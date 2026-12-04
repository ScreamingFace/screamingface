"""The max-deliveries advisory against a real broker (OME-2058, GitHub #2107).

FEATURE: a run the queue gave up on gets a named terminal failure.

The unit suite builds the advisory by hand, and for months it built one the broker never
sends (with the message embedded). This file takes the advisory from the broker itself:
exhaust a message's deliveries on the queue's own consumer config, capture what the broker
publishes on the advisor's own subject, and hand it to the handler. Skipped wherever no NATS
is reachable; the CI `conformance` job runs it against `nats:2.10` and fails on a skip.
"""

import asyncio
import json
import os
import socket
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import nats
import nats.errors
import pytest
from nats.js.api import RetentionPolicy, StorageType

from screamingface_engine.adapters.max_deliveries import (
    MAX_DELIVERIES,
    MaxDeliveriesAdvisor,
    advisory_subject_for,
)
from screamingface_engine.runner_queue import _work_queue_consumer_config, encode_message
from url4.streaming.protocol import TerminatedEvent

NATS_URL = os.environ.get("URL4_CLOUD_TEST_NATS_URL", "nats://localhost:4222")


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


class _Publisher:
    def __init__(self) -> None:
        self.published: list[Any] = []

    async def last_frame(self, topic: str) -> Any:
        return None

    async def ensure_stream(self, topic: str) -> None:
        pass

    async def publish(self, topic: str, event: Any) -> None:
        self.published.append(event)

    async def flush(self) -> None:
        pass


async def _exhaust_one_message(nc: Any, stream: str, topic: str) -> tuple[int, bytes]:
    """Publish one run, let both deliveries lapse, and return (its sequence, the advisory the
    broker published for it)."""
    js = nc.jetstream()
    advisories: asyncio.Queue[bytes] = asyncio.Queue()

    async def on_advisory(msg: Any) -> None:
        advisories.put_nowait(msg.data)

    await nc.subscribe(advisory_subject_for(stream), cb=on_advisory)
    sub = await js.pull_subscribe(
        f"{stream}.00",
        durable="url4-runners-00",
        stream=stream,
        config=_work_queue_consumer_config(ack_wait_s=0.5, max_deliver=2, max_ack_pending=4),
    )
    ack = await js.publish(f"{stream}.00", encode_message(topic, "'hi'", 60))
    # Two deliveries, never acked: the queue's whole `max_deliver` budget.
    for _ in range(2):
        (msg,) = await sub.fetch(1, timeout=3)
        assert msg.metadata.sequence.stream == ack.seq
        await asyncio.sleep(0.6)
    # The third attempt is what makes the broker publish the advisory.
    with pytest.raises(nats.errors.TimeoutError):
        await sub.fetch(1, timeout=1)
    return ack.seq, await asyncio.wait_for(advisories.get(), timeout=5)


async def test_a_real_advisory_fails_the_run_the_queue_gave_up_on() -> None:
    stream = f"it-maxdeliver-{uuid4().hex[:12]}"
    topic = f"t-{uuid4().hex[:8]}"
    nc = await nats.connect(NATS_URL)
    js = nc.jetstream()
    await js.add_stream(
        name=stream,
        subjects=[f"{stream}.*"],
        retention=RetentionPolicy.WORK_QUEUE,
        storage=StorageType.MEMORY,
    )
    try:
        seq, payload = await _exhaust_one_message(nc, stream, topic)

        # INVARIANT pinned: the broker's advisory names a sequence and embeds no message.
        advisory = json.loads(payload)
        assert advisory["stream_seq"] == seq
        assert "message" not in advisory

        advisor = MaxDeliveriesAdvisor(NATS_URL, run_queue_stream=stream)
        advisor._bind_reader(nc)
        publisher = _Publisher()
        await advisor._handle(publisher, payload)

        assert len(publisher.published) == 1
        frame = publisher.published[0]
        assert isinstance(frame, TerminatedEvent)
        assert frame.subject == topic
        assert frame.data.status == "failed"
        assert frame.data.error is not None and frame.data.error.code == MAX_DELIVERIES
    finally:
        await js.delete_stream(stream)
        await nc.close()
