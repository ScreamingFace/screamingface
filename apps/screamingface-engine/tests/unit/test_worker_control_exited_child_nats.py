"""A stop request for an exited child over a real broker and real child processes (OME-1090).

The worker serves `url4.runctl.*` on a real core-NATS connection; the App side is a second
connection's request, as `QueueJobRunner._stop` sends it. One child was reaped by asyncio before the
stop (its transport raises `ProcessLookupError` on `terminate()`), the other is live.
INVARIANT: the reaped child's stop is answered `ok`, with no cancel mark, and the control loop keeps
serving; the live child's stop is marked and SIGTERMs it.

Needs a reachable NATS (`URL4_CLOUD_TEST_NATS_URL`).
"""

from __future__ import annotations

import asyncio
import signal
import sys
from uuid import uuid4

import nats
import nats.errors
import pytest
from nats.aio.client import Client
from test_jetstream_append_outcome import NATS_URL, needs_nats
from test_worker_claim import _FakePublisher, _FakeQueue, _worker

from screamingface_engine.subjects import control_subject_for

pytestmark = [pytest.mark.asyncio, needs_nats]

ASK_S = 2.0


async def _ask(nc: Client, topic: str) -> bytes:
    """The App's control request; retried only while the worker's subscription is not up yet."""
    for _ in range(50):
        try:
            reply = await nc.request(control_subject_for(topic), b"", timeout=ASK_S)
        except nats.errors.NoRespondersError:
            await asyncio.sleep(0.05)
            continue
        return reply.data
    raise AssertionError("the worker never subscribed")


async def test_a_stop_for_a_reaped_child_is_answered_over_a_real_broker() -> None:
    reaped = await asyncio.create_subprocess_exec(sys.executable, "-c", "pass")
    assert await reaped.wait() == 0
    live = await asyncio.create_subprocess_exec(sys.executable, "-c", "import time; time.sleep(60)")
    done, running = f"exited-{uuid4().hex}", f"live-{uuid4().hex}"
    worker_nc, app_nc = await nats.connect(NATS_URL), await nats.connect(NATS_URL)
    worker = _worker(_FakeQueue([]), _FakePublisher(), slots=2, control=worker_nc)
    worker._children_by_topic.update({done: reaped, running: live})
    try:
        async with asyncio.TaskGroup() as tg:
            ctl = tg.create_task(worker._control_loop(tg))

            assert await _ask(app_nc, running) == b"ok"
            assert await asyncio.wait_for(live.wait(), 10) == -signal.SIGTERM
            assert await _ask(app_nc, done) == b"ok"

            assert not ctl.done(), "the control loop keeps serving"
            assert running in worker._cancelled and done not in worker._cancelled
            worker._drained.set()
    finally:
        if live.returncode is None:
            live.kill()
            await live.wait()
        await worker_nc.close()
        await app_nc.close()
