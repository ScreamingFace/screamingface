"""The App's consumer of a prepared root GET's terminal proposals, offline (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. A worker proposes a prepared GET's terminal on the outcome
channel; the App commits it through Runs' compare-and-set, puts the committed kind on the stream,
then applies the proposal's end report.
INVARIANT: nothing is appended without a kind the decision store answered. The winner by its own
compare-and-set appends its own status and code; every other proposal the committed kind with the
fixed code.
INVARIANT: a proposal is settled only once its frame is on the stream (written, or a terminal there
already) and its end report applied; anything else raises, so it is not acked and comes again.
INVARIANT: an end report is applied only to a pending stop, after a bound stop of its own was sent.
INVARIANT: a proposal the topic's GET does not hold appends nothing and is left to the ordinary
path.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from _fakes import RecordingJobRunner

from screamingface_engine.candidate_outcomes import CandidateOutcome, EndReport, OutcomeStatus
from screamingface_engine.ports import AppendOutcome, TerminalStatus
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_outcomes import PreparedOutcomes, ProposalNotSettled
from screamingface_engine.runs.prepared_stops import PreparedStops
from screamingface_engine.runs.prepared_terminal_rows import Committed, Decision, Kind
from screamingface_engine.runs.prepared_terminals import PreparedTerminals
from url4.streaming.protocol import ErrorInfo

TOPIC = "prepared-topic"
ADMISSION = uuid4()
CLAIM = uuid4()
HELD = Decision(ADMISSION, None, None)
REPORT = EndReport(CLAIM, 3)
FAILED_TEXT = "the run failed; it may have run and been billed"
OWED = [("pending", ADMISSION), ("bound stop", TOPIC), ("complete", ADMISSION, CLAIM, 3)]

Log = list[tuple[Any, ...]]


class _Runner(RecordingJobRunner):
    """The queue runner's prepared slice, recording each step into the shared log."""

    def __init__(
        self,
        log: Log,
        *,
        appended: AppendOutcome | None = AppendOutcome.WRITTEN,
        sends: bool = True,
    ) -> None:
        super().__init__()
        self._log = log
        self._appended = appended
        self._sends = sends
        self.frames: list[tuple[TerminalStatus, ErrorInfo | None]] = []

    async def stop_prepared(self, topic: str) -> None:
        self._log.append(("bound stop", topic))
        if not self._sends:
            raise ConnectionError("the broker is gone")

    async def append_prepared_terminal(
        self, topic: str, status: TerminalStatus, error: ErrorInfo | None
    ) -> AppendOutcome:
        self._log.append(("append", topic, status, None if error is None else error.code))
        self.frames.append((status, error))
        if self._appended is None:
            raise ConnectionError("the stream is gone")
        return self._appended


class _Terminals(PreparedTerminals):
    """The decision store, answering from fixed rows and recording each read and write."""

    def __init__(
        self,
        log: Log,
        *,
        found: Decision | None = HELD,
        standing: Committed | None = None,
        pending: bool = True,
        down: str | None = None,
    ) -> None:
        store = cast(PreparedInputStore, object())
        super().__init__(store, lost_after=timedelta(hours=48))
        self._log = log
        self._found = found
        self._standing = standing
        self._pending = pending
        self._down = down

    def _answer(self, step: str) -> None:
        if self._down == step:
            raise TimeoutError("the store did not answer")

    async def decision(self, topic: str) -> Decision | None:
        self._log.append(("decision", topic))
        self._answer("decision")
        return self._found

    async def commit(self, admission_id: UUID, kind: Kind) -> Committed | None:
        self._log.append(("commit", admission_id, kind))
        self._answer("commit")
        return self._standing or Committed(admission_id, True, kind)

    async def stop_pending(self, admission_id: UUID) -> bool:
        self._log.append(("pending", admission_id))
        self._answer("pending")
        return self._pending

    async def complete_ended(self, admission_id: UUID, claim_id: UUID, epoch: int) -> bool:
        self._log.append(("complete", admission_id, claim_id, epoch))
        self._answer("complete")
        return True


def _consumer(log: Log, runner: _Runner | None = None, **rows: Any) -> PreparedOutcomes:
    return PreparedOutcomes(PreparedStops(_Terminals(log, **rows), runner or _Runner(log)))


def _proposal(
    status: OutcomeStatus = "succeeded",
    code: str | None = None,
    *,
    admission_id: UUID | None = ADMISSION,
    report: EndReport | None = None,
) -> CandidateOutcome:
    return CandidateOutcome(status, code, admission_id=admission_id, end_report=report)


@pytest.mark.asyncio
async def test_an_outcome_that_names_no_admission_is_the_ordinary_paths() -> None:
    log: Log = []

    assert await _consumer(log).settle(TOPIC, _proposal(admission_id=None)) is False
    assert log == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "found",
    [None, Decision(None, None, None), Decision(uuid4(), None, None)],
    ids=["no-row", "marker", "another-admission"],
)
async def test_a_proposal_the_topics_get_does_not_hold_appends_nothing(
    found: Decision | None, caplog: pytest.LogCaptureFixture
) -> None:
    log: Log = []
    caplog.set_level(logging.WARNING, logger="screamingface_engine.runs.prepared_outcomes")

    assert await _consumer(log, found=found).settle(TOPIC, _proposal(report=REPORT)) is False
    assert log == [("decision", TOPIC)]
    assert "prepared proposal unbound" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "code", "kind", "frame"),
    [
        ("succeeded", None, "succeeded", ("succeeded", None)),
        ("failed", "worker_lost", "failed", ("failed", "worker_lost")),
        ("failed", None, "failed", ("failed", "internal_error")),
        ("timed_out", "deadline_exceeded", "failed", ("timed_out", "deadline_exceeded")),
        ("stopped", "cancelled", "stopped", ("stopped", "cancelled")),
    ],
)
async def test_the_winner_commits_its_kind_and_appends_its_own_status_and_code(
    status: OutcomeStatus, code: str | None, kind: Kind, frame: tuple[str, str | None]
) -> None:
    log: Log = []
    runner = _Runner(log)

    assert await _consumer(log, runner).settle(TOPIC, _proposal(status, code)) is True
    assert log == [("decision", TOPIC), ("commit", ADMISSION, kind), ("append", TOPIC, *frame)]
    ((_, error),) = runner.frames
    assert error is None or error.message in {FAILED_TEXT, "the run was stopped"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("standing", "frame"),
    [
        ("succeeded", ("succeeded", None)),
        ("failed", ("failed", "internal_error")),
        ("stopped", ("stopped", "cancelled")),
    ],
)
@pytest.mark.parametrize("status", ["succeeded", "failed", "timed_out", "stopped"])
async def test_every_other_proposal_appends_the_committed_kind_with_the_fixed_code(
    standing: Kind, frame: tuple[str, str | None], status: OutcomeStatus
) -> None:
    """A loser, a copy of the winner and an ambiguous commit read back alike: the store keeps the
    kind alone, so the winner's own code is not this proposal's to write."""
    log: Log = []
    committed = Committed(ADMISSION, False, standing)

    proposal = _proposal(status, "deadline_exceeded" if status == "timed_out" else None)
    assert await _consumer(log, standing=committed).settle(TOPIC, proposal) is True
    assert log[-1] == ("append", TOPIC, *frame)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "appended", [AppendOutcome.CONFLICT_EXHAUSTED, AppendOutcome.UNREADABLE, None]
)
async def test_a_frame_not_on_the_stream_leaves_the_proposal_unsettled(
    appended: AppendOutcome | None,
) -> None:
    log: Log = []
    committed = Committed(ADMISSION, True, "stopped")
    consumer = _consumer(log, _Runner(log, appended=appended), standing=committed)

    with pytest.raises(ProposalNotSettled):
        await consumer.settle(TOPIC, _proposal("stopped", "cancelled", report=REPORT))
    assert ("bound stop", TOPIC) not in log


@pytest.mark.asyncio
@pytest.mark.parametrize("step", ["decision", "commit"])
async def test_a_store_that_cannot_answer_appends_nothing_and_settles_nothing(step: str) -> None:
    log: Log = []

    with pytest.raises(TimeoutError):
        await _consumer(log, down=step).settle(TOPIC, _proposal("failed", "worker_lost"))
    assert not [entry for entry in log if entry[0] == "append"]


@pytest.mark.asyncio
async def test_an_end_report_sends_the_bound_stop_then_completes_a_pending_stop() -> None:
    log: Log = []
    lost = Committed(ADMISSION, False, "stopped")

    proposal = _proposal("failed", "worker_lost", report=REPORT)
    assert await _consumer(log, standing=lost).settle(TOPIC, proposal) is True
    assert log == [
        ("decision", TOPIC),
        ("commit", ADMISSION, "failed"),
        ("append", TOPIC, "stopped", "cancelled"),
        *OWED,
    ]


@pytest.mark.asyncio
async def test_an_unsent_bound_stop_completes_nothing_and_leaves_the_proposal_unsettled() -> None:
    log: Log = []
    lost = Committed(ADMISSION, False, "stopped")
    consumer = _consumer(log, _Runner(log, sends=False), standing=lost)

    with pytest.raises(ProposalNotSettled):
        await consumer.settle(TOPIC, _proposal("succeeded", report=REPORT))
    assert log[-2:] == OWED[:2]


@pytest.mark.asyncio
@pytest.mark.parametrize("step", ["pending", "complete"])
async def test_an_end_report_the_store_cannot_apply_leaves_the_proposal_unsettled(
    step: str,
) -> None:
    log: Log = []
    lost = Committed(ADMISSION, False, "stopped")

    with pytest.raises(TimeoutError):
        await _consumer(log, standing=lost, down=step).settle(TOPIC, _proposal(report=REPORT))


@pytest.mark.asyncio
async def test_an_end_report_after_the_stop_completed_sends_nothing() -> None:
    log: Log = []
    lost = Committed(ADMISSION, False, "stopped")

    assert await _consumer(log, standing=lost, pending=False).settle(
        TOPIC, _proposal(report=REPORT)
    )
    assert log[-1] == ("pending", ADMISSION)


@pytest.mark.asyncio
@pytest.mark.parametrize("standing", ["succeeded", "failed"])
async def test_an_end_report_with_no_stop_committed_owes_nothing(standing: Kind) -> None:
    log: Log = []
    committed = Committed(ADMISSION, standing == "failed", standing)

    assert await _consumer(log, standing=committed).settle(
        TOPIC, _proposal("failed", "worker_lost", report=REPORT)
    )
    assert log[-1][0] == "append"


@pytest.mark.asyncio
async def test_a_stop_without_an_end_report_owes_nothing_here() -> None:
    log: Log = []

    assert await _consumer(log).settle(TOPIC, _proposal("stopped", "cancelled")) is True
    assert log[-1] == ("append", TOPIC, "stopped", "cancelled")
