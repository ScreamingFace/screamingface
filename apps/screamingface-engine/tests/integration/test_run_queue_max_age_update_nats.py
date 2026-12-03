"""A runner start gives the live run queue stream the queue's new `max_age`, against a real broker
(docs/spec/2026-11-30-detached-candidate-deadline.md C7, section 4.5).

FEATURE: a detached Run's Candidate runs until the Run's deadline (up to 7 days). WHY a real
broker: the broker answers a second declaration with other limits with "name in use" (10058), and
only the broker decides whether a live WorkQueue stream takes a changed `max_age`. A fake cannot
pin this. Skipped wherever no NATS is reachable; the CI `conformance` job runs it against
`nats:2.10` and fails on a skip.
"""

import contextlib
import os
import socket
from urllib.parse import urlsplit
from uuid import uuid4

import nats
import pytest
from nats.js.api import RetentionPolicy, StorageType
from nats.js.errors import NotFoundError

from screamingface_engine.runner_queue import RunQueue, encode_message

NATS_URL = os.environ.get("URL4_CLOUD_TEST_NATS_URL", "nats://localhost:4222")
_DAY_S = 86_400.0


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


def _queue(name: str, max_age_s: float) -> RunQueue:
    return RunQueue(
        NATS_URL,
        stream=name,
        subject_prefix=name,
        bucket_count=1,
        replicas=1,
        max_age_s=max_age_s,
    )


async def test_a_runner_start_gives_a_live_queue_its_new_max_age() -> None:
    name = f"it-maxage-{uuid4().hex[:12]}"
    nc = await nats.connect(NATS_URL)
    js = nc.jetstream()
    old = _queue(name, _DAY_S)
    new = _queue(name, 8 * _DAY_S)
    try:
        await old.ensure_stream()
        await old.publish(encode_message("topic-kept", "'hi'", 60))

        await new.ensure_stream(update=True)

        info = await js.stream_info(name)
        assert info.config.max_age == 8 * _DAY_S
        assert info.config.subjects == [f"{name}.>"]
        assert info.config.retention == RetentionPolicy.WORK_QUEUE
        assert info.config.storage == StorageType.FILE
        assert info.config.num_replicas == 1
        assert info.config.duplicate_window == 120.0
        assert info.state.messages == 1  # the update keeps the queued run
    finally:
        with contextlib.suppress(NotFoundError):
            await js.delete_stream(name)
        await nc.close()
        await old.close()
        await new.close()


async def test_an_app_declaration_leaves_the_live_max_age() -> None:
    name = f"it-maxage-{uuid4().hex[:12]}"
    nc = await nats.connect(NATS_URL)
    js = nc.jetstream()
    old = _queue(name, _DAY_S)
    new = _queue(name, 8 * _DAY_S)
    try:
        await old.ensure_stream()
        await new.ensure_stream()

        assert (await js.stream_info(name)).config.max_age == _DAY_S
    finally:
        with contextlib.suppress(NotFoundError):
            await js.delete_stream(name)
        await nc.close()
        await old.close()
        await new.close()


async def test_a_runner_start_never_shortens_a_live_queue() -> None:
    """INVARIANT (OME-2085): the pool only raises the retention. A smaller `max_age` makes the
    broker delete at once every message older than it, also one that a worker holds."""
    name = f"it-maxage-{uuid4().hex[:12]}"
    nc = await nats.connect(NATS_URL)
    js = nc.jetstream()
    longer = _queue(name, 8 * _DAY_S)
    shorter = _queue(name, _DAY_S)
    try:
        await longer.ensure_stream()

        await shorter.ensure_stream(update=True)

        assert (await js.stream_info(name)).config.max_age == 8 * _DAY_S
    finally:
        with contextlib.suppress(NotFoundError):
            await js.delete_stream(name)
        await nc.close()
        await longer.close()
        await shorter.close()
