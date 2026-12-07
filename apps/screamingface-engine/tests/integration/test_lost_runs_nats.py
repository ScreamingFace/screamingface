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


# --- review fix (PR #2302): a frame this App cannot decode still stands -------------------------


@contextlib.asynccontextmanager
async def _stack_with_real_events() -> AsyncIterator[tuple[_Stack, Any]]:
    """`_stack`, with the REAL `JetStreamPublisher` over the shared events stream."""
    from screamingface_engine.adapters.jetstream import JetStreamPublisher

    name = f"it-lost-{uuid4().hex[:12]}"
    queue = RunQueue(NATS_URL, stream=name, subject_prefix=name, bucket_count=1, replicas=1)
    control = ControlClient(NATS_URL)
    events = JetStreamPublisher(NATS_URL)
    await events.declare_events_stream()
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
        stack = _Stack(
            runner, LostRunSweeper(runner, grace_s=GRACE), _Events(), js, f"{name}.00", now
        )
        yield stack, events
    finally:
        with contextlib.suppress(NotFoundError):
            await js.delete_stream(name)
        await nc.close()
        await control.close()
        await queue.close()
        await events.close()


async def _frames_on(js: JetStreamContext, topic: str) -> list[dict[str, Any]]:
    import json

    from screamingface_engine.subjects import subject_for

    frames: list[dict[str, Any]] = []
    seq = 1
    while True:
        try:
            msg = await js.get_msg("url4-events", seq=seq, subject=subject_for(topic), next=True)
        except NotFoundError:
            return frames
        frames.append(json.loads(msg.data or b"{}"))
        seq = (msg.seq or seq) + 1


def _undecodable_terminal(topic: str) -> bytes:
    """A terminal frame of a type this App's url4 does not know: a newer worker's frame."""
    import json

    from url4.streaming.codec import encode
    from url4.streaming.protocol import TerminatedData

    frame = json.loads(
        encode(
            TerminatedEvent(
                id="x", source="/t", subject=topic, time=T0, data=TerminatedData(status="succeeded")
            )
        )
    )
    frame["sequence"], frame["sequencetype"] = "1", "Integer"
    frame["type"] += ".v2"
    return json.dumps(frame).encode()


async def test_a_finished_run_whose_last_frame_the_app_cannot_decode_is_not_failed() -> None:
    from screamingface_engine.subjects import subject_for

    async with _stack_with_real_events() as (s, events):
        topic = await s.schedule()
        sub = await s.bind()
        (msg,) = await sub.fetch(1, timeout=5)
        await s.js.publish(subject_for(topic), _undecodable_terminal(topic))
        await msg.ack_sync()  # frames first, then the ack: the worker's order
        assert await events.last_frame(topic) is None  # the App cannot read it
        s.past_the_grace()

        await s.sweeper.sweep()

        assert s.sweeper.lost_total == {"message_gone": 0, "consumer_forgot": 0}
        assert len(await _frames_on(s.js, topic)) == 1


async def test_the_lost_run_failure_is_refused_when_a_frame_already_landed() -> None:
    """The write is conditional on an EMPTY subject (`Nats-Expected-Last-Subject-Sequence: 0`):
    a frame that lands between the re-read and the write makes the broker refuse it."""
    from screamingface_engine.subjects import subject_for
    from url4.streaming.protocol import ErrorInfo, TerminatedData

    async with _stack_with_real_events() as (s, events):
        topic = f"t-{uuid4().hex[:10]}"
        failure = TerminatedEvent(
            id="f",
            source="/t",
            subject=topic,
            time=T0,
            data=TerminatedData(status="failed", error=ErrorInfo(code="queue_lost", message="m")),
        )
        await s.js.publish(subject_for(topic), _undecodable_terminal(topic))

        assert await events.publish_first(topic, failure) is False
        assert len(await _frames_on(s.js, topic)) == 1

        empty = f"t-{uuid4().hex[:10]}"
        assert await events.publish_first(empty, failure.model_copy(update={"subject": empty}))
        assert len(await _frames_on(s.js, empty)) == 1
