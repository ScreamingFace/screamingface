"""One fenced, unpipelined append of a prepared root GET's child frame (Unit 6, C14).

FEATURE: Router Recipe extension, Unit 6 prepared inputs. A prepared GET's child appends each frame
right after its own previous one and waits for the broker's answer; another frame where its next
one belonged refuses it.
INVARIANT: a frame is stored only right after the stream sequence it names, or not at all.
INVARIANT: an id the broker already stored inside its duplicate window stores nothing and reads
as a refusal, never as a stored frame.
INVARIANT: a broker failure or a lost answer raises; only a refusal is answered with None.

The broker cases need a reachable NATS (`URL4_CLOUD_TEST_NATS_URL`); the failure cases replace the
JetStream context, as `test_jetstream_append_outcome.py` does.
"""

from __future__ import annotations

import asyncio

import nats.errors
import pytest
from nats.js.api import Header
from nats.js.errors import APIError
from test_jetstream_append_outcome import (
    _NO_MESSAGE,
    NATS_URL,
    _FailingJetStream,
    _log,
    _offline,
    _stopped,
    _topic,
    needs_nats,
)

from screamingface_engine.adapters.jetstream import (
    WRONG_LAST_SEQUENCE_ERR_CODE,
    JetStreamConsumer,
    JetStreamPublisher,
)
from screamingface_engine.ports import AppendOutcome
from screamingface_engine.subjects import subject_for
from url4.streaming.codec import encode
from url4.streaming.protocol import LogEvent, TerminatedEvent


@needs_nats
@pytest.mark.asyncio
async def test_each_frame_is_stored_right_after_the_childs_previous_one() -> None:
    topic = _topic()
    child = JetStreamPublisher(NATS_URL)
    try:
        await child.ensure_stream(topic)
        first = await child.append_after(topic, _log(topic, 1), after=0)
        assert first is not None
        second = await child.append_after(topic, _log(topic, 2), after=first)
        assert second is not None and second > first
        last = await child.last_frame(topic)
        assert isinstance(last, LogEvent) and last.sequence == "2"
    finally:
        await child.close()


@needs_nats
@pytest.mark.asyncio
async def test_a_terminal_appended_between_two_frames_refuses_the_second() -> None:
    topic = _topic()
    child, app = JetStreamPublisher(NATS_URL), JetStreamPublisher(NATS_URL)
    try:
        await child.ensure_stream(topic)
        first = await child.append_after(topic, _log(topic, 1), after=0)
        assert first is not None
        stop = _stopped(topic)
        assert await app.append_next(topic, stop) is AppendOutcome.WRITTEN

        assert await child.append_after(topic, _log(topic, 2), after=first) is None

        last = await app.last_frame(topic)
        assert isinstance(last, TerminatedEvent) and last.id == stop.id
    finally:
        await child.close()
        await app.close()


@needs_nats
@pytest.mark.asyncio
async def test_a_frame_under_another_id_where_the_next_belonged_refuses_it_by_its_place() -> None:
    """WHY its own case: a terminal numbered like the child's next frame shares its id, and the
    broker answers that as a duplicate before it compares sequences. A terminal written under an
    id of its own (a retried append) is refused by the expected sequence alone."""
    topic = _topic()
    child = JetStreamPublisher(NATS_URL)
    try:
        await child.ensure_stream(topic)
        first = await child.append_after(topic, _log(topic, 1), after=0)
        assert first is not None
        stop = _stopped(topic).model_copy(update={"sequence": "2", "sequencetype": "Integer"})
        js = await child._jetstream()
        await js.publish(
            subject_for(topic), encode(stop), headers={Header.MSG_ID: f"{topic}:2:{stop.id}"}
        )

        assert await child.append_after(topic, _log(topic, 2), after=first) is None

        last = await child.last_frame(topic)
        assert isinstance(last, TerminatedEvent) and last.id == stop.id
    finally:
        await child.close()


@needs_nats
@pytest.mark.asyncio
async def test_a_first_frame_is_refused_when_the_subject_already_holds_one() -> None:
    topic = _topic()
    child, app = JetStreamPublisher(NATS_URL), JetStreamPublisher(NATS_URL)
    try:
        stop = _stopped(topic)
        assert await app.append_next(topic, stop) is AppendOutcome.WRITTEN

        assert await child.append_after(topic, _log(topic, 1), after=0) is None

        last = await app.last_frame(topic)
        assert isinstance(last, TerminatedEvent) and last.id == stop.id
    finally:
        await child.close()
        await app.close()


@needs_nats
@pytest.mark.asyncio
async def test_an_id_stored_inside_the_duplicate_window_stores_nothing() -> None:
    """The stop took `<topic>:1` and was evicted: the child's first frame has the same id."""
    topic = _topic()
    child, app = JetStreamPublisher(NATS_URL), JetStreamPublisher(NATS_URL)
    reader = JetStreamConsumer(NATS_URL)
    try:
        assert await app.append_next(topic, _stopped(topic)) is AppendOutcome.WRITTEN
        await reader.purge(topic)

        assert await child.append_after(topic, _log(topic, 1), after=0) is None

        assert await app.last_frame(topic) is None
    finally:
        await child.close()
        await app.close()
        await reader.close()


@pytest.mark.asyncio
async def test_a_frame_without_its_producers_number_is_refused_before_any_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FailingJetStream(tail_error=_NO_MESSAGE)
    publisher = _offline(monkeypatch, fake)
    with pytest.raises(ValueError, match="numbered"):
        await publisher.append_after("t", _stopped("t"), after=0)
    assert fake.published == []


@pytest.mark.asyncio
async def test_a_wrong_last_sequence_is_a_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    conflict = APIError(code=400, err_code=WRONG_LAST_SEQUENCE_ERR_CODE, description="wrong last")
    fake = _FailingJetStream(tail_error=_NO_MESSAGE, publish_error=conflict)
    publisher = _offline(monkeypatch, fake)
    assert await publisher.append_after("t", _log("t", 1), after=0) is None
    assert len(fake.published) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        pytest.param(nats.errors.TimeoutError(), id="answer-lost"),
        pytest.param(APIError(code=503, description="leader unavailable"), id="broker-refused"),
        pytest.param(asyncio.CancelledError(), id="cancelled"),
    ],
)
async def test_any_other_answer_raises(
    monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> None:
    fake = _FailingJetStream(tail_error=_NO_MESSAGE, publish_error=error)
    publisher = _offline(monkeypatch, fake)
    with pytest.raises(type(error)):
        await publisher.append_after("t", _log("t", 1), after=0)
    assert len(fake.published) == 1
