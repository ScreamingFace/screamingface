"""A stop of a prepared root GET, offline: Runs decides, then what the stop owes (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. `PreparedStops` keeps the order in one place; the orphan
reaper reaches it through `PreparedReapControl`, and the queue runner gives it the terminal append
and the bound stop.
INVARIANT: only a committed ``stopped`` appends its frame, then sends the bound stop, then
completes; a stop that lost to a success or a failure owes nothing.
INVARIANT: no ordinary stop, tombstone or purge reaches the queue for a prepared GET.
INVARIANT: a bound stop counts as sent on a reply, a timeout or no responders, never on a raise;
an unsent one completes nothing.
INVARIANT: a store that cannot answer stops nothing; the reaper re-arms.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from _fakes import RecordingJobRunner
from nats.errors import NoRespondersError

from screamingface_engine.adapters.queue_runner import QueueJobRunner
from screamingface_engine.ports import AppendOutcome, PreparedStartUnsupported, TerminalStatus
from screamingface_engine.reaper import RunReaper
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_stops import (
    PreparedReapControl,
    PreparedStops,
    StopAnswer,
    Stopper,
)
from screamingface_engine.runs.prepared_terminal_rows import Committed, Decision, Kind
from screamingface_engine.runs.prepared_terminals import PreparedTerminals, StopDecision
from screamingface_engine.subjects import RUN_ROOT_NODE, control_subject_for
from url4.streaming.protocol import (
    ErrorInfo,
    StartedData,
    StartedEvent,
    TerminatedEvent,
    source_for,
)

pytestmark = pytest.mark.asyncio

TOPIC = "prepared-topic"
ADMISSION = uuid4()
T0 = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
WON = Committed(ADMISSION, won=True, kind="stopped")
AGAIN = Committed(ADMISSION, won=False, kind="stopped")
OWED = [("append", TOPIC, "stopped", "cancelled"), ("bound stop", TOPIC), ("complete", ADMISSION)]
STOPPER = Stopper(caller="alice", expires_at=T0 + timedelta(hours=1))

Log = list[tuple[Any, ...]]


class _Runner(RecordingJobRunner):
    """The queue runner's prepared slice, recording each step into the shared log."""

    def __init__(
        self,
        log: Log,
        *,
        sends: bool = True,
        appended: AppendOutcome = AppendOutcome.WRITTEN,
        live: bool = False,
    ) -> None:
        super().__init__(exists=live)
        self._log = log
        self._sends = sends
        self._appended = appended

    async def stop(self, topic: str) -> None:
        self._log.append(("ordinary stop", topic))
        await super().stop(topic)

    async def stop_prepared(self, topic: str) -> None:
        self._log.append(("bound stop", topic))
        if not self._sends:
            raise ConnectionError("the broker is gone")

    async def append_prepared_terminal(
        self, topic: str, status: TerminalStatus, error: ErrorInfo | None
    ) -> AppendOutcome:
        self._log.append(("append", topic, status, None if error is None else error.code))
        return self._appended


class _Terminals(PreparedTerminals):
    """The decision store, answering from fixed rows and recording each write."""

    def __init__(
        self,
        log: Log,
        *,
        standing: Committed | None = None,
        found: Decision | None = None,
        down: bool = False,
        completes: bool = True,
    ) -> None:
        store = cast(PreparedInputStore, object())
        super().__init__(store, lost_after=timedelta(hours=48))
        self._log = log
        self._standing = standing
        self._found = found
        self._down = down
        self._completes = completes

    def _answer(self) -> None:
        if self._down:
            raise TimeoutError("the store did not answer")

    async def stop(self, topic: str) -> StopDecision | None:
        # WHY StopDecision(None) for no standing terminal: it models a marker already holding
        # the topic, which decides the stop with no new marker (an unheld topic is `None`).
        self._answer()
        self._log.append(("decide", topic))
        return StopDecision(self._standing)

    async def decision(self, topic: str) -> Decision | None:
        self._answer()
        return self._found

    async def commit(self, admission_id: UUID, kind: Kind) -> Committed | None:
        self._answer()
        self._log.append(("commit", admission_id, kind))
        return self._standing

    async def complete_unreleased(self, admission_id: UUID) -> bool:
        self._log.append(("complete", admission_id))
        if not self._completes:
            raise TimeoutError("the store did not answer")
        return True


def _stops(log: Log, runner: _Runner | None = None, **rows: Any) -> PreparedStops:
    return PreparedStops(_Terminals(log, **rows), runner or _Runner(log))


@pytest.mark.parametrize("standing", [WON, AGAIN], ids=["won", "repeated"])
async def test_a_decided_stop_appends_its_frame_then_sends_the_bound_stop_then_completes(
    standing: Committed,
) -> None:
    log: Log = []

    assert await _stops(log, standing=standing).stop(TOPIC, STOPPER) is StopAnswer.STOPPED
    assert log == [("decide", TOPIC), *OWED], "a repeated stop owes the same and no second frame"


@pytest.mark.parametrize("kind", ["succeeded", "failed"])
async def test_a_stop_that_lost_to_another_terminal_owes_nothing(kind: Kind) -> None:
    log: Log = []
    lost = Committed(ADMISSION, won=False, kind=kind)

    assert await _stops(log, standing=lost).stop(TOPIC, STOPPER) is StopAnswer.STOPPED
    assert log == [("decide", TOPIC)]


async def test_a_topic_no_prepared_get_holds_is_left_to_the_entry() -> None:
    log: Log = []

    assert await _stops(log, standing=None).stop(TOPIC, STOPPER) is StopAnswer.ORDINARY
    assert log == [("decide", TOPIC)], "the marker is the decision; the queue sees nothing yet"


async def test_an_unsent_bound_stop_is_not_confirmed_and_completes_nothing() -> None:
    log: Log = []
    stops = _stops(log, _Runner(log, sends=False), standing=WON)

    assert await stops.stop(TOPIC, STOPPER) is StopAnswer.NOT_SENT
    assert log == [("decide", TOPIC), *OWED[:2]]


@pytest.mark.parametrize("appended", [AppendOutcome.CONFLICT_EXHAUSTED, AppendOutcome.UNREADABLE])
async def test_an_unended_append_still_sends_the_bound_stop(appended: AppendOutcome) -> None:
    log: Log = []
    stops = _stops(log, _Runner(log, appended=appended), standing=WON)

    assert await stops.stop(TOPIC, STOPPER) is StopAnswer.STOPPED
    assert log == [("decide", TOPIC), *OWED]


async def test_a_completion_the_store_cannot_answer_is_left_to_the_stop_sweep() -> None:
    log: Log = []

    answer = await _stops(log, standing=WON, completes=False).stop(TOPIC, STOPPER)

    assert answer is StopAnswer.STOPPED
    assert log == [("decide", TOPIC), *OWED]


async def test_a_store_that_cannot_answer_raises_and_reaches_no_queue() -> None:
    log: Log = []

    with pytest.raises(TimeoutError):
        await _stops(log, standing=WON, down=True).stop(TOPIC, STOPPER)
    assert log == []


class _Nobody:
    async def has_subscriber(self, topic: str) -> bool:
        return False


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


async def _reap(control: PreparedReapControl) -> tuple[tuple[str, ...], RunReaper]:
    """One sweep after ``TOPIC``'s grace window closed with nobody attached."""
    clock = _Clock()
    reaper = RunReaper(control, _Nobody(), grace_s=60.0, clock=clock, tick_s=10.0)
    reaper.audience_left(TOPIC)
    clock.now = 61.0
    return await reaper.sweep(), reaper


async def test_an_unsettled_prepared_get_is_reaped_through_runs_with_no_marker() -> None:
    log: Log = []
    unset = Decision(ADMISSION, None, T0)
    stops = _stops(log, standing=WON, found=unset)

    reaped, _ = await _reap(PreparedReapControl(_Runner(log), lambda: stops))

    assert reaped == (TOPIC,), "live until its terminal commits, whatever the runner says"
    assert log == [("commit", ADMISSION, "stopped"), *OWED]


async def test_a_settled_prepared_get_is_not_reaped_even_while_the_runner_has_it() -> None:
    log: Log = []
    stops = _stops(log, found=Decision(ADMISSION, "succeeded", T0))

    reaped, reaper = await _reap(PreparedReapControl(_Runner(log, live=True), lambda: stops))

    assert reaped == ()
    assert log == []
    assert not reaper.is_armed(TOPIC)


@pytest.mark.parametrize(
    "found", [None, Decision(None, None, None)], ids=["no row", "a stop marker"]
)
async def test_any_other_topic_is_the_runners_to_answer_and_stop(found: Decision | None) -> None:
    log: Log = []
    stops = _stops(log, found=found)

    reaped, _ = await _reap(PreparedReapControl(_Runner(log, live=True), lambda: stops))

    assert reaped == (TOPIC,)
    assert log == [("ordinary stop", TOPIC)]


async def test_with_prepared_stops_off_the_reaper_is_the_runners() -> None:
    log: Log = []

    reaped, _ = await _reap(PreparedReapControl(_Runner(log, live=True), lambda: None))

    assert reaped == (TOPIC,)
    assert log == [("ordinary stop", TOPIC)]


async def test_a_store_that_cannot_answer_rearms_the_reaper_and_stops_nothing() -> None:
    log: Log = []
    stops = _stops(log, standing=WON, found=Decision(ADMISSION, None, T0), down=True)

    reaped, reaper = await _reap(PreparedReapControl(_Runner(log, live=True), lambda: stops))

    assert reaped == ()
    assert log == []
    assert reaper.is_armed(TOPIC)


class _Publisher:
    """The JetStream publisher slice the queue runner uses, recording what it writes."""

    def __init__(self) -> None:
        self.published: list[Any] = []
        self.appended: list[Any] = []

    async def last_frame(self, topic: str) -> Any:
        # WHY a started run: an ordinary stop of it would tombstone it on a timeout.
        return StartedEvent(
            id="s", source=source_for(topic), subject=topic, data=StartedData(url4="'hi'")
        )

    async def ensure_stream(self, topic: str) -> None:
        return None

    async def publish(self, topic: str, event: Any) -> None:
        self.published.append(event)

    async def flush(self) -> None:
        return None


class _Appending(_Publisher):
    async def append_next(
        self, topic: str, event: Any, *, writer: str | None = None
    ) -> AppendOutcome:
        self.appended.append((topic, event))
        return AppendOutcome.TERMINAL_PRESENT


class _Control:
    def __init__(self, answer: BaseException | None) -> None:
        self._answer = answer
        self.asked: list[str] = []

    async def request(self, subject: str, payload: bytes, *, timeout: float) -> Any:
        self.asked.append(subject)
        if self._answer is not None:
            raise self._answer
        return object()


class _Queue:
    async def publish(
        self, message: bytes, *, identity: Any = None, enqueued_at: Any = None
    ) -> None:
        raise AssertionError("a prepared stop schedules nothing")

    async def depth(self) -> int:
        return 0

    async def oldest_age(self) -> float | None:
        return None


def _queue_runner(publisher: _Publisher, control: _Control) -> QueueJobRunner:
    return QueueJobRunner(
        queue=_Queue(),
        publisher=publisher,
        control=control,
        clock=lambda: T0,
        capability_lifetime_s=100.0,
    )


@pytest.mark.parametrize(
    "answer",
    [None, TimeoutError(), NoRespondersError()],
    ids=["a reply", "a timeout", "no responders"],
)
async def test_the_bound_stop_is_the_control_ask_alone(answer: BaseException | None) -> None:
    publisher, control = _Publisher(), _Control(answer)
    runner = _queue_runner(publisher, control)

    await runner.stop_prepared(TOPIC)

    assert control.asked == [control_subject_for(TOPIC)]
    assert publisher.published == [], "no tombstone"
    # WHY: a later start of the topic is refused by its committed decision at the worker's
    # begin, never by a stop record of this App's.
    assert runner._stopped_before_schedule == {}


async def test_a_control_ask_that_raises_is_not_sent() -> None:
    with pytest.raises(ConnectionError):
        await _queue_runner(_Publisher(), _Control(ConnectionError())).stop_prepared(TOPIC)


async def test_the_appended_terminal_is_the_runs_own_frame_of_the_committed_status() -> None:
    publisher = _Appending()
    error = ErrorInfo(code="cancelled", message="the run was stopped")

    outcome = await _queue_runner(publisher, _Control(None)).append_prepared_terminal(
        TOPIC, "stopped", error
    )

    assert outcome is AppendOutcome.TERMINAL_PRESENT
    ((topic, event),) = publisher.appended
    assert topic == TOPIC
    assert isinstance(event, TerminatedEvent)
    assert (event.source, event.subject, event.time) == (
        source_for(TOPIC, RUN_ROOT_NODE),
        TOPIC,
        T0,
    )
    assert event.data.status == "stopped"
    assert event.data.error == error
    assert publisher.published == []


async def test_a_publisher_that_cannot_append_conditionally_refuses() -> None:
    with pytest.raises(PreparedStartUnsupported):
        await _queue_runner(_Publisher(), _Control(None)).append_prepared_terminal(
            TOPIC, "stopped", None
        )
