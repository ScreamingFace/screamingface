"""A run queue message that a worker HOLDS, at the stream's `max_age`, against a real broker
(docs/spec/2026-11-30-detached-candidate-deadline.md §2 A2, C7).

FEATURE: a detached Run's Candidate runs until the Run's deadline (up to 7 days).

WHY a real broker: the whole fact is broker behavior. The Engine learns that a worker died from
the broker's second delivery of the worker's unacked message. The spec says the broker deletes a
message at the stream's `max_age` even while a consumer holds it, so a run that outlives the
queue's retention is never delivered again and nothing reports its end. The queue's retention
must therefore outlast the longest run (C7). A fake cannot pin this. Skipped wherever no NATS is
reachable; the CI `conformance` job runs it against `nats:2.10` and fails on a skip.
"""

import asyncio
import contextlib
import os
import socket
from collections.abc import AsyncIterator
from urllib.parse import urlsplit
from uuid import uuid4

import nats
import pytest
from nats.aio.msg import Msg
from nats.errors import TimeoutError as NatsTimeoutError
from nats.js import JetStreamContext
from nats.js.api import RetentionPolicy, StorageType
from nats.js.errors import NotFoundError

from screamingface_engine.runner_queue import _consumer_for, _work_queue_consumer_config

NATS_URL = os.environ.get("URL4_CLOUD_TEST_NATS_URL", "nats://localhost:4222")

# The worker's `ack_wait`, made short: the broker sends an unacked message again after it.
ACK_WAIT_S = 1.0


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


@contextlib.asynccontextmanager
async def _queue(max_age_s: float) -> AsyncIterator[tuple[JetStreamContext, str]]:
    """A stream of this test's own, declared as `RunQueue.ensure_stream` declares the run queue."""
    name = f"it-held-{uuid4().hex[:12]}"
    nc = await nats.connect(NATS_URL)
    js = nc.jetstream()
    try:
        await js.add_stream(
            name=name,
            subjects=[f"{name}.>"],
            retention=RetentionPolicy.WORK_QUEUE,
            storage=StorageType.FILE,
            num_replicas=1,
            max_age=max_age_s,
            duplicate_window=min(max_age_s, 1.0),
        )
        yield js, name
    finally:
        try:
            await js.delete_stream(name)
        except NotFoundError:
            pass
        await nc.close()


async def _bind(js: JetStreamContext, subject: str) -> JetStreamContext.PullSubscription:
    """Bind a bucket consumer exactly as a worker does (`RunQueue._bound_subscription`)."""
    return await js.pull_subscribe(
        subject,
        durable=_consumer_for(subject),
        stream=subject.rsplit(".", 1)[0],
        config=_work_queue_consumer_config(ack_wait_s=ACK_WAIT_S, max_deliver=2, max_ack_pending=4),
    )


async def _stream_messages(js: JetStreamContext, name: str) -> int:
    return (await js.stream_info(name)).state.messages


async def _held_until_the_stream_is_empty(
    js: JetStreamContext, name: str, held: Msg, *, limit_s: float
) -> bool:
    """Heartbeat `held` as a live worker does; True once the stream holds no message."""
    loop = asyncio.get_running_loop()
    end = loop.time() + limit_s
    while loop.time() < end:
        await held.in_progress()
        if await _stream_messages(js, name) == 0:
            return True
        await asyncio.sleep(0.25)
    return False


async def test_the_broker_deletes_a_message_a_live_worker_holds_at_max_age() -> None:
    """INVARIANT (C7): the queue's `max_age` bounds a HELD message too, so it must exceed the
    longest run. Here the worker is alive and heartbeats; the message still goes at 2 s."""
    async with _queue(max_age_s=2.0) as (js, name):
        subject = f"{name}.00"
        sub = await _bind(js, subject)
        await js.publish(subject, b"run")
        (held,) = await sub.fetch(1, timeout=2.0)
        assert await _stream_messages(js, name) == 1

        assert await _held_until_the_stream_is_empty(js, name, held, limit_s=10.0)


async def test_a_message_past_max_age_is_never_delivered_again() -> None:
    """STORY: a worker dies with a run that is older than the queue's retention. The broker has
    deleted the message, so no second delivery comes and nothing reports the run's end (A2)."""
    async with _queue(max_age_s=2.0) as (js, name):
        subject = f"{name}.00"
        sub = await _bind(js, subject)
        await js.publish(subject, b"run")
        (held,) = await sub.fetch(1, timeout=2.0)
        assert await _held_until_the_stream_is_empty(js, name, held, limit_s=10.0)

        # The worker "dies" here: no ack and no more heartbeats. Wait well past `ack_wait`.
        with pytest.raises(NatsTimeoutError):
            await sub.fetch(1, timeout=ACK_WAIT_S * 4)


async def test_a_message_inside_max_age_is_delivered_again_when_its_worker_dies() -> None:
    """The control case: with retention longer than the run, the same death IS reported — the
    broker sends the message a second time. This is what C7's longer retention keeps true."""
    async with _queue(max_age_s=120.0) as (js, name):
        subject = f"{name}.00"
        sub = await _bind(js, subject)
        await js.publish(subject, b"run")
        (first,) = await sub.fetch(1, timeout=2.0)
        assert first.metadata.num_delivered == 1

        # No ack and no heartbeat: the worker is gone.
        (second,) = await sub.fetch(1, timeout=ACK_WAIT_S * 6)
        assert second.metadata.num_delivered == 2
        await second.ack()
