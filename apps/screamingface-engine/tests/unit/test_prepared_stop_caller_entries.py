"""`DELETE /` and the WebSocket `stop` charge stop markers to the verified caller (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. Hosted callers stop through both entries with the real
Runs store: a caller at its marker cap is refused with its own earliest release, while another
verified caller's stop of the same topic is confirmed and charged to that caller.
INVARIANT: a per-caller refusal is the generic unconfirmed answer: a retryable 503 with the
scope's estimate and no code on `DELETE /`, `stop_unconfirmed` on the WebSocket; it stops no
queue work, purges nothing and writes nothing.
"""

from __future__ import annotations

import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import httpx
import pytest
import run_registry_support
from _fakes import RecordingJobRunner
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport
from orm_cache_support import orm_cache_cleared
from prepared_input_support import World, world
from run_registry_support import PG_ENABLED, postgres_server
from test_prepared_stop_caller_markers import _callers, _close_to, _release_s, _seed
from test_prepared_stop_entries import (
    LIFETIME_S,
    SECRET,
    TOPIC,
    WINDOW_S,
    _no_reply_before_junk,
    _reply,
    _started,
    _stop,
    _Stops,
)
from test_prepared_stop_markers import _markers, _now, _terminals
from tortoise.backends.base.executor import EXECUTOR_CACHE

from screamingface_engine.app import create_app
from screamingface_engine.auth import JwtCodec
from screamingface_engine.config import Settings
from screamingface_engine.runs import db
from screamingface_engine.runs.prepared_marker_budget import MarkerBudget
from screamingface_engine.runs.prepared_stops import PreparedStops, StopAnswer
from screamingface_engine.runs.records import owner_key
from screamingface_engine.testing import InMemoryEventStream

# WHY not `POSTGRES`: it marks every test asyncio, and the WebSocket test is synchronous.
pytestmark = [
    pytest.mark.needs_postgres,
    pytest.mark.skipif(not PG_ENABLED, reason="URL4_CLOUD_TEST_PG=1 not set"),
]
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

ALICE_EMAIL, BOB_EMAIL = "alice@example.com", "bob@example.com"
ALICE, BOB = owner_key(ALICE_EMAIL), owner_key(BOB_EMAIL)
CAP = 2


def _issued() -> datetime:
    """WHY a minute ago: the token library refuses an issue time later than the host's clock, and
    the marker must still be live when the stop arrives."""
    return datetime.fromtimestamp(int(time.time()) - 60, UTC)


def _token(t0: datetime) -> str:
    codec = JwtCodec(secret=SECRET, iat_window_s=WINDOW_S, capability_lifetime_s=LIFETIME_S)
    return codec.sign(TOPIC, t0)


def _app(stream: InMemoryEventStream, runner: RecordingJobRunner, t0: datetime) -> FastAPI:
    settings = Settings(jwt_secret=SECRET, iat_window_s=WINDOW_S, ws_heartbeat_s=0.05)
    app = create_app(settings, stream=stream, job_runner=runner, clock=lambda: t0)
    app.state.runs_require_identity = True
    return app


def _hosted(email: str | None) -> dict[str, str]:
    return {} if email is None else {"X-User-Email": email}


async def _delete(app: FastAPI, t0: datetime, email: str | None) -> httpx.Response:
    headers = {"URL4-Capability": _token(t0), **_hosted(email)}
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.delete("/", params={"topic": TOPIC}, headers=headers)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("refused_email", "refused", "other_email", "other"),
    [(ALICE_EMAIL, ALICE, BOB_EMAIL, BOB), (None, "", ALICE_EMAIL, ALICE)],
    ids=["alice at her cap, bob stops", "the no-identity bucket at its cap, alice stops"],
)
async def test_delete_refuses_a_caller_at_its_cap_and_confirms_another_callers_stop(
    world: World, refused_email: str | None, refused: str, other_email: str, other: str
) -> None:
    t0, now = _issued(), await _now(world)
    await _seed(world, refused, [now + timedelta(seconds=100), now + timedelta(hours=2)])
    stream, runner = InMemoryEventStream(), RecordingJobRunner()
    await _started(stream)
    app = _app(stream, runner, t0)
    app.state.prepared_stops = PreparedStops(
        _terminals(world), runner, MarkerBudget(5, caller_cap=CAP)
    )
    unconfirmed = _app(InMemoryEventStream(), RecordingJobRunner(), t0)
    unconfirmed.state.prepared_stops = _Stops(StopAnswer.NOT_SENT)

    refusal = await _delete(app, t0, refused_email)
    queue_after_refusal, kept = list(runner.stopped), len(stream._log[TOPIC])
    markers_after_refusal = set(await _markers(world))
    confirmed = await _delete(app, t0, other_email)
    generic = await _delete(unconfirmed, t0, refused_email)

    assert refusal.status_code == 503
    assert _close_to(int(refusal.headers["retry-after"]), _release_s(100))
    assert refusal.headers["content-type"].startswith("application/problem+json")
    assert "code" not in refusal.json()
    assert refusal.json() == generic.json(), "the detail names neither cap nor caller"
    assert (queue_after_refusal, kept) == ([], 1), "a refused stop stops and purges nothing"
    assert TOPIC not in markers_after_refusal
    assert confirmed.status_code == 204
    charged = await _callers(world)
    assert charged[TOPIC] == other
    assert Counter(charged.values()) == {refused: CAP, other: 1}


async def _fresh_world(url: str) -> World:
    """The `world` fixture's database, opened on the running loop: the test client's own."""
    await run_registry_support._fresh_postgres(url)
    EXECUTOR_CACHE.clear()
    await db.migrate(url)
    return World(url, await asyncpg.connect(url), await db.open_context(url))


async def _alice_at_her_cap(world: World) -> None:
    now = await _now(world)
    await _seed(world, ALICE, [now + timedelta(seconds=100)] * CAP)


async def _close(world: World) -> None:
    await world.conn.close()
    await world.context.close_connections()


def _ws_refused(client: TestClient, url: str, email: str) -> dict[str, Any]:
    """The error a stop sent as ``email`` answers."""
    with client.websocket_connect(url, headers=_hosted(email)) as ws:
        ws.send_json(_stop("stp-refused"))
        return _reply(ws)


def _ws_confirmed(client: TestClient, url: str, email: str) -> None:
    """Send a stop as ``email`` that must answer nothing."""
    with client.websocket_connect(url, headers=_hosted(email)) as ws:
        ws.send_json(_stop("stp-confirmed"))
        _no_reply_before_junk(ws)


def test_a_ws_stop_refuses_alice_at_her_cap_and_confirms_bobs(postgres_server: str) -> None:
    """WHY no `world` fixture: the WebSocket runs on the test client's loop, and a pool serves
    only the loop that opened it, so the database is opened there."""
    t0, runner = _issued(), RecordingJobRunner()
    app = _app(InMemoryEventStream(), runner, t0)
    url = f"/ws?ticket={_token(t0)}"
    with TestClient(app) as client:
        portal = client.portal
        assert portal is not None
        opened = portal.call(_fresh_world, postgres_server)
        try:
            portal.call(_alice_at_her_cap, opened)
            budget = MarkerBudget(5, caller_cap=CAP)
            app.state.prepared_stops = PreparedStops(_terminals(opened), runner, budget)
            nack = _ws_refused(client, url, ALICE_EMAIL)
            queue_after_refusal = list(runner.stopped)
            charged_after_refusal = portal.call(_callers, opened)
            _ws_confirmed(client, url, BOB_EMAIL)
            charged = portal.call(_callers, opened)
        finally:
            portal.call(_close, opened)

    assert (nack["data"]["code"], nack["data"]["ref_id"]) == ("stop_unconfirmed", "stp-refused")
    assert queue_after_refusal == []
    assert TOPIC not in charged_after_refusal
    assert charged[TOPIC] == BOB
    assert Counter(charged.values()) == {ALICE: CAP, BOB: 1}
