"""The root ``GET /?q=`` with a Router the Engine does not advertise (C12).

FEATURE: Router placement. A root `GET` runs any URL4 its caller writes, so the Engine refuses a
Router it does not advertise here too, as `POST /runs` does.
INVARIANT: an inline Router is refused after the target limit and before every later check, so the
request claims no topic, holds no audience and queues nothing, and its token can still start a run.
A prepared one is refused where its own scan answers, before its admission.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Sequence
from typing import Any

import httpx
import pytest
import test_prepared_root_get_ambiguous
from _fakes import RecordingJobRunner
from fastapi import FastAPI
from httpx import ASGITransport
from router_admission_support import BASE, MARKED_FUSION, NEITHER, ORDINARY, PLACED, UNREADABLE
from router_limit_support import REPEATED
from test_prepared_classify import MISSED
from test_prepared_root_get_ambiguous import _assert_busy, _get, _scheduled
from test_prepared_root_get_dormant import _assert_dormant
from test_prepared_root_get_refusals import IDENTITY, READABLE, _Admitting, _Store
from test_root_target_limit import _token

from screamingface_engine.rest.router_capability import CAPABILITY_MISSING_DETAIL
from screamingface_engine.runs.scan_pool import ScanPool
from screamingface_engine.world.prepared_marker import Marking, classify_root
from screamingface_engine.world.router_admission import ROUTER_START_UNREADABLE
from screamingface_engine.world.router_steps import ROUTER_ADMIT_ROUTE

pytestmark = pytest.mark.asyncio

ROOT_ONLY = ("router-v1",)
PLACEMENT = ("router-v1", "router-placement-v1")
ASYNC = {"Prefer": "respond-async"}
# WHY not the medxpert start: percent-encoded, it is over the target limit.
_FITS = {name: q for name, q in BASE.items() if name != "benchmark with a runtime recipe"}


def _advertise(app: FastAPI, ids: Sequence[str]) -> None:
    app.state.settings = app.state.settings.model_copy(
        update={"advertised_capabilities": list(ids)}
    )


def _app(
    *,
    store: object = None,
    runner: RecordingJobRunner | None = None,
    no_runner: bool = False,
    subscriber: bool = True,
) -> FastAPI:
    """The shared App, with no Router capability advertised."""
    app = test_prepared_root_get_ambiguous._app(
        store=store, runner=runner, no_runner=no_runner, subscriber=subscriber
    )
    _advertise(app, ())
    return app


def _assert_missing(resp: httpx.Response) -> None:
    assert resp.status_code == 400
    assert resp.headers["cache-control"] == "private, no-store"
    assert "retry-after" not in resp.headers
    body: dict[str, Any] = resp.json()
    assert (body["code"], body["detail"], body["permanent"]) == (
        "engine_capability_missing",
        CAPABILITY_MISSING_DETAIL,
        True,
    )


def _assert_unreadable(resp: httpx.Response) -> None:
    assert (resp.status_code, resp.json()["code"]) == (400, "invalid_request")
    assert resp.headers["cache-control"] == "private, no-store"


@pytest.mark.parametrize("q", _FITS.values(), ids=_FITS.keys())
async def test_a_root_router_needs_router_v1(q: str) -> None:
    app = _app()
    _assert_missing(await _get(app, q, **ASYNC))
    assert _scheduled(app) == []

    _advertise(app, ROOT_ONLY)

    assert (await _get(app, q, **ASYNC)).status_code == 202
    assert len(_scheduled(app)) == 1


@pytest.mark.parametrize("q", PLACED.values(), ids=PLACED.keys())
async def test_a_placed_router_or_a_mark_needs_placement_too(q: str) -> None:
    app = _app()
    _assert_missing(await _get(app, q, **ASYNC))
    _advertise(app, ROOT_ONLY)
    _assert_missing(await _get(app, q, **ASYNC))
    assert _scheduled(app) == []

    _advertise(app, PLACEMENT)

    assert (await _get(app, q, **ASYNC)).status_code == 202


@pytest.mark.parametrize("name", [name for name in NEITHER if "Candidate" not in name])
async def test_a_root_that_only_quotes_a_router_needs_nothing(name: str) -> None:
    app = _app()

    assert (await _get(app, NEITHER[name], **ASYNC)).status_code == 202
    assert len(_scheduled(app)) == 1


@pytest.mark.parametrize("ids", [(), PLACEMENT], ids=["none", "placement"])
@pytest.mark.parametrize("q", UNREADABLE.values(), ids=UNREADABLE.keys())
async def test_an_unreadable_router_root_is_invalid_whatever_is_advertised(
    q: str, ids: tuple[str, ...]
) -> None:
    app = _app()
    _advertise(app, ids)

    _assert_unreadable(await _get(app, q, **ASYNC))
    assert _scheduled(app) == []


async def test_an_unreadable_root_the_lexical_read_calls_ordinary_names_no_prepared_input() -> None:
    q = f"{ROUTER_ADMIT_ROUTE}?binding=router_1&x=1&q=('hi')!'{{}}'"
    assert classify_root(q) is Marking.ORDINARY

    resp = await _get(_app(), q, **ASYNC)

    _assert_unreadable(resp)
    assert resp.json()["detail"] == ROUTER_START_UNREADABLE


# --- where the refusal stands -------------------------------------------------------------------


@pytest.mark.parametrize("headers", [{}, ASYNC], ids=["sync", "async"])
async def test_a_refused_root_leaves_its_token_unused(headers: dict[str, str]) -> None:
    app = _app()

    _assert_missing(await _get(app, BASE["root"], **headers))
    assert _scheduled(app) == []
    started = await _get(app, ORDINARY, **ASYNC)

    assert started.status_code == 202
    assert [run.url4 for run in _scheduled(app)] == [ORDINARY]


async def test_the_refusal_comes_before_the_runner_and_the_subscriber_checks() -> None:
    _assert_missing(await _get(_app(no_runner=True), BASE["root"], **ASYNC))
    _assert_missing(await _get(_app(subscriber=False), BASE["root"], **ASYNC))
    _assert_missing(await _get(_app(), BASE["root"], Prefer="wait=nonsense"))


async def test_the_token_and_the_target_limit_are_checked_first() -> None:
    app = _app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        unsigned = await c.get("/", params={"q": BASE["root"]})
        long = f"/openai/gpt('{'a' * 16_384}')!{BASE['root']}"
        over = await c.get("/", params={"q": long}, headers={"URL4-Capability": _token("over")})

    assert (unsigned.status_code, over.status_code) == (401, 414)


@pytest.mark.parametrize("q", [REPEATED["inline"]], ids=["repeated binding"])
async def test_a_router_limit_answers_before_the_capability(q: str) -> None:
    _assert_unreadable(await _get(_app(), q, **ASYNC))


async def test_a_dormant_node_names_its_missing_inputs_first() -> None:
    _assert_dormant(await _get(_app(), MISSED["bound answer intent"], **ASYNC))


@pytest.mark.parametrize("q", [READABLE, MISSED["bound answer intent"]], ids=["marked", "scanned"])
async def test_a_prepared_root_is_refused_after_the_ordinary_checks_and_before_its_admission(
    q: str,
) -> None:
    store = _Store()
    assert (await _get(_app(store=store, no_runner=True), q, **ASYNC)).status_code == 503
    app = _app(store=store, runner=_Admitting())

    _assert_missing(await _get(app, q, **ASYNC, **IDENTITY))

    assert store.calls == []
    assert _scheduled(app) == []


async def test_a_busy_scan_is_an_outage_never_a_root_with_no_router() -> None:
    assert classify_root(MARKED_FUSION) is Marking.ORDINARY
    release, pool = threading.Event(), ScanPool(1)
    app = _app(runner=RecordingJobRunner())
    app.state.prepared_scan = pool
    held = asyncio.ensure_future(pool.run(lambda: release.wait(10)))
    await asyncio.sleep(0)
    try:
        resp = await _get(app, MARKED_FUSION, **ASYNC)
        ordinary = await _get(app, ORDINARY, **ASYNC)
    finally:
        release.set()
        await held
        pool.close()

    _assert_busy(resp)
    assert ordinary.status_code == 202
