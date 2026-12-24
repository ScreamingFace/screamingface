"""Which stops are charged to the marker budget, offline (Unit 6, C14 gate 3).

FEATURE: Unit 6 prepared Router inputs. `PreparedStops.stop` decides what holds the topic first;
only a topic that nothing holds and that runs no live ordinary work needs a new marker, and only
that marker's transaction takes a slot of the budget and counts against the global cap.
INVARIANT: stops of admitted executions and of live ordinary work are never charged and never
refused for marker load.
INVARIANT: a refused or unbounded marker writes nothing and reaches no queue stop or purge.
INVARIANT: a stop with no signed expiry is refused only where it would need a new marker.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import uuid4

import pytest
from _fakes import RecordingJobRunner

from screamingface_engine.adapters.jetstream import QueueReadError
from screamingface_engine.ports import AppendOutcome, TerminalStatus
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_marker_budget import (
    BUSY_RETRY_AFTER_S,
    MarkerBudget,
    MarkerRefused,
)
from screamingface_engine.runs.prepared_stops import (
    PreparedStops,
    StopAnswer,
    Stopper,
    UnboundedMarker,
)
from screamingface_engine.runs.prepared_terminal_rows import Committed
from screamingface_engine.runs.prepared_terminals import PreparedTerminals, StopDecision
from url4.streaming.protocol import ErrorInfo

pytestmark = pytest.mark.asyncio

TOPIC = "budget-topic"
EXP = datetime(2026, 12, 21, 21, 0, tzinfo=UTC)
ALICE = Stopper(caller="alice", expires_at=EXP)
WON = Committed(uuid4(), won=True, kind="stopped")

Log = list[tuple[Any, ...]]


class _Runner(RecordingJobRunner):
    """The queue runner: whether the topic runs live ordinary work, and each step it takes."""

    def __init__(self, log: Log, *, live: bool | Exception = False) -> None:
        super().__init__()
        self._log = log
        self._live = live

    async def exists(self, topic: str) -> bool:
        self._log.append(("live?", topic))
        if isinstance(self._live, Exception):
            raise self._live
        return self._live

    async def stop(self, topic: str) -> None:
        self._log.append(("ordinary stop", topic))

    async def stop_prepared(self, topic: str) -> None:
        self._log.append(("bound stop", topic))

    async def append_prepared_terminal(
        self, topic: str, status: TerminalStatus, error: ErrorInfo | None
    ) -> AppendOutcome:
        self._log.append(("append", topic, status))
        return AppendOutcome.WRITTEN


class _Terminals(PreparedTerminals):
    """What holds the topic, fixed, and the marker write's answer."""

    def __init__(
        self,
        log: Log,
        holds: StopDecision | None,
        marked: StopDecision | Exception = StopDecision(None),
    ) -> None:
        super().__init__(cast(PreparedInputStore, object()), lost_after=timedelta(hours=48))
        self._log = log
        self._holds = holds
        self._marked = marked

    async def stop(self, topic: str) -> StopDecision | None:
        self._log.append(("decide", topic))
        return self._holds

    async def mark(
        self, topic: str, expires_at: datetime, cap: int, **charge: object
    ) -> StopDecision:
        self._log.append(("mark", topic, expires_at, cap))
        if isinstance(self._marked, Exception):
            raise self._marked
        return self._marked

    async def complete_unreleased(self, admission_id: Any) -> bool:
        self._log.append(("complete", admission_id))
        return True


def _stops(
    log: Log,
    holds: StopDecision | None,
    *,
    live: bool | Exception = False,
    marked: StopDecision | Exception = StopDecision(None),
    budget: MarkerBudget | None = None,
) -> PreparedStops:
    return PreparedStops(
        _Terminals(log, holds, marked), _Runner(log, live=live), budget or MarkerBudget(5, cap=7)
    )


async def test_an_admitted_stop_is_decided_with_no_budget_left_at_all() -> None:
    log: Log = []
    stops = _stops(log, StopDecision(WON), budget=MarkerBudget(0, cap=0))

    assert await stops.stop(TOPIC, ALICE) is StopAnswer.STOPPED

    assert log[0] == ("decide", TOPIC)
    assert not [step for step in log if step[0] in {"live?", "mark"}]


async def test_a_topic_a_marker_already_holds_takes_the_ordinary_stop_uncharged() -> None:
    log: Log = []
    stops = _stops(log, StopDecision(None), budget=MarkerBudget(0, cap=0))

    assert await stops.stop(TOPIC, ALICE) is StopAnswer.ORDINARY
    assert log == [("decide", TOPIC)]


async def test_live_ordinary_work_is_stopped_with_no_marker_and_no_budget() -> None:
    log: Log = []
    stops = _stops(log, None, live=True, budget=MarkerBudget(0, cap=0))

    assert await stops.stop(TOPIC, ALICE) is StopAnswer.ORDINARY
    # WHY decided twice: live work may be a GET admitted after the first decision.
    assert log == [("decide", TOPIC), ("live?", TOPIC), ("decide", TOPIC)]


async def test_an_unused_topic_is_marked_with_the_tokens_expiry_under_the_cap() -> None:
    log: Log = []

    assert await _stops(log, None).stop(TOPIC, ALICE) is StopAnswer.ORDINARY
    assert log == [("decide", TOPIC), ("live?", TOPIC), ("mark", TOPIC, EXP, 7)]


async def test_a_mark_that_meets_an_admission_delivers_its_stop() -> None:
    log: Log = []

    answer = await _stops(log, None, marked=StopDecision(WON)).stop(TOPIC, ALICE)

    assert answer is StopAnswer.STOPPED
    assert log[3:] == [
        ("append", TOPIC, "stopped"),
        ("bound stop", TOPIC),
        ("complete", WON.admission_id),
    ]


async def test_an_unused_topic_with_no_signed_expiry_is_not_confirmed() -> None:
    log: Log = []

    with pytest.raises(UnboundedMarker):
        await _stops(log, None).stop(TOPIC, Stopper(caller="alice", expires_at=None))

    assert log == [("decide", TOPIC), ("live?", TOPIC)]


async def test_a_third_marker_transaction_of_one_caller_is_refused_before_any_write() -> None:
    log: Log = []
    budget = MarkerBudget(20)
    stops = _stops(log, None, budget=budget)

    with budget.slot("alice"), budget.slot("alice"), pytest.raises(MarkerRefused) as refused:
        await stops.stop(TOPIC, ALICE)
    assert await stops.stop(TOPIC, Stopper(caller="bob", expires_at=EXP)) is StopAnswer.ORDINARY

    assert refused.value.retry_after_s == BUSY_RETRY_AFTER_S
    assert [step for step in log if step[0] == "mark"] == [("mark", TOPIC, EXP, budget.cap)]


async def test_marker_work_past_the_pool_share_is_refused_before_any_write() -> None:
    log: Log = []

    with pytest.raises(MarkerRefused) as refused:
        await _stops(log, None, budget=MarkerBudget(1)).stop(TOPIC, ALICE)

    assert refused.value.retry_after_s == BUSY_RETRY_AFTER_S
    assert not [step for step in log if step[0] == "mark"]


async def test_the_caps_refusal_and_its_estimate_reach_the_entry() -> None:
    log: Log = []

    with pytest.raises(MarkerRefused) as refused:
        await _stops(log, None, marked=MarkerRefused(7300)).stop(TOPIC, ALICE)

    assert refused.value.retry_after_s == 7300
    assert not [step for step in log if step[0] in {"ordinary stop", "bound stop", "append"}]


async def test_a_slot_is_free_again_after_its_mark_raised() -> None:
    log: Log = []
    budget = MarkerBudget(20)
    stops = _stops(log, None, marked=TimeoutError("the store did not answer"), budget=budget)

    for _ in range(3):
        with pytest.raises(TimeoutError):
            await stops.stop(TOPIC, ALICE)
    with budget.slot("alice"), budget.slot("alice"):
        pass


async def test_an_unreadable_queue_tail_marks_nothing() -> None:
    log: Log = []

    with pytest.raises(QueueReadError):
        await _stops(log, None, live=QueueReadError("tail unreadable")).stop(TOPIC, ALICE)

    assert log == [("decide", TOPIC), ("live?", TOPIC)]


@pytest.mark.parametrize(
    ("holds", "live", "answer"),
    [
        (StopDecision(WON), False, StopAnswer.STOPPED),
        (StopDecision(None), False, StopAnswer.ORDINARY),
        (None, True, StopAnswer.ORDINARY),
    ],
    ids=["admitted", "marker", "live"],
)
async def test_a_stopper_with_no_signed_expiry_still_stops_what_already_holds_the_topic(
    holds: StopDecision | None, live: bool, answer: StopAnswer
) -> None:
    log: Log = []
    stops = _stops(log, holds, live=live)

    assert await stops.stop(TOPIC, Stopper(caller="alice", expires_at=None)) is answer
    assert not [step for step in log if step[0] == "mark"]
