"""The two prepared root GET counters, offline (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs, operator signals. A terminal proposal that names an
admission the topic's GET does not hold, and a prepared append that finds a terminal of another
kind already ending the stream, are each counted, with no topic or id kept.
INVARIANT: a proposal is unbound only when it names an admission and no kind was committed for
it (no row, a marker, another admission, or no such GET at its commit). An ordinary outcome, a
store that did not answer and a settled proposal count nothing.
INVARIANT: a mismatch is a found terminal whose kind differs from the appended one; `timed_out`
is a failure. The observation reads what the append already read, and the append answers the
same either way.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from _fakes import RecordingJobRunner
from test_prepared_outcomes import (
    ADMISSION,
    REPORT,
    TOPIC,
    Log,
    _consumer,
    _proposal,
    _Runner,
    _Terminals,
)
from test_prepared_stops import _Control, _Publisher, _queue_runner

from screamingface_engine.config import Settings
from screamingface_engine.ports import AppendOutcome, TerminalStatus
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_outcomes import PreparedOutcomes, ProposalNotSettled
from screamingface_engine.runs.prepared_stops import PreparedStops
from screamingface_engine.runs.prepared_terminal_rows import Committed, Decision, Kind
from screamingface_engine.runs.prepared_wiring import (
    PreparedParts,
    clear_prepared,
    prepared_stops,
    publish_prepared,
)
from url4.streaming.protocol import TerminatedData, TerminatedEvent, source_for

SECRET = "prepared-terminal-counters-secret-0123456789"
_UNSET: Any = object()


class _GoneAtCommit(_Terminals):
    """The GET's admission is read, and gone by its commit: the store answers no such GET."""

    async def commit(self, admission_id: UUID, kind: Kind) -> Committed | None:
        await super().commit(admission_id, kind)
        return None


class _Observed(_Publisher):
    """A conditional appender whose subject ends in a terminal of ``found`` (None: it ends in
    none, and the frame is written). Records whether each append was handed a report."""

    def __init__(self, found: TerminalStatus | None) -> None:
        super().__init__()
        self.found: TerminalStatus | None = found
        self.handed: list[bool] = []

    async def append_next(
        self, topic: str, event: Any, *, writer: str | None = None, on_terminal: Any = _UNSET
    ) -> AppendOutcome:
        self.handed.append(on_terminal is not _UNSET)
        if self.found is None:
            return AppendOutcome.WRITTEN
        if on_terminal is not _UNSET:
            on_terminal(_terminal(topic, self.found))
        return AppendOutcome.TERMINAL_PRESENT


class _Inputs:
    """The slice of the prepared input store the stops' factory reads."""

    def pool_size(self) -> int:
        return 10


def _terminal(topic: str, status: TerminalStatus) -> TerminatedEvent:
    return TerminatedEvent(
        id=uuid4().hex,
        source=source_for(topic),
        subject=topic,
        data=TerminatedData(status=status),
    )


# --- unbound proposals -------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "found",
    [None, Decision(None, None, None), Decision(uuid4(), None, None)],
    ids=["no-row", "marker", "another-admission"],
)
async def test_a_proposal_the_topics_get_does_not_hold_is_counted_unbound(
    found: Decision | None,
) -> None:
    consumer = _consumer([], found=found)

    assert await consumer.settle(TOPIC, _proposal(report=REPORT)) is False
    assert consumer.unbound_proposals == 1


@pytest.mark.asyncio
async def test_a_get_gone_by_its_commit_is_counted_unbound_each_time() -> None:
    log: Log = []
    consumer = PreparedOutcomes(PreparedStops(_GoneAtCommit(log), _Runner(log)))

    assert await consumer.settle(TOPIC, _proposal()) is False
    assert await consumer.settle(TOPIC, _proposal("failed")) is False
    assert consumer.unbound_proposals == 2
    assert log[:2] == [("decision", TOPIC), ("commit", ADMISSION, "succeeded")]


@pytest.mark.asyncio
@pytest.mark.parametrize("down", ["decision", "commit"])
async def test_a_store_that_does_not_answer_counts_nothing(down: str) -> None:
    consumer = _consumer([], down=down)

    with pytest.raises(TimeoutError):
        await consumer.settle(TOPIC, _proposal())
    assert consumer.unbound_proposals == 0


@pytest.mark.asyncio
async def test_an_ordinary_outcome_and_a_settled_proposal_count_nothing() -> None:
    consumer = _consumer([])

    assert await consumer.settle(TOPIC, _proposal(admission_id=None)) is False
    assert await consumer.settle(TOPIC, _proposal()) is True
    assert consumer.unbound_proposals == 0


@pytest.mark.asyncio
async def test_a_proposal_whose_frame_is_not_on_the_stream_yet_counts_nothing() -> None:
    log: Log = []
    consumer = _consumer(log, _Runner(log, appended=AppendOutcome.UNREADABLE))

    with pytest.raises(ProposalNotSettled):
        await consumer.settle(TOPIC, _proposal())
    assert consumer.unbound_proposals == 0


# --- terminal mismatches -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("appended", "found", "counted"),
    [
        ("stopped", "succeeded", 1),
        ("stopped", "failed", 1),
        ("succeeded", "stopped", 1),
        ("failed", "succeeded", 1),
        ("timed_out", "stopped", 1),
        ("failed", "timed_out", 0),
        ("timed_out", "failed", 0),
        ("stopped", "stopped", 0),
        ("succeeded", "succeeded", 0),
    ],
)
def test_only_a_terminal_of_another_kind_is_a_mismatch(
    appended: TerminalStatus, found: TerminalStatus, counted: int
) -> None:
    stops = PreparedStops(_Terminals([]), RecordingJobRunner())

    stops.observe_terminal(appended, found)

    assert stops.terminal_mismatches == counted


@pytest.mark.asyncio
async def test_an_unobserved_runner_hands_the_publisher_no_report() -> None:
    publisher = _Observed("succeeded")

    outcome = await _queue_runner(publisher, _Control(None)).append_prepared_terminal(
        TOPIC, "stopped", None
    )

    assert outcome is AppendOutcome.TERMINAL_PRESENT
    assert publisher.handed == [False]


@pytest.mark.asyncio
@pytest.mark.parametrize("found", [None, "succeeded", "timed_out"])
async def test_the_observed_runner_reports_the_terminal_found_and_answers_as_before(
    found: TerminalStatus | None,
) -> None:
    publisher = _Observed(found)
    runner = _queue_runner(publisher, _Control(None))
    seen: list[tuple[TerminalStatus, TerminalStatus]] = []
    runner.observe_prepared_terminals(lambda appended, there: seen.append((appended, there)))

    outcome = await runner.append_prepared_terminal(TOPIC, "failed", None)

    assert outcome is (AppendOutcome.WRITTEN if found is None else AppendOutcome.TERMINAL_PRESENT)
    assert seen == ([] if found is None else [("failed", found)])
    assert publisher.handed == [True]


@pytest.mark.asyncio
async def test_the_stops_count_what_their_runners_appends_find() -> None:
    publisher = _Observed("succeeded")
    runner = _queue_runner(publisher, _Control(None))
    stops = prepared_stops(Settings(jwt_secret=SECRET), cast(PreparedInputStore, _Inputs()), runner)
    assert stops is not None

    assert await stops.append(TOPIC, "stopped", None) is True
    publisher.found = "stopped"
    assert await stops.append(TOPIC, "stopped", None) is True
    publisher.found = None
    assert await stops.append(TOPIC, "stopped", None) is True

    assert stops.terminal_mismatches == 1


def test_a_runner_that_appends_no_prepared_terminal_observes_none() -> None:
    inputs = cast(PreparedInputStore, _Inputs())

    stops = prepared_stops(Settings(jwt_secret=SECRET), inputs, RecordingJobRunner())

    assert stops is not None and stops.terminal_mismatches == 0


def test_the_app_is_handed_the_outcome_consumer_and_withdrawn_from_it() -> None:
    state = SimpleNamespace()
    outcomes = cast(PreparedOutcomes, object())

    publish_prepared(state, PreparedParts(None, None, None, outcomes=outcomes))
    assert state.prepared_outcomes is outcomes

    clear_prepared(state)
    assert state.prepared_outcomes is None
