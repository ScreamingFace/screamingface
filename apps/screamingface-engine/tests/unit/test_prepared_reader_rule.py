"""The prepared reader rule on a real subject (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. A prepared GET's terminal appended again after an eviction
starts its producer sequence over, below a resuming reader's cursor.
INVARIANT: `subscribe_ending_below` asks its question at a terminal below the cursor only: True
ends the read with `StreamNotFoundError`, False skips the terminal and the read waits, and what
the question raises ends the read. Frames below the cursor that are not terminals are skipped,
and the frames from the cursor on are read, the terminal included, with no question asked.
INVARIANT: `subscribe` is unchanged: it skips the same terminal below the cursor, and waits.

The cases need a reachable NATS (`URL4_CLOUD_TEST_NATS_URL`).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from test_jetstream_append_outcome import NATS_URL, _log, _stopped, _topic, needs_nats

from screamingface_engine.adapters.jetstream import JetStreamConsumer, JetStreamPublisher
from screamingface_engine.ports import AppendOutcome, PreparedReplay
from url4.streaming.interfaces import StreamNotFoundError
from url4.streaming.protocol import OutboundFrame, TerminatedEvent

pytestmark = [needs_nats, pytest.mark.asyncio]

# WHY a bound on every read: a read the rule fails to end waits for frames that never come.
BOUND_S = 5.0
QUIET_S = 0.5


class _Ends:
    """Runs' answer at a terminal below the cursor, fixed; counts each question."""

    def __init__(self, answer: bool | Exception) -> None:
        self._answer = answer
        self.asked = 0

    async def __call__(self) -> bool:
        self.asked += 1
        if isinstance(self._answer, Exception):
            raise self._answer
        return self._answer


@pytest_asyncio.fixture
async def publisher() -> AsyncIterator[JetStreamPublisher]:
    events = JetStreamPublisher(NATS_URL)
    try:
        yield events
    finally:
        await events.close()


@pytest_asyncio.fixture
async def consumer() -> AsyncIterator[JetStreamConsumer]:
    reader = JetStreamConsumer(NATS_URL)
    try:
        yield reader
    finally:
        await reader.close()


async def _terminal_alone(publisher: JetStreamPublisher) -> str:
    """A subject whose one frame is a terminal, at producer sequence 1."""
    topic = _topic()
    assert await publisher.append_next(topic, _stopped(topic)) is AppendOutcome.WRITTEN
    return topic


async def _next(frames: AsyncIterator[OutboundFrame], within_s: float = BOUND_S) -> OutboundFrame:
    async with asyncio.timeout(within_s):
        return await anext(frames)


async def test_the_broker_binding_has_the_rule() -> None:
    assert isinstance(JetStreamConsumer(NATS_URL), PreparedReplay)


@pytest.mark.parametrize(
    ("answer", "raised", "within_s"),
    [
        (True, StreamNotFoundError, BOUND_S),
        (False, TimeoutError, QUIET_S),
        (ConnectionError("store down"), ConnectionError, BOUND_S),
    ],
    ids=["held: ends", "not held: skipped, waits", "no answer: ends with it"],
)
async def test_at_a_terminal_below_the_cursor_the_answer_decides(
    publisher: JetStreamPublisher,
    consumer: JetStreamConsumer,
    answer: bool | Exception,
    raised: type[BaseException],
    within_s: float,
) -> None:
    topic, ends = await _terminal_alone(publisher), _Ends(answer)

    with pytest.raises(raised):
        await _next(consumer.subscribe_ending_below(topic, 3, ends), within_s=within_s)

    assert ends.asked == 1


async def test_the_ordinary_read_skips_that_terminal_and_waits(
    publisher: JetStreamPublisher, consumer: JetStreamConsumer
) -> None:
    topic = await _terminal_alone(publisher)

    with pytest.raises(TimeoutError):
        await _next(consumer.subscribe(topic, 3), within_s=QUIET_S)


async def test_a_live_run_is_read_from_the_cursor_with_no_question(
    publisher: JetStreamPublisher, consumer: JetStreamConsumer
) -> None:
    topic, ends = _topic(), _Ends(ConnectionError("store down"))
    await publisher.ensure_stream(topic)
    after = 0
    for n in (1, 2, 3):
        stored = await publisher.append_after(topic, _log(topic, n), after=after)
        assert stored is not None
        after = stored
    assert await publisher.append_next(topic, _stopped(topic)) is AppendOutcome.WRITTEN

    frames = consumer.subscribe_ending_below(topic, 2, ends)
    read = [await _next(frames) for _ in range(3)]

    assert [frame.sequence for frame in read] == ["2", "3", "4"]
    assert isinstance(read[-1], TerminatedEvent)
    assert ends.asked == 0
