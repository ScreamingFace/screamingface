"""The prepared reader rule of a WebSocket resume (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. A resume (an attach with a cursor) on a node where Runs
decides prepared GETs reads with the rule: at a terminal below the cursor, Runs is asked whether a
prepared GET holds the topic.
INVARIANT: Runs is asked at that terminal only, never at the attach. A fresh attach, a node without
prepared stops and a binding without the rule never ask.
INVARIANT: held -> the connection gets `stream_reclaimed`; not held -> the terminal is skipped and
the frames from the cursor follow, as before; no answer -> the log keeps the error's type only and
the connection gets the transient `stream_failed`, never `stream_reclaimed`.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest
from _fakes import RecordingJobRunner
from fastapi.testclient import TestClient
from test_prepared_stop_entries import SECRET_TEXT, TOPIC, _app, _reply, _token
from test_prepared_stops import ADMISSION, _Runner, _Terminals
from test_ws_pump_failure_surfaces import _raw_attach

from screamingface_engine.ports import PreparedReplay
from screamingface_engine.runs.prepared_stops import PreparedStops
from screamingface_engine.runs.prepared_terminal_rows import Decision
from screamingface_engine.testing import InMemoryEventStream
from screamingface_engine.ws.replay import resume_frames
from url4.streaming.interfaces import StreamNotFoundError
from url4.streaming.protocol import OutboundFrame, StartedData, StartedEvent, source_for

ORDINARY, PREPARED = "ordinary", "prepared"
LOGGER = "screamingface_engine.ws.replay"

type Ends = Callable[[], Awaitable[bool]]


class _Holder:
    """Runs' answer to whether a prepared GET holds a topic, fixed; records each topic asked."""

    def __init__(self, held: bool | Exception) -> None:
        self._held = held
        self.asked: list[str] = []

    async def holds(self, topic: str) -> bool:
        self.asked.append(topic)
        if isinstance(self._held, Exception):
            raise self._held
        return self._held


class _Recording(InMemoryEventStream):
    """An in-process stream without the prepared reader rule; records each subscription read."""

    def __init__(self) -> None:
        super().__init__()
        self.read: list[tuple[str, int | None]] = []
        self.ends: Ends | None = None

    def subscribe(
        self, topic: str, from_sequence: int | None = None
    ) -> AsyncIterator[OutboundFrame]:
        self.read.append((ORDINARY, from_sequence))
        return super().subscribe(topic, from_sequence)


class _Replay(_Recording):
    """As `_Recording`, with the prepared reader rule, over a subject that meets a terminal below
    the cursor first, as the broker binding meets one: the read ends, or the frames from the
    cursor follow."""

    def subscribe_ending_below(
        self, topic: str, from_sequence: int, ends: Ends
    ) -> AsyncIterator[OutboundFrame]:
        self.read.append((PREPARED, from_sequence))
        self.ends = ends
        return self._edge(topic, from_sequence, ends)

    async def _edge(
        self, topic: str, from_sequence: int, ends: Ends
    ) -> AsyncIterator[OutboundFrame]:
        if await ends():
            raise StreamNotFoundError(topic)
        async for frame in InMemoryEventStream.subscribe(self, topic, from_sequence):
            yield frame


def test_a_binding_has_the_rule_only_with_its_read() -> None:
    assert isinstance(_Replay(), PreparedReplay)
    assert not isinstance(_Recording(), PreparedReplay)
    assert not isinstance(InMemoryEventStream(), PreparedReplay)


@pytest.mark.parametrize(
    ("stream", "with_holder", "cursor", "read"),
    [
        (_Replay, True, None, (ORDINARY, None)),
        (_Replay, False, 3, (ORDINARY, 3)),
        (_Recording, True, 3, (ORDINARY, 3)),
        (_Replay, True, 3, (PREPARED, 3)),
    ],
    ids=["fresh attach", "no prepared stops", "binding without the rule", "resume"],
)
def test_only_a_resume_of_a_binding_with_the_rule_reads_with_it_and_none_asks_at_the_attach(
    stream: type[_Recording], with_holder: bool, cursor: int | None, read: tuple[str, int | None]
) -> None:
    replay, holder = stream(), _Holder(True)

    resume_frames(replay, holder if with_holder else None, TOPIC, cursor)

    assert (replay.read, holder.asked) == ([read], [])


@pytest.mark.asyncio
@pytest.mark.parametrize("held", [True, False], ids=["held", "not held"])
async def test_at_a_terminal_below_the_cursor_runs_says_whether_the_read_ends(held: bool) -> None:
    stream, holder = _Replay(), _Holder(held)
    resume_frames(stream, holder, TOPIC, 3)
    assert stream.ends is not None

    assert await stream.ends() is held
    assert holder.asked == [TOPIC]


@pytest.mark.asyncio
async def test_no_answer_there_ends_the_read_with_the_error_logged_by_type_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    stream = _Replay()
    resume_frames(stream, _Holder(ConnectionError(SECRET_TEXT)), TOPIC, 3)
    assert stream.ends is not None

    with caplog.at_level(logging.WARNING, logger=LOGGER), pytest.raises(ConnectionError):
        await stream.ends()

    assert [r.getMessage() for r in caplog.records] == [
        f"ws resume: prepared GET unknown topic={TOPIC} (ConnectionError)"
    ]
    assert SECRET_TEXT not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("found", "held"),
    [(Decision(ADMISSION, None, None), True), (Decision(None, None, None), False), (None, False)],
    ids=["admission", "stop marker alone", "nothing"],
)
async def test_runs_holds_a_topic_by_its_admission_alone(
    found: Decision | None, held: bool
) -> None:
    stops = PreparedStops(_Terminals([], found=found), _Runner([]))

    assert await stops.holds(TOPIC) is held


@pytest.mark.asyncio
async def test_runs_gives_no_answer_when_its_store_is_down() -> None:
    stops = PreparedStops(_Terminals([], down=True), _Runner([]))

    with pytest.raises(TimeoutError):
        await stops.holds(TOPIC)


def _started(event_id: str) -> StartedEvent:
    return StartedEvent(
        id=event_id, source=source_for(TOPIC), subject=TOPIC, data=StartedData(url4="'hi'")
    )


def _resumed(holder: _Holder, *, published: int = 0) -> tuple[dict[str, Any], _Replay]:
    """The first frame that is not a heartbeat on a connection resumed from sequence 2."""
    stream = _Replay()
    app = _app(stream, RecordingJobRunner(), heartbeat_s=0.05)
    with TestClient(app) as client:
        app.state.prepared_stops = holder
        portal = client.portal
        assert portal is not None
        for n in range(1, published + 1):
            portal.call(stream.publish, TOPIC, _started(f"s{n}"))
        with client.websocket_connect(f"/ws?ticket={_token(TOPIC)}") as ws:
            ws.send_json(_raw_attach(2))
            return _reply(ws), stream


def test_a_resume_of_a_prepared_get_ends_reclaimed_on_the_connection() -> None:
    holder = _Holder(True)

    frame, stream = _resumed(holder)

    assert (frame["type"], frame["data"]["code"]) == ("ai.url4.error", "stream_reclaimed")
    assert (stream.read, holder.asked) == ([(PREPARED, 2)], [TOPIC])


def test_a_resume_no_prepared_get_holds_reads_on_from_its_cursor() -> None:
    holder = _Holder(False)

    frame, stream = _resumed(holder, published=2)

    assert (frame["type"], frame["id"]) == ("ai.url4.started", "s2")
    assert (stream.read, holder.asked) == ([(PREPARED, 2)], [TOPIC])


def test_a_resume_runs_cannot_answer_for_fails_transiently(
    caplog: pytest.LogCaptureFixture,
) -> None:
    holder = _Holder(ConnectionError(SECRET_TEXT))

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        frame, _ = _resumed(holder, published=2)

    assert (frame["type"], frame["data"]["code"]) == ("ai.url4.error", "stream_failed")
    assert "ConnectionError" in frame["data"]["message"]
    assert SECRET_TEXT not in frame["data"]["message"] + caplog.text
