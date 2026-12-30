"""A conditional append reports the terminal it found already ending the subject (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs, operator signals. The prepared writer counts a terminal of
another kind than the one it appends; the publisher hands it the frame its own tail read found.
INVARIANT: the report is the tail read the append already made: no second read, and the append
answers exactly as it did without one. Nothing is reported for a frame it wrote.

The broker case needs a reachable NATS (`URL4_CLOUD_TEST_NATS_URL`).
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from test_jetstream_append_outcome import NATS_URL, _stopped, _topic, needs_nats

from screamingface_engine.adapters.jetstream import JetStreamPublisher
from screamingface_engine.ports import AppendOutcome
from url4.streaming.protocol import OutboundFrame, TerminatedData, TerminatedEvent, source_for

pytestmark = pytest.mark.asyncio


def _succeeded(topic: str) -> TerminatedEvent:
    return TerminatedEvent(
        id=uuid4().hex,
        source=source_for(topic),
        subject=topic,
        time=datetime.now(UTC),
        data=TerminatedData(status="succeeded"),
    )


async def test_the_terminal_its_tail_read_found_is_reported_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    publisher = JetStreamPublisher("nats://unused:4222")
    there = _succeeded("t")
    reads: list[str] = []

    async def tail(topic: str) -> tuple[int, OutboundFrame | None]:
        reads.append(topic)
        return 7, there

    async def declared(topic: str) -> None:
        del topic

    monkeypatch.setattr(publisher, "_tail", tail)
    monkeypatch.setattr(publisher, "ensure_stream", declared)
    seen: list[TerminatedEvent] = []

    outcome = await publisher.append_next("t", _stopped("t"), on_terminal=seen.append)

    assert outcome is AppendOutcome.TERMINAL_PRESENT
    assert seen == [there]
    assert reads == ["t"], "the report is the append's own tail read"


@needs_nats
async def test_on_a_real_broker_only_a_terminal_already_there_is_reported() -> None:
    topic = _topic()
    first, app = JetStreamPublisher(NATS_URL), JetStreamPublisher(NATS_URL)
    seen: list[TerminatedEvent] = []
    try:
        earlier = _succeeded(topic)
        assert await first.append_next(topic, earlier, on_terminal=seen.append) is (
            AppendOutcome.WRITTEN
        )
        assert seen == [], "nothing is reported for a frame the append wrote"

        outcome = await app.append_next(topic, _stopped(topic), on_terminal=seen.append)

        assert outcome is AppendOutcome.TERMINAL_PRESENT
        assert [(frame.id, frame.data.status) for frame in seen] == [(earlier.id, "succeeded")]
        last = await app.last_frame(topic)
        assert last is not None and last.id == earlier.id, "nothing was written"
    finally:
        await first.close()
        await app.close()
