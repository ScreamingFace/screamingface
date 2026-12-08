"""`GET /runner-demand` with the runners' slot reports (OME-2133 spec D4, acceptance section 7).

WHY the `runners` object is optional: with no reports the endpoint answers today's body, so the
KEDA trigger reads the same keys it always did.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient

from screamingface_engine.app import create_app
from screamingface_engine.config import Settings
from screamingface_engine.runner_demand import RunnerDemandSampler
from screamingface_engine.runner_queue import BucketReading
from screamingface_engine.runner_slots import SlotCounts
from screamingface_engine.testing import InMemoryEventStream

SECRET = "runner-demand-route-runners-secret-0123456789abcdef"
T0 = datetime(2026, 11, 10, 12, 0, 0, tzinfo=UTC)
# The broker's running is 3 + 1 = 4. The claimable is min(2, 4 - 3) + min(0, 4 - 1) = 1.
READINGS = [BucketReading(3, 2, 4), BucketReading(1, 0, 4), None]
ACCEPTANCE = SlotCounts(live_busy=16, draining_busy=0, live_runners=4, draining_runners=0)
TODAY_KEYS = {"demand", "running", "claimable", "queued", "unbound_buckets", "sampled_at", "age_s"}


class _Source:
    async def bucket_readings(self) -> list[BucketReading | None]:
        return list(READINGS)


class _Clock:
    def __call__(self) -> datetime:
        return T0


def _sampled(slots: Callable[[], SlotCounts | None] | None = None) -> RunnerDemandSampler:
    sampler = RunnerDemandSampler(_Source(), stale_s=30.0, clock=_Clock(), slots=slots)
    asyncio.run(sampler.sample())
    return sampler


def _get(sampler: RunnerDemandSampler) -> Any:
    app = create_app(Settings(jwt_secret=SECRET), stream=InMemoryEventStream(), job_runner=None)
    app.state.runner_demand = sampler
    response = TestClient(app).get("/runner-demand")
    assert response.status_code == 200
    return response.json()


def test_the_runners_object_carries_both_counts_and_demand_is_running_plus_claimable() -> None:
    body = _get(_sampled(lambda: ACCEPTANCE))

    assert body["running"] == 16
    assert body["demand"] == 17
    assert body["demand"] == 16 + body["claimable"]
    assert body["runners"] == {
        "source": "runners",
        "running_broker": 4,
        "running_reported": 16,
        "running_draining": 0,
        "reporting": 4,
        "draining": 0,
    }


def test_draining_slots_show_in_their_own_key_and_not_in_running() -> None:
    counts = SlotCounts(live_busy=5, draining_busy=3, live_runners=2, draining_runners=1)

    body = _get(_sampled(lambda: counts))

    assert body["running"] == 5
    assert body["runners"]["running_draining"] == 3
    assert body["runners"]["reporting"] == 2
    assert body["runners"]["draining"] == 1


def test_with_no_live_runner_running_is_the_broker_count_less_the_draining_runs() -> None:
    counts = SlotCounts(live_busy=0, draining_busy=2, live_runners=0, draining_runners=1)

    body = _get(_sampled(lambda: counts))

    assert body["running"] == 2
    assert body["runners"]["source"] == "broker"
    assert body["runners"]["running_broker"] == 4
    assert body["runners"]["running_draining"] == 2


def test_a_live_count_below_the_broker_count_answers_the_broker_count() -> None:
    # Spec D3 floor: one live runner reports 1 run, the broker still holds 4.
    counts = SlotCounts(live_busy=1, draining_busy=0, live_runners=1, draining_runners=0)

    body = _get(_sampled(lambda: counts))

    assert body["running"] == 4
    assert body["demand"] == 4 + body["claimable"]
    assert body["runners"] == {
        "source": "broker",
        "running_broker": 4,
        "running_reported": 1,
        "running_draining": 0,
        "reporting": 1,
        "draining": 0,
    }


def test_no_counts_answers_today_s_body_without_a_runners_key() -> None:
    body = _get(_sampled(lambda: None))

    assert set(body) == TODAY_KEYS
    assert body["running"] == 4


def test_no_slots_source_answers_today_s_body_without_a_runners_key() -> None:
    body = _get(_sampled())

    assert set(body) == TODAY_KEYS
