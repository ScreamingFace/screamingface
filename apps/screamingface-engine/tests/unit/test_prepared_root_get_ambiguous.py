"""A root ``GET /?q=`` the lexical read cannot settle: one scan decides it (Unit 6, C14).

FEATURE: Router Recipe extension, Unit 6 prepared inputs. A root ``q`` the bounded lexical read
can neither mark nor prove ordinary (a bound or escaped intent, a Router Candidate linked into a
benchmark protocol) is read by the run's own scan once, off the event loop, where the marked one is
refused on a dormant node. That one reading is reused when the root is admitted.
STORY: as an SDK caller, a prepared call in a form the cheap read cannot settle gets the answers a
marked one gets, and a call that holds no prepared input keeps every answer it gets today.
INVARIANT (dormant node): a site the scan finds, or a root it cannot read whole, is the dormant
``400``; a busy scan is the private ``503 internal_error`` with no ``Retry-After``. Both come before
the runner check, ``q`` validation, ``Prefer`` and the subscriber gate, and schedule nothing.
INVARIANT (enabled node): the same reading's refusal, an unreadable root or a busy scan, is answered
after every check an ordinary ``GET`` makes, where a marked root's own scan answers.
INVARIANT: one scan per request: the admission holds the reading made where the dormant node
refuses, never a second parse of ``q``.
INVARIANT: a proven-ordinary root is never scanned, so a busy scan never touches it.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest
import pytest_asyncio
from _fakes import FixedGate, RecordingJobRunner
from fastapi import FastAPI
from httpx import ASGITransport
from pydantic import SecretStr
from test_prepared_classify import MISSED, MISSED_REFUSED, ORDINARY, SCANNED_ORDINARY, UNREADABLE
from test_prepared_root_get_dormant import _assert_dormant
from test_prepared_root_get_refusals import GRANT, IDENTITY, READABLE, _Admitting, _Store
from test_root_target_limit import SECRET, T0, WINDOW_S, _token

from screamingface_engine.app import create_app
from screamingface_engine.config import Settings
from screamingface_engine.rest import prepared_get
from screamingface_engine.runs.prepared_admission import (
    AdmissionRefusal,
    AdmissionRefused,
    GetAdmission,
)
from screamingface_engine.runs.scan_pool import ScanPool
from screamingface_engine.testing import InMemoryEventStream
from screamingface_engine.world import gateway_endpoints
from screamingface_engine.world.gateway_endpoints import (
    PREPARED_ROOT_UNREADABLE,
    prepared_root_sources,
)
from screamingface_engine.world.prepared_marker import Marking, classify_root

pytestmark = pytest.mark.asyncio

TOPIC = "prepared-ambiguous-topic"
REFUSED = {**MISSED_REFUSED, **UNREADABLE}
_NO_RUNNER = "run scheduling is not configured (URL4_CLOUD_RUNNER)"
_NOT_STARTED = "the run could not be started"
_UNAVAILABLE = "a prepared input of this request is not available"


def _app(
    *,
    store: object = None,
    runner: RecordingJobRunner | None = None,
    no_runner: bool = False,
    subscriber: bool = True,
) -> FastAPI:
    app = create_app(
        Settings(
            jwt_secret=SECRET,
            iat_window_s=WINDOW_S,
            prepared_input_grant_key=SecretStr(GRANT),
            advertised_capabilities=["router-v1", "router-placement-v1"],
        ),
        stream=InMemoryEventStream(),
        job_runner=None if no_runner else runner or RecordingJobRunner(),
        clock=lambda: T0,
        interest=FixedGate(present=subscriber),
    )
    # WHY set after create_app: the test transport runs no lifespan, so nothing resets it.
    app.state.prepared_inputs = store
    return app


async def _get(app: FastAPI, q: str, **headers: str) -> httpx.Response:
    sent = {"URL4-Capability": _token(TOPIC), **headers}
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        return await c.get("/", params={"q": q}, headers=sent)


async def _send(app: FastAPI, q: str, **headers: str) -> int | str:
    """The status ``q`` is answered with, or the client's own refusal to send it."""
    try:
        return (await _get(app, q, **headers)).status_code
    except httpx.InvalidURL as exc:
        return str(exc)


def _scheduled(app: FastAPI) -> list[Any]:
    runner = app.state.job_runner
    return [] if runner is None else list(runner.scheduled)


def _assert_busy(resp: httpx.Response) -> None:
    """The private 503 a busy scan is: nothing was admitted, and no estimate to retry by."""
    assert resp.status_code == 503
    assert resp.headers["cache-control"] == "private, no-store"
    assert "retry-after" not in resp.headers
    body = resp.json()
    assert (body.get("code"), body["detail"]) == ("internal_error", _NOT_STARTED)


def _assert_no_runner(resp: httpx.Response) -> None:
    assert resp.status_code == 503
    assert resp.json()["detail"] == _NO_RUNNER


@pytest.fixture
def scans(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Each root the run's own carrier scan read during the test."""
    read: list[str] = []
    inspect = vars(gateway_endpoints)["inspect_execution_carriers"]

    def counted(expression: str, **options: object) -> object:
        read.append(expression)
        return inspect(expression, **options)

    monkeypatch.setitem(vars(gateway_endpoints), "inspect_execution_carriers", counted)
    return read


@pytest_asyncio.fixture
async def held() -> AsyncIterator[Callable[[FastAPI], None]]:
    """Hold the only slot of a one-slot pool on each app it is given, until the test ends."""
    release = threading.Event()
    pools: list[tuple[ScanPool, asyncio.Future[bool]]] = []

    def hold(app: FastAPI) -> None:
        pool = ScanPool(1)
        app.state.prepared_scan = pool
        pools.append((pool, asyncio.ensure_future(pool.run(lambda: release.wait(10)))))

    yield hold
    release.set()
    for pool, scan in pools:
        await scan
        pool.close()


async def _busy(app: FastAPI, held: Callable[[FastAPI], None]) -> None:
    held(app)
    # The held scan takes the one slot before its first await.
    await asyncio.sleep(0)
    assert app.state.prepared_scan.busy == 1


# --- a dormant node: the scan comes where the marked refusal does --------------------------------


@pytest.mark.parametrize("q", MISSED.values(), ids=MISSED.keys())
async def test_a_dormant_node_refuses_a_root_whose_scan_finds_a_prepared_input(q: str) -> None:
    _assert_dormant(await _get(_app(no_runner=True), q))
    app = _app(subscriber=False)

    resp = await _get(app, q, Prefer="respond-async")

    _assert_dormant(resp)
    assert _scheduled(app) == []


@pytest.mark.parametrize("q", REFUSED.values(), ids=REFUSED.keys())
async def test_a_dormant_node_refuses_a_root_its_scan_cannot_read(q: str) -> None:
    _assert_dormant(await _get(_app(no_runner=True), q))
    app = _app(subscriber=False)

    resp = await _get(app, q, Prefer="respond-async")

    _assert_dormant(resp)
    assert _scheduled(app) == []


@pytest.mark.parametrize("q", SCANNED_ORDINARY.values(), ids=SCANNED_ORDINARY.keys())
async def test_a_root_the_scan_reads_whole_with_no_site_keeps_its_answers(q: str) -> None:
    _assert_no_runner(await _get(_app(no_runner=True), q))
    assert (await _get(_app(subscriber=False), q, Prefer="respond-async")).status_code == 428
    app = _app()

    resp = await _get(app, q, Prefer="respond-async")

    assert resp.status_code == 202
    assert len(_scheduled(app)) == 1


@pytest.mark.parametrize("q", SCANNED_ORDINARY.values(), ids=SCANNED_ORDINARY.keys())
async def test_an_enabled_node_runs_such_a_root_as_an_ordinary_one(q: str) -> None:
    store = _Store()
    app = _app(store=store)

    resp = await _get(app, q, Prefer="respond-async")

    assert resp.status_code == 202
    assert len(_scheduled(app)) == 1
    assert store.calls == []


async def test_a_busy_scan_on_a_dormant_node_is_a_private_503_before_the_runner_check(
    held: Callable[[FastAPI], None],
) -> None:
    q = MISSED["bound answer intent"]
    app = _app(no_runner=True)
    await _busy(app, held)

    _assert_busy(await _get(app, q))


async def test_a_busy_scan_on_a_dormant_node_comes_before_the_subscriber_gate(
    held: Callable[[FastAPI], None],
) -> None:
    q = SCANNED_ORDINARY["inline Router"]
    app = _app(subscriber=False)
    await _busy(app, held)

    resp = await _get(app, q, Prefer="respond-async")

    _assert_busy(resp)
    assert _scheduled(app) == []


@pytest.mark.parametrize("q", ORDINARY.values(), ids=ORDINARY.keys())
async def test_a_proven_ordinary_root_is_never_scanned_so_a_busy_scan_never_touches_it(
    q: str, held: Callable[[FastAPI], None], scans: list[str]
) -> None:
    # WHY against its own answer: some of these are no valid GET (too long, unreadable q).
    free = _app()
    expected = await _send(free, q, Prefer="respond-async")
    app = _app()
    await _busy(app, held)

    answered = await _send(app, q, Prefer="respond-async")

    assert answered == expected
    assert len(_scheduled(app)) == len(_scheduled(free))
    assert scans == []


# --- an enabled node: the same reading, answered where a marked root's own scan is ---------------


@pytest.mark.parametrize("q", MISSED.values(), ids=MISSED.keys())
async def test_an_enabled_node_takes_such_a_prepared_root_on_to_the_runner_check(q: str) -> None:
    _assert_no_runner(await _get(_app(store=_Store(), no_runner=True), q))


@pytest.mark.parametrize("q", REFUSED.values(), ids=REFUSED.keys())
async def test_an_unreadable_root_on_an_enabled_node_is_refused_after_the_ordinary_checks(
    q: str,
) -> None:
    _assert_no_runner(await _get(_app(store=_Store(), no_runner=True), q))
    resp = await _get(_app(store=_Store(), subscriber=False), q, Prefer="respond-async")
    assert resp.status_code == 428
    store = _Store()
    app = _app(store=store, runner=_Admitting())

    # No identity header: the scan's refusal comes before the caller is read.
    resp = await _get(app, q, Prefer="respond-async")

    assert resp.status_code == 400
    assert "retry-after" not in resp.headers
    body = resp.json()
    assert (body["code"], body["detail"], body["permanent"]) == (
        "invalid_request",
        PREPARED_ROOT_UNREADABLE,
        True,
    )
    assert store.calls == []
    assert _scheduled(app) == []


async def test_a_busy_scan_on_an_enabled_node_is_answered_after_the_ordinary_checks(
    held: Callable[[FastAPI], None],
) -> None:
    q = MISSED["bound answer intent"]
    app = _app(store=_Store(), no_runner=True)
    await _busy(app, held)
    _assert_no_runner(await _get(app, q))
    store = _Store()
    app = _app(store=store, runner=_Admitting())
    await _busy(app, held)

    resp = await _get(app, q, Prefer="respond-async", **IDENTITY)

    _assert_busy(resp)
    assert store.calls == []
    assert _scheduled(app) == []


@pytest.mark.parametrize(
    "q", [MISSED["bound answer intent"], MISSED["medxpert start of a prepared Router"]]
)
async def test_the_admission_holds_the_one_reading_made_where_a_dormant_node_refuses(
    q: str, scans: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = prepared_root_sources(q)
    scans.clear()
    admitted: list[GetAdmission] = []

    async def admit(_store: object, _key: str, admission: GetAdmission, **_: object) -> None:
        admitted.append(admission)
        raise AdmissionRefused(AdmissionRefusal.INPUT_UNAVAILABLE)

    monkeypatch.setattr(prepared_get, "admit_get", admit)
    app = _app(store=_Store(), runner=_Admitting())

    resp = await _get(app, q, Prefer="respond-async", **IDENTITY)

    assert (resp.status_code, resp.json()["detail"]) == (400, _UNAVAILABLE)
    assert [admission.sources for admission in admitted] == [expected]
    assert scans == [q]


async def test_a_marked_root_is_still_scanned_once_at_its_admission(
    scans: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    q = READABLE
    assert classify_root(q) is Marking.PREPARED
    admitted: list[GetAdmission] = []

    async def admit(_store: object, _key: str, admission: GetAdmission, **_: object) -> None:
        admitted.append(admission)
        raise AdmissionRefused(AdmissionRefusal.INPUT_UNAVAILABLE)

    monkeypatch.setattr(prepared_get, "admit_get", admit)
    app = _app(store=_Store(), runner=_Admitting())

    await _get(app, q, Prefer="respond-async", **IDENTITY)

    assert len(admitted) == 1
    assert scans == [q]
