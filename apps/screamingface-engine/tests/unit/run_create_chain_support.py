"""One Run from ``POST /runs`` to its settled Candidate, in this process.

FEATURE: Router Recipe extension, rollout and withdrawal (C12, C19). The real route registers the
Run on a real SQLite registry, the real driver starts its Candidate, the real queue runner encodes
the message, a real worker supervisor claims those exact bytes, the real warm child's run step runs
the recipe, and the real outcome writer settles the Candidate.

WHY in this process: a broker, a spawned interpreter and two released builds belong to the hosted
rollout check. What stands in here is only the queue's transport (a list of the published bytes),
the event stream and the outcome stream (the Engine's own in-memory adapters), the child's process
(a task over a real control pipe) and the Gateway's HTTP (a transport that records every request).
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import os
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, cast

import httpx
import pytest
from router_block_support import world as gateway_world
from router_support import router_gateway
from routing_support import CHAT_PATH, CLASSIFICATIONS_PATH, Gateway
from run_driver_support import drivers
from run_registry_support import Registry
from test_router_spec_version_fence import _Claimed
from test_runs_routes import ALICE, LIFETIME_S, _Engine
from test_schedule_time_admission_rest import _FakeControl, _FakeQueue
from test_worker_topic_claim import _Fleet, _gate

from screamingface_engine import child_protocol, job_env
from screamingface_engine.adapters.memory import (
    InMemoryCandidateOutcomeStream,
    InMemoryEventStream,
    InMemoryTopicClaims,
)
from screamingface_engine.adapters.queue_runner import QueueJobRunner
from screamingface_engine.artifacts.run_results import EMPTY_RESULT_SHA256, result_prefix
from screamingface_engine.benchmarks.contract import decode_candidate_invocation
from screamingface_engine.runner import main
from screamingface_engine.runs.consumer import OutcomeWriter
from screamingface_engine.runs.records import owner_key
from screamingface_engine.worker.supervisor import RunSupervisor
from screamingface_engine.world.candidate_adapter import install_candidate_invocation
from screamingface_engine.world.factory import SharedWorld

WORKER: Final = "worker-1"
WAIT_S: Final = 10.0


@dataclass
class HeldGateway(Gateway):
    """The recording Gateway, whose classification waits for ``resume`` while ``held_open``."""

    held_open: bool = False
    arrived: asyncio.Event = field(default_factory=asyncio.Event)
    resume: asyncio.Event = field(default_factory=asyncio.Event)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        if self.held_open and request.url.path == CLASSIFICATIONS_PATH:
            self.arrived.set()
            await self.resume.wait()
        return await super().handle(request)


class _Frames(InMemoryEventStream):
    """The run subjects, shared by the App, the worker and its children."""

    async def flush(self) -> None:
        """Nothing is buffered: a publish has landed when it returns."""


class _Child:
    """A launched child whose process is a task."""

    def __init__(self, task: asyncio.Task[int]) -> None:
        self._task = task
        self.returncode: int | None = None
        self.stdout: Any = None
        self.stderr: Any = None

    async def wait(self) -> int:
        await asyncio.wait({self._task})
        if self.returncode is None:
            failed = self._task.cancelled() or self._task.exception() is not None
            self.returncode = 1 if failed else self._task.result()
        return self.returncode

    def terminate(self) -> None:
        self._task.cancel()

    def kill(self) -> None:
        self._task.cancel()


class _Children:
    """The worker's launcher: a RUN_SPEC on stdin, the SETTLED line back on a real pipe."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._monkeypatch = monkeypatch
        self.launched: list[dict[str, str]] = []
        self._controls: dict[int, int] = {}

    async def launch(self, env: Mapping[str, str], *, io_budget: Callable[[], int]) -> _Child:
        self.launched.append(dict(env))
        read_fd, write_fd = os.pipe()
        # WHY set first: the child writes these into its environment itself, and monkeypatch
        # restores only what it set.
        written = {job_env.IO_CONCURRENCY: "1", child_protocol.CONTROL_FD_ENV: str(write_fd)}
        for name, value in {**env, **written}.items():
            self._monkeypatch.setenv(name, value)
        spec = child_protocol.encode_spec(dict(env), io_concurrency=io_budget())
        child = _Child(asyncio.create_task(main._warm_process(os.environ, io.BytesIO(spec))))
        self._controls[id(child)] = read_fd
        return child

    async def settlement(self, proc: _Child) -> child_protocol.Settled | None:
        """The child's SETTLED line, after its READY and its ACK."""
        with os.fdopen(self._controls.pop(id(proc)), "rb") as control:
            lines = control.read().splitlines()
        return child_protocol.decode_settled(lines[2]) if len(lines) == 3 else None

    def close(self) -> None:
        for read_fd in self._controls.values():
            os.close(read_fd)
        self._controls.clear()


@dataclass(frozen=True)
class Ending:
    """How a Run and its one Candidate ended, as the registry records it."""

    candidate: str
    error_code: str | None
    run: str


@dataclass(frozen=True)
class Effects:
    """Everything a start can leave behind: Runs, queued messages, children, Gateway requests."""

    runs: int
    queued: int
    children: int
    requests: int


class Chain:
    """One App and one worker over one registry, one queue and one Gateway."""

    def __init__(
        self, registry: Registry, gateway: HeldGateway, results: Path, children: _Children
    ) -> None:
        self.gateway, self.frames, self.queue = gateway, _Frames(), _FakeQueue()
        self.claims, self._outcomes = InMemoryTopicClaims(), InMemoryCandidateOutcomeStream()
        self._registry, self._results, self._children = registry, results, children
        runner = QueueJobRunner(
            queue=self.queue,
            publisher=self.frames,
            control=_FakeControl(),
            clock=registry.clock,
            capability_lifetime_s=LIFETIME_S,
        )
        self._drivers = drivers(registry.store, cast(Any, runner), registry.clock)
        self.engine = _Engine(registry, runner=cast(Any, runner))
        self.engine.app.state.prepared_inputs = None
        self.engine.app.state.run_drivers = self._drivers
        self._writer = OutcomeWriter(self._outcomes, registry.store, retry_s=0.05)
        self._worker = RunSupervisor(
            publisher=self.frames,
            memory_budget_bytes=1024**3,
            launcher=children,
            io_capacity=4,
            draining=asyncio.Event(),
            terminating=asyncio.Event(),
            children=set(),
            children_by_topic={},
            cancelled=set(),
            worker_id=WORKER,
            outcomes=self._outcomes,
            claim_gate=_gate(WORKER, self.claims, _Fleet()),
        )

    # --- the operator --------------------------------------------------------------------------

    def advertise(self, *ids: str) -> None:
        """The capability ids this App advertises from now on."""
        state = self.engine.app.state
        state.settings = state.settings.model_copy(update={"advertised_capabilities": list(ids)})

    # --- the caller ----------------------------------------------------------------------------

    async def post(self, client_key: str, url4: str) -> httpx.Response:
        """``POST /runs`` with one Candidate."""
        return await self.engine.create(
            client_key=client_key, candidates=[{"name": "c0", "url4": url4}]
        )

    async def accepted(self, client_key: str, url4: str) -> str:
        """The id of a Run the App accepted."""
        resp = await self.post(client_key, url4)
        assert resp.status_code == 201, resp.text
        return resp.json()["id"]

    async def ended(self, run_id: str) -> Ending:
        """The recorded ending, once ``GET /runs/{id}`` no longer reads the Run as running."""
        async with asyncio.timeout(WAIT_S):
            while (await self._read(run_id))["state"] == "running":
                await asyncio.sleep(0.01)
        record = await self._registry.store.get(owner_key(ALICE["X-User-Email"]), run_id)
        assert record is not None
        (candidate,) = record.candidates
        return Ending(candidate.state, candidate.error_code, record.state)

    async def _read(self, run_id: str) -> dict[str, Any]:
        resp = await self.engine.client.get(f"/runs/{run_id}", headers=ALICE)
        assert resp.status_code == 200, resp.text
        return resp.json()

    def result(self, run_id: str) -> str:
        """The one result stored for the Run's Candidate, as the run wrote it."""
        # WHY skipped: the run writes this empty object first, to prove its store before any call.
        stored = [
            path
            for path in (self._results / result_prefix(run_id, 0)).iterdir()
            if path.name != EMPTY_RESULT_SHA256
        ]
        assert len(stored) == 1, stored
        return stored[0].read_text()

    def answer(self, run_id: str) -> str:
        """The answer in the result of a linked Candidate."""
        output, _, refusal = decode_candidate_invocation(self.result(run_id))
        assert refusal is None
        return output

    # --- the App's driver and the worker -------------------------------------------------------

    async def drive(self) -> None:
        """One pass of the App's driver over every Run the registry says is due."""
        for run_id in await self._drivers.tick():
            await self._drivers.drive_once(run_id)

    async def queued(self) -> bytes:
        """Drive, and the one message that put on the queue."""
        before = len(self.queue.published)
        await self.drive()
        published = self.queue.published[before:]
        assert len(published) == 1, f"{len(published)} messages queued"
        return published[0]

    async def deliver(self, message: bytes) -> _Claimed:
        """The worker takes ``message`` and sees its run through."""
        delivery = _Claimed(message)
        async with asyncio.timeout(WAIT_S):
            await self._worker.supervise(cast(Any, delivery))
        return delivery

    async def classifying(self, run_id: str, running: asyncio.Task[_Claimed]) -> None:
        """Until the running child's classification is held; a Run that ended first fails here."""
        arrived = asyncio.create_task(self.gateway.arrived.wait())
        await asyncio.wait({arrived, running}, timeout=WAIT_S, return_when=asyncio.FIRST_COMPLETED)
        arrived.cancel()
        assert self.gateway.arrived.is_set(), await self.ended(run_id)

    async def finish(self, run_id: str) -> Ending:
        """Start an accepted Run, run its message and wait for its ending."""
        await self.deliver(await self.queued())
        return await self.ended(run_id)

    # --- what happened -------------------------------------------------------------------------

    @property
    def launched(self) -> list[dict[str, str]]:
        """The environment of every child the worker launched."""
        return self._children.launched

    def chats(self) -> list[str]:
        """The model of every chat call, sorted: independent sources may call in any order."""
        return sorted(body["model"] for body in self.gateway.posts(CHAT_PATH))

    async def effects(self) -> Effects:
        listed = await self.engine.client.get("/runs", headers=ALICE)
        assert listed.status_code == 200, listed.text
        return Effects(
            len(listed.json()["runs"]),
            len(self.queue.published),
            len(self.launched),
            len(self.gateway.requests),
        )

    # --- lifetime ------------------------------------------------------------------------------

    @asynccontextmanager
    async def writing(self) -> AsyncIterator[None]:
        """The App's outcome writer, running until the block ends."""
        writing = asyncio.create_task(self._writer.run())
        try:
            yield
        finally:
            writing.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await writing
            self._children.close()
            await self.engine.client.aclose()


@asynccontextmanager
async def open_chain(
    registry: Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Chain]:
    """The chain, its children running over one world on the recording Gateway."""
    results = tmp_path / "results"
    # The worker's own deployment settings, which every child inherits.
    deployed = {
        job_env.RECLAIM_OWNER: "worker",
        job_env.RUN_RESULTS_STORE: "filesystem",
        job_env.RUN_RESULTS_DIR: str(results),
        job_env.ARTIFACTS_DIR: str(tmp_path / "artifacts"),
    }
    for name, value in deployed.items():
        monkeypatch.setenv(name, value)
    gateway = HeldGateway(script=router_gateway().script)
    chain = Chain(registry, gateway, results, _Children(monkeypatch))
    async with gateway_world(gateway) as node:
        # WHY: a Router runs only inside a Candidate call, whose route a Benchmark world installs.
        install_candidate_invocation(node)

        async def warm_up(environ: Mapping[str, str]) -> main.WarmState:
            """A warm child's boot: the broker and the world it would have built ahead."""
            del environ
            shared = SharedWorld(io=node, section=None)
            return main.WarmState(publisher=chain.frames, world_ok=True, shared=shared)

        monkeypatch.setattr(main, "warm_up", warm_up)
        async with chain.writing():
            yield chain
