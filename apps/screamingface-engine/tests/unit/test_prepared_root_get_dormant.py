"""A prepared root ``GET /?q=`` on a node that serves no prepared Router inputs (C14).

FEATURE: Router Recipe extension, Unit 6 prepared inputs. A root ``q`` that names a prepared input
by reference is refused with one fixed ``400 invalid_request`` when the node has no prepared input
store: local, Runs off, or the capability never advertised.
STORY: as an SDK caller on such a node, my prepared call is refused before it ran, with an answer
that says nothing about my input, rather than a may-have-run ``503`` or ``428``.

INVARIANT: the refusal comes after authentication, the selector refusal and the target limit, and
before the runner check, ``q`` validation, ``Prefer``, the subscriber gate and the header reads; it
schedules nothing and carries the private cache headers and no ``Retry-After``.
INVARIANT: a ``GET`` that names no prepared input keeps every answer it gets today, and an enabled
node takes a prepared ``GET`` on to the same prerequisites as any other.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from _fakes import FixedGate, RecordingJobRunner
from fastapi import FastAPI
from httpx import ASGITransport
from test_prepared_marker import MARKED, QUESTION_CALL, UNMARKED, broken_claim, nested
from test_root_target_limit import SECRET, T0, WINDOW_S, _token
from test_router_prepared_executor import _DEFINITION_REF, _body, _inline, _prepared

from screamingface_engine.app import create_app
from screamingface_engine.config import Settings
from screamingface_engine.rest.router_inputs import DORMANT_DETAIL
from screamingface_engine.testing import InMemoryEventStream

PROBLEM = "application/problem+json"
TOPIC = "prepared-dormant-topic"
# WHY one oversized pad: the target limit counts `path?query`, so this q is over it with any marker.
_PAD = "a" * 16_384


def _app(*, runner: bool = True, subscriber: bool = False, store: object = None) -> FastAPI:
    app = create_app(
        Settings(
            jwt_secret=SECRET,
            iat_window_s=WINDOW_S,
            advertised_capabilities=["router-v1", "router-placement-v1"],
        ),
        stream=InMemoryEventStream(),
        job_runner=RecordingJobRunner() if runner else None,
        clock=lambda: T0,
        interest=FixedGate(present=subscriber),
    )
    # WHY set after create_app: the test transport runs no lifespan, so nothing resets it.
    app.state.prepared_inputs = store
    return app


def _scheduled(app: FastAPI) -> list[Any]:
    runner = app.state.job_runner
    return [] if runner is None else list(runner.scheduled)


async def _get(app: FastAPI, q: str | None, **headers: str) -> httpx.Response:
    sent = {"URL4-Capability": _token(TOPIC), **headers}
    params = {} if q is None else {"q": q}
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        return await c.get("/", params=params, headers=sent)


def _assert_dormant(resp: httpx.Response) -> None:
    assert resp.status_code == 400
    assert resp.headers["content-type"] == PROBLEM
    assert resp.headers["cache-control"] == "private, no-store"
    assert resp.headers["vary"] == "X-User-Email"
    assert "retry-after" not in resp.headers
    body = resp.json()
    assert (body["status"], body["code"], body["detail"]) == (
        400,
        "invalid_request",
        DORMANT_DETAIL,
    )


PREPARED = {
    "question": _prepared(_body()),
    "definition": _inline(_body(_DEFINITION_REF)),
    "both": _prepared(_body(_DEFINITION_REF)),
    "broken definition claim": _inline(_body(broken_claim())),
    "escaped definition claim": MARKED["json-escaped schema"],
    "unparseable": MARKED["unparseable root"],
    # WHY these depths: each percent-encoded target stays within the target limit, and 1,000
    # braces is past the depth (about 500) where a url4 parse stops with a RecursionError.
    "deep parentheses": "(" * 2000 + QUESTION_CALL + ")" * 2000,
    # WHY ten: the deepest answer intent a percent-encoded target holds; past the depth of eight
    # the lexical read once stopped at.
    "question call ten intents down": nested(QUESTION_CALL, 10),
}
ORDINARY = {
    "prose in the inline question": UNMARKED["prose in the inline question"],
    "prose in a model prompt": UNMARKED["prose in a model prompt"],
    "deep braces": "{a: " * 1000 + "1" + "}" * 1000,
    "a prompt nine intents down": nested(UNMARKED["prose in a model prompt"], 9),
}


# --- the refusal and what it wins over ---------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("q", PREPARED.values(), ids=PREPARED.keys())
async def test_a_prepared_get_with_no_runner_gets_the_dormant_400_not_the_runner_503(
    q: str,
) -> None:
    app = _app(runner=False)

    _assert_dormant(await _get(app, q))


@pytest.mark.asyncio
@pytest.mark.parametrize("q", PREPARED.values(), ids=PREPARED.keys())
async def test_a_prepared_get_without_a_subscriber_gets_the_dormant_400_not_the_428(q: str) -> None:
    app = _app()

    resp = await _get(app, q, Prefer="respond-async")

    _assert_dormant(resp)
    assert _scheduled(app) == []


@pytest.mark.asyncio
async def test_the_dormant_400_wins_over_a_malformed_answer_seed_header() -> None:
    app = _app(subscriber=True)

    resp = await _get(app, PREPARED["question"], **{"X-Answer-Seed": "not-a-number"})

    _assert_dormant(resp)
    assert _scheduled(app) == []


@pytest.mark.asyncio
async def test_a_sync_prepared_get_with_a_subscriber_is_refused_before_scheduling() -> None:
    app = _app(subscriber=True)

    resp = await _get(app, PREPARED["both"])

    _assert_dormant(resp)
    assert _scheduled(app) == []


# --- what still comes first ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_authentication_comes_before_the_dormant_400() -> None:
    app = _app(runner=False)
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        resp = await c.get("/", params={"q": PREPARED["question"]})

    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_the_selector_refusal_comes_before_the_dormant_400() -> None:
    app = _app(runner=False)

    resp = await _get(app, PREPARED["question"], **{"X-Profile": "fast"})

    assert resp.status_code == 400
    assert resp.json()["code"] == "x_profile_unsupported"


@pytest.mark.asyncio
async def test_the_target_limit_comes_before_the_dormant_400() -> None:
    app = _app(runner=False)

    resp = await _get(app, PREPARED["question"] + _PAD)

    assert resp.status_code == 414
    assert resp.json()["code"] == "uri_too_long"


# --- what does not change ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_inline_get_with_no_runner_keeps_the_runner_503() -> None:
    resp = await _get(_app(runner=False), _inline(_body()))

    assert resp.status_code == 503


@pytest.mark.asyncio
async def test_a_get_with_no_q_and_no_runner_keeps_the_runner_503_first() -> None:
    resp = await _get(_app(runner=False), None)

    assert resp.status_code == 503


@pytest.mark.asyncio
async def test_an_inline_get_without_a_subscriber_keeps_the_428() -> None:
    app = _app()

    resp = await _get(app, _inline(_body()), Prefer="respond-async")

    assert resp.status_code == 428
    assert _scheduled(app) == []


@pytest.mark.asyncio
async def test_an_inline_get_with_a_subscriber_is_scheduled_as_today() -> None:
    app = _app(subscriber=True)

    resp = await _get(app, _inline(_body()), Prefer="respond-async")

    assert resp.status_code == 202
    assert len(_scheduled(app)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("q", ORDINARY.values(), ids=ORDINARY.keys())
async def test_a_get_that_only_spells_a_marker_keeps_its_answers(q: str) -> None:
    assert (await _get(_app(runner=False), q)).status_code == 503
    assert (await _get(_app(), q, Prefer="respond-async")).status_code == 428
    app = _app(subscriber=True)

    resp = await _get(app, q, Prefer="respond-async")

    assert resp.status_code == 202
    assert len(_scheduled(app)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("q", PREPARED.values(), ids=PREPARED.keys())
async def test_an_enabled_node_takes_a_prepared_get_on_to_the_runner_check(q: str) -> None:
    resp = await _get(_app(runner=False, store=object()), q)

    assert resp.status_code == 503
