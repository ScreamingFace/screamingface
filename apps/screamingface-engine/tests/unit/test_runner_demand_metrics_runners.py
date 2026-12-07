"""The runner-demand gauges with the runners' slot reports (OME-2133 spec D4): four more series
when the table gives counts, absent otherwise, and the six existing series keep their values."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest

from screamingface_engine.metrics import Metrics, build_metrics, register_runner_demand_metrics
from screamingface_engine.runner_demand import RunnerDemandSampler
from screamingface_engine.runner_queue import BucketReading
from screamingface_engine.runner_slots import SlotCounts

T0 = datetime(2026, 11, 10, 12, 0, 0, tzinfo=UTC)
# The broker's running is 3 + 1 = 4. The claimable is min(2, 4 - 3) = 1.
READINGS = [BucketReading(3, 2, 4), BucketReading(1, 0, 4), None]
COUNTS = SlotCounts(live_busy=16, draining_busy=3, live_runners=4, draining_runners=1)
REPORTED_NAMES = [
    "screamingface_engine_runner_demand_running_broker",
    "screamingface_engine_runner_demand_running_reported",
    "screamingface_engine_runner_demand_running_draining",
    "screamingface_engine_runner_demand_reporting_runners",
]
EXISTING_NAMES = [
    "screamingface_engine_runner_demand",
    "screamingface_engine_runner_demand_running",
    "screamingface_engine_runner_demand_claimable",
    "screamingface_engine_runner_demand_queued",
    "screamingface_engine_runner_demand_unbound_buckets",
    "screamingface_engine_runner_demand_sample_age_s",
]


def _collector_values(metrics: Metrics, name: str) -> list[float]:
    return [
        sample.value
        for metric in metrics.registry.collect()
        for sample in metric.samples
        if sample.name == name
    ]


class _Source:
    async def bucket_readings(self) -> list[BucketReading | None]:
        return list(READINGS)


class _Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


@pytest.mark.asyncio
async def test_four_reported_gauges_follow_the_counts_after_a_sample() -> None:
    metrics = build_metrics()
    clock = _Clock()
    sampler = RunnerDemandSampler(_Source(), stale_s=30.0, clock=clock, slots=lambda: COUNTS)
    register_runner_demand_metrics(metrics, lambda: sampler)

    await sampler.sample()
    clock.now = T0 + timedelta(seconds=2)

    assert _collector_values(metrics, REPORTED_NAMES[0]) == [4.0]
    assert _collector_values(metrics, REPORTED_NAMES[1]) == [16.0]
    assert _collector_values(metrics, REPORTED_NAMES[2]) == [3.0]
    assert _collector_values(metrics, REPORTED_NAMES[3]) == [4.0]


@pytest.mark.asyncio
async def test_the_six_existing_gauges_keep_their_values_with_counts() -> None:
    metrics = build_metrics()
    clock = _Clock()
    sampler = RunnerDemandSampler(_Source(), stale_s=30.0, clock=clock, slots=lambda: COUNTS)
    register_runner_demand_metrics(metrics, lambda: sampler)

    await sampler.sample()
    clock.now = T0 + timedelta(seconds=2)

    assert _collector_values(metrics, EXISTING_NAMES[0]) == [17.0]
    assert _collector_values(metrics, EXISTING_NAMES[1]) == [16.0]
    assert _collector_values(metrics, EXISTING_NAMES[2]) == [1.0]
    assert _collector_values(metrics, EXISTING_NAMES[3]) == [2.0]
    assert _collector_values(metrics, EXISTING_NAMES[4]) == [1.0]
    assert _collector_values(metrics, EXISTING_NAMES[5]) == [2.0]


async def _sampled_without_counts(slots: Callable[[], SlotCounts | None] | None) -> Metrics:
    metrics = build_metrics()
    sampler = RunnerDemandSampler(_Source(), stale_s=30.0, clock=_Clock(), slots=slots)
    register_runner_demand_metrics(metrics, lambda: sampler)

    await sampler.sample()
    return metrics


@pytest.mark.asyncio
async def test_no_reported_gauges_when_there_is_no_slots_source() -> None:
    metrics = await _sampled_without_counts(None)

    for name in REPORTED_NAMES:
        assert _collector_values(metrics, name) == []
    assert _collector_values(metrics, EXISTING_NAMES[0]) == [5.0]


@pytest.mark.asyncio
async def test_no_reported_gauges_when_the_table_gives_no_counts() -> None:
    metrics = await _sampled_without_counts(lambda: None)

    for name in REPORTED_NAMES:
        assert _collector_values(metrics, name) == []
    assert _collector_values(metrics, EXISTING_NAMES[0]) == [5.0]
