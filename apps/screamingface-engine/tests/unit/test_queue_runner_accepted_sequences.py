"""`QueueJobRunner` keeps each accepted run's queue sequence (OME-2058, spec D1).

FEATURE: lost-run check (OME-2058).
INVARIANT: the sequence lives and dies with the accept-time record (`_scheduled_at`); a run
whose publish outcome was unknown has none.
"""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import nats.errors
import pytest

from screamingface_engine.adapters.queue_runner import QueueJobRunner
from screamingface_engine.runner_queue import PublishOutcomeUnknown, RunQueueUnavailable

pytestmark = pytest.mark.asyncio

T0 = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
CALLER: Mapping[str, str] = {"X-User-Email": "a@example.com"}
LEASE_S = 3600.0


class _Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


class _Queue:
    """Acknowledges each publish with the next sequence, unless told to time out."""

    def __init__(self) -> None:
        self.seq = 100
        self.timeout_next = False

    async def publish(
        self, message: bytes, *, identity: Mapping[str, str] | None = None, enqueued_at: Any = None
    ) -> int:
        if self.timeout_next:
            self.timeout_next = False
            raise PublishOutcomeUnknown from nats.errors.TimeoutError()
        self.seq += 1
        return self.seq

    async def depth(self) -> int:
        return 0

    async def oldest_age(self) -> float | None:
        return None


class _Publisher:
    async def last_frame(self, topic: str) -> Any:
        return None

    async def ensure_stream(self, topic: str) -> None:
        pass

    async def publish(self, topic: str, event: Any, **_: Any) -> None:
        pass

    async def flush(self) -> None:
        pass


class _Control:
    async def request(self, subject: str, payload: bytes, *, timeout: float) -> Any:
        raise TimeoutError


def _runner(queue: _Queue, clock: _Clock) -> QueueJobRunner:
    return QueueJobRunner(
        queue=queue,
        publisher=_Publisher(),
        control=_Control(),
        clock=clock,
        capability_lifetime_s=LEASE_S,
        caller_inflight_cap=5,
        state_cache_ttl_s=0.0,
    )


async def test_an_accepted_run_keeps_its_queue_sequence() -> None:
    runner = _runner(_Queue(), _Clock())
    await runner.schedule("run-a", "'hi'", 60, identity=CALLER)
    await runner.schedule("run-b", "'hi'", 60, identity=CALLER)
    assert runner.accepted_sequences() == {"run-a": 101, "run-b": 102}


async def test_the_sequence_sits_beside_the_accept_time() -> None:
    runner = _runner(_Queue(), _Clock())
    await runner.schedule("run-a", "'hi'", 60, identity=CALLER)
    record = runner._scheduled_at["run-a"]  # noqa: SLF001
    assert record.queue_seq == 101
    assert record.accepted_at == T0


async def test_the_mapping_is_a_copy() -> None:
    runner = _runner(_Queue(), _Clock())
    await runner.schedule("run-a", "'hi'", 60, identity=CALLER)
    runner.accepted_sequences().clear()
    assert runner.accepted_sequences() == {"run-a": 101}


async def test_a_pruned_record_takes_its_sequence_with_it() -> None:
    clock = _Clock()
    runner = _runner(_Queue(), clock)
    await runner.schedule("run-a", "'hi'", 60, identity=CALLER)
    clock.now = T0 + timedelta(seconds=LEASE_S + 1)
    runner._prune()  # noqa: SLF001
    assert "run-a" not in runner._scheduled_at  # noqa: SLF001
    assert runner.accepted_sequences() == {}


async def test_a_run_with_no_known_sequence_is_absent_from_the_mapping() -> None:
    runner = _runner(_Queue(), _Clock())
    await runner.schedule("run-a", "'hi'", 60, identity=CALLER)
    # A record with no sequence (e.g. kept without one): present for ages, absent here.
    record = runner._scheduled_at["run-b"] = runner._scheduled_at["run-a"]._replace(  # noqa: SLF001
        queue_seq=None
    )
    assert record.queue_seq is None
    assert runner.accepted_sequences() == {"run-a": 101}
    assert set(runner.accepted_ages()) == {"run-a", "run-b"}


async def test_an_unknown_publish_outcome_leaves_no_sequence() -> None:
    queue = _Queue()
    runner = _runner(queue, _Clock())
    queue.timeout_next = True
    with pytest.raises(RunQueueUnavailable):
        await runner.schedule("run-a", "'hi'", 60, identity=CALLER)
    assert runner.accepted_sequences() == {}
