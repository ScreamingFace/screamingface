"""FEATURE: the C14 X5 M2 fake child and launcher behind the real supervisor's launch seam.

STORY: as a researcher, every Router-input read a child makes is decided by the landed in-memory
ClaimFence, and the Engine's own supervisor decides what the child's exit means for the Candidate.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID, uuid4

from x5_fence import (
    CapabilityBase,
    ClaimGrant,
    ClaimRefusal,
    PreparedKind,
    RefusalClass,
    VerifiedInput,
)
from x5_fence_controls import QualificationFence
from x5_oracles import ChildDisposition, child_disposition

from screamingface_engine import job_env
from screamingface_engine.adapters.memory import InMemoryEventStream
from screamingface_engine.child_protocol import Settled
from screamingface_engine.subjects import RUN_ROOT_NODE
from url4.streaming.protocol import ErrorInfo, TerminatedData, TerminatedEvent, source_for

ROUTER_INPUT_UNAVAILABLE = "router_input_unavailable"
STALE_SETTLEMENT = "stale_child_settled"
WAIT_S = 5.0


class Barrier:
    """A child parks here until the test resumes it."""

    def __init__(self) -> None:
        self.parked = asyncio.Event()
        self.resume = asyncio.Event()

    async def __call__(self) -> None:
        self.parked.set()
        await self.resume.wait()

    async def reached(self, run: asyncio.Task[None]) -> None:
        """Wait until the child parks; a supervision that ended first raises its own error."""
        waiter = asyncio.create_task(self.parked.wait())
        await asyncio.wait({waiter, run}, timeout=WAIT_S, return_when=asyncio.FIRST_COMPLETED)
        waiter.cancel()
        if not self.parked.is_set():
            if run.done():
                run.result()
            raise AssertionError("the child never parked")


async def cancelled(run: asyncio.Task[None]) -> None:
    """The worker dies: its supervision is cancelled before it publishes or acks."""
    run.cancel()
    [ended] = await asyncio.gather(run, return_exceptions=True)
    assert isinstance(ended, asyncio.CancelledError)


@dataclass(slots=True)
class ChildObservation:
    worker: str
    claim_id: UUID
    refusal: RefusalClass | None = None
    released_bytes: int = 0
    provider_calls: int = 0
    exit_code: int | None = None
    frames: list[str] = field(default_factory=list)
    settlement: Settled | None = None


class ChildExecution:
    """One run's child: it reads Router input only through the fence, then reports.

    INVARIANT (D2): `superseded` and `terminal` step aside with exit 0, no frame and no
    settlement; any other refusal fails closed with its own `failed` frame and settlement.
    """

    fail_closed_exit = 1

    def __init__(
        self,
        fence: QualificationFence,
        capability: CapabilityBase,
        stream: InMemoryEventStream,
        *,
        worker: str,
        binding: str = "router-a",
        hold: Barrier | None = None,
    ) -> None:
        self.fence, self.capability, self.stream = fence, capability, stream
        self.binding, self.hold = binding, hold
        self.observation = ChildObservation(worker, uuid4())

    async def run(self, topic: str) -> int:
        seen = self.observation
        begun = await self.fence.begin(self.capability, seen.claim_id, seen.worker)
        if self.hold is not None:
            await self.hold()
        if isinstance(begun, ClaimRefusal):
            return await self._refused(topic, begun)
        return await self._read(topic, begun)

    async def _read(self, topic: str, grant: ClaimGrant) -> int:
        read = await self.fence.release(grant, self.binding, PreparedKind.DEFINITION)
        if isinstance(read, ClaimRefusal):
            return await self._refused(topic, read)
        return await self._succeed(topic, read)

    async def _succeed(self, topic: str, read: VerifiedInput) -> int:
        self.observation.released_bytes = len(read.data)
        self.observation.provider_calls += 1  # WHY: the provider stub runs only after a release
        await self._terminate(topic, "succeeded", None)
        self.observation.settlement = Settled("succeeded", None, Decimal(0))
        return 0

    async def _refused(self, topic: str, refusal: ClaimRefusal) -> int:
        self.observation.refusal = refusal.refusal
        self.observation.released_bytes = refusal.bytes_released  # WHY: the fence's count
        if child_disposition(refusal) is ChildDisposition.STEP_ASIDE:
            return self._step_aside()
        return await self._fail_closed(topic)

    def _step_aside(self) -> int:
        return 0

    async def _fail_closed(self, topic: str) -> int:
        await self._terminate(topic, "failed", ROUTER_INPUT_UNAVAILABLE)
        self.observation.settlement = Settled("failed", ROUTER_INPUT_UNAVAILABLE, Decimal(0))
        return self.fail_closed_exit

    async def _terminate(
        self, topic: str, status: Literal["succeeded", "failed"], code: str | None
    ) -> None:
        """The child's own root terminal frame, as the runner's lifecycle publishes it."""
        error = None if code is None else ErrorInfo(code=code, message="Router input refused")
        frame = TerminatedEvent(
            id=uuid4().hex,
            source=source_for(topic, RUN_ROOT_NODE),
            subject=topic,
            time=datetime.now(UTC),
            data=TerminatedData(status=status, error=error),
        )
        await self.stream.publish(topic, frame)
        self.observation.frames.append(status)


class ExitZeroFailClosedChild(ChildExecution):
    """Not a defect: the real runner exits 0 after a run whatever its outcome."""

    fail_closed_exit = 0


class ExitNonZeroChild(ChildExecution):
    """Defect: a step-aside child exits 1, which the supervisor classifies `child_exited`."""

    def _step_aside(self) -> int:
        return 1


class SettlingStepAsideChild(ChildExecution):
    """Defect: a step-aside child reports a settlement, which the supervisor relays."""

    def _step_aside(self) -> int:
        self.observation.settlement = Settled("failed", STALE_SETTLEMENT, Decimal(0))
        return 0


class StepAsideOnFailClosedChild(ChildExecution):
    """Defect: a fail-closed refusal is mapped to step-aside, so the Candidate never settles."""

    async def _fail_closed(self, topic: str) -> int:
        return self._step_aside()


class NaiveFence(QualificationFence):
    """Defect: release never compares the grant's epoch, so a stale child reads bytes."""

    async def release(
        self, grant: ClaimGrant, router_binding: str, kind: PreparedKind
    ) -> VerifiedInput | ClaimRefusal:
        state = self._states[(grant.run_id, grant.candidate)]
        accepted = state.accepted.get((router_binding, kind))
        if accepted is None or grant.epoch >= state.current_epoch:
            return await super().release(grant, router_binding, kind)
        async with state.lock:
            self._record(state, "release", "granted", grant.epoch, grant.claim_id)
        return VerifiedInput(kind, accepted.digest, accepted.data)


class FakeProc:
    """The `_ChildProcess` slice the supervisor reads: no pid, no pipes, a cancellable run."""

    stdout: Any = None
    stderr: Any = None
    pid: int | None = None

    def __init__(self, child: ChildExecution, topic: str) -> None:
        self.child = child
        self.returncode: int | None = None
        self._done = asyncio.Event()
        self._task = asyncio.create_task(child.run(topic))
        self._task.add_done_callback(self._exited)

    def _exited(self, task: asyncio.Task[int]) -> None:
        if self.returncode is None:
            # WHY 70: a child that raised is a harness bug, and the supervisor must not see 0.
            self.returncode = 70 if task.cancelled() or task.exception() else task.result()
        self.child.observation.exit_code = self.returncode
        self._done.set()

    async def wait(self) -> int:
        await self._done.wait()
        assert self.returncode is not None
        return self.returncode

    def _signal(self, number: int) -> None:
        if self.returncode is None and not self._task.done():
            self.returncode = self.child.observation.exit_code = -number
            self._task.cancel()

    def terminate(self) -> None:
        self._signal(15)

    def kill(self) -> None:
        self._signal(9)


class FakeLauncher:
    """Stands where `DirectLauncher` stood and hands the supervisor one fake child per launch."""

    def __init__(self, spawn: Callable[[], ChildExecution]) -> None:
        self.spawn = spawn
        self.children: list[ChildExecution] = []

    @property
    def launches(self) -> int:
        return len(self.children)

    async def launch(self, env: Mapping[str, str], *, io_budget: Callable[[], int]) -> FakeProc:
        del io_budget
        child = self.spawn()
        self.children.append(child)
        return FakeProc(child, env[job_env.TOPIC])

    async def settlement(self, proc: FakeProc) -> Settled | None:
        return proc.child.observation.settlement
