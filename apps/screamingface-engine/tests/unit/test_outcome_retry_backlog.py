"""E5 P2 spec R6: many refused outcomes are retried a few at a time, none is dropped while the
worker lives, and an operator can see the backlog and what a drain gave up on.

FEATURE: a detached Run (OME-1837). STORY: as an operator whose broker was down, I see how many
outcomes wait, and the broker is not met by all of them at once when it is back.
"""

from __future__ import annotations

import asyncio
import logging
from decimal import Decimal
from typing import Any

import pytest

from screamingface_engine.candidate_outcomes import CandidateOutcome, OutcomeNotAccepted
from screamingface_engine.worker.metrics import (
    WorkerMetrics,
    build_worker_metrics,
    register_outcome_stream_metrics,
)
from screamingface_engine.worker.outcome_retry import OutcomeRetries

pytestmark = pytest.mark.asyncio

OUTCOME = CandidateOutcome("succeeded", None, Decimal("0.5"))
PENDING = "screamingface_engine_worker_outcome_retries_pending"
DROPPED = "screamingface_engine_worker_outcome_publish_dropped_total"
ACL = "screamingface_engine_worker_outcome_nats_acl_errors_total"


class _Broker:
    """Refuses every publish while ``down``, and records how many run at once."""

    def __init__(self) -> None:
        self.down = True
        self.landed: list[str] = []
        self.running = 0
        self.most_at_once = 0

    async def publish(self, topic: str, outcome: CandidateOutcome) -> None:
        self.running += 1
        self.most_at_once = max(self.most_at_once, self.running)
        try:
            await asyncio.sleep(0.001)
        finally:
            self.running -= 1
        if self.down:
            raise OutcomeNotAccepted("the broker is unreachable")
        self.landed.append(topic)


def _sample(metrics: WorkerMetrics, name: str) -> float | None:
    return metrics.registry.get_sample_value(name)


async def test_a_large_backlog_is_retried_a_few_at_a_time_and_none_is_dropped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    broker = _Broker()
    retries = OutcomeRetries(broker, first_delay_s=0.01, max_delay_s=0.05)
    topics = [f"t{index}" for index in range(300)]
    with caplog.at_level(logging.WARNING):
        for topic in topics:
            await retries.publish(topic, OUTCOME)
    assert retries.pending == 300
    broker.most_at_once = 0
    await asyncio.sleep(0.1)
    assert broker.most_at_once == 4

    broker.down = False
    await retries.drain(10)

    assert sorted(broker.landed) == sorted(topics)
    backlog = [record for record in caplog.records if "outcomes wait" in record.getMessage()]
    assert len(backlog) == 1


async def test_a_drain_tries_an_outcome_that_was_waiting_out_a_long_backoff() -> None:
    """WHY: with the backoff at 30 s and a drain floor of 10 s, a broker that came back would
    never be asked again, and the outcome would be lost with it reachable."""
    broker = _Broker()
    retries = OutcomeRetries(broker, first_delay_s=30, max_delay_s=30)
    await retries.publish("t", OUTCOME)
    broker.down = False

    await asyncio.wait_for(retries.drain(5), 2)

    assert broker.landed == ["t"]


async def test_an_outcome_the_drain_gives_up_on_is_counted_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    metrics = build_worker_metrics()
    retries = _metered(_Broker(), metrics)
    await retries.publish("t-lost", OUTCOME)
    assert _sample(metrics, PENDING) == 1

    await retries.drain(0.05)

    assert _sample(metrics, PENDING) == 0
    assert _sample(metrics, DROPPED) == 1
    assert "t-lost was not published before the worker stopped" in caplog.text


async def test_a_final_refusal_is_counted_once_and_not_retried() -> None:
    class _Refuses:
        attempts = 0

        async def publish(self, topic: str, outcome: CandidateOutcome) -> None:
            self.attempts += 1
            raise ValueError("an outcome the codec refuses")

    metrics, stream = build_worker_metrics(), _Refuses()
    retries = _metered(stream, metrics)

    await retries.publish("t", OUTCOME)
    await retries.drain(1)

    assert stream.attempts == 1
    assert _sample(metrics, DROPPED) == 1


async def test_the_worker_exposes_the_streams_permission_errors() -> None:
    class _Stream:
        acl_errors = 3

    metrics = build_worker_metrics()
    register_outcome_stream_metrics(metrics, _Stream())

    assert _sample(metrics, ACL) == 3


def _metered(stream: Any, metrics: WorkerMetrics) -> OutcomeRetries:
    return OutcomeRetries(stream, first_delay_s=0.01, max_delay_s=0.02, metrics=metrics)
