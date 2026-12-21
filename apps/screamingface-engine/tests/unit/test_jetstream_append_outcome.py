"""A conditional append names which of its four outcomes happened (Unit 6, C14).

FEATURE: Router Recipe extension, Unit 6 prepared inputs. A writer that is not the child appends
a terminal frame after the subject's last frame, and only a frame it saw stored, or a terminal
already there, ends its step. Every other answer leaves the frame to a later writer, so the
answer must tell them apart: written, a terminal already present, every try lost to another
writer, or a subject that could not be read or whose write's answer was lost.
INVARIANT: `publish_next` keeps its answer: True only for a written frame, and a broker failure
still raises.

The broker cases need a reachable NATS (`URL4_CLOUD_TEST_NATS_URL`); the failure cases replace the
JetStream context, as `test_jetstream_pipelining.py` does.
"""

from __future__ import annotations

import asyncio
import itertools
import os
import socket
from datetime import UTC, datetime
from urllib.parse import urlsplit
from uuid import uuid4

import nats.errors
import pytest
from nats.js.errors import APIError, NotFoundError

from screamingface_engine.adapters.jetstream import (
    MAX_CONDITIONAL_ATTEMPTS,
    JetStreamPublisher,
)
from screamingface_engine.ports import AppendOutcome, QueueReadError
from url4.streaming.protocol import (
    LogData,
    LogEvent,
    OutboundFrame,
    TerminatedData,
    TerminatedEvent,
)
from url4.streaming.protocol.envelope import source_for

NATS_URL = os.environ.get("URL4_CLOUD_TEST_NATS_URL", "nats://localhost:4222")


def _reachable(url: str = NATS_URL) -> bool:
    parsed = urlsplit(url)
    try:
        with socket.create_connection((parsed.hostname or "localhost", parsed.port or 4222), 0.5):
            return True
    except OSError:
        return False


needs_nats = pytest.mark.skipif(
    not _reachable(), reason=f"needs a reachable NATS at {NATS_URL} (set URL4_CLOUD_TEST_NATS_URL)"
)


def _topic() -> str:
    return f"append-outcome-{uuid4().hex}"


def _log(topic: str, n: int) -> LogEvent:
    """A SEQUENCED frame, as the child's url4 producer stamps it."""
    return LogEvent(
        id=uuid4().hex,
        source=source_for(topic),
        subject=topic,
        time=datetime.now(UTC),
        sequence=str(n),
        sequencetype="Integer",
        data=LogData.at("INFO", f"frame {n}"),
    )


def _stopped(topic: str) -> TerminatedEvent:
    """An UNSEQUENCED terminal frame, as a writer that is not the child builds it."""
    return TerminatedEvent(
        id=uuid4().hex,
        source=source_for(topic),
        subject=topic,
        time=datetime.now(UTC),
        data=TerminatedData(status="stopped"),
    )


@needs_nats
@pytest.mark.asyncio
async def test_an_append_to_an_empty_subject_is_written_as_its_first_frame() -> None:
    topic = _topic()
    app = JetStreamPublisher(NATS_URL)
    try:
        frame = _stopped(topic)
        assert await app.append_next(topic, frame) is AppendOutcome.WRITTEN
        last = await app.last_frame(topic)
        assert isinstance(last, TerminatedEvent)
        assert (last.id, last.sequence) == (frame.id, "1")
    finally:
        await app.close()


@needs_nats
@pytest.mark.asyncio
async def test_an_append_after_the_childs_frames_is_written_next() -> None:
    topic = _topic()
    child, app = JetStreamPublisher(NATS_URL), JetStreamPublisher(NATS_URL)
    try:
        for n in (1, 2, 3):
            await child.publish(topic, _log(topic, n))
        await child.flush()
        assert await app.append_next(topic, _stopped(topic)) is AppendOutcome.WRITTEN
        last = await app.last_frame(topic)
        assert isinstance(last, TerminatedEvent) and last.sequence == "4"
        assert not app.publish_conflicts
    finally:
        await child.close()
        await app.close()


@needs_nats
@pytest.mark.asyncio
async def test_a_terminal_already_there_is_present_and_nothing_is_written() -> None:
    topic = _topic()
    first, app = JetStreamPublisher(NATS_URL), JetStreamPublisher(NATS_URL)
    try:
        earlier = _stopped(topic)
        assert await first.append_next(topic, earlier) is AppendOutcome.WRITTEN
        assert await app.append_next(topic, _stopped(topic)) is AppendOutcome.TERMINAL_PRESENT
        last = await app.last_frame(topic)
        assert last is not None and last.id == earlier.id
        assert await app.publish_next(topic, _stopped(topic)) is False
    finally:
        await first.close()
        await app.close()


@needs_nats
@pytest.mark.asyncio
async def test_a_live_child_that_appends_before_every_try_exhausts_the_append(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A child that has not seen a terminal keeps appending: every try loses, and the subject
    keeps only the child's frames."""
    topic = _topic()
    child, app = JetStreamPublisher(NATS_URL), JetStreamPublisher(NATS_URL)
    numbers = itertools.count(2)
    try:
        await child.publish(topic, _log(topic, 1))
        await child.flush()
        real_tail = app._tail

        async def tail_then_a_child_frame(t: str) -> tuple[int, OutboundFrame | None]:
            read = await real_tail(t)
            await child.publish(topic, _log(topic, next(numbers)))
            await child.flush()
            return read

        monkeypatch.setattr(app, "_tail", tail_then_a_child_frame)
        outcome = await app.append_next(topic, _stopped(topic), writer="stop")
        assert outcome is AppendOutcome.CONFLICT_EXHAUSTED
        assert app.publish_conflicts == {"stop": MAX_CONDITIONAL_ATTEMPTS}
        monkeypatch.setattr(app, "_tail", real_tail)
        last = await app.last_frame(topic)
        assert isinstance(last, LogEvent)
    finally:
        await child.close()
        await app.close()


class _FailingJetStream:
    """A JetStream context whose tail read or publish fails as `tail_error`/`publish_error`."""

    def __init__(
        self, *, tail_error: BaseException, publish_error: BaseException | None = None
    ) -> None:
        self.tail_error = tail_error
        self.publish_error = publish_error
        self.published: list[str] = []

    async def get_last_msg(self, stream: str, subject: str) -> object:
        raise self.tail_error

    async def publish(
        self, subject: str, payload: bytes, headers: dict[str, str] | None = None
    ) -> object:
        self.published.append(subject)
        if self.publish_error is not None:
            raise self.publish_error
        raise AssertionError("this context stores nothing")


def _offline(monkeypatch: pytest.MonkeyPatch, fake: _FailingJetStream) -> JetStreamPublisher:
    publisher = JetStreamPublisher("nats://unused:4222")

    async def _context() -> _FailingJetStream:
        return fake

    async def _declared(topic: str) -> None:
        del topic

    monkeypatch.setattr(publisher, "_jetstream", _context)
    monkeypatch.setattr(publisher, "ensure_stream", _declared)
    return publisher


_NO_MESSAGE = NotFoundError(code=404, err_code=10037, description="no message found")


@pytest.mark.asyncio
async def test_an_unreadable_tail_is_unreadable_and_nothing_is_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FailingJetStream(tail_error=APIError(code=503, description="leader unavailable"))
    publisher = _offline(monkeypatch, fake)
    assert await publisher.append_next("t", _stopped("t")) is AppendOutcome.UNREADABLE
    assert fake.published == []
    # INVARIANT: the boolean writer still raises; an unreadable tail is never "not written".
    with pytest.raises(QueueReadError):
        await publisher.publish_next("t", _stopped("t"))


@pytest.mark.asyncio
async def test_a_write_whose_answer_was_lost_is_unreadable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The broker may have stored it: only a frame it answered for ends a writer's step."""
    fake = _FailingJetStream(tail_error=_NO_MESSAGE, publish_error=nats.errors.TimeoutError())
    publisher = _offline(monkeypatch, fake)
    assert await publisher.append_next("t", _stopped("t")) is AppendOutcome.UNREADABLE
    assert len(fake.published) == 1
    with pytest.raises(nats.errors.TimeoutError):
        await publisher.publish_next("t", _stopped("t"))


@pytest.mark.asyncio
async def test_a_cancelled_append_is_not_an_outcome(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FailingJetStream(tail_error=_NO_MESSAGE, publish_error=asyncio.CancelledError())
    publisher = _offline(monkeypatch, fake)
    with pytest.raises(asyncio.CancelledError):
        await publisher.append_next("t", _stopped("t"))
