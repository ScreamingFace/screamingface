"""Runner demand from the runners' slot reports (OME-2133, spec D3, D4)."""

import logging
from datetime import UTC, datetime, timedelta

import pytest

from screamingface_engine.runner_demand import RunnerDemand, RunnerDemandSampler, claimable_demand
from screamingface_engine.runner_queue import BucketReading
from screamingface_engine.runner_slots import SlotCounts

LOGGER = "screamingface_engine.runner_demand"
T0 = datetime(2026, 12, 7, 12, 0, 0, tzinfo=UTC)
# The broker runs 4 and queues 5 (4 + 1 claimable). One bucket is unbound.
READINGS = [
    BucketReading(running=4, queued=4, max_ack_pending=8),
    BucketReading(running=0, queued=1, max_ack_pending=4),
    None,
]
BROKER = RunnerDemand(demand=9, running=4, claimable=5, queued=5, unbound_buckets=1)
LIVE_16 = SlotCounts(live_busy=16, draining_busy=0, live_runners=4, draining_runners=0)
REPORTED = RunnerDemand(
    demand=21,
    running=16,
    claimable=5,
    queued=5,
    unbound_buckets=1,
    running_broker=4,
    reported=LIVE_16,
)


def test_reported_busy_slots_replace_the_broker_running() -> None:
    result = claimable_demand([BucketReading(running=4, queued=10, max_ack_pending=8)], LIVE_16)

    assert result == RunnerDemand(
        demand=16 + 4,
        running=16,
        claimable=4,
        queued=10,
        unbound_buckets=0,
        running_broker=4,
        reported=LIVE_16,
    )
    assert result.running_source == "runners"


def test_draining_busy_slots_are_not_running() -> None:
    counts = SlotCounts(live_busy=8, draining_busy=11, live_runners=2, draining_runners=7)

    result = claimable_demand([BucketReading(running=4, queued=0, max_ack_pending=8)], counts)

    assert result.running == 8
    assert result.running_broker == 4
    assert result.reported == counts
    assert result.demand == 8


def test_the_claimable_uses_the_broker_headroom_not_the_reported_count() -> None:
    # The reports show 1 busy run, but the broker bucket is at its cap of 4: nothing to hand out.
    one_busy = SlotCounts(live_busy=1, draining_busy=0, live_runners=1, draining_runners=0)
    at_cap = claimable_demand([BucketReading(running=4, queued=4, max_ack_pending=4)], one_busy)

    assert at_cap.claimable == 0
    assert at_cap.running == 4
    assert at_cap.demand == 4

    # The reports show 6 busy runs, but the broker runs 1 with a cap of 4: 3 more can be claimed.
    six_busy = SlotCounts(live_busy=6, draining_busy=0, live_runners=2, draining_runners=0)
    headroom = claimable_demand([BucketReading(running=1, queued=5, max_ack_pending=4)], six_busy)

    assert headroom.claimable == 3
    assert headroom.running == 6
    assert headroom.demand == 9


def test_no_live_runner_counts_the_broker_runs_that_no_draining_runner_reports() -> None:
    counts = SlotCounts(live_busy=0, draining_busy=5, live_runners=0, draining_runners=2)

    # The broker runs 8, and the draining runners report 5 of them: 3 are on no known runner.
    result = claimable_demand([BucketReading(running=8, queued=0, max_ack_pending=8)], counts)

    assert result == RunnerDemand(
        demand=3,
        running=3,
        claimable=0,
        queued=0,
        unbound_buckets=0,
        running_broker=8,
        reported=counts,
    )
    assert result.running_source == "broker"


def test_the_floor_is_never_negative() -> None:
    # The draining runners report more runs than the broker counts (the OME-2133 sighting).
    counts = SlotCounts(live_busy=0, draining_busy=5, live_runners=0, draining_runners=2)

    result = claimable_demand([BucketReading(running=3, queued=2, max_ack_pending=4)], counts)

    assert result.running == 0
    assert result.running_broker == 3
    assert result.demand == 1
    assert result.running_source == "broker"


def test_the_broker_count_is_the_floor_when_the_live_reports_read_lower() -> None:
    # INVARIANT (spec D3): a runner that died with no last report drops out of the reports, but
    # the broker still holds its runs and gives them out again. They stay in the demand.
    counts = SlotCounts(live_busy=12, draining_busy=0, live_runners=3, draining_runners=0)

    result = claimable_demand([BucketReading(running=16, queued=0, max_ack_pending=16)], counts)

    assert result.running == 16
    assert result.demand == 16
    assert result.running_broker == 16
    assert result.reported == counts
    assert result.running_source == "broker"


def test_the_floor_leaves_out_the_runs_that_draining_runners_report() -> None:
    counts = SlotCounts(live_busy=2, draining_busy=4, live_runners=1, draining_runners=1)

    result = claimable_demand([BucketReading(running=10, queued=0, max_ack_pending=16)], counts)

    # 10 at the broker less 4 on the draining runner = 6, which is more than the 2 reported live.
    assert result.running == 6
    assert result.running_source == "broker"


def test_the_issue_sighting_reads_the_live_runs() -> None:
    # OME-2133, 7 Dec 2026: 16 runs on live pods, 11 on Terminating pods, the broker read 14.
    counts = SlotCounts(live_busy=16, draining_busy=11, live_runners=4, draining_runners=7)

    result = claimable_demand([BucketReading(running=14, queued=0, max_ack_pending=16)], counts)

    assert result.running == 16
    assert result.demand == 16
    assert result.running_source == "runners"


def test_equal_counts_read_the_runners_source() -> None:
    counts = SlotCounts(live_busy=4, draining_busy=0, live_runners=1, draining_runners=0)

    result = claimable_demand([BucketReading(running=4, queued=0, max_ack_pending=4)], counts)

    assert result.running == 4
    assert result.running_source == "runners"


def test_live_runners_that_are_all_idle_keep_the_broker_count() -> None:
    counts = SlotCounts(live_busy=0, draining_busy=0, live_runners=3, draining_runners=0)

    result = claimable_demand([BucketReading(running=3, queued=2, max_ack_pending=4)], counts)

    assert result.running == 3
    assert result.running_broker == 3
    assert result.running_source == "broker"
    assert result.demand == 4


def test_live_runners_that_are_all_idle_read_zero_running_when_the_broker_agrees() -> None:
    counts = SlotCounts(live_busy=0, draining_busy=0, live_runners=3, draining_runners=0)

    result = claimable_demand([BucketReading(running=0, queued=2, max_ack_pending=4)], counts)

    assert result.running == 0
    assert result.running_source == "runners"
    assert result.demand == 2


def test_without_reports_the_result_is_todays_object() -> None:
    readings = [BucketReading(running=1, queued=1, max_ack_pending=4)]

    result = claimable_demand(readings, None)

    assert result == claimable_demand(readings)
    assert result == RunnerDemand(demand=2, running=1, claimable=1, queued=1, unbound_buckets=0)
    assert result.running_broker is None
    assert result.reported is None
    assert result.running_source == "broker"


class _Source:
    def __init__(self, readings: list[BucketReading | None]) -> None:
        self.readings = readings

    async def bucket_readings(self) -> list[BucketReading | None]:
        return list(self.readings)


class _Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


class _Slots:
    def __init__(self, counts: SlotCounts | None) -> None:
        self.counts = counts
        self.error: Exception | None = None
        self.calls = 0

    def __call__(self) -> SlotCounts | None:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.counts


def _differ_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == LOGGER]


@pytest.mark.asyncio
async def test_the_sampler_carries_the_reported_demand() -> None:
    clock = _Clock()
    s = RunnerDemandSampler(_Source(READINGS), stale_s=30.0, clock=clock, slots=_Slots(LIVE_16))

    await s.sample()

    assert s.fresh() == (REPORTED, T0, 0.0)
    assert s.snapshot() == (REPORTED, T0)


@pytest.mark.asyncio
async def test_slots_that_give_no_counts_keep_todays_sample() -> None:
    s = RunnerDemandSampler(_Source(READINGS), stale_s=30.0, clock=_Clock(), slots=_Slots(None))

    await s.sample()

    assert s.fresh() == (BROKER, T0, 0.0)


@pytest.mark.asyncio
async def test_slots_is_read_once_per_sample() -> None:
    slots = _Slots(LIVE_16)
    s = RunnerDemandSampler(_Source(READINGS), stale_s=30.0, clock=_Clock(), slots=slots)

    await s.sample()
    assert slots.calls == 1

    await s.sample()
    assert slots.calls == 2


@pytest.mark.asyncio
async def test_the_differ_line_is_logged_when_the_counts_differ(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    s = RunnerDemandSampler(_Source(READINGS), stale_s=30.0, clock=_Clock(), slots=_Slots(LIVE_16))

    await s.sample()

    assert [(r.levelno, r.getMessage()) for r in caplog.records if r.name == LOGGER] == [
        (logging.INFO, "runner demand counts differ reported=16 broker=4 draining=0")
    ]


@pytest.mark.asyncio
async def test_the_differ_line_is_logged_at_most_once_a_minute(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    clock = _Clock()
    s = RunnerDemandSampler(_Source(READINGS), stale_s=30.0, clock=clock, slots=_Slots(LIVE_16))

    await s.sample()
    await s.sample()
    clock.now = T0 + timedelta(seconds=59)
    await s.sample()
    assert len(_differ_lines(caplog)) == 1

    clock.now = T0 + timedelta(seconds=61)
    await s.sample()
    assert len(_differ_lines(caplog)) == 2


@pytest.mark.asyncio
async def test_no_differ_line_when_the_counts_agree(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    agree = SlotCounts(live_busy=4, draining_busy=0, live_runners=1, draining_runners=0)
    s = RunnerDemandSampler(_Source(READINGS), stale_s=30.0, clock=_Clock(), slots=_Slots(agree))

    await s.sample()

    assert _differ_lines(caplog) == []


@pytest.mark.asyncio
async def test_no_differ_line_when_the_source_is_the_broker(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    no_live = SlotCounts(live_busy=0, draining_busy=5, live_runners=0, draining_runners=2)
    s = RunnerDemandSampler(_Source(READINGS), stale_s=30.0, clock=_Clock(), slots=_Slots(no_live))

    await s.sample()

    assert _differ_lines(caplog) == []


@pytest.mark.asyncio
async def test_a_failing_slots_read_fails_the_sample_and_keeps_the_last_one() -> None:
    clock = _Clock()
    slots = _Slots(LIVE_16)
    s = RunnerDemandSampler(_Source(READINGS), stale_s=30.0, clock=clock, slots=slots)
    await s.sample()

    slots.error = RuntimeError("table bug")
    clock.now = T0 + timedelta(seconds=10)
    with pytest.raises(RuntimeError):
        await s.sample()

    assert s.snapshot() == (REPORTED, T0)


def test_the_broker_count_reads_the_same_under_both_sources() -> None:
    readings = [BucketReading(running=4, queued=0, max_ack_pending=4)]

    from_runners = claimable_demand(readings, SlotCounts(16, 0, 4, 0))
    from_broker = claimable_demand(readings, SlotCounts(0, 5, 0, 2))

    assert (from_runners.running, from_runners.broker_count) == (16, 4)
    assert (from_broker.running, from_broker.broker_count) == (0, 4)


@pytest.mark.asyncio
async def test_the_differ_line_carries_the_live_reported_count_when_the_floor_gives_running(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)
    # The broker runs 4; one live runner reports 1. `running` is the floor (4), the line says 1.
    low = SlotCounts(live_busy=1, draining_busy=0, live_runners=1, draining_runners=0)
    s = RunnerDemandSampler(_Source(READINGS), stale_s=30.0, clock=_Clock(), slots=_Slots(low))

    await s.sample()

    fresh = s.fresh()
    assert fresh is not None
    assert fresh[0].running == 4
    assert _differ_lines(caplog) == ["runner demand counts differ reported=1 broker=4 draining=0"]
