"""Claimable runner demand: the signal the runner pool autoscales on (runner-pool autoscaling,
spec D1-D3).

The App reads every bucket's durable consumer on its own cadence (`RunnerDemandSampler`), turns
the readings into one number (`claimable_demand`), and serves it on `GET /runner-demand` for a
KEDA `metrics-api` trigger. The chart's ScaledObject keeps `replicas = ceil(demand / workerSlots)`.

`running` comes from the runners' slot reports when they are available (OME-2133): the busy
slots of the live runners, from `runner_slots`, and never less than the broker's count less the
runs that draining runners report. Without reports it is the broker's count, as before.

LAYERING: CONTROL PLANE (`check_layering.py` lists it). It imports the shared leaves `runner_queue`
for `BucketReading` and `runner_slots` for `SlotCounts`. Neither may import this module. It imports
nothing from `adapters` or `app`: the queue runner reaches it only through the `DemandSource`
protocol.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

from screamingface_engine.runner_queue import BucketReading
from screamingface_engine.runner_slots import SlotCounts

logger = logging.getLogger(__name__)
# At most one "counts differ" log line this often.
DIFFER_LOG_INTERVAL_S = 60.0


@dataclass(frozen=True, slots=True)
class RunnerDemand:
    """One demand reading across all buckets.

    demand = running + claimable: the scale signal.
    running = runs executing now. Without reports: the sum of num_ack_pending over the buckets
        (the broker's count). With reports: the busy slots of the live runners, or the floor when
        that is higher. floor = max(0, broker's count - busy slots of the draining runners).
    claimable = queued runs a new pod could claim now: per bucket, min(queued, headroom), where
        headroom = max(0, max_ack_pending - running). A bucket with no cap has headroom = queued.
    queued = sum of num_pending over the bound buckets, held-back runs included (operators only).
    unbound_buckets = consumers that no worker has bound yet (they add 0).
    running_broker = the broker's count; set whenever the table gave counts.
    reported = the report table's counts, whenever the table gave some.
    """

    demand: int
    running: int
    claimable: int
    queued: int
    unbound_buckets: int
    running_broker: int | None = None
    reported: SlotCounts | None = None

    @property
    def running_source(self) -> Literal["runners", "broker"]:
        """Which count gave `running`: `runners` when a live runner reports and the live reports
        are not below the floor, else `broker`."""
        reported = self.reported
        if reported is None or reported.live_runners == 0:
            return "broker"
        return "runners" if self.running == reported.live_busy else "broker"

    @property
    def broker_count(self) -> int:
        """The broker's count of running runs, whichever source `running` used."""
        return self.running if self.running_broker is None else self.running_broker


def claimable_demand(
    readings: Sequence[BucketReading | None], reported: SlotCounts | None = None
) -> RunnerDemand:
    """Turn per-bucket readings into one `RunnerDemand` (spec D1).

    WHY not the stream message count: runs that a bucket's `max_ack_pending` holds back cannot be
    claimed by ANY pod, so counting them adds pods that stay idle. Spec scenario: A and B are at
    their cap of 4 with 4 runs queued each, and C has n runs queued. The stream count is 16 + n
    (5 pods), but only one new pod can do work. Here demand = 8 + min(n, 4), so 3 pods.

    OME-2133: with reports, `running` is the busy slots of the live runners. The broker's count
    leaves out runs that still execute. A draining runner's runs are not counted, because their
    slots take no new work. `claimable` still uses the broker's running.

    INVARIANT (spec D3): with reports, `running` is never below the floor: the broker's count less
    the busy slots that draining runners report. WHY: a runner that died with no last report drops
    out of the reports, but the broker still holds its runs and gives them out again. A runner on
    an image from before the reports is in the broker's count only.
    """
    running = 0
    queued = 0
    claimable = 0
    unbound = 0
    for r in readings:
        if r is None:
            unbound += 1
            continue
        # WHY the broker's running here, not the reported one: the broker's own count decides if
        # it hands out one more message of that bucket.
        # A running count above a lowered cap gives 0 headroom, never a negative one.
        headroom = r.queued if r.max_ack_pending <= 0 else max(0, r.max_ack_pending - r.running)
        running += r.running
        queued += r.queued
        claimable += min(r.queued, headroom)
    if reported is None:
        return RunnerDemand(
            demand=running + claimable,
            running=running,
            claimable=claimable,
            queued=queued,
            unbound_buckets=unbound,
        )
    floor = max(0, running - reported.draining_busy)
    counted = max(reported.live_busy, floor)
    return RunnerDemand(
        demand=counted + claimable,
        running=counted,
        claimable=claimable,
        queued=queued,
        unbound_buckets=unbound,
        running_broker=running,
        reported=reported,
    )


@runtime_checkable
class DemandSource(Protocol):
    """Anything that reads every bucket's consumer. `QueueJobRunner` satisfies it structurally,
    even over a queue that cannot read buckets, so the composition root also checks the runner's
    `reads_buckets` before it installs the sampler. The in-process runner does not satisfy it (it
    has no queue)."""

    async def bucket_readings(self) -> list[BucketReading | None]: ...


class RunnerDemandSampler:
    """One per App process. It keeps the LAST GOOD sample with its time.

    A failed `sample()` raises and leaves the old sample in place, which ages out to stale.
    INVARIANT: `fresh()` never returns a reading older than `stale_s`, so `/runner-demand` never
    answers a 0 it did not read. An all-unbound sample also reads no demand, so `bound()` tells
    the route to answer 503 instead of that 0. `stale_s` > 0 is enforced by `Settings`.
    """

    def __init__(
        self,
        source: DemandSource,
        *,
        stale_s: float,
        clock: Callable[[], datetime],
        slots: Callable[[], SlotCounts | None] | None = None,
    ) -> None:
        self._source = source
        self.stale_s = stale_s
        self._clock = clock
        self._slots = slots
        # (demand, sampled_at, bound): one tuple, so `bound()` always describes the sample that
        # `fresh()` returns.
        self._last: tuple[RunnerDemand, datetime, bool] | None = None
        # When the last "counts differ" line was logged; None before the first one.
        self._differ_logged_at: datetime | None = None

    async def sample(self) -> None:
        readings = await self._source.bucket_readings()
        reported = None if self._slots is None else self._slots()
        bound = any(r is not None for r in readings)
        demand = claimable_demand(readings, reported)
        self._last = (demand, self._clock(), bound)
        self._log_difference(demand)

    def _log_difference(self, demand: RunnerDemand) -> None:
        reported = demand.reported
        if demand.running_broker is None or reported is None or reported.live_runners == 0:
            return
        if demand.running_broker == reported.live_busy:
            return
        now = self._clock()
        last = self._differ_logged_at
        if last is not None and (now - last).total_seconds() < DIFFER_LOG_INTERVAL_S:
            return
        self._differ_logged_at = now
        logger.info(
            "runner demand counts differ reported=%d broker=%d draining=%d",
            reported.live_busy,
            demand.running_broker,
            reported.draining_busy,
        )

    def bound(self) -> bool:
        """True when the last sample read at least one bound bucket consumer. False before any
        sample and when every bucket was unbound (or there were no buckets): then the sample read
        no demand at all, and the route must not answer it as a 0."""
        return self._last is not None and self._last[2]

    def snapshot(self) -> tuple[RunnerDemand, datetime] | None:
        return None if self._last is None else self._last[:2]

    def age_s(self) -> float | None:
        return None if self._last is None else self._age(self._last[1])

    def fresh(self) -> tuple[RunnerDemand, datetime, float] | None:
        """(demand, sampled_at, age_s) of the last good sample, from ONE read; None when there is
        no sample or it is older than `stale_s`."""
        if self._last is None:
            return None
        demand, sampled_at, _ = self._last
        age = self._age(sampled_at)
        return None if age > self.stale_s else (demand, sampled_at, age)

    def _age(self, sampled_at: datetime) -> float:
        # A clock that stepped back reads as age 0, never a negative age.
        return max(0.0, (self._clock() - sampled_at).total_seconds())


__all__ = [
    "DIFFER_LOG_INTERVAL_S",
    "DemandSource",
    "RunnerDemand",
    "RunnerDemandSampler",
    "claimable_demand",
]
