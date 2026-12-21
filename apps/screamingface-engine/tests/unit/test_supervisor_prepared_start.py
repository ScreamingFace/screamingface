"""A prepared start's begin, in the supervisor: the last gate before any child exists.

FEATURE: Unit 6 prepared Router inputs (C14). A start the App marked prepared spawns only with the
grant its begin returned; every other answer is settled before a child exists, so no member of
any plan, inline or prepared, sends anything.
INVARIANT: no grant, no child. There is no grantless fallback.
INVARIANT: a refusal the worker cannot settle leaves the message unacked and the claim unfinished,
so a redelivery decides again.
INVARIANT: a committed outcome is never inferred as a cancel.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, Literal

import pytest

from screamingface_engine import job_env
from screamingface_engine.adapters.memory import (
    InMemoryCandidateOutcomeStream,
    InMemoryTopicClaims,
)
from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.prepared_begin import BeginAnswer, ClaimProof
from screamingface_engine.subjects import RUN_ROOT_NODE
from screamingface_engine.worker.supervisor import (
    CANCELLED,
    QUEUE_EXPIRED,
    WORKER_LOST,
    RunSupervisor,
)
from screamingface_engine.worker.topic_claim import ClaimGate
from url4.streaming.protocol import (
    ErrorInfo,
    OutboundFrame,
    TerminatedData,
    TerminatedEvent,
    source_for,
)

TOPIC = "url4-cloud.prepared"
WORKER = "w-here"
GRANT = "v1.Z3JhbnQ.0123abcd"
ADMISSION = "0b8f8f3e-8d3c-4a53-9d2c-6a0f3c1e7b21"
CANDIDATE = "runs/r1/c1"
"""A Run's Candidate stores its result: its own terminal frame is its to write. A prepared root
GET stores none, and its ending is proposed instead (`test_supervisor_prepared_proposals`)."""


class _Msg:
    def __init__(
        self,
        *,
        prepared: bool = True,
        exclusive: bool = True,
        delivered: int = 1,
        result_prefix: str | None = CANDIDATE,
    ):
        env = {
            job_env.TOPIC: TOPIC,
            job_env.EXPRESSION: "'hi'",
            job_env.JOB_DEADLINE_S: "60",
            job_env.STREAM_GRACE_S: "0",
        }
        if exclusive:
            env |= {job_env.EXCLUSIVE: "1", job_env.SPEC_VERSION: "3"}
        if prepared:
            env[job_env.PREPARED_ADMISSION] = ADMISSION
        if result_prefix is not None:
            env[job_env.RESULT_PREFIX] = result_prefix
        self.data = json.dumps(env).encode()
        self.metadata = SimpleNamespace(timestamp=datetime.now(UTC), num_delivered=delivered)
        self.headers = None
        self.acks = 0

    async def ack(self) -> None:
        self.acks += 1

    async def in_progress(self) -> None:
        return None


class _Publisher:
    """The run's stream: ``tail`` is what others wrote, ``published`` what this worker wrote."""

    def __init__(self) -> None:
        self.tail: OutboundFrame | None = None
        self.published: list[OutboundFrame] = []

    async def last_frame(self, topic: str) -> OutboundFrame | None:
        return self.published[-1] if self.published else self.tail

    async def ensure_stream(self, topic: str) -> None:
        return None

    async def publish(self, topic: str, event: OutboundFrame) -> None:
        self.published.append(event)

    async def flush(self) -> None:
        return None


class _Proc:
    def __init__(self) -> None:
        self.returncode: int | None = None
        self.stdout: Any = None
        self.stderr: Any = None

    async def wait(self) -> int:
        self.returncode = 0
        return 0

    def terminate(self) -> None:
        self.returncode = -15

    def kill(self) -> None:
        self.returncode = -9


class _Launcher:
    def __init__(self) -> None:
        self.grants: list[str | None] = []
        self.envs: list[dict[str, str]] = []

    async def launch(
        self, env: Mapping[str, str], *, io_budget: Callable[[], int], grant: str | None = None
    ) -> _Proc:
        self.grants.append(grant)
        self.envs.append(dict(env))
        return _Proc()


class _Starts:
    """The App's begin: answers ``answer``, after ``before`` (a frame landing, say)."""

    def __init__(self, answer: BeginAnswer, before: Callable[[], None] | None = None) -> None:
        self._answer, self._before = answer, before
        self.proofs: list[ClaimProof] = []

    async def begin(self, proof: ClaimProof) -> BeginAnswer:
        self.proofs.append(proof)
        if self._before is not None:
            self._before()
        return self._answer


class _Claims(InMemoryTopicClaims):
    def __init__(self) -> None:
        super().__init__()
        self.finished_at: list[int | None] = []

    async def finish(self, topic: str, worker_id: str, *, revision: int | None = None) -> None:
        self.finished_at.append(revision)
        await super().finish(topic, worker_id, revision=revision)


async def _never(topic: str) -> bool:
    return False


class _Rig:
    def __init__(self, starts: _Starts | None, *, gated: bool = True) -> None:
        self.claims, self.publisher, self.launcher = _Claims(), _Publisher(), _Launcher()
        self.outcomes = InMemoryCandidateOutcomeStream()
        self.cancelled: set[str] = set()
        self.gate = (
            ClaimGate(claims=self.claims, worker_id=WORKER, ask=None, ended=_never, claimed=set())
            if gated
            else None
        )
        self.supervisor = RunSupervisor(
            publisher=self.publisher,
            memory_budget_bytes=1024**3,
            launcher=self.launcher,
            io_capacity=4,
            draining=asyncio.Event(),
            terminating=asyncio.Event(),
            children=set(),
            children_by_topic={},
            cancelled=self.cancelled,
            worker_id=WORKER,
            deadline_margin_s=0.05,
            kill_grace_s=0.05,
            outcomes=self.outcomes,
            claim_gate=self.gate,
            prepared=starts,
        )

    async def outcomes_sent(self) -> list[CandidateOutcome]:
        sent: list[CandidateOutcome] = []

        async def take() -> None:
            async for delivery in self.outcomes.consume():
                sent.append(delivery.outcome)
                await delivery.ack()

        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(0.05):
                await take()
        return sent

    async def assert_left_for_redelivery(self, msg: _Msg) -> None:
        assert msg.acks == 0
        assert self.launcher.grants == []
        assert self.publisher.published == []
        assert await self.outcomes_sent() == []
        claim = await self.claims.read(TOPIC)
        assert claim is None or (claim.holder == WORKER and not claim.finished)
        assert self.gate is None or self.gate.proof(TOPIC) is None


def _codes(frames: list[OutboundFrame]) -> list[tuple[str, str | None, str]]:
    return [
        (f.data.status, f.data.error.code if f.data.error else None, f.source)
        for f in frames
        if isinstance(f, TerminatedEvent)
    ]


Committed = Literal["succeeded", "failed", "stopped"]
COMMITTED: tuple[Committed, ...] = ("succeeded", "failed", "stopped")


def _committed(status: Committed) -> TerminatedEvent:
    error = None if status == "succeeded" else ErrorInfo(code="committed", message="m")
    return TerminatedEvent(
        id="e1",
        source=source_for(TOPIC, RUN_ROOT_NODE),
        subject=TOPIC,
        data=TerminatedData(status=status, error=error),
    )


@pytest.mark.asyncio
async def test_a_granted_start_spawns_once_with_its_grant_in_the_spec_only() -> None:
    rig = _Rig(_Starts(BeginAnswer(grant=GRANT)))
    msg = _Msg()

    await rig.supervisor.supervise(msg)

    assert rig.launcher.grants == [GRANT]
    assert all(GRANT not in value for value in rig.launcher.envs[0].values())
    assert msg.acks == 1


@pytest.mark.asyncio
async def test_the_begin_proves_the_confirmed_claim_and_the_ack_finishes_exactly_it() -> None:
    starts = _Starts(BeginAnswer(grant=GRANT))
    rig = _Rig(starts)

    await rig.supervisor.supervise(_Msg())

    [proof] = starts.proofs
    assert (proof.topic, proof.worker) == (TOPIC, WORKER)
    assert rig.claims.finished_at == [proof.revision]
    claim = await rig.claims.read(TOPIC)
    assert claim is not None and claim.finished and claim.revision > proof.revision


@pytest.mark.asyncio
async def test_an_unmarked_start_never_asks_and_spawns_as_before() -> None:
    starts = _Starts(BeginAnswer(grant=GRANT))
    rig = _Rig(starts)

    await rig.supervisor.supervise(_Msg(prepared=False))

    assert starts.proofs == []
    assert rig.launcher.grants == [None]


@pytest.mark.asyncio
@pytest.mark.parametrize("refusal", ["outage", "unavailable", "revoked"])
async def test_an_unsettled_begin_releases_the_claim_for_redelivery(refusal: str) -> None:
    rig = _Rig(_Starts(BeginAnswer(refusal=refusal)))
    msg = _Msg()

    await rig.supervisor.supervise(msg)

    await rig.assert_left_for_redelivery(msg)


@pytest.mark.asyncio
async def test_a_worker_that_cannot_ask_never_runs_a_marked_start() -> None:
    rig = _Rig(None)
    msg = _Msg()

    await rig.supervisor.supervise(msg)

    await rig.assert_left_for_redelivery(msg)


@pytest.mark.asyncio
async def test_a_marked_start_without_a_claim_to_prove_never_runs() -> None:
    starts = _Starts(BeginAnswer(grant=GRANT))
    rig = _Rig(starts, gated=False)
    msg = _Msg()

    await rig.supervisor.supervise(msg)

    assert starts.proofs == []
    await rig.assert_left_for_redelivery(msg)


@pytest.mark.asyncio
async def test_a_marked_start_that_is_not_exclusive_never_runs() -> None:
    starts = _Starts(BeginAnswer(grant=GRANT))
    rig = _Rig(starts)
    msg = _Msg(exclusive=False)

    await rig.supervisor.supervise(msg)

    assert starts.proofs == []
    await rig.assert_left_for_redelivery(msg)


@pytest.mark.asyncio
async def test_a_superseded_copy_is_acked_away_without_a_proposal() -> None:
    rig = _Rig(_Starts(BeginAnswer(refusal="superseded")))
    msg = _Msg()

    await rig.supervisor.supervise(msg)

    assert msg.acks == 1
    assert rig.launcher.grants == [] and rig.publisher.published == []
    assert await rig.outcomes_sent() == []


@pytest.mark.asyncio
async def test_a_released_slot_proposes_worker_lost_and_never_runs_again() -> None:
    rig = _Rig(_Starts(BeginAnswer(refusal="released")))
    msg = _Msg()

    await rig.supervisor.supervise(msg)

    assert rig.launcher.grants == []
    root = source_for(TOPIC, RUN_ROOT_NODE)
    assert _codes(rig.publisher.published) == [("failed", WORKER_LOST, root)]
    assert await rig.outcomes_sent() == [CandidateOutcome("failed", WORKER_LOST)]
    assert msg.acks == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("delivered", "code", "rooted"), [(1, QUEUE_EXPIRED, False), (2, WORKER_LOST, True)]
)
async def test_an_expired_read_window_proposes_its_ending(
    delivered: int, code: str, rooted: bool
) -> None:
    rig = _Rig(_Starts(BeginAnswer(refusal="expired")))
    msg = _Msg(delivered=delivered)

    await rig.supervisor.supervise(msg)

    source = source_for(TOPIC, RUN_ROOT_NODE) if rooted else source_for(TOPIC)
    assert _codes(rig.publisher.published) == [("failed", code, source)]
    assert await rig.outcomes_sent() == [CandidateOutcome("failed", code)]
    assert rig.launcher.grants == [] and msg.acks == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("status", COMMITTED)
async def test_a_committed_outcome_on_the_stream_is_acked_and_never_cancelled(
    status: Committed,
) -> None:
    """The frame lands between the tail read before the claim and the begin."""
    frame = _committed(status)

    def land() -> None:
        rig.publisher.tail = frame

    rig = _Rig(_Starts(BeginAnswer(refusal="terminal"), land))
    msg = _Msg()

    await rig.supervisor.supervise(msg)

    assert msg.acks == 1
    assert rig.publisher.published == [] and rig.launcher.grants == []
    assert await rig.outcomes_sent() == []


@pytest.mark.asyncio
async def test_a_committed_outcome_without_its_frame_is_left_for_the_app() -> None:
    """The App writes the frame from the committed outcome; this worker writes none, and never
    a cancel. A redelivery acks once the frame is there."""
    rig = _Rig(_Starts(BeginAnswer(refusal="terminal")))
    msg = _Msg()

    await rig.supervisor.supervise(msg)

    await rig.assert_left_for_redelivery(msg)


@pytest.mark.asyncio
async def test_an_accepted_cancel_before_the_begin_proposes_stopped_and_never_asks() -> None:
    starts = _Starts(BeginAnswer(grant=GRANT))
    rig = _Rig(starts)
    rig.cancelled.add(TOPIC)
    msg = _Msg()

    await rig.supervisor.supervise(msg)

    assert starts.proofs == [] and rig.launcher.grants == []
    assert [code for _, code, _ in _codes(rig.publisher.published)] == [CANCELLED]
    assert msg.acks == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "refusal", ["superseded", "terminal", "released", "expired", "outage", "unavailable"]
)
async def test_no_refusal_ever_starts_a_child(refusal: str) -> None:
    rig = _Rig(_Starts(BeginAnswer(refusal=refusal)))

    await rig.supervisor.supervise(_Msg(delivered=2))

    assert rig.launcher.grants == []
