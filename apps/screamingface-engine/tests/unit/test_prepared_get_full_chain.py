"""A prepared root GET from its route to the App's terminal, over the deployed path (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. The real root handler admits the GET and queues its run;
a worker claims the queued bytes, confirms its claim and is granted by the App's begin; the run's
warm child reads its prepared question with that grant, runs the Router against the gateway and
reports its ending; the worker proposes it, and the App's outcome writer commits it and appends
the run's one terminal.
STORY: as an SDK caller with a prepared Router question, my GET runs once and ends with the App's
terminal, however often its message or its proposal is delivered.

INVARIANT: the child's frames reach the subject and its terminal does not: the App appends the
kind it committed, once.
INVARIANT: a copy of the start delivered again, before or after the App settled, launches no
child and calls no provider; a proposal delivered again commits and appends nothing more.

WHY in this process: a spawned child would need the whole world config. The child here is the
warm child's own run step, given its RUN_SPEC on stdin and reporting on a real control pipe; its
world is the test gateway's. The envelope is exactly the bytes the route queued.
Needs PostgreSQL (`URL4_CLOUD_TEST_PG=1`) and a broker (`URL4_CLOUD_TEST_NATS_URL`).
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import os
from collections.abc import AsyncIterator, Callable, Mapping
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, Final
from uuid import UUID, uuid4

import asyncpg
import pytest
import pytest_asyncio
from _fakes import FixedGate
from nats.aio.client import Client
from nats.js.errors import NotFoundError
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import OTHER_WORKER, WORKER, open_authority
from prepared_input_support import POSTGRES, SCHEMA, World, world
from pydantic import SecretStr
from router_block_support import SCOPE
from router_block_support import world as gateway_world
from router_support import router_gateway
from run_registry_support import postgres_server
from test_prepared_input_round_trip import SECRET as GRANT
from test_prepared_input_round_trip import app, claims, nc
from test_prepared_root_get_start import _get, _Node, _upload
from test_queue_schedule_unknown_publish import LEASE_S, _Control, _Queue
from test_root_target_limit import SECRET, WINDOW_S
from test_runner_prepared_get import _Sink
from test_topic_claims_contract import NATS_URL, NO_BROKER
from test_worker_topic_claim import _Fleet, _gate

from screamingface_engine import child_protocol, job_env
from screamingface_engine.adapters.candidate_outcomes_jetstream import (
    CandidateOutcomesStreamConfig,
    JetStreamCandidateOutcomeStream,
)
from screamingface_engine.adapters.jetstream import JetStreamPublisher
from screamingface_engine.adapters.queue_runner import QueueJobRunner
from screamingface_engine.adapters.topic_claims_jetstream import JetStreamTopicClaims
from screamingface_engine.app import create_app
from screamingface_engine.candidate_outcomes import CandidateOutcome, EndReport
from screamingface_engine.config import Settings
from screamingface_engine.prepared_grant_token import read_grant
from screamingface_engine.runner import main
from screamingface_engine.runner.executor import Url4Executor
from screamingface_engine.runner.operation_capture import OperationCapturingExecutor
from screamingface_engine.runner_queue import decode_message
from screamingface_engine.runs.consumer import OutcomeWriter
from screamingface_engine.runs.prepared_grant import GrantKey
from screamingface_engine.runs.prepared_outcomes import PreparedOutcomes
from screamingface_engine.runs.prepared_stops import PreparedStops
from screamingface_engine.runs.prepared_wiring import prepared_stops
from screamingface_engine.subjects import EVENTS_STREAM, RUN_ROOT_NODE, subject_for
from screamingface_engine.testing import InMemoryEventStream
from screamingface_engine.worker.prepared_start import PreparedBegin
from screamingface_engine.worker.supervisor import RunSupervisor
from url4.streaming.codec import decode
from url4.streaming.protocol import OutboundFrame, TerminatedEvent, source_for

pytestmark = [*POSTGRES, NO_BROKER]
__all__ = ["app", "claims", "nc", "orm_cache_cleared", "postgres_server", "world"]

BUDGET_S: Final = 5.0
WAIT_S: Final = 20.0


class _Delivery:
    """One delivery of the queued run: the envelope's bytes, exactly as the route queued them."""

    def __init__(self, data: bytes, delivered: int) -> None:
        self.data = data
        self.metadata = SimpleNamespace(timestamp=datetime.now(UTC), num_delivered=delivered)
        self.headers, self.acks = None, 0

    async def ack(self) -> None:
        self.acks += 1

    async def in_progress(self) -> None:
        return None


class _Child:
    """A launched child, in this process: its task is the warm child's run step."""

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


class _WarmChildren:
    """A worker's launcher: each launch hands a RUN_SPEC carrying the grant to the warm child's
    run step over stdin, and reads its SETTLED line back off a real control pipe, as the warm pool
    does."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._monkeypatch = monkeypatch
        self.grants: list[str | None] = []
        self._controls: dict[int, int] = {}

    async def launch(
        self, env: Mapping[str, str], *, io_budget: Callable[[], int], grant: str | None = None
    ) -> _Child:
        self.grants.append(grant)
        read_fd, write_fd = os.pipe()
        # WHY set first: the child writes these into its environment itself, and monkeypatch
        # restores only what it set.
        written = {job_env.IO_CONCURRENCY: "1", child_protocol.CONTROL_FD_ENV: str(write_fd)}
        for name, value in {**env, **written}.items():
            self._monkeypatch.setenv(name, value)
        spec = child_protocol.encode_spec(dict(env), io_concurrency=io_budget(), grant=grant)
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


class _Proposals(JetStreamCandidateOutcomeStream):
    """The workers' end of the outcome channel, keeping what was published on it."""

    def __init__(self, config: CandidateOutcomesStreamConfig) -> None:
        super().__init__(NATS_URL, config=config)
        self.sent: list[CandidateOutcome] = []

    async def publish(self, topic: str, outcome: CandidateOutcome) -> None:
        await super().publish(topic, outcome)
        self.sent.append(outcome)


class _Settling(PreparedOutcomes):
    """The App's consumer of terminal proposals, keeping what each settle answered."""

    def __init__(self, stops: PreparedStops) -> None:
        super().__init__(stops)
        self.answers: list[bool] = []

    async def settle(self, topic: str, outcome: CandidateOutcome) -> bool:
        answer = await super().settle(topic, outcome)
        self.answers.append(answer)
        return answer


class _NoRuns:
    """The Runs registry: a prepared root GET is no Run, so nothing of it reaches here."""

    def __init__(self) -> None:
        self.topics: list[str] = []

    async def settle(self, topic: str, outcome: CandidateOutcome) -> None:
        self.topics.append(topic)


class _Chain:
    """The App and two workers of one fleet, over one broker and one database."""

    def __init__(self, world: World, claims: JetStreamTopicClaims, nc: Client) -> None:
        self.topic = f"prepared-chain-{uuid4().hex}"
        self.gateway, self.claims, self._world, self._nc = router_gateway(), claims, world, nc
        self._app_frames, self._worker_frames = JetStreamPublisher(NATS_URL), None
        settings = Settings(
            jwt_secret=SECRET, iat_window_s=WINDOW_S, prepared_input_grant_key=SecretStr(GRANT)
        ).model_copy(update={"advertised_capabilities": ["router-v1", "router-placement-v1"]})
        queue, now = _Queue(), datetime.now(UTC)
        runner = QueueJobRunner(
            queue=queue,
            publisher=self._app_frames,
            control=_Control(),
            clock=lambda: datetime.now(UTC),
            capability_lifetime_s=58_800,
            caller_inflight_cap=1,
            state_cache_ttl_s=0.0,
            reservation_lease_s=LEASE_S,
        )
        served = create_app(
            settings,
            stream=InMemoryEventStream(),
            job_runner=runner,
            clock=lambda: now,
            interest=FixedGate(present=True),
        )
        # WHY set after create_app: the test transport runs no lifespan, so nothing resets it.
        served.state.prepared_inputs = world.store()
        self.node = _Node(served, queue, runner, now)
        stops = prepared_stops(settings, world.store(), runner)
        assert stops is not None
        self.consumer, self.registry = _Settling(stops), _NoRuns()
        # WHY a fresh channel: the broker is shared, and a work queue keeps what is unacked.
        channel = CandidateOutcomesStreamConfig(name=f"test-outcomes-{uuid4().hex}", ack_wait_s=2)
        self.proposals = _Proposals(channel)
        self._app_outcomes = JetStreamCandidateOutcomeStream(NATS_URL, config=channel)
        self._writing: asyncio.Task[None] | None = None
        self._children: dict[str, _WarmChildren] = {}
        self._workers: dict[str, RunSupervisor] = {}

    def staff(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Two workers of one fleet, each launching its children in this process."""
        fleet, frames = _Fleet(), JetStreamPublisher(NATS_URL)
        self._worker_frames = frames
        for name in (WORKER, OTHER_WORKER):
            self._children[name] = _WarmChildren(monkeypatch)
            self._workers[name] = RunSupervisor(
                publisher=frames,
                memory_budget_bytes=1024**3,
                launcher=self._children[name],
                io_capacity=4,
                draining=asyncio.Event(),
                terminating=asyncio.Event(),
                children=set(),
                children_by_topic={},
                cancelled=set(),
                worker_id=name,
                outcomes=self.proposals,
                claim_gate=_gate(name, self.claims, fleet),
                prepared=PreparedBegin(self._nc, budget_s=BUDGET_S),
            )

    async def start(self) -> bytes:
        """The caller's GET, admitted and queued: the queued envelope's bytes."""
        await self.proposals.ensure_stream()
        await open_authority(self._world.conn, key_id=GrantKey(GRANT.encode()).key_id)
        await _upload(self.node)
        resp = await _get(self.node, topic=self.topic)
        assert resp.status_code == 202, resp.text
        (envelope,) = self.node.queue.published
        return envelope

    async def deliver(self, envelope: bytes, worker: str, delivered: int = 1) -> _Delivery:
        delivery = _Delivery(envelope, delivered)
        async with asyncio.timeout(WAIT_S):
            await self._workers[worker].supervise(delivery)
        return delivery

    def launched(self, worker: str) -> list[str | None]:
        return self._children[worker].grants

    async def settled(self, count: int) -> None:
        """Until the App's outcome writer, started on first use, settled ``count`` proposals."""
        if self._writing is None:
            writer = OutcomeWriter(
                self._app_outcomes, self.registry, retry_s=0.05, prepared=self.consumer
            )
            self._writing = asyncio.create_task(writer.run())
        async with asyncio.timeout(WAIT_S):
            while len(self.consumer.answers) < count:
                assert not self._writing.done(), "the outcome writer stopped"
                await asyncio.sleep(0.02)

    async def frames(self) -> list[OutboundFrame]:
        """Every frame stored on the run's subject, oldest first."""
        js, frames, seq = self._nc.jetstream(), [], 1
        while True:
            try:
                msg = await js.get_msg(
                    EVENTS_STREAM, seq=seq, subject=subject_for(self.topic), next=True
                )
            except NotFoundError:
                return frames
            frames.append(decode(msg.data or b""))
            seq = (msg.seq or seq) + 1

    async def row(self, admission: UUID) -> asyncpg.Record:
        row = await self._world.conn.fetchrow(
            f"SELECT terminal_kind, terminal_at FROM {SCHEMA}.admission_decisions "
            "WHERE admission_id = $1",
            admission,
        )
        assert row is not None
        return row

    async def aclose(self) -> None:
        if self._writing is not None:
            self._writing.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._writing
        for children in self._children.values():
            children.close()
        for closing in (self.proposals, self._app_outcomes, self._app_frames, self._worker_frames):
            if closing is not None:
                await closing.close()
        with contextlib.suppress(NotFoundError):
            await self._nc.jetstream().delete_stream(self.proposals.config.name)


@pytest_asyncio.fixture
async def chain(
    world: World,
    claims: JetStreamTopicClaims,
    nc: Client,
    app: None,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[_Chain]:
    """The chain, beside the App serving begins and reads. WHY these seams: the child builds no
    world ahead and exports no spans; its executor is the one the run mode wraps, over the
    gateway."""
    built, publishers = _Chain(world, claims, nc), list[JetStreamPublisher]()
    async with gateway_world(built.gateway) as node:

        async def warm_up(environ: Mapping[str, str]) -> main.WarmState:
            del environ
            publishers.append(JetStreamPublisher(NATS_URL))
            return main.WarmState(publisher=publishers[-1], world_ok=True)

        def executor(env: Mapping[str, str], *args: Any, **kwargs: Any) -> Any:
            del env, args
            return OperationCapturingExecutor(
                Url4Executor(
                    node,
                    request_scope_factory=lambda: SCOPE,
                    prepared_inputs=kwargs["prepared_inputs"],
                )
            )

        monkeypatch.setattr(main, "warm_up", warm_up)
        monkeypatch.setattr(main, "build_executor", executor)
        monkeypatch.setattr(main, "span_sink", lambda env: _Sink())
        monkeypatch.setenv(job_env.NATS_URL, NATS_URL)
        for name in (job_env.RESULT_PREFIX, job_env.RECLAIM_OWNER, job_env.TRACEPARENT):
            monkeypatch.delenv(name, raising=False)
        built.staff(monkeypatch)
        try:
            yield built
        finally:
            await built.aclose()
            for publisher in publishers:
                await publisher.close()


def _terminals(frames: list[OutboundFrame]) -> list[TerminatedEvent]:
    return [frame for frame in frames if isinstance(frame, TerminatedEvent)]


async def test_a_prepared_root_get_runs_once_from_its_route_to_the_apps_terminal(
    chain: _Chain,
) -> None:
    envelope = await chain.start()
    env = decode_message(envelope)
    admission = UUID(env[job_env.PREPARED_ADMISSION])
    # A claimed start, marked with its admission, that stores no result.
    assert (env[job_env.EXCLUSIVE], env[job_env.SPEC_VERSION]) == ("1", job_env.ROUTER_SPEC_VERSION)
    assert job_env.RESULT_PREFIX not in env

    delivery = await chain.deliver(envelope, WORKER)

    # The worker confirmed its claim, was granted for this admission, and launched with the grant.
    (token,) = chain.launched(WORKER)
    grant = read_grant(token)
    assert grant is not None and (grant.admission_id, grant.worker) == (admission, WORKER)
    claim = await chain.claims.read(chain.topic)
    assert claim is not None and (claim.holder, claim.finished) == (WORKER, True)
    assert delivery.acks == 1
    # The child read its question and ran the Router; its frames are there, its terminal is not.
    assert chain.gateway.calls() != []
    ran = await chain.frames()
    assert ran != [] and _terminals(ran) == []
    # Its ending is one proposal naming the admission and the grant the child was launched with.
    (proposal,) = chain.proposals.sent
    assert (proposal.status, proposal.error_code, proposal.admission_id, proposal.end_report) == (
        "succeeded",
        None,
        admission,
        EndReport(grant.claim_id, grant.epoch),
    )

    await chain.settled(1)

    assert (chain.consumer.answers, chain.registry.topics) == ([True], [])
    assert (await chain.row(admission))["terminal_kind"] == "succeeded"
    *frames, last = await chain.frames()
    assert frames == ran
    assert isinstance(last, TerminatedEvent)
    assert (last.data.status, last.data.error) == ("succeeded", None)
    assert last.source == source_for(chain.topic, RUN_ROOT_NODE)


async def test_a_start_or_a_proposal_delivered_again_runs_nothing_and_appends_nothing(
    chain: _Chain,
) -> None:
    envelope = await chain.start()
    admission = UUID(decode_message(envelope)[job_env.PREPARED_ADMISSION])
    await chain.deliver(envelope, WORKER)
    calls = len(chain.gateway.calls())

    # Another worker gets a copy before the App settled: the claim it would need is finished.
    early = await chain.deliver(envelope, OTHER_WORKER, delivered=2)
    await chain.settled(1)
    committed = await chain.row(admission)
    # The proposal sent again, as a publish whose answer was lost is.
    (proposal,) = chain.proposals.sent
    await chain.proposals.publish(chain.topic, proposal)
    await chain.settled(2)
    # The first worker gets a copy after the App's terminal.
    late = await chain.deliver(envelope, WORKER, delivered=3)

    assert (early.acks, late.acks) == (1, 1)
    assert (len(chain.launched(WORKER)), chain.launched(OTHER_WORKER)) == (1, [])
    assert len(chain.gateway.calls()) == calls
    assert chain.proposals.sent == [proposal, proposal]
    assert (chain.consumer.answers, chain.registry.topics) == ([True, True], [])
    assert await chain.row(admission) == committed
    frames = await chain.frames()
    assert _terminals(frames) == [frames[-1]]
