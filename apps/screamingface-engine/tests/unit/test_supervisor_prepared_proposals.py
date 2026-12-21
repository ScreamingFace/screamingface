"""A prepared root GET's endings, in the supervisor: proposed to the App, never appended.

FEATURE: Unit 6 prepared Router inputs (C14). A prepared root GET stores no result, so its terminal
is the App's: every ending this worker decides is one proposal on the outcome channel, naming the
GET's admission, and the App appends the kind it commits.
INVARIANT: no worker writes a prepared root GET's terminal frame.
INVARIANT: a child's exit is one proposal: its own outcome, else the exit's classification.
INVARIANT: an end report names the grant the child was launched with, and only a proposal made
after that launch carries one.
INVARIANT: the job is acked only once the channel took the proposal.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import pytest
from test_prepared_claim_grant import SECRET, _grant
from test_supervisor_prepared_start import (
    ADMISSION,
    TOPIC,
    _codes,
    _Launcher,
    _Msg,
    _Proc,
    _Rig,
    _Starts,
)

from screamingface_engine.candidate_outcomes import (
    CandidateOutcome,
    EndReport,
    OutcomeNotAccepted,
)
from screamingface_engine.child_protocol import Settled
from screamingface_engine.prepared_begin import BeginAnswer
from screamingface_engine.runs.prepared_grant import GrantKey
from screamingface_engine.worker.prepared_proposals import PreparedProposals
from screamingface_engine.worker.supervisor import (
    CANCELLED,
    CHILD_EXITED,
    KILLED,
    QUEUE_EXPIRED,
    WORKER_DRAINING,
    WORKER_LOST,
)
from screamingface_engine.worker.warm_pool import SPAWN_FAILED, LaunchFailed

KEY = GrantKey(SECRET.encode())
CLAIMED = _grant(KEY)
TOKEN = KEY.sign(CLAIMED)
REPORT = EndReport(CLAIMED.claim_id, CLAIMED.epoch)


class _Get(_Msg):
    """A prepared root GET: claimed, marked, and storing no result; counts its in-progress marks."""

    def __init__(self, *, delivered: int = 1) -> None:
        super().__init__(delivered=delivered, result_prefix=None)
        self.marks = 0

    async def in_progress(self) -> None:
        self.marks += 1


class _Exits(_Proc):
    """A child that exits with ``code`` on its own."""

    def __init__(self, code: int) -> None:
        super().__init__()
        self._code = code

    async def wait(self) -> int:
        self.returncode = self._code
        return self._code


class _Hangs(_Proc):
    """A child that runs until it is signalled."""

    def __init__(self) -> None:
        super().__init__()
        self._ended = asyncio.Event()

    async def wait(self) -> int:
        await self._ended.wait()
        assert self.returncode is not None
        return self.returncode

    def terminate(self) -> None:
        super().terminate()
        self._ended.set()

    def kill(self) -> None:
        super().kill()
        self._ended.set()


class _Spawns(_Launcher):
    """Launches ``make()``; reports ``settled`` as the child's own outcome when it is set."""

    def __init__(self, make: Callable[[], _Proc], settled: Settled | None = None) -> None:
        super().__init__()
        self._make, self._settled = make, settled

    async def launch(
        self, env: Mapping[str, str], *, io_budget: Callable[[], int], grant: str | None = None
    ) -> _Proc:
        await super().launch(env, io_budget=io_budget, grant=grant)
        return self._make()

    async def settlement(self, proc: _Proc) -> Settled | None:
        return self._settled


class _Refuses(_Launcher):
    async def launch(
        self, env: Mapping[str, str], *, io_budget: Callable[[], int], grant: str | None = None
    ) -> _Proc:
        raise LaunchFailed(SPAWN_FAILED, "no child could take the run")


class _Channel:
    """The outcome channel: refuses the first ``refusals`` publishes, then waits for ``open``."""

    def __init__(self, refusals: int = 0) -> None:
        self.refusals = refusals
        self.open = asyncio.Event()
        self.open.set()
        self.taken: list[CandidateOutcome] = []

    async def publish(self, topic: str, outcome: CandidateOutcome) -> None:
        if self.refusals:
            self.refusals -= 1
            raise OutcomeNotAccepted("the stream is unreachable")
        await self.open.wait()
        self.taken.append(outcome)


def _rig(launcher: _Launcher, channel: _Channel | None = None) -> tuple[_Rig, _Channel]:
    rig = _Rig(_Starts(BeginAnswer(grant=TOKEN)))
    rig.launcher = launcher
    rig.supervisor._launcher = launcher
    taken = channel or _Channel()
    rig.supervisor._proposals = PreparedProposals(taken, first_delay_s=0.001)
    return rig, taken


def _one(channel: _Channel) -> CandidateOutcome:
    [proposal] = channel.taken
    assert proposal.admission_id == UUID(ADMISSION)
    return proposal


@pytest.mark.asyncio
async def test_a_clean_exit_without_an_outcome_is_proposed_failed_with_its_end_report() -> None:
    rig, channel = _rig(_Spawns(lambda: _Exits(0)))
    msg = _Get()

    await rig.supervisor.supervise(msg)

    proposal = _one(channel)
    assert (proposal.status, proposal.error_code) == ("failed", CHILD_EXITED)
    assert proposal.end_report == REPORT
    assert rig.launcher.grants == [TOKEN]
    assert rig.publisher.published == []
    assert await rig.outcomes_sent() == []
    assert msg.acks == 1
    # WHY: a later run of the same topic, a Run's Candidate say, must not inherit the hold.
    assert rig.supervisor._prepared_gets == {}


@pytest.mark.asyncio
async def test_the_childs_own_outcome_is_the_one_proposal_for_its_exit() -> None:
    finished = datetime(2026, 12, 21, 3, 0, tzinfo=UTC)
    settled = Settled("succeeded", None, Decimal("0.25"), finished, {"answer": "hi"})
    rig, channel = _rig(_Spawns(lambda: _Exits(0), settled))

    await rig.supervisor.supervise(_Get())

    proposal = _one(channel)
    assert (proposal.status, proposal.error_code, proposal.cost_usd) == (
        "succeeded",
        None,
        Decimal("0.25"),
    )
    assert (proposal.finished_at, proposal.record, proposal.end_report) == (
        finished,
        {"answer": "hi"},
        REPORT,
    )
    assert rig.publisher.published == []


@pytest.mark.asyncio
async def test_a_child_that_reported_then_died_proposes_only_its_own_outcome() -> None:
    """Its classification is not a second proposal: the App would commit whichever came first."""
    settled = Settled("failed", "upstream_error", None)
    rig, channel = _rig(_Spawns(lambda: _Exits(-9), settled))

    await rig.supervisor.supervise(_Get())

    proposal = _one(channel)
    assert (proposal.status, proposal.error_code, proposal.end_report) == (
        "failed",
        "upstream_error",
        REPORT,
    )
    assert rig.publisher.published == []
    assert await rig.outcomes_sent() == []


@pytest.mark.asyncio
async def test_a_killed_child_is_proposed_killed_with_its_end_report() -> None:
    rig, channel = _rig(_Spawns(lambda: _Exits(-9)))

    await rig.supervisor.supervise(_Get())

    proposal = _one(channel)
    assert (proposal.status, proposal.error_code, proposal.end_report) == (
        "failed",
        KILLED,
        REPORT,
    )
    assert rig.publisher.published == []


@pytest.mark.asyncio
async def test_a_drained_child_is_proposed_failed_not_stopped() -> None:
    """Only its owner's stop ends a prepared GET stopped; a drain is this worker not finishing."""
    rig, channel = _rig(_Spawns(_Hangs))
    rig.supervisor._terminating.set()

    await rig.supervisor.supervise(_Get())

    proposal = _one(channel)
    assert (proposal.status, proposal.error_code, proposal.end_report) == (
        "failed",
        WORKER_DRAINING,
        REPORT,
    )
    assert rig.publisher.published == []


@pytest.mark.asyncio
async def test_a_launch_failure_is_proposed_without_an_end_report() -> None:
    rig, channel = _rig(_Refuses())
    msg = _Get()

    await rig.supervisor.supervise(msg)

    proposal = _one(channel)
    assert (proposal.status, proposal.error_code, proposal.end_report) == (
        "failed",
        SPAWN_FAILED,
        None,
    )
    assert rig.publisher.published == [] and msg.acks == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("refusal", "delivered", "code"),
    [("released", 1, WORKER_LOST), ("expired", 1, QUEUE_EXPIRED), ("expired", 2, WORKER_LOST)],
)
async def test_an_unbegun_get_is_proposed_without_a_frame_or_an_end_report(
    refusal: str, delivered: int, code: str
) -> None:
    rig, channel = _rig(_Spawns(lambda: _Exits(0)))
    rig.supervisor._prepared = _Starts(BeginAnswer(refusal=refusal))
    msg = _Get(delivered=delivered)

    await rig.supervisor.supervise(msg)

    proposal = _one(channel)
    assert (proposal.status, proposal.error_code, proposal.end_report) == ("failed", code, None)
    assert rig.launcher.grants == [] and rig.publisher.published == []
    assert msg.acks == 1


@pytest.mark.asyncio
async def test_an_accepted_cancel_is_proposed_stopped_without_a_frame() -> None:
    rig, channel = _rig(_Spawns(lambda: _Exits(0)))
    rig.cancelled.add(TOPIC)
    msg = _Get()

    await rig.supervisor.supervise(msg)

    proposal = _one(channel)
    assert (proposal.status, proposal.error_code, proposal.end_report) == (
        "stopped",
        CANCELLED,
        None,
    )
    assert rig.launcher.grants == [] and rig.publisher.published == []
    assert msg.acks == 1


@pytest.mark.asyncio
async def test_the_job_is_acked_only_after_the_channel_took_the_proposal() -> None:
    channel = _Channel()
    channel.open.clear()
    rig, _ = _rig(_Spawns(lambda: _Exits(0)), channel)
    msg = _Get()

    run = asyncio.create_task(rig.supervisor.supervise(msg))
    for _ in range(50):
        await asyncio.sleep(0)
    assert msg.acks == 0 and not run.done()

    channel.open.set()
    await run

    assert len(channel.taken) == 1 and msg.acks == 1


@pytest.mark.asyncio
async def test_a_refused_proposal_is_published_again_while_the_job_is_kept() -> None:
    channel = _Channel(refusals=2)
    rig, _ = _rig(_Spawns(lambda: _Exits(0)), channel)
    msg = _Get()

    await rig.supervisor.supervise(msg)

    assert (len(channel.taken), msg.marks, msg.acks) == (1, 2, 1)


async def _reclaimed(rig: _Rig, msg: _Msg) -> list[str]:
    """The subjects the supervisor purged after ``msg``'s run and its grace."""
    purged: list[str] = []

    async def reclaim(topic: str) -> None:
        purged.append(topic)

    rig.supervisor._reclaim = reclaim
    await rig.supervisor.supervise(msg)
    await asyncio.gather(*rig.supervisor._reclaims)
    return purged


@pytest.mark.asyncio
async def test_a_prepared_gets_subject_is_left_to_the_app() -> None:
    rig, _ = _rig(_Spawns(lambda: _Exits(0)))

    assert await _reclaimed(rig, _Get()) == []


@pytest.mark.asyncio
async def test_a_runs_candidates_subject_is_still_reclaimed_after_its_grace() -> None:
    rig, _ = _rig(_Spawns(lambda: _Exits(0)))

    assert await _reclaimed(rig, _Msg()) == [TOPIC]


@pytest.mark.asyncio
async def test_a_runs_candidate_still_writes_its_own_frame_and_proposes_nothing() -> None:
    rig, channel = _rig(_Spawns(lambda: _Exits(-9)))

    await rig.supervisor.supervise(_Msg())

    assert channel.taken == []
    assert [(status, code) for status, code, _ in _codes(rig.publisher.published)] == [
        ("failed", KILLED)
    ]
    assert await rig.outcomes_sent() == [CandidateOutcome("failed", KILLED)]
