"""The capability gate of a Router replay and re-grade from a pinned cache (C12).

FEATURE: the capability gate for the first authored sf.Router (root ``select="one"``, Unit 6). A
replay or re-grade of a Router runs from its frozen copy, so it needs ``router-v1`` and
``classify-frozen-copy-v1``. The Scoreboard and Benchmark reads that plan the replay come first;
the one fresh capability read comes before the run is registered.
STORY: as a researcher, a Router replay my Engine fleet cannot answer from the copy is refused
before it starts, and a Model replay pays no extra request.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from typing import Any

import httpx
import pytest
from _router_capability_fixtures import (
    CAPABILITIES,
    FROZEN_ID,
    ROUTER_ID,
    Engine,
    Port,
    Reached,
    document,
    linked,
    model,
    router,
    signature,
)
from _run_transport import AsyncPlaying
from test_leaderboards import SCORE_ID, SCOREBOARD_URL, _score_response
from test_reproduce import COPY
from url4 import RelExpr, expr, render, src, text

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.linking import _prepare_benchmark
from screamingface.errors import EngineCapabilityError, ReproductionError

LOOKUP = f"GET /v1/public/scores/by-pinned-cache/{COPY}"
PUBLIC = f"GET /v1/public/scores/{SCORE_ID}"
DRACO = "GET /v1/benchmarks/draco"
_OLD, _NEW = "old-revision", "new-revision"
_BOTH = (ROUTER_ID, FROZEN_ID)
_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])


def _draco(revision: str) -> str:
    """A one-Case Benchmark url4 that names its revision, as the Engine's protocol does."""

    return render(
        expr(
            src(
                RelExpr(
                    path=f"/benchmarks/draco/{revision}/cases",
                    context="question",
                    intent=text("$candidate"),
                ),
                name="answer",
                weight=0.0,
            ),
            intent=text("aggregate:1"),
        )
    )


def _published(recipe: sf.Recipe) -> str:
    """The evaluation url4 a score keeps: the old revision bound to the compiled Candidate."""

    return _prepare_benchmark(_draco(_OLD)).bind(compile_candidate(recipe).url4).url4


class _Engine(Engine):
    """The Engine, also serving the current DRACO revision a re-grade rebuilds on."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path != "/v1/benchmarks/draco":
            return super().__call__(request)
        self.log.append(f"{request.method} {request.url.path}")
        body = {
            "schema": "screamingface.benchmark.v1",
            "id": "draco",
            "title": "DRACO",
            "description": "Fixture DRACO Benchmark.",
            "revision": _NEW,
            "case_count": 1,
            "selected_case_count": 1,
            "url4": _draco(_NEW),
            "regradable_from": [_OLD],
        }
        return httpx.Response(200, json=body)


def _board(log: list[str], served: dict[str, dict[str, object]]) -> httpx.MockTransport:
    """The Scoreboard: logs each read into the Engine's log; 404 for a score it does not hold."""

    def answer(request: httpx.Request) -> httpx.Response:
        line = f"{request.method} {request.url.path}"
        log.append(line)
        if line in served:
            return httpx.Response(200, json=served[line])
        return httpx.Response(404, json={"detail": "not found"})

    return httpx.MockTransport(answer)


def _lookup(url4: str) -> dict[str, object]:
    return {
        "score_id": SCORE_ID,
        "benchmark_id": "draco",
        "benchmark_revision": _OLD,
        "url4_expression": url4,
        "answer_seed": 7,
        "score": 1.0,
        "total_questions": 1,
        "capture_status": "complete",
    }


def _source(url4: str) -> dict[str, object]:
    return {
        **_score_response(),
        "url4_expression": url4,
        "total_questions": 1,
        "benchmark_revision": _OLD,
        "frozen_copy_id": COPY,
        "capture_status": "complete",
        "answer_seed": 7,
    }


def _options(engine: Engine, served: dict[str, dict[str, object]]) -> dict[str, Any]:
    return {
        "engine_url": "http://engine.test",
        "http_transport": httpx.MockTransport(engine),
        "scoreboard_url": SCOREBOARD_URL,
        "scoreboard_transport": _board(engine.log, served),
    }


@dataclass(frozen=True, slots=True)
class _Form:
    """One replay form: what the Scoreboard serves, the url4 passed, and the planning reads."""

    served: dict[str, dict[str, object]]
    url4: str | None
    planning: tuple[str, ...]
    regrade: bool = False


def _forms(recipe: sf.Recipe) -> dict[str, _Form]:
    """A capture never submitted (S4) names its url4; a published score or a re-grade need not."""

    return {
        "unsubmitted-capture": _Form({}, linked(recipe), (LOOKUP,)),
        "published-score": _Form({LOOKUP: _lookup(linked(recipe))}, None, (LOOKUP,)),
        "regrade": _Form(
            {PUBLIC: _source(_published(recipe))}, None, (PUBLIC, DRACO), regrade=True
        ),
    }


def _partial(form: _Form) -> _Form:
    """The same form whose published capture is partial, so no replay can be judged (Q14)."""

    served = {line: {**body, "capture_status": "partial"} for line, body in form.served.items()}
    return replace(form, served=served)


def _outcome(engine: Engine, form: _Form, *, asynchronous: bool) -> object:
    """The replay's (or re-grade's) refusal, or `Reached` where the run would be registered."""

    if asynchronous:
        return asyncio.run(_async_outcome(engine, form))
    options = _options(engine, form.served)
    with sf.Client(**options, run_transport=Port(engine.log)) as client:
        try:
            return (
                client.regrade(SCORE_ID, progress=False)
                if form.regrade
                else client.evaluate(pinned_cache=COPY, url4=form.url4, progress=False)
            )
        except (Reached, sf.ScreamingFaceError) as exc:
            return exc


async def _async_outcome(engine: Engine, form: _Form) -> object:
    options = _options(engine, form.served)
    async with sf.AsyncClient(**options, run_transport=AsyncPlaying(Port(engine.log))) as client:
        try:
            return await (
                client.regrade(SCORE_ID, progress=False)
                if form.regrade
                else client.evaluate(pinned_cache=COPY, url4=form.url4, progress=False)
            )
        except (Reached, sf.ScreamingFaceError) as exc:
            return exc


# --- the replay forms: a capture never submitted, a published score, a re-grade -----------------


_FORMS = pytest.mark.parametrize("form", ["unsubmitted-capture", "published-score", "regrade"])


@_TWINS
@_FORMS
@pytest.mark.parametrize(
    ("advertised", "missing"),
    [((), [FROZEN_ID, ROUTER_ID]), ((ROUTER_ID,), [FROZEN_ID]), ((FROZEN_ID,), [ROUTER_ID])],
    ids=["none", "base-only", "dependent-only"],
)
def test_a_router_replay_missing_an_id_stops_after_planning_and_before_registration(
    asynchronous: bool, form: str, advertised: tuple[str, ...], missing: list[str]
) -> None:
    replay = _forms(router())[form]
    engine = _Engine(document(*advertised))

    refused = _outcome(engine, replay, asynchronous=asynchronous)

    assert isinstance(refused, EngineCapabilityError), refused
    assert refused.details == {"path": "/v1/capabilities", "missing": missing}
    assert engine.log == [*replay.planning, CAPABILITIES]


@_TWINS
@_FORMS
def test_a_router_replay_with_both_ids_reaches_registration_after_one_read(
    asynchronous: bool, form: str
) -> None:
    replay = _forms(router())[form]
    engine = _Engine(document(*_BOTH))

    reached = _outcome(engine, replay, asynchronous=asynchronous)

    assert isinstance(reached, Reached), reached
    assert engine.log == [*replay.planning, CAPABILITIES, "register"]


@_TWINS
@pytest.mark.parametrize(
    "answer",
    [lambda: httpx.Response(404), lambda: httpx.Response(401), lambda: httpx.ConnectError("x")],
    ids=["404", "401", "offline"],
)
def test_a_failed_discovery_stops_a_router_replay_with_the_readers_refusal(
    asynchronous: bool, answer: Any
) -> None:
    replay = _forms(router())["unsubmitted-capture"]
    engine = _Engine(answer())
    direct = sf.Client(**_options(_Engine(answer()), {}))
    with direct, pytest.raises(sf.ScreamingFaceError) as expected:
        direct._capabilities.require(frozenset(_BOTH))

    refused = _outcome(engine, replay, asynchronous=asynchronous)

    assert isinstance(refused, sf.ScreamingFaceError), refused
    assert signature(refused) == signature(expected.value)
    assert engine.log == [*replay.planning, CAPABILITIES]


@_TWINS
@pytest.mark.parametrize(
    ("form", "reads"), [("published-score", (LOOKUP,)), ("regrade", (PUBLIC,))]
)
def test_a_partial_router_capture_is_refused_before_any_capability_read(
    asynchronous: bool, form: str, reads: tuple[str, ...]
) -> None:
    # WHY both IDs advertised: a capability read placed before the capture check would pass
    # and show in the log, so the order is what this row asserts.
    replay = _partial(_forms(router())[form])
    engine = _Engine(document(*_BOTH))

    refused = _outcome(engine, replay, asynchronous=asynchronous)

    assert isinstance(refused, ReproductionError), refused
    assert refused.code == "not_reproducible"
    assert refused.reproduction is not None and refused.reproduction.reason == "partial"
    assert engine.log == list(reads)


@_TWINS
@_FORMS
def test_a_model_replay_makes_no_capability_request(asynchronous: bool, form: str) -> None:
    replay = _forms(model())[form]
    engine = _Engine()

    reached = _outcome(engine, replay, asynchronous=asynchronous)

    assert isinstance(reached, Reached), reached
    assert engine.log == [*replay.planning, "register"]
