"""FEATURE: the C14 X5 M2 world on the Engine's own broker-free worker seams.

STORY: as a researcher, I drive real `Worker`s whose supervisor, claim gate and outcome retries
are unmodified, over an in-memory transport, so every claim, ack, frame and outcome decision
under test is made by Engine code.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from x5_child import Barrier, ChildExecution, FakeLauncher
from x5_fence import JournalHook
from x5_fence_controls import QualificationFence
from x5_fence_protocol import InMemoryFenceBridge, M2Fence
from x5_oracles import AcceptedInput, ManualClock, PreparedKind, assert_authority_order
from x5_pg_profiles import FIXTURE_START_WINDOW_S, derived_exact_claim_age_s

from screamingface_engine.adapters.memory import (
    InMemoryCandidateOutcomeStream,
    InMemoryEventStream,
    InMemoryTopicClaims,
)
from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.runner_queue import encode_message
from screamingface_engine.topic_claims import Claim, TopicClaimsUnavailable
from screamingface_engine.worker.loop import Worker
from screamingface_engine.worker.supervisor import DirectLauncher
from url4.streaming.protocol import OutboundFrame, TerminatedEvent

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
RUN = "c14-x5-m2"
TOPIC = "c14x5m2".ljust(64, "0")
BUDGET_S = 0.05
WAIT_S = 5.0
DEFAULT_CLAIMS_MAX_AGE_S: float = derived_exact_claim_age_s()


class RunStream(InMemoryEventStream):
    """The run subject; it also records each terminal frame as `(status, code)`."""

    def __init__(self) -> None:
        super().__init__()
        self.terminals: list[tuple[str, str | None]] = []

    async def publish(self, topic: str, event: OutboundFrame) -> None:
        await super().publish(topic, event)
        if isinstance(event, TerminatedEvent):
            error = event.data.error
            self.terminals.append((event.data.status, None if error is None else error.code))

    async def flush(self) -> None:
        return None


class Outcomes(InMemoryCandidateOutcomeStream):
    """The outcome stream. The Candidate's first outcome makes its read authority terminal."""

    def __init__(self, fence: M2Fence, *, admission_id: str = RUN, slot_index: int = 0) -> None:
        super().__init__()
        self.fence, self.admission_id, self.slot_index = fence, admission_id, slot_index
        self.seen: list[tuple[str, CandidateOutcome]] = []

    async def publish(self, topic: str, outcome: CandidateOutcome) -> None:
        await super().publish(topic, outcome)
        self.seen.append((topic, outcome))
        await self.fence.terminal(self.admission_id, self.slot_index, "settled")


class UnreachableClaims(InMemoryTopicClaims):
    """A bucket this worker cannot reach. WHY only `claim`: the gate fails open on that first
    read, so this worker never wins, takes over or finishes a claim."""

    def __init__(self, mode: str) -> None:
        super().__init__()
        self.mode = mode

    async def claim(self, topic: str, worker_id: str) -> Claim:
        if self.mode == "slow":
            await asyncio.Event().wait()  # WHY: only the worker's own claim budget ends this
        raise TopicClaimsUnavailable("the claim bucket is unreachable")


@dataclass(eq=False)
class Message:
    data: bytes
    acked: bool = False
    deliveries: int = 0


@dataclass(eq=False)
class Delivery:
    """One delivery of a message. WHY: here an ack on any delivery acks the message."""

    message: Message
    data: bytes
    metadata: SimpleNamespace
    headers: None = None
    acked: bool = False

    async def ack(self) -> None:
        self.acked = self.message.acked = True

    async def in_progress(self) -> None:
        return None


@dataclass
class DeliveryLog:
    """The run queue; the test delivers its messages by hand, so a worker never pulls."""

    messages: list[Message] = field(default_factory=list)

    def publish(self, data: bytes) -> Message:
        self.messages.append(m := Message(data))
        return m

    def deliver(self, message: Message) -> Delivery:
        """INVARIANT: an acknowledged message is never delivered again."""
        assert not message.acked
        message.deliveries += 1
        meta = SimpleNamespace(timestamp=datetime.now(UTC), num_delivered=message.deliveries)
        return Delivery(message, message.data, meta)

    def remaining(self) -> list[Message]:
        return [m for m in self.messages if not m.acked]

    async def pull(self, batch: int, timeout_s: float) -> Sequence[Any]:
        raise AssertionError("deliveries come from the test")

    async def release_held(self) -> int:
        return 0


@dataclass
class World:
    fence: M2Fence
    capability: Any
    stream: RunStream
    outcomes: Outcomes
    bucket: InMemoryTopicClaims
    admission_id: str = RUN
    slot_index: int = 0
    log: DeliveryLog = field(default_factory=DeliveryLog)


def world(
    *,
    fence_type: type[QualificationFence] = QualificationFence,
    journal_hook: JournalHook | None = None,
    claims_max_age_s: float = DEFAULT_CLAIMS_MAX_AGE_S,
) -> World:
    hook: dict[str, Any] = {} if journal_hook is None else {"journal_hook": journal_hook}
    raw = fence_type({"k1": b"x5-m2-key"}, ManualClock(NOW), **hook)
    acc = AcceptedInput(
        "router-a", PreparedKind.DEFINITION, "g1", hashlib.sha256(b"bytes").hexdigest(), b"bytes"
    )
    cap = raw.admit(
        run_id=RUN,
        candidate=0,
        accepted=(acc,),
        cutoff=NOW + timedelta(hours=1),
        incarnation="i1",
        key_id="k1",
    )
    f = InMemoryFenceBridge(raw)
    return World(f, cap, RunStream(), Outcomes(f), InMemoryTopicClaims(max_age_s=claims_max_age_s))


@dataclass
class Peer:
    worker: Worker
    launcher: FakeLauncher
    hold: Barrier | None
    deliveries: list[Delivery] = field(default_factory=list)

    @property
    def id(self) -> str:
        return self.worker._worker_id

    @property
    def child(self) -> ChildExecution:
        [child] = self.launcher.children
        return child

    async def supervise(self, delivery: Delivery) -> None:
        self.deliveries.append(delivery)
        await self.worker._supervisor.supervise(delivery)

    def run(self, delivery: Delivery) -> asyncio.Task[None]:
        return asyncio.create_task(self.supervise(delivery))

    async def parked(self, run: asyncio.Task[None]) -> None:
        assert self.hold is not None
        await self.hold.reached(run)

    def resume(self) -> None:
        assert self.hold is not None
        self.hold.resume.set()


def peer(
    w: World,
    name: str,
    *,
    child: type[ChildExecution] = ChildExecution,
    binding: str = "router-a",
    hold: Barrier | None = None,
    claims: str = "ok",
    gated: bool = True,
    ask: Any = None,
) -> Peer:
    """A real `Worker`; only its cold launcher is swapped for the fake one."""
    path = w.bucket if claims == "ok" else UnreachableClaims(claims)
    kw: dict[str, Any] = dict(queue=w.log, publisher=w.stream, slots=1, drain_grace_s=1.0)
    kw.update(io_capacity=4, memory_budget_bytes=1024**3, spawn=asyncio.create_subprocess_exec)
    kw.update(control=ask, kill_grace_s=0.05, outcomes=w.outcomes, claims=path if gated else None)
    worker = Worker(**kw, topic_claim_budget_s=BUDGET_S)
    assert isinstance(worker._supervisor._launcher, DirectLauncher)  # the seam, not a warm pool
    launcher = FakeLauncher(
        lambda: child(w.fence, w.capability, w.stream, worker=name, binding=binding, hold=hold)
    )
    worker._supervisor._launcher = launcher
    return Peer(worker, launcher, hold)


def start() -> bytes:
    """The driver's exclusive start, encoded by the Engine's own queue codec."""
    return encode_message(TOPIC, "'x5'", FIXTURE_START_WINDOW_S, exclusive=True)


def assert_stepped_aside(child: ChildExecution) -> None:
    seen = child.observation
    assert (seen.released_bytes, seen.provider_calls, seen.exit_code) == (0, 0, 0)
    assert seen.frames == [] and seen.settlement is None


def assert_settled_once(w: World, status: str, code: str | None) -> None:
    """One terminal frame on the run subject and one outcome, both `(status, code)`."""
    assert w.stream.terminals == [(status, code)]
    assert [(o.status, o.error_code) for _, o in w.outcomes.seen] == [(status, code)]


def assert_authority(w: World, *, grants: int) -> None:
    assert isinstance(w.fence, InMemoryFenceBridge)
    assert_authority_order(w.fence.rows(w.admission_id, w.slot_index))
    c = w.fence.grant_count(w.admission_id, w.slot_index)
    assert c == w.fence.epoch_high_water(w.admission_id, w.slot_index) == grants


async def assert_authority_async(w: World, *, grants: int) -> None:
    assert_authority_order(await w.fence.read_rows(w.admission_id, w.slot_index))
    c = await w.fence.read_grant_count(w.admission_id, w.slot_index)
    assert c == await w.fence.read_epoch_high_water(w.admission_id, w.slot_index) == grants
