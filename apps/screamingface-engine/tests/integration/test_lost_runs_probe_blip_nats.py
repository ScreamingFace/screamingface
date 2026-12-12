"""The ownership probe across an App-side reconnect, against a real broker (OME-2058, PR #2302
review 2, case 2).

FEATURE: find and fail a run the queue will never start (GitHub #2107).

RULE: never fail a run that can still start. A probe whose control connection dropped while
the worker's reply was in flight is unknown, even when the connection is back by the time the
timeout is handled. Skipped wherever no NATS is reachable, like `test_lost_runs_nats.py`.
"""

import contextlib
import os
import socket
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import nats
import pytest
from nats.js.errors import NotFoundError

from screamingface_engine.adapters.queue_runner import ControlClient, QueueJobRunner
from screamingface_engine.lost_runs import LostRunSweeper
from screamingface_engine.runner_queue import RunQueue, _consumer_for, _work_queue_consumer_config
from url4.streaming.protocol import OutboundFrame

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


async def _ack_away(js: Any, name: str, subject: str) -> None:
    """A worker's copy acked away as a duplicate while the worker still starts the run: no
    frame, message gone, and only the probe can see it."""
    sub = await js.pull_subscribe(
        subject,
        durable=_consumer_for(subject),
        stream=name,
        config=_work_queue_consumer_config(ack_wait_s=60.0, max_deliver=2, max_ack_pending=4),
    )
    (msg,) = await sub.fetch(1, timeout=5)
    await msg.ack_sync()


@contextlib.asynccontextmanager
async def _runner_with_fast_reconnect(name: str) -> AsyncIterator[tuple[QueueJobRunner, Any]]:
    queue = RunQueue(NATS_URL, stream=name, subject_prefix=name, bucket_count=1, replicas=1)
    control = ControlClient(NATS_URL)
    # Dial the control client up front with a fast reconnect, so the connection is back long
    # before the probe's timeout fires: connected before the request AND when it times out.
    control._nc = await nats.connect(  # type: ignore[assignment]
        NATS_URL, reconnect_time_wait=0.05, disconnected_cb=control._on_disconnected
    )
    now = [T0]
    runner = QueueJobRunner(
        queue=queue,
        publisher=_Events(),
        control=control,
        clock=lambda: now[0],
        capability_lifetime_s=58_800,
        control_timeout_s=2.0,
    )
    nc = await nats.connect(NATS_URL)
    js = nc.jetstream()
    try:
        await queue.ensure_stream()
        yield runner, SimpleNamespace(control=control, js=js, now=now)
    finally:
        with contextlib.suppress(NotFoundError):
            await js.delete_stream(name)
        await nc.close()
        await control.close()
        await queue.close()


async def test_a_reply_lost_to_an_app_side_reconnect_does_not_fail_the_run() -> None:
    name = f"it-blip-{uuid4().hex[:12]}"
    async with _runner_with_fast_reconnect(name) as (runner, ctx):
        sweeper = LostRunSweeper(runner, grace_s=GRACE)
        topic = f"t-{uuid4().hex[:10]}"
        await runner.schedule(topic, "'hi'", 60)
        await _ack_away(ctx.js, name, f"{name}.00")
        answered: list[str] = []

        async def _answer(probe: Any) -> None:
            # The App's control connection drops while this reply is in flight.
            ctx.control._nc._transport.close()
            await probe.respond(b"worker-1")
            answered.append(probe.subject)

        worker = await nats.connect(NATS_URL)
        try:
            await worker.subscribe(f"url4.runown.{topic}", cb=_answer)
            await worker.flush()
            ctx.now[0] = T0 + timedelta(seconds=GRACE + 1)

            await sweeper.sweep()
        finally:
            await worker.close()

        assert answered, "the worker received the probe"
        assert ctx.control.interruptions >= 1
        assert not ctx.control.is_disconnected, "the connection is back at the timeout"
        assert sweeper.lost_total == {"message_gone": 0, "consumer_forgot": 0}
        assert await runner.status(topic) == "scheduled"
