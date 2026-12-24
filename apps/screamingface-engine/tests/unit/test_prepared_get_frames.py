"""A prepared root GET's child frames: fenced on its own, unpipelined, and never its terminal.

FEATURE: Unit 6 prepared Router inputs (C14). The terminal of a prepared root GET is the App's: the
child's own ending travels its control pipe, and the App appends the kind it commits.
INVARIANT: the child appends no terminal frame to a prepared subject.
INVARIANT: each frame is appended right after the child's own previous one (an empty subject for
the first), and only once the one before it was answered: no write is outstanding across another.
INVARIANT: a refused append ends the child's publishing. Nothing it writes after can land.
INVARIANT: a write whose answer was lost raises, and the next frame is fenced on the same frame.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import nats.errors
import pytest

from screamingface_engine.runner.prepared_get_frames import FencedFrames, FrameRefused
from url4.streaming.protocol import (
    LogData,
    LogEvent,
    OutboundFrame,
    TerminatedData,
    TerminatedEvent,
    source_for,
)

TOPIC = "url4-cloud.prepared-get"


def _log(n: int) -> LogEvent:
    return LogEvent(
        id=uuid4().hex,
        source=source_for(TOPIC),
        subject=TOPIC,
        time=datetime.now(UTC),
        sequence=str(n),
        sequencetype="Integer",
        data=LogData.at("INFO", f"frame {n}"),
    )


def _terminal(n: int) -> TerminatedEvent:
    return TerminatedEvent(
        id=uuid4().hex,
        source=source_for(TOPIC),
        subject=TOPIC,
        time=datetime.now(UTC),
        sequence=str(n),
        sequencetype="Integer",
        data=TerminatedData(status="succeeded"),
    )


class _Broker:
    """Stores each frame appended after the subject's last stored one; ``answers`` scripts it."""

    def __init__(self, *, first: int = 0) -> None:
        self.last = first
        self.appends: list[tuple[int, OutboundFrame]] = []
        self.answers: list[str] = []
        self.gate: asyncio.Event | None = None
        self.streams: list[str] = []

    async def ensure_stream(self, topic: str) -> None:
        self.streams.append(topic)

    async def append_after(self, topic: str, event: OutboundFrame, *, after: int) -> int | None:
        self.appends.append((after, event))
        if self.gate is not None:
            await self.gate.wait()
        answer = self.answers.pop(0) if self.answers else "stored"
        if answer == "lost":
            raise nats.errors.TimeoutError
        if answer == "refused" or after != self.last:
            return None
        self.last += 10
        return self.last


@pytest.mark.asyncio
async def test_each_frame_is_fenced_on_the_childs_previous_one_and_the_terminal_is_held() -> None:
    broker = _Broker()
    frames = FencedFrames(broker)

    for frame in (_log(1), _log(2), _log(3), _terminal(4)):
        await frames.publish(TOPIC, frame)
    await frames.flush()

    assert [after for after, _ in broker.appends] == [0, 10, 20]
    assert not any(isinstance(frame, TerminatedEvent) for _, frame in broker.appends)
    assert frames.dropped(TOPIC) is False


@pytest.mark.asyncio
async def test_a_subject_that_already_holds_a_frame_refuses_the_first_and_ends_publishing() -> None:
    """The App's stop landed first: the child fences on an empty subject and loses."""
    broker = _Broker(first=7)
    frames = FencedFrames(broker)

    with pytest.raises(FrameRefused):
        await frames.publish(TOPIC, _log(1))
    await frames.publish(TOPIC, _log(1))
    await frames.publish(TOPIC, _terminal(2))

    assert [after for after, _ in broker.appends] == [0]
    assert frames.dropped(TOPIC) is True


@pytest.mark.asyncio
async def test_a_refused_frame_mid_run_ends_publishing() -> None:
    broker = _Broker()
    broker.answers = ["stored", "refused"]
    frames = FencedFrames(broker)

    await frames.publish(TOPIC, _log(1))
    with pytest.raises(FrameRefused):
        await frames.publish(TOPIC, _log(2))
    await frames.publish(TOPIC, _log(2))

    assert len(broker.appends) == 2
    assert frames.dropped(TOPIC) is True


@pytest.mark.asyncio
async def test_a_lost_answer_raises_and_the_next_frame_is_fenced_on_the_same_frame() -> None:
    """The lifecycle gives a raised frame's number to the next frame: if the lost one was stored,
    that append is refused; if not, it takes its place. Either way no gap and no collision."""
    broker = _Broker()
    broker.answers = ["stored", "lost"]
    frames = FencedFrames(broker)

    await frames.publish(TOPIC, _log(1))
    with pytest.raises(nats.errors.TimeoutError):
        await frames.publish(TOPIC, _log(2))
    await frames.publish(TOPIC, _log(2))

    assert [after for after, _ in broker.appends] == [0, 10, 10]
    assert frames.dropped(TOPIC) is False


@pytest.mark.asyncio
async def test_a_frame_returns_only_once_its_append_was_answered() -> None:
    broker = _Broker()
    broker.gate = asyncio.Event()
    frames = FencedFrames(broker)

    first = asyncio.create_task(frames.publish(TOPIC, _log(1)))
    for _ in range(20):
        await asyncio.sleep(0)
    assert not first.done()

    broker.gate.set()
    await first
    await frames.publish(TOPIC, _log(2))

    assert [after for after, _ in broker.appends] == [0, 10]


@pytest.mark.asyncio
async def test_a_cancelled_append_propagates_and_ends_nothing() -> None:
    broker = _Broker()
    broker.gate = asyncio.Event()
    frames = FencedFrames(broker)

    pending = asyncio.create_task(frames.publish(TOPIC, _log(1)))
    for _ in range(5):
        await asyncio.sleep(0)
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending

    assert frames.dropped(TOPIC) is False


@pytest.mark.asyncio
async def test_the_stream_is_declared_by_the_publisher_beneath() -> None:
    broker = _Broker()

    await FencedFrames(broker).ensure_stream(TOPIC)

    assert broker.streams == [TOPIC]
