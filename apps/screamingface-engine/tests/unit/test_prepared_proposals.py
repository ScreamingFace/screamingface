"""A prepared root GET's ending, proposed to the App instead of appended (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. STORY: as a worker running a prepared root GET, I never
write its terminal: I propose each ending on the outcome channel, naming its admission, and wait
for the channel to confirm it before I ack the job, keeping the job in progress meanwhile.

INVARIANT: only a marked start with no result prefix is a prepared root GET; a Run's Candidate
and an ordinary start are not.
INVARIANT: a proposal names its admission, and an end report only once a child was launched with
a grant: that grant's claim and epoch.
INVARIANT: a refusal the channel may outgrow is published again, with the job kept in progress,
until the window after the run ended; any other refusal is final. Nothing here raises but a
cancel.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from uuid import UUID

import pytest
from test_prepared_claim_grant import SECRET, _grant

from screamingface_engine import job_env
from screamingface_engine.candidate_outcomes import (
    CandidateOutcome,
    EndReport,
    OutcomeNotAccepted,
)
from screamingface_engine.runs.prepared_grant import GrantKey
from screamingface_engine.worker.prepared_proposals import (
    PROPOSAL_WINDOW_S,
    PreparedGet,
    PreparedProposals,
    end_report_of,
    exit_proposal,
    prepared_get,
)

TOPIC = "prepared-get-topic"
ADMISSION = UUID("00000000-0000-4000-8000-0000000000a1")
REPORT = EndReport(UUID("00000000-0000-4000-8000-0000000000c1"), 2)
LOGGER = "screamingface_engine.worker.prepared_proposals"
MARKED = {job_env.TOPIC: TOPIC, job_env.PREPARED_ADMISSION: str(ADMISSION)}


async def _nothing() -> None:
    return None


class _Progress:
    def __init__(self, *, fails: bool = False) -> None:
        self.calls, self._fails = 0, fails

    async def __call__(self) -> None:
        self.calls += 1
        if self._fails:
            raise ConnectionError("the queue is unreachable")


class _Channel:
    """The outcome channel: refuses the first ``refusals`` publishes with ``error``."""

    def __init__(self, refusals: int = 0, error: Exception | None = None) -> None:
        self.refusals, self.error = refusals, error or OutcomeNotAccepted("full")
        self.tries: list[tuple[str, CandidateOutcome]] = []

    async def publish(self, topic: str, outcome: CandidateOutcome) -> None:
        self.tries.append((topic, outcome))
        if len(self.tries) <= self.refusals:
            raise self.error


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _get(progress: Any = _nothing, report: EndReport | None = None) -> PreparedGet:
    return PreparedGet(ADMISSION, progress, report)


def _proposals(channel: _Channel | None, **options: Any) -> PreparedProposals:
    return PreparedProposals(channel, first_delay_s=0.001, max_delay_s=0.004, **options)


# --- which start is a prepared root GET ------------------------------------------------------


def test_a_marked_start_with_no_result_prefix_is_a_prepared_get() -> None:
    get = prepared_get(MARKED, _nothing)

    assert get is not None and (get.admission_id, get.end_report) == (ADMISSION, None)


@pytest.mark.parametrize(
    "env",
    [
        pytest.param({job_env.TOPIC: TOPIC}, id="unmarked"),
        pytest.param(MARKED | {job_env.RESULT_PREFIX: "runs/r1/c1"}, id="a-runs-candidate"),
    ],
)
def test_any_other_start_is_not_one(env: dict[str, str]) -> None:
    assert prepared_get(env, _nothing) is None


def test_a_marked_get_naming_no_admission_is_still_one_that_names_none() -> None:
    get = prepared_get(MARKED | {job_env.PREPARED_ADMISSION: "not-a-uuid"}, _nothing)

    assert get is not None and get.admission_id is None


# --- the end report and the ending -----------------------------------------------------------


def test_an_end_report_names_the_claim_and_epoch_of_the_childs_grant() -> None:
    key = GrantKey(SECRET.encode())
    grant = _grant(key)

    assert end_report_of(key.sign(grant)) == EndReport(grant.claim_id, grant.epoch)


@pytest.mark.parametrize("grant", [None, "", "not-a-grant"])
def test_no_grant_names_no_end_report(grant: str | None) -> None:
    assert end_report_of(grant) is None


def test_the_childs_own_outcome_is_the_ending_it_reported() -> None:
    child = CandidateOutcome("succeeded", cost_usd=None)

    assert exit_proposal(child, ("failed", "killed", "m"), clean_exit="child_exited") is child


def test_with_no_outcome_the_exit_is_classified() -> None:
    proposal = exit_proposal(None, ("timed_out", "deadline_exceeded", "m"), clean_exit="x")

    assert proposal == CandidateOutcome("timed_out", "deadline_exceeded")


def test_a_clean_exit_that_reported_nothing_is_a_failure_with_the_fixed_code() -> None:
    assert exit_proposal(None, None, clean_exit="child_exited") == CandidateOutcome(
        "failed", "child_exited"
    )


# --- proposing -------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_proposal_names_its_admission_and_end_report_and_is_published_once() -> None:
    channel, progress = _Channel(), _Progress()

    await _proposals(channel).propose(
        TOPIC, _get(progress, REPORT), CandidateOutcome("failed", "killed")
    )

    expected = CandidateOutcome("failed", "killed", admission_id=ADMISSION)
    assert channel.tries == [(TOPIC, expected)]
    # WHY apart: an outcome's equality leaves its end report out.
    assert channel.tries[0][1].end_report == REPORT
    assert progress.calls == 0


@pytest.mark.asyncio
async def test_a_refusal_the_channel_may_outgrow_is_retried_with_the_job_in_progress() -> None:
    channel, progress = _Channel(refusals=3), _Progress()

    await _proposals(channel).propose(TOPIC, _get(progress), CandidateOutcome("succeeded"))

    assert len(channel.tries) == 4 and len({outcome for _, outcome in channel.tries}) == 1
    assert progress.calls == 3


@pytest.mark.asyncio
async def test_a_job_that_cannot_be_kept_in_progress_still_retries() -> None:
    channel, progress = _Channel(refusals=2), _Progress(fails=True)

    await _proposals(channel).propose(TOPIC, _get(progress), CandidateOutcome("succeeded"))

    assert (len(channel.tries), progress.calls) == (3, 2)


@pytest.mark.asyncio
async def test_retries_end_at_the_window_after_the_run_ended(
    caplog: pytest.LogCaptureFixture,
) -> None:
    clock = _Clock()

    class _Late(_Channel):
        async def publish(self, topic: str, outcome: CandidateOutcome) -> None:
            clock.now += PROPOSAL_WINDOW_S / 2
            await super().publish(topic, outcome)

    channel = _Late(refusals=10)
    caplog.set_level(logging.ERROR, logger=LOGGER)

    await _proposals(channel, clock=clock).propose(TOPIC, _get(), CandidateOutcome("succeeded"))

    assert len(channel.tries) == 2
    assert [r.getMessage() for r in caplog.records] == [
        f"the proposal of {TOPIC} was not taken within {PROPOSAL_WINDOW_S:.0f} s; "
        "its job is acked with its state unknown"
    ]


@pytest.mark.asyncio
async def test_any_other_refusal_is_final(caplog: pytest.LogCaptureFixture) -> None:
    channel, progress = _Channel(refusals=5, error=ValueError("too large")), _Progress()
    caplog.set_level(logging.ERROR, logger=LOGGER)

    await _proposals(channel).propose(TOPIC, _get(progress), CandidateOutcome("succeeded"))

    assert (len(channel.tries), progress.calls) == (1, 0)
    assert [r.getMessage() for r in caplog.records] == [f"the proposal of {TOPIC} was refused"]


@pytest.mark.asyncio
@pytest.mark.parametrize("wired", [False, True])
async def test_a_proposal_with_no_channel_or_no_admission_publishes_nothing(
    wired: bool, caplog: pytest.LogCaptureFixture
) -> None:
    channel = _Channel()
    caplog.set_level(logging.ERROR, logger=LOGGER)
    get = PreparedGet(None, _nothing) if wired else _get()

    await _proposals(channel if wired else None).propose(TOPIC, get, CandidateOutcome("failed"))

    assert channel.tries == []
    assert [r.getMessage() for r in caplog.records] == [
        f"the ending of prepared GET {TOPIC} cannot be proposed; nothing is written for it"
    ]


@pytest.mark.asyncio
async def test_a_cancel_while_waiting_to_publish_again_ends_the_proposal() -> None:
    channel = _Channel(refusals=1_000)
    proposals = PreparedProposals(channel, first_delay_s=10.0)

    task = asyncio.create_task(proposals.propose(TOPIC, _get(), CandidateOutcome("succeeded")))
    while not channel.tries:
        await asyncio.sleep(0)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(channel.tries) == 1
