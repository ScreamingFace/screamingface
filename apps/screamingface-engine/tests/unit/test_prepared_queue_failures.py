"""The queue's own failure writers, on a prepared root GET's topic: Runs decides first (Unit 6).

FEATURE: Unit 6 prepared Router inputs (C14). The max-deliveries advisor and the lost-run sweep
fail a run the queue gave up on, or will never start. On a prepared GET's topic each one commits
``failed`` through Runs' compare-and-set first, and only the kind that stands reaches the stream:
its own frame when it won, the fixed frame of the winner's kind when it lost.
INVARIANT: a writer whose decision could not be read writes nothing; on any other topic each
writes as before.
INVARIANT: the lost-run sweep still never fails a run with a frame on its subject.
"""

from __future__ import annotations

import logging
from typing import Any, cast

import pytest
from fastapi import FastAPI
from test_lost_runs_queue_reads import T0, _Outcomes, _Publisher, _runner
from test_lost_runs_wiring import _app, _LostRunRunner
from test_prepared_stops import ADMISSION, TOPIC, Log, _Runner, _Terminals

from screamingface_engine.adapters.max_deliveries import (
    MAX_DELIVERIES,
    MAX_DELIVERIES_MESSAGE,
    MaxDeliveriesAdvisor,
)
from screamingface_engine.adapters.queue_runner import QUEUE_LOST, QUEUE_LOST_MESSAGE
from screamingface_engine.app import _install_max_deliveries_advisor
from screamingface_engine.candidate_outcomes import CandidateOutcomeStream
from screamingface_engine.config import Settings
from screamingface_engine.ports import PreparedFailure
from screamingface_engine.runs.prepared_stops import PreparedStops, prepared_failure
from screamingface_engine.runs.prepared_terminal_rows import Committed, Decision
from url4.streaming.protocol import StartedData, StartedEvent, TerminatedEvent

pytestmark = pytest.mark.asyncio

HELD = Decision(ADMISSION, None, None)
Asked = list[tuple[str, str, str]]


def _stops(log: Log, **rows: Any) -> PreparedStops:
    return PreparedStops(_Terminals(log, **rows), _Runner(log))


def _deciding(asked: Asked, decided: bool | None = True) -> PreparedFailure:
    async def decide(topic: str, code: str, message: str) -> bool | None:
        asked.append((topic, code, message))
        return decided

    return decide


async def _unanswered(topic: str, code: str, message: str) -> bool | None:
    raise TimeoutError("the store did not answer for alice@example.com")


# --- Runs' decision of a queue failure ---------------------------------------------------------


@pytest.mark.parametrize("found", [None, Decision(None, None, None)], ids=["none", "marker"])
async def test_a_topic_no_prepared_get_holds_is_left_to_the_ordinary_writer(
    found: Decision | None,
) -> None:
    log: Log = []

    assert await _stops(log, found=found).fail(TOPIC, QUEUE_LOST, QUEUE_LOST_MESSAGE) is None
    assert log == []


async def test_a_failure_that_wins_appends_its_own_code() -> None:
    log: Log = []
    stops = _stops(log, found=HELD, standing=Committed(ADMISSION, won=True, kind="failed"))

    assert await stops.fail(TOPIC, MAX_DELIVERIES, MAX_DELIVERIES_MESSAGE) is True
    assert log == [("commit", ADMISSION, "failed"), ("append", TOPIC, "failed", MAX_DELIVERIES)]


@pytest.mark.parametrize(
    ("kind", "frame"),
    [("stopped", ("stopped", "cancelled")), ("failed", ("failed", "internal_error"))],
)
async def test_a_failure_that_loses_appends_the_kind_that_stands_with_its_fixed_code(
    kind: Any, frame: tuple[str, str]
) -> None:
    log: Log = []
    stops = _stops(log, found=HELD, standing=Committed(ADMISSION, won=False, kind=kind))

    assert await stops.fail(TOPIC, QUEUE_LOST, QUEUE_LOST_MESSAGE) is False
    assert log == [("commit", ADMISSION, "failed"), ("append", TOPIC, *frame)]


async def test_a_failure_whose_get_is_gone_decides_and_appends_nothing() -> None:
    log: Log = []

    assert await _stops(log, found=HELD).fail(TOPIC, QUEUE_LOST, QUEUE_LOST_MESSAGE) is False
    assert log == [("commit", ADMISSION, "failed")]


async def test_a_store_that_cannot_answer_raises_and_nothing_is_appended() -> None:
    log: Log = []

    with pytest.raises(TimeoutError):
        await _stops(log, found=HELD, down=True).fail(TOPIC, QUEUE_LOST, QUEUE_LOST_MESSAGE)
    assert log == []


async def test_the_apps_decision_is_read_per_failure_and_absent_while_runs_are_stopped() -> None:
    log: Log = []
    current: list[PreparedStops | None] = [None]
    decide = prepared_failure(lambda: current[0])

    assert await decide(TOPIC, QUEUE_LOST, QUEUE_LOST_MESSAGE) is None
    current[0] = _stops(log, found=HELD, standing=Committed(ADMISSION, won=True, kind="failed"))
    assert await decide(TOPIC, QUEUE_LOST, QUEUE_LOST_MESSAGE) is True


# --- the lost-run sweep ------------------------------------------------------------------------


@pytest.mark.parametrize("decided", [True, False])
async def test_the_lost_run_sweep_on_a_prepared_get_writes_only_through_runs(
    decided: bool,
) -> None:
    publisher, outcomes, asked = _Publisher(), _Outcomes(), []
    runner = _runner(publisher=publisher, outcomes=outcomes)
    runner.use_prepared_failure(_deciding(asked, decided))

    assert await runner.fail_lost_run("t") is decided

    assert asked == [("t", QUEUE_LOST, QUEUE_LOST_MESSAGE)]
    assert (publisher.published, outcomes.published) == ([], [])


async def test_the_lost_run_sweep_on_any_other_topic_writes_as_before() -> None:
    publisher, asked = _Publisher(), []
    runner = _runner(publisher=publisher)
    runner.use_prepared_failure(_deciding(asked, None))

    assert await runner.fail_lost_run("t") is True

    [(_, frame)] = publisher.published
    assert isinstance(frame, TerminatedEvent)
    assert frame.data.error is not None and frame.data.error.code == QUEUE_LOST


async def test_the_lost_run_sweep_asks_nothing_over_a_frame_and_writes_nothing_unanswered() -> None:
    started = StartedEvent(id="s", source="/t", subject="t", time=T0, data=StartedData(url4="'x'"))
    publisher, asked = _Publisher(started), []
    runner = _runner(publisher=publisher)
    runner.use_prepared_failure(_deciding(asked))

    assert await runner.fail_lost_run("t") is False
    assert asked == []

    publisher.tail = None
    runner.use_prepared_failure(_unanswered)
    with pytest.raises(TimeoutError):
        await runner.fail_lost_run("t")
    assert publisher.published == []


# --- the max-deliveries advisor -----------------------------------------------------------------


async def test_the_advisor_on_a_prepared_get_writes_only_through_runs_whatever_the_tail() -> None:
    publisher, outcomes, asked = _Publisher(unreadable=True), _Outcomes(), []
    advisor = MaxDeliveriesAdvisor(
        "nats://unused:4222",
        clock=lambda: T0,
        outcomes=cast(CandidateOutcomeStream, outcomes),
        prepared=_deciding(asked),
    )

    await advisor._publish_failure(publisher, "t")

    assert asked == [("t", MAX_DELIVERIES, MAX_DELIVERIES_MESSAGE)]
    assert (publisher.published, outcomes.published) == ([], [])


async def test_the_advisor_on_any_other_topic_writes_as_before() -> None:
    publisher, asked = _Publisher(), []
    advisor = MaxDeliveriesAdvisor(
        "nats://unused:4222", clock=lambda: T0, prepared=_deciding(asked, None)
    )

    await advisor._publish_failure(publisher, "t")

    [(_, frame)] = publisher.published
    assert isinstance(frame, TerminatedEvent)
    assert frame.data.error is not None
    assert (frame.data.error.code, frame.data.error.message) == (
        MAX_DELIVERIES,
        MAX_DELIVERIES_MESSAGE,
    )


async def test_the_advisor_writes_nothing_when_runs_cannot_answer(
    caplog: pytest.LogCaptureFixture,
) -> None:
    publisher = _Publisher()
    advisor = MaxDeliveriesAdvisor("nats://unused:4222", clock=lambda: T0, prepared=_unanswered)

    with caplog.at_level(logging.WARNING):
        await advisor._publish_failure(publisher, "t")

    assert publisher.published == []
    assert "TimeoutError" in caplog.text
    assert "alice@example.com" not in caplog.text


# --- the App's wiring --------------------------------------------------------------------------


class _Binding(_LostRunRunner):
    def __init__(self) -> None:
        super().__init__()
        self.prepared: PreparedFailure | None = None

    def use_prepared_failure(self, decide: PreparedFailure) -> None:
        self.prepared = decide


async def test_both_writers_ask_the_apps_stop_decisions_of_the_moment() -> None:
    """WHY the advisor's installer alone: a queue App needs object storage to be built."""
    runner = _Binding()
    lost_app = _app(job_runner=runner)
    advisor_app = FastAPI()
    settings = Settings(jwt_secret="prepared-queue-failures-secret-0123456789", runner="queue")
    _install_max_deliveries_advisor(advisor_app, settings)
    advisor = advisor_app.state.max_deliveries_advisor
    log: Log = []
    stops = _stops(log, found=HELD, standing=Committed(ADMISSION, won=True, kind="failed"))

    assert runner.prepared is not None
    assert advisor._prepared is not None
    for app, decide in ((lost_app, runner.prepared), (advisor_app, advisor._prepared)):
        assert await decide(TOPIC, QUEUE_LOST, QUEUE_LOST_MESSAGE) is None
        app.state.prepared_stops = stops
        assert await decide(TOPIC, QUEUE_LOST, QUEUE_LOST_MESSAGE) is True
        app.state.prepared_stops = None
        assert await decide(TOPIC, QUEUE_LOST, QUEUE_LOST_MESSAGE) is None
