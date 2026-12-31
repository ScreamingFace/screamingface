"""The outcome writer's stall alarm: how soon it fires, and what never fires it (E5 P1 spec R4).

FEATURE: first-class Runs. An operator learns that outcomes are not being written within 35 s,
whatever part stopped: the broker, the pull, or the database.
INVARIANT: a prepared root GET's first settlement may take up to 120 s and is not a stall.

WHY simulated time: the bounds are exact, and each holds for a fault at any moment between two of
the alarm's ticks.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable
from uuid import UUID

import pytest

from screamingface_engine.adapters.memory import InMemoryCandidateOutcomeStream
from screamingface_engine.candidate_outcomes import CandidateOutcome, OutcomeDelivery
from screamingface_engine.metrics import build_metrics
from screamingface_engine.outcome_flow import OutcomeBacklog, OutcomeFlow
from screamingface_engine.runs.consumer import OutcomeWriter
from screamingface_engine.runs.writer_alarm import WriterAlarm
from screamingface_engine.runs.writer_metrics import register_outcome_writer_metrics

TICK_S = 5.0
PHASES = [0.0, 0.1, 2.5, 4.9]
EMPTY = OutcomeBacklog(delivered=5, ack_floor=5)


class _World:
    """The alarm's ticks and probes over simulated time. ``broker`` answers each probe."""

    def __init__(self) -> None:
        self.now = 0.0
        self.flow = OutcomeFlow(ack_wait_s=30, clock=lambda: self.now)
        self.alarm = WriterAlarm(self.flow)
        self.broker: Callable[[], OutcomeBacklog | None] = lambda: EMPTY
        self._next_tick = 0.0
        self.flow.binding()
        self.flow.bound()
        self.flow.fetched([])
        self.run_until(60)

    def run_until(self, end: float) -> None:
        while self._next_tick <= end:
            self.now = self._next_tick
            self.alarm.check()
            self._probe()
            self._next_tick += TICK_S
        self.now = end

    def _probe(self) -> None:
        backlog = self.broker()
        if backlog is None:
            self.flow.probe_failed(self.now, linked=False)
        else:
            self.flow.probed(backlog, self.now)
        self.alarm.probed()

    def fires_within(self, limit: float) -> float:
        """How long after now the alarm fires; the test fails when it is over ``limit``."""
        onset = self.now
        while not self.alarm.stalled:
            self.run_until(self.now + 0.1)
            assert self.now - onset <= limit + 0.1, "the alarm is late"
        return self.now - onset


@pytest.fixture
def world() -> _World:
    return _World()


@pytest.mark.parametrize("phase", PHASES)
def test_a_broker_that_stops_answering(world: _World, phase: float) -> None:
    world.run_until(60 + phase)
    world.broker = lambda: None

    assert world.fires_within(35.0) >= 25


@pytest.mark.parametrize("phase", PHASES)
def test_a_pull_that_cannot_be_bound(world: _World, phase: float) -> None:
    world.run_until(60 + phase)
    world.flow.released()

    world.fires_within(35.0)


@pytest.mark.parametrize("phase", PHASES)
def test_a_database_write_that_hangs(world: _World, phase: float) -> None:
    world.run_until(60 + phase)
    world.flow.fetched(["reply-1"])
    world.alarm.writing()

    world.fires_within(35.0)


def test_a_write_that_fails_again_and_again(world: _World) -> None:
    world.flow.fetched(["reply-1"])
    world.alarm.writing()
    world.alarm.failed()

    world.fires_within(35.0)


def test_a_writer_that_stopped_pulling(world: _World) -> None:
    world.flow.pause(True)

    world.fires_within(35.0)


@pytest.mark.parametrize("phase", PHASES)
def test_outcomes_delivered_over_and_over_and_never_written(world: _World, phase: float) -> None:
    """The pull works, yet no write is ever tried."""
    world.run_until(60 + phase)
    onset = world.now
    world.broker = lambda: OutcomeBacklog(
        ack_pending=1, delivered=6 + int(world.now - onset), ack_floor=5
    )

    world.fires_within(35.0)


def test_waiting_outcomes_the_pull_never_returns_fire_at_the_second_probe(world: _World) -> None:
    world.broker = lambda: OutcomeBacklog(pending=1, delivered=5, ack_floor=5)

    assert world.fires_within(35.0) <= 10.1


def test_the_same_right_after_a_delivery_waits_out_the_empty_window(world: _World) -> None:
    world.run_until(60.1)
    world.flow.fetched(["reply-1"])
    world.flow.settled("reply-1")
    world.broker = lambda: OutcomeBacklog(pending=1, delivered=6, ack_floor=6)

    assert 15 < world.fires_within(35.0)


def test_outcomes_nobody_acked_and_nobody_gets(world: _World) -> None:
    world.run_until(60.1)
    world.flow.fetched(["reply-1"])
    world.flow.released()
    world.flow.binding()
    world.flow.bound()
    world.flow.fetched([])
    world.broker = lambda: OutcomeBacklog(ack_pending=1, delivered=6, ack_floor=5)

    assert world.fires_within(60.0) > 30


@pytest.mark.parametrize("seconds", [40, 61])
@pytest.mark.parametrize("paused", [False, True])
def test_a_healthy_prepared_settlement_is_not_a_stall(
    world: _World, seconds: float, paused: bool
) -> None:
    """INVARIANT: it comes before the ordinary limit, and before a writer that is full."""
    world.flow.fetched([f"reply-{index}" for index in range(128 if paused else 1)])
    world.flow.pause(paused)
    world.broker = lambda: OutcomeBacklog(
        pending=30, ack_pending=128, delivered=133 + int(world.now) // 30, ack_floor=5
    )
    world.alarm.writing(prepared=True)

    world.run_until(world.now + seconds)
    assert not world.alarm.stalled
    assert world.flow.pulls_paused is paused

    world.flow.pause(False)
    world.alarm.committed()
    world.run_until(world.now + 4)
    assert not world.alarm.stalled


def test_a_prepared_settlement_past_its_own_limit(world: _World) -> None:
    world.flow.fetched(["reply-1"])
    world.alarm.writing(prepared=True)

    assert world.fires_within(125.0) >= 119


@pytest.mark.parametrize("phase", PHASES)
def test_a_prepared_settlement_that_failed_is_held_to_the_ordinary_limit(
    world: _World, phase: float
) -> None:
    world.flow.fetched(["reply-1"])
    world.alarm.writing(prepared=True)
    world.run_until(world.now + 40 + phase)

    world.alarm.failed()

    assert world.fires_within(35.0) >= 25


def test_a_full_writer_whose_database_is_down(world: _World) -> None:
    world.flow.fetched([f"reply-{index}" for index in range(128)])
    world.flow.pause(True)
    world.alarm.writing()
    world.alarm.failed()

    world.fires_within(35.0)
    assert world.flow.pulls_paused


def test_a_broker_outage_is_reported_during_a_healthy_prepared_settlement(world: _World) -> None:
    """The settlement cannot be acked, whatever the database does."""
    world.flow.fetched(["reply-1"])
    world.alarm.writing(prepared=True)
    world.broker = lambda: None

    world.fires_within(35.0)


def test_a_commit_ends_the_alarm_and_a_new_first_try_does_not(world: _World) -> None:
    world.flow.fetched(["reply-1", "reply-2"])
    world.alarm.writing()
    world.alarm.failed()
    world.fires_within(35.0)

    world.alarm.writing(prepared=True)
    world.run_until(world.now + 10)
    assert world.alarm.stalled, "a try is not a commit"

    world.alarm.committed()
    assert not world.alarm.stalled


def test_an_empty_stream_ends_the_alarm(world: _World) -> None:
    world.broker = lambda: None
    world.fires_within(35.0)

    world.broker = lambda: EMPTY
    world.run_until(world.now + 5)

    assert not world.alarm.stalled


def test_an_empty_stream_does_not_end_the_alarm_of_a_pull_that_cannot_be_bound(
    world: _World,
) -> None:
    world.flow.released()
    world.fires_within(35.0)

    world.run_until(world.now + 60)

    assert world.alarm.stalled


def test_a_quiet_day_fires_nothing(world: _World) -> None:
    world.run_until(86_400)

    assert not world.alarm.stalled
    assert world.flow.rebinds == 0


def test_the_metrics_report_the_writer(world: _World) -> None:
    metrics = build_metrics()
    register_outcome_writer_metrics(metrics, lambda: world.alarm)
    world.flow.fetched(["reply-1", "reply-2"])
    world.flow.pause(True)
    world.flow.rebinds = 3
    world.broker = lambda: OutcomeBacklog(
        pending=7, ack_pending=2, redelivered=1, delivered=7, ack_floor=5
    )
    world.alarm.committed()
    world.run_until(world.now + 40)
    world.flow.probe_failed(world.now)

    def read(name: str) -> float | None:
        return metrics.registry.get_sample_value(f"screamingface_engine_outcome_writer_{name}")

    assert {
        name: read(name)
        for name in (
            "stalled",
            "park_saturated",
            "pulls_paused",
            "num_pending",
            "num_ack_pending",
            "num_redelivered",
            "local_held",
            "last_commit_age_s",
            "rebinds_total",
            "probe_errors_total",
        )
    } == {
        "stalled": 1,
        "park_saturated": 1,
        "pulls_paused": 1,
        "num_pending": 7,
        "num_ack_pending": 2,
        "num_redelivered": 1,
        "local_held": 2,
        "last_commit_age_s": 40,
        "rebinds_total": 3,
        "probe_errors_total": 1,
    }


def test_an_app_without_a_writer_reports_no_series() -> None:
    metrics = build_metrics()
    register_outcome_writer_metrics(metrics, lambda: None)

    assert not [
        family.name for family in metrics.registry.collect() if "outcome_writer" in family.name
    ]


@pytest.mark.asyncio
async def test_a_probe_that_hangs_delays_no_tick() -> None:
    """INVARIANT: the alarm is independent of what it watches."""

    class _Hung(InMemoryCandidateOutcomeStream):
        async def probe(self) -> None:
            await asyncio.Event().wait()

    stream = _Hung()
    alarm = WriterAlarm(stream.flow, probe=stream.probe, tick_s=0.01, stall_s=0.05)
    task = asyncio.create_task(alarm.run())
    alarm.writing()
    try:
        async with asyncio.timeout(2):
            while not alarm.stalled:
                await asyncio.sleep(0.01)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_a_writer_whose_first_pull_never_binds_is_reported(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """INVARIANT: the alarm watches before the first pull, so it does not wait for one."""

    class _Unbindable(InMemoryCandidateOutcomeStream):
        async def consume(self) -> AsyncGenerator[OutcomeDelivery, None]:
            self.flow.binding()
            await asyncio.Event().wait()
            yield OutcomeDelivery("t", CandidateOutcome("succeeded"), self.probe)

    writer = OutcomeWriter(_Unbindable(), _NoRegistry())
    writer.alarm = WriterAlarm(writer.alarm.flow, tick_s=0.01, stall_s=0.05)
    task = asyncio.create_task(writer.run())
    try:
        async with asyncio.timeout(2):
            while not writer.alarm.stalled:
                await asyncio.sleep(0.01)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert "the writer cannot pull from the stream" in caplog.text


class _NoRegistry:
    async def settle(self, topic: str, outcome: CandidateOutcome) -> None:
        raise AssertionError("nothing was delivered")


@pytest.mark.asyncio
async def test_only_the_first_try_of_a_prepared_settlement_gets_the_long_limit() -> None:
    class _FailsThenHangs:
        tries = 0

        async def settle(self, topic: str, outcome: CandidateOutcome) -> bool:
            self.tries += 1
            if self.tries == 1:
                raise ConnectionError("the database is down")
            await asyncio.Event().wait()
            return True

    stream, prepared = InMemoryCandidateOutcomeStream(), _FailsThenHangs()
    writer = OutcomeWriter(stream, _NoRegistry(), retry_s=0.01, prepared=prepared)
    writer.alarm = WriterAlarm(stream.flow, probe=stream.probe, tick_s=0.01, stall_s=0.1)
    task = asyncio.create_task(writer.run())
    try:
        await stream.publish("t", CandidateOutcome("succeeded", admission_id=UUID(int=1)))
        async with asyncio.timeout(2):
            while not writer.alarm.stalled:
                await asyncio.sleep(0.01)
        assert prepared.tries == 2
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
