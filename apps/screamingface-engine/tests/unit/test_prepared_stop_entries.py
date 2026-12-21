"""`DELETE /` and the WebSocket `stop` while Runs decides prepared stops (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. Each entry asks `PreparedStops` first and translates its
answer; the ordinary queue stop runs only for a topic no prepared GET holds.
INVARIANT: a decided stop answers 204 and reaches no ordinary stop, tombstone or purge.
INVARIANT: an unconfirmed stop (not sent, or a store that cannot answer) is a retryable 503 on
`DELETE /`, and `stop_unconfirmed` to the sending connection only on the WebSocket, whose
connection and heartbeats stay; its fixed message carries no internal state.
INVARIANT: a capability for another topic is refused before any lookup.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast

import httpx
import pytest
from _fakes import RecordingJobRunner
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport

from screamingface_engine.app import create_app
from screamingface_engine.auth import JwtCodec
from screamingface_engine.config import Settings
from screamingface_engine.ports import IdentityAwareJobRunner
from screamingface_engine.rest.stopping import QUEUE_UNAVAILABLE_RETRY_AFTER_S
from screamingface_engine.runs.prepared_marker_budget import MarkerRefused
from screamingface_engine.runs.prepared_stops import (
    PreparedStops,
    StopAnswer,
    Stopper,
    UnboundedMarker,
)
from screamingface_engine.runs.prepared_terminals import PreparedTerminals
from screamingface_engine.runs.records import owner_key
from screamingface_engine.testing import InMemoryEventStream
from url4.streaming.protocol import StartedData, StartedEvent, StopData, StopEvent, source_for

SECRET = "prepared-stop-secret"
WINDOW_S = 60
LIFETIME_S = 58_800
# WHY in the past: the token library refuses an issue time later than the host's own clock.
T0 = datetime(2026, 7, 21, 9, 0, tzinfo=UTC)
TOPIC = "prepared-stop-topic"
SECRET_TEXT = "postgres://app:hunter2@db/engine"
EXP = datetime.fromtimestamp(int(T0.timestamp()) + LIFETIME_S, UTC)


class _Stops(PreparedStops):
    """Runs' answer to every stop, fixed; records each topic asked and who asked it."""

    def __init__(self, answer: StopAnswer | Exception) -> None:
        super().__init__(cast(PreparedTerminals, object()), cast(IdentityAwareJobRunner, object()))
        self._answer = answer
        self.asked: list[str] = []
        self.stoppers: list[Stopper] = []

    async def stop(self, topic: str, stopper: Stopper) -> StopAnswer:
        self.asked.append(topic)
        self.stoppers.append(stopper)
        if isinstance(self._answer, Exception):
            raise self._answer
        return self._answer


def _token(topic: str) -> str:
    return JwtCodec(secret=SECRET, iat_window_s=WINDOW_S, capability_lifetime_s=LIFETIME_S).sign(
        topic, T0
    )


def _app(
    stream: InMemoryEventStream, runner: RecordingJobRunner, *, heartbeat_s: float = 30.0
) -> FastAPI:
    settings = Settings(jwt_secret=SECRET, iat_window_s=WINDOW_S, ws_heartbeat_s=heartbeat_s)
    return create_app(settings, stream=stream, job_runner=runner, clock=lambda: T0)


async def _started(stream: InMemoryEventStream) -> None:
    started = StartedEvent(
        id="s", source=source_for(TOPIC), subject=TOPIC, data=StartedData(url4="'hi'")
    )
    await stream.publish(TOPIC, started)


async def _delete(
    app: FastAPI, topic: str = TOPIC, identity: dict[str, str] | None = None
) -> httpx.Response:
    transport = ASGITransport(app=app)
    headers = {"URL4-Capability": _token(TOPIC), **(identity or {})}
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.delete("/", params={"topic": topic}, headers=headers)


# WHY the hosted caller with no identity: every such caller shares one key, so its marker work is
# bounded as one caller's.
CALLERS = pytest.mark.parametrize(
    ("hosted", "identity", "caller"),
    [
        (False, {}, owner_key("local")),
        (True, {"X-User-Email": "alice@example.com"}, owner_key("alice@example.com")),
        (True, {}, ""),
    ],
    ids=["local", "hosted", "hosted with no identity"],
)


@pytest.mark.asyncio
async def test_a_decided_stop_is_204_with_no_queue_stop_and_no_purge() -> None:
    stream, runner, stops = InMemoryEventStream(), RecordingJobRunner(), _Stops(StopAnswer.STOPPED)
    await _started(stream)
    app = _app(stream, runner)
    app.state.prepared_stops = stops

    response = await _delete(app)

    assert response.status_code == 204
    assert stops.asked == [TOPIC]
    assert runner.stopped == []
    assert len(stream._log[TOPIC]) == 1, "the run's stream is not purged"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer", [StopAnswer.NOT_SENT, TimeoutError(SECRET_TEXT)], ids=["not sent", "store down"]
)
async def test_an_unconfirmed_stop_is_a_retryable_503_that_stops_nothing(
    answer: StopAnswer | Exception,
) -> None:
    stream, runner = InMemoryEventStream(), RecordingJobRunner()
    await _started(stream)
    app = _app(stream, runner)
    app.state.prepared_stops = _Stops(answer)

    response = await _delete(app)

    assert response.status_code == 503
    assert response.headers["retry-after"] == str(QUEUE_UNAVAILABLE_RETRY_AFTER_S)
    assert response.headers["content-type"].startswith("application/problem+json")
    assert "hunter2" not in response.text
    assert runner.stopped == []
    assert len(stream._log[TOPIC]) == 1


@pytest.mark.asyncio
async def test_a_topic_no_prepared_get_holds_takes_the_ordinary_stop() -> None:
    stream, runner, stops = InMemoryEventStream(), RecordingJobRunner(), _Stops(StopAnswer.ORDINARY)
    await _started(stream)
    app = _app(stream, runner)
    app.state.prepared_stops = stops

    response = await _delete(app)

    assert response.status_code == 204
    assert (stops.asked, runner.stopped) == ([TOPIC], [TOPIC])
    assert stream._log[TOPIC] == [], "the ordinary stop purges"


@pytest.mark.asyncio
@CALLERS
async def test_delete_hands_runs_the_tokens_signed_expiry_and_the_verified_caller(
    hosted: bool, identity: dict[str, str], caller: str
) -> None:
    stops = _Stops(StopAnswer.STOPPED)
    app = _app(InMemoryEventStream(), RecordingJobRunner())
    app.state.prepared_stops = stops
    app.state.runs_require_identity = hosted

    assert (await _delete(app, identity=identity)).status_code == 204

    assert stops.stoppers == [Stopper(caller=caller, expires_at=EXP)]


@pytest.mark.asyncio
async def test_a_refused_marker_is_a_503_with_its_estimate_and_no_code_that_stops_nothing() -> None:
    stream, runner = InMemoryEventStream(), RecordingJobRunner()
    await _started(stream)
    app = _app(stream, runner)
    app.state.prepared_stops = _Stops(MarkerRefused(7300))
    unconfirmed = _app(InMemoryEventStream(), RecordingJobRunner())
    unconfirmed.state.prepared_stops = _Stops(StopAnswer.NOT_SENT)

    response = await _delete(app)
    other = await _delete(unconfirmed)

    assert response.status_code == 503
    assert response.headers["retry-after"] == "7300"
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert "code" not in body
    assert body == other.json(), "the detail names neither quota nor storage"
    assert runner.stopped == []
    assert len(stream._log[TOPIC]) == 1, "nothing is purged"


@pytest.mark.asyncio
async def test_an_unbounded_marker_is_the_unconfirmed_503() -> None:
    stream, runner = InMemoryEventStream(), RecordingJobRunner()
    await _started(stream)
    app = _app(stream, runner)
    app.state.prepared_stops = _Stops(UnboundedMarker())

    response = await _delete(app)

    assert response.status_code == 503
    assert response.headers["retry-after"] == str(QUEUE_UNAVAILABLE_RETRY_AFTER_S)
    assert runner.stopped == []
    assert len(stream._log[TOPIC]) == 1


@pytest.mark.asyncio
async def test_a_capability_for_another_topic_is_403_before_any_lookup() -> None:
    runner, stops = RecordingJobRunner(), _Stops(StopAnswer.STOPPED)
    app = _app(InMemoryEventStream(), runner)
    app.state.prepared_stops = stops

    response = await _delete(app, topic="someone-else")

    assert response.status_code == 403
    assert (stops.asked, runner.stopped) == ([], [])


def _stop(event_id: str = "stp") -> dict[str, Any]:
    event = StopEvent(id=event_id, source="/client", subject=TOPIC, data=StopData())
    return event.model_dump(mode="json", by_alias=True)


def _reply(ws: Any, *, heartbeats_allowed: int = 40) -> dict[str, Any]:
    """The next frame that is not a heartbeat."""
    for _ in range(heartbeats_allowed + 1):
        frame: dict[str, Any] = ws.receive_json()
        if frame["type"] != "ai.url4.heartbeat":
            return frame
    raise AssertionError(f"no reply, only heartbeats, after {heartbeats_allowed} heartbeats")


def _no_reply_before_junk(ws: Any) -> None:
    """WHY a junk frame: frames are handled in order, so a reply to anything sent before it would
    arrive before its `invalid_frame` nack."""
    ws.send_text("junk")
    assert _reply(ws)["data"]["code"] == "invalid_frame"


@pytest.mark.parametrize(
    "answer", [StopAnswer.NOT_SENT, TimeoutError(SECRET_TEXT)], ids=["not sent", "store down"]
)
def test_an_unconfirmed_ws_stop_tells_the_sender_alone_and_keeps_the_connection(
    answer: StopAnswer | Exception,
) -> None:
    runner, stops = RecordingJobRunner(), _Stops(answer)
    app = _app(InMemoryEventStream(), runner, heartbeat_s=0.05)
    ticket = f"/ws?ticket={_token(TOPIC)}"
    with TestClient(app) as client:
        app.state.prepared_stops = stops
        with client.websocket_connect(ticket) as sender, client.websocket_connect(ticket) as other:
            sender.send_json(_stop("stp-1"))
            nack = _reply(sender)
            _no_reply_before_junk(other)
            sender.send_json(_stop("stp-2"))
            again = _reply(sender)
            assert sender.receive_json()["type"] == "ai.url4.heartbeat"

    assert nack["type"] == "ai.url4.error"
    assert (nack["data"]["code"], nack["data"]["ref_id"]) == ("stop_unconfirmed", "stp-1")
    assert (again["data"]["code"], again["data"]["ref_id"]) == ("stop_unconfirmed", "stp-2")
    assert nack["data"]["message"] == again["data"]["message"]
    assert "hunter2" not in nack["data"]["message"]
    assert stops.asked == [TOPIC, TOPIC]
    assert runner.stopped == []


def test_a_decided_ws_stop_has_no_reply_and_no_queue_stop() -> None:
    runner, stops = RecordingJobRunner(), _Stops(StopAnswer.STOPPED)
    app = _app(InMemoryEventStream(), runner, heartbeat_s=0.05)
    with TestClient(app) as client:
        app.state.prepared_stops = stops
        with client.websocket_connect(f"/ws?ticket={_token(TOPIC)}") as ws:
            ws.send_json(_stop())
            _no_reply_before_junk(ws)

    assert (stops.asked, runner.stopped) == ([TOPIC], [])


def test_a_ws_stop_of_a_topic_no_prepared_get_holds_is_the_ordinary_stop() -> None:
    runner, stops = RecordingJobRunner(), _Stops(StopAnswer.ORDINARY)
    app = _app(InMemoryEventStream(), runner, heartbeat_s=0.05)
    with TestClient(app) as client:
        app.state.prepared_stops = stops
        with client.websocket_connect(f"/ws?ticket={_token(TOPIC)}") as ws:
            ws.send_json(_stop())
            _no_reply_before_junk(ws)

    assert (stops.asked, runner.stopped) == ([TOPIC], [TOPIC])


@CALLERS
def test_a_ws_stop_hands_runs_the_tickets_signed_expiry_and_the_verified_caller(
    hosted: bool, identity: dict[str, str], caller: str
) -> None:
    stops = _Stops(StopAnswer.STOPPED)
    app = _app(InMemoryEventStream(), RecordingJobRunner(), heartbeat_s=0.05)
    with TestClient(app) as client:
        app.state.prepared_stops = stops
        app.state.runs_require_identity = hosted
        url = f"/ws?ticket={_token(TOPIC)}"
        with client.websocket_connect(url, headers=identity) as ws:
            ws.send_json(_stop())
            _no_reply_before_junk(ws)

    assert stops.stoppers == [Stopper(caller=caller, expires_at=EXP)]


@pytest.mark.parametrize(
    "refusal", [MarkerRefused(7300), UnboundedMarker()], ids=["refused", "unbounded"]
)
def test_a_ws_stop_whose_marker_is_not_written_is_stop_unconfirmed(refusal: Exception) -> None:
    runner, stops = RecordingJobRunner(), _Stops(refusal)
    app = _app(InMemoryEventStream(), runner, heartbeat_s=0.05)
    with TestClient(app) as client:
        app.state.prepared_stops = stops
        with client.websocket_connect(f"/ws?ticket={_token(TOPIC)}") as ws:
            ws.send_json(_stop("stp-r"))
            nack = _reply(ws)

    assert (nack["data"]["code"], nack["data"]["ref_id"]) == ("stop_unconfirmed", "stp-r")
    assert runner.stopped == []
