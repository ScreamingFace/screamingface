"""A prepared root ``GET /?q=`` refused before its admission, on a node that serves prepared inputs.

FEATURE: Unit 6 prepared Router inputs (C14). After every check an ordinary ``GET`` makes, a marked
``q`` is scanned once, then its caller is read, then the grant key and the token's expiry; only
then does the runner's start admit it.
STORY: as an SDK caller, a prepared call refused before it ran says so with an answer that names
none of my inputs, is never run as an ordinary call, and leaves nothing to clean up.
INVARIANT (order): the scan before the caller: an unreadable root is a 400 even with no identity.
INVARIANT: every refusal here touches no store, schedules nothing, and carries the private cache
headers and no ``Retry-After``.
INVARIANT: a runner that cannot start a prepared run fails closed, never runs it as an ordinary one.
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import httpx
import jwt
import pytest
from _fakes import FixedGate, RecordingJobRunner
from fastapi import FastAPI
from httpx import ASGITransport
from pydantic import SecretStr
from test_prepared_get_scan import REFUSED
from test_root_target_limit import SECRET, T0, WINDOW_S, _token
from test_router_prepared_executor import _body, _prepared

from screamingface_engine.app import create_app
from screamingface_engine.config import Settings
from screamingface_engine.ports import PreparedAdmit
from screamingface_engine.runs.scan_pool import ScanPool
from screamingface_engine.testing import InMemoryEventStream
from screamingface_engine.world.gateway_endpoints import PREPARED_ROOT_UNREADABLE

pytestmark = pytest.mark.asyncio

TOPIC = "prepared-refusal-topic"
GRANT = "prepared-input-grant-key-for-tests!!"
IDENTITY = {"X-User-Email": "alice@example.com"}
READABLE = _prepared(_body())
# WHY these three: each is refused by the scan itself and stays within the root target limit.
UNREADABLE = {
    name: REFUSED[name]
    for name in ("no prepared input", "unparseable", "a definition claim with no reference")
}
EXPIRED_DETAIL = "missing, invalid, or expired capability token"


class _Store:
    """A prepared input store no refusal here may reach."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def transact(self, work: Any) -> Any:
        self.calls.append("transact")
        raise AssertionError("a refused prepared GET reached the store")


class _Admitting(RecordingJobRunner):
    """A runner whose prepared start admits at once, so only the route's own checks keep a refused
    GET from the store."""

    async def schedule_prepared(
        self, topic: str, url4: str, deadline_s: int, *, admit: PreparedAdmit, **_: Any
    ) -> str:
        await admit(_room)
        return topic


async def _room() -> None:
    """A capacity check with room."""


def _app(
    store: _Store, *, grant: str | None = GRANT, runner: RecordingJobRunner | None = None
) -> FastAPI:
    app = create_app(
        Settings(
            jwt_secret=SECRET,
            iat_window_s=WINDOW_S,
            prepared_input_grant_key=None if grant is None else SecretStr(grant),
            advertised_capabilities=["router-v1", "router-placement-v1"],
        ),
        stream=InMemoryEventStream(),
        job_runner=runner or _Admitting(),
        clock=lambda: T0,
        interest=FixedGate(present=True),
    )
    # WHY set after create_app: the test transport runs no lifespan, so nothing resets it.
    app.state.prepared_inputs = store
    return app


async def _get(app: FastAPI, q: str, *, token: str | None = None, **headers: str) -> httpx.Response:
    sent = {"URL4-Capability": token or _token(TOPIC), "Prefer": "respond-async", **headers}
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        return await c.get("/", params={"q": q}, headers=sent)


def _refused(resp: httpx.Response, status: int, code: str | None, app: FastAPI) -> dict[str, Any]:
    """The refusal's body, after the checks every refusal here shares."""
    assert resp.status_code == status
    assert resp.headers["cache-control"] == "private, no-store"
    assert resp.headers["vary"] == "X-User-Email"
    assert "retry-after" not in resp.headers
    body = resp.json()
    assert body.get("code") == code
    assert app.state.job_runner.scheduled == []
    return body


@pytest.mark.parametrize("q", UNREADABLE.values(), ids=UNREADABLE.keys())
async def test_a_root_its_run_cannot_read_is_a_permanent_400_before_the_caller_is_read(
    q: str,
) -> None:
    store = _Store()
    app = _app(store)

    # No identity header: the scan's refusal comes first.
    body = _refused(await _get(app, q), 400, "invalid_request", app)

    assert (body["detail"], body["permanent"]) == (PREPARED_ROOT_UNREADABLE, True)
    assert store.calls == []


async def test_a_busy_scan_is_a_503_internal_error_that_reads_nothing() -> None:
    store = _Store()
    app = _app(store)
    pool = ScanPool(1)
    app.state.prepared_scan = pool
    release = threading.Event()
    held = asyncio.ensure_future(pool.run(lambda: release.wait(10)))
    try:
        # The held scan takes the one slot before its first await.
        await asyncio.sleep(0)
        assert pool.busy == 1
        resp = await _get(app, READABLE, **IDENTITY)
    finally:
        release.set()
        await held
        pool.close()

    body = _refused(resp, 503, "internal_error", app)
    assert body["detail"] == "the run could not be started"
    assert store.calls == []


async def test_a_readable_root_with_no_verified_caller_is_a_401_identity_required() -> None:
    store = _Store()
    app = _app(store)

    _refused(await _get(app, READABLE), 401, "identity_required", app)

    assert store.calls == []


@pytest.mark.parametrize("grant", [None, "too-short"], ids=["unset", "too short"])
async def test_a_node_with_no_usable_grant_key_fails_closed_with_a_503(grant: str | None) -> None:
    store = _Store()
    app = _app(store, grant=grant)

    body = _refused(await _get(app, READABLE, **IDENTITY), 503, "internal_error", app)

    assert body["detail"] == "the run could not be started"
    assert store.calls == []


async def test_a_token_with_no_expiry_is_refused_as_an_expired_one() -> None:
    store = _Store()
    app = _app(store)
    no_exp = jwt.encode({"sub": TOPIC, "iat": int(T0.timestamp())}, SECRET, algorithm="HS256")

    body = _refused(await _get(app, READABLE, token=no_exp, **IDENTITY), 401, None, app)

    assert body["detail"] == EXPIRED_DETAIL
    assert store.calls == []


async def test_the_expired_detail_is_the_capability_checks_own() -> None:
    app = _app(_Store())
    stale = _token(TOPIC, at=T0.replace(year=2025))

    resp = await _get(app, READABLE, token=stale, **IDENTITY)

    assert resp.status_code == 401
    assert resp.json()["detail"] == EXPIRED_DETAIL


async def test_a_runner_with_no_prepared_start_fails_closed_and_admits_nothing() -> None:
    store = _Store()
    app = _app(store, runner=RecordingJobRunner())

    body = _refused(await _get(app, READABLE, **IDENTITY), 503, "internal_error", app)

    assert body["detail"] == "the run could not be started"
    assert store.calls == []
