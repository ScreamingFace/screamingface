"""The lost-run sweep against a real broker (OME-2058 spec D2, section 6; GitHub #2107).

FEATURE: find and fail a run the queue will never start.

The verdict rests on broker behaviour the unit suite can only assume: what `get_msg` answers
for an acked message, what a consumer reads after `max_deliver`, and that a NAK'd message stays
ack-pending. This file runs the real `RunQueue`, the real `QueueJobRunner` and the real ownership
probe against the broker, with the test playing the worker. The event stream is an in-memory
fake, so "the run reads failed" is `QueueJobRunner.status()` over the frame the sweep wrote.
Skipped wherever no NATS is reachable; the CI `conformance` job runs it against `nats:2.10` and
fails on a skip.
"""

import asyncio
import contextlib
import os
import socket
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import nats
import nats.errors
import pytest
from nats.js import JetStreamContext
from nats.js.errors import NotFoundError

from screamingface_engine.adapters.queue_runner import QUEUE_LOST, ControlClient, QueueJobRunner
from screamingface_engine.lost_runs import LostRunSweeper
from screamingface_engine.runner_queue import RunQueue, _consumer_for, _work_queue_consumer_config
from url4.streaming.protocol import OutboundFrame, TerminatedEvent

NATS_URL = os.environ.get("URL4_CLOUD_TEST_NATS_URL", "nats://localhost:4222")
GRACE = 300.0
T0 = datetime(2026, 12, 7, 9, 0, 0, tzinfo=UTC)


def _nats_reachable(url: str = NATS_URL) -> bool:
    parsed = urlsplit(url)
    try:
        with socket.create_connection((parsed.hostname or "localhost", parsed.port or 4222), 0.5):
            return True
    except OSError:
        return False


pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not _nats_reachable(),
        reason=f"needs a reachable NATS at {NATS_URL} (set URL4_CLOUD_TEST_NATS_URL)",
    ),
]


class _Events:
    """The run's event stream, in memory: the last frame per topic."""

    def __init__(self) -> None:
        self.frames: dict[str, list[OutboundFrame]] = {}

    async def last_frame(self, topic: str) -> OutboundFrame | None:
        frames = self.frames.get(topic)
        return frames[-1] if frames else None

    async def ensure_stream(self, topic: str) -> None:
        pass

    async def publish(self, topic: str, event: OutboundFrame) -> None:
        self.frames.setdefault(topic, []).append(event)

    async def flush(self) -> None:
        pass


@dataclass
class _Stack:
    runner: QueueJobRunner
    sweeper: LostRunSweeper
    events: _Events
    js: JetStreamContext
    subject: str
    now: list[datetime]

    async def schedule(self) -> str:
        topic = f"t-{uuid4().hex[:10]}"
        await self.runner.schedule(topic, "'hi'", 60)
        return topic

    def past_the_grace(self) -> None:
        self.now[0] = T0 + timedelta(seconds=GRACE + 1)

    async def bind(self, *, ack_wait_s: float = 60.0, max_ack_pending: int = 4) -> Any:
        """Bind the bucket consumer exactly as a worker does (`_bound_subscription`)."""
        return await self.js.pull_subscribe(
            self.subject,
            durable=_consumer_for(self.subject),
            stream=self.subject.rsplit(".", 1)[0],
            config=_work_queue_consumer_config(
                ack_wait_s=ack_wait_s, max_deliver=2, max_ack_pending=max_ack_pending
            ),
        )


@contextlib.asynccontextmanager
async def _stack() -> AsyncIterator[_Stack]:
    name = f"it-lost-{uuid4().hex[:12]}"
    # One bucket, so every run of this test lands on `<name>.00` and its one consumer.
    queue = RunQueue(NATS_URL, stream=name, subject_prefix=name, bucket_count=1, replicas=1)
    control = ControlClient(NATS_URL)
    events = _Events()
    now = [T0]
    runner = QueueJobRunner(
        queue=queue,
        publisher=events,
        control=control,
        clock=lambda: now[0],
        capability_lifetime_s=58_800,
    )
    nc = await nats.connect(NATS_URL)
    js = nc.jetstream()
    try:
        await queue.ensure_stream()
        yield _Stack(runner, LostRunSweeper(runner, grace_s=GRACE), events, js, f"{name}.00", now)
    finally:
        with contextlib.suppress(NotFoundError):
            await js.delete_stream(name)
        await nc.close()
        await control.close()
        await queue.close()


async def test_a_run_acked_without_running_is_failed_as_message_gone() -> None:
    async with _stack() as s:
        topic = await s.schedule()
        sub = await s.bind()
        (msg,) = await sub.fetch(1, timeout=5)
        await msg.ack_sync()  # a worker acked it and never ran it: no frame anywhere
        s.past_the_grace()

        await s.sweeper.sweep()

        assert s.sweeper.lost_total == {"message_gone": 1, "consumer_forgot": 0}
        assert await s.runner.status(topic) == "failed"
        frame = await s.events.last_frame(topic)
        assert isinstance(frame, TerminatedEvent)
        assert frame.data.error is not None and frame.data.error.code == QUEUE_LOST


async def test_a_run_whose_deliveries_ran_out_is_failed_as_consumer_forgot() -> None:
    async with _stack() as s:
        topic = await s.schedule()
        sub = await s.bind(ack_wait_s=0.5)
        # Two deliveries, never acked: the queue's whole `max_deliver` budget.
        deliveries = []
        for _ in range(2):
            deliveries += await sub.fetch(1, timeout=3)
            await asyncio.sleep(0.6)
        with pytest.raises(nats.errors.TimeoutError):
            await sub.fetch(1, timeout=1)
        s.past_the_grace()

        await s.sweeper.sweep()

        assert s.sweeper.lost_total == {"message_gone": 0, "consumer_forgot": 1}
        assert await s.runner.status(topic) == "failed"
        assert [m.metadata.num_delivered for m in deliveries] == [1, 2]


async def test_a_nakd_run_waiting_for_redelivery_is_waiting() -> None:
    async with _stack() as s:
        topic = await s.schedule()
        sub = await s.bind()
        (msg,) = await sub.fetch(1, timeout=5)
        await msg.nak(delay=30)  # given back, redelivered in 30 s: delivered, still pending
        await asyncio.sleep(0.2)
        s.past_the_grace()

        await s.sweeper.sweep()

        assert s.sweeper.lost_total == {"message_gone": 0, "consumer_forgot": 0}
        assert await s.runner.status(topic) == "scheduled"


async def test_a_saturated_bucket_with_a_healthy_queue_has_no_lost_run() -> None:
    """The 2026-09-28 owner decision: every slot busy, runs waiting behind them. The held runs
    have no frame yet and are pending; the rest are not delivered. None is lost."""
    async with _stack() as s:
        topics = [await s.schedule() for _ in range(5)]
        sub = await s.bind(max_ack_pending=2)
        held = await sub.fetch(2, timeout=5)
        assert len(held) == 2
        s.past_the_grace()

        for _ in range(3):
            await s.sweeper.sweep()

        assert s.sweeper.lost_total == {"message_gone": 0, "consumer_forgot": 0}
        assert [await s.runner.status(topic) for topic in topics] == ["scheduled"] * 5


async def test_a_run_a_worker_still_holds_is_not_failed_though_its_message_is_gone() -> None:
    """The race the ownership probe closes: a worker starting the run (no frame yet) while its
    copy was acked away as a duplicate. A worker answering on `url4.runown.<topic>` holds it."""
    async with _stack() as s:
        topic = await s.schedule()
        sub = await s.bind()
        (msg,) = await sub.fetch(1, timeout=5)
        await msg.ack_sync()
        worker = await nats.connect(NATS_URL)

        async def _answer(probe: Any) -> None:
            await probe.respond(b"worker-1")

        await worker.subscribe(f"url4.runown.{topic}", cb=_answer)
        await worker.flush()
        s.past_the_grace()
        try:
            await s.sweeper.sweep()
            assert s.sweeper.lost_total == {"message_gone": 0, "consumer_forgot": 0}
            assert await s.runner.status(topic) == "scheduled"
        finally:
            await worker.close()

        # Once no worker holds it, the run is lost.
        await s.sweeper.sweep()
        assert s.sweeper.lost_total == {"message_gone": 1, "consumer_forgot": 0}
