"""`RunQueue.publish` returns the stream sequence of its acknowledgement (OME-2058, spec D1).

FEATURE: lost-run check (OME-2058). STORY: as the operator, the queue remembers where each
accepted run sits in the stream, so a later check can ask the broker about that exact message.
"""

from types import SimpleNamespace
from typing import Any

import nats.errors
import pytest

from screamingface_engine.runner_queue import PublishOutcomeUnknown, RunQueue, encode_message

pytestmark = pytest.mark.asyncio


class _Js:
    def __init__(self, ack: Any = None, error: BaseException | None = None) -> None:
        self._ack = ack
        self._error = error

    async def publish(self, subject: str, payload: bytes, *, headers: Any = None) -> Any:
        if self._error is not None:
            raise self._error
        return self._ack


def _queue(js: _Js) -> RunQueue:
    queue = RunQueue("nats://unused:4222", subject_prefix="t", stream="t", replicas=1)

    async def _ensure() -> None:
        return None

    async def _jetstream() -> Any:
        return js

    async def _wake(_: bytes) -> None:
        return None

    queue.ensure_stream = _ensure  # type: ignore[method-assign]
    queue._jetstream = _jetstream  # type: ignore[method-assign]  # noqa: SLF001
    queue._wake = _wake  # type: ignore[method-assign]  # noqa: SLF001
    return queue


async def test_publish_returns_the_acknowledgement_sequence() -> None:
    queue = _queue(_Js(ack=SimpleNamespace(seq=42, duplicate=False)))
    assert await queue.publish(encode_message("run-1", "'hi'", 60)) == 42


async def test_publish_returns_the_sequence_of_a_duplicate_acknowledgement() -> None:
    queue = _queue(_Js(ack=SimpleNamespace(seq=7, duplicate=True)))
    assert await queue.publish(encode_message("run-1", "'hi'", 60)) == 7


async def test_an_unanswered_publish_still_raises_outcome_unknown() -> None:
    queue = _queue(_Js(error=nats.errors.TimeoutError()))
    with pytest.raises(PublishOutcomeUnknown):
        await queue.publish(encode_message("run-1", "'hi'", 60))
