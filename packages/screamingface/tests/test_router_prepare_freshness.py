"""A Router bound to a prepared Vote definition revalidates the catalog it pins (C14).

FEATURE: Unit 6 prepared Router inputs. A Vote's definition pins the Engine's operator catalog,
and preparing it reads the catalog fresh, which warms the Client's copy for its max-age. A later
submission of the bound Router on the same Client (an evaluation, after its benchmark, or a chat
call or endpoint) reads the catalog again, conditionally, before it compiles and compares the
revision, so a catalog that changed meanwhile is refused before anything is spent.
STORY: as a benchmark author, a Vote definition that no longer matches what I prepared is refused
on my machine, even when I prepared it a moment ago on the same Client.
INVARIANT: an unbound reducer or Vote evaluation still reuses the warm copy within its max-age,
and a ``304`` is accepted only for a conditional read backed by a cached ``ETag``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from _chat_engine import ok
from _prepared_input_fixtures import (
    INPUT_REF_ID,
    INPUTS_PREFIX,
    MODES,
    OPERATORS,
    PUT_DEFINITION,
    Inputs,
    async_client,
    client,
    operator_catalog,
    prepare,
    quiet_retries,
    receipt,
)
from _router_capability_fixtures import (
    BENCHMARK,
    CAPABILITIES,
    ENGINE_URL,
    ROUTER_ID,
    Reached,
    document,
    router,
)
from _run_transport import AsyncPlaying
from test_reducer_operator_catalog import _async, _Clock, _Engine, _sync
from test_router_capability_chat import CHAT, _async_call, _sync_call
from test_router_prepare_registered import Recording, VoteEngine, routes_of
from test_router_subset_vote_metadata import vote_router

import screamingface as sf


@pytest.fixture(autouse=True)
def _quiet(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    return quiet_retries(monkeypatch)


def drifted() -> httpx.Response:
    """The Engine's catalog once its ``last_line`` extract operator moved to version 2."""

    newer = operator_catalog(etag='"v2"')
    body = newer.json()
    for row in body["data"]:
        if row["name"] == "last_line":
            row.update(id="last_line@2", version=2)
    return httpx.Response(200, json=body, headers=dict(newer.headers))


class SameClient(VoteEngine):
    """The Vote evaluation Engine that also stores prepared inputs and answers each catalog read
    in turn, keeping the ``If-None-Match`` each one sent."""

    def __init__(self, catalogs: tuple[httpx.Response, ...], routes: list[str]) -> None:
        ready = document(ROUTER_ID, INPUT_REF_ID)
        super().__init__(catalogs[0], routes, ready, ready)
        self.catalogs = list(catalogs)
        self.conditions: list[str | None] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "PUT" and path.startswith(INPUTS_PREFIX):
            kind = path.removeprefix(INPUTS_PREFIX).split("/")[0]
            self.log.append(f"PUT {kind}")
            return receipt(kind, request.content)
        if path == "/v1/operators":
            self.conditions.append(request.headers.get("if-none-match"))
            self.catalog = self.catalogs.pop(0)
        return super().__call__(request)


def evaluated(engine: SameClient, mode: str, *, bind: bool = True) -> tuple[object, Recording]:
    """Prepare the Vote Router on one Client, then evaluate it there, bound or not."""

    authored = vote_router()
    port = Recording(engine.log)
    transport = httpx.MockTransport(engine)

    async def run_async() -> object:
        async with sf.AsyncClient(
            engine_url=ENGINE_URL, http_transport=transport, run_transport=AsyncPlaying(port)
        ) as session:
            ref = await session.prepare_router_definition(authored)
            value = authored.with_prepared_definition(ref) if bind else authored
            return await session.evaluate(value, benchmark="fixture", progress=False)

    def run_sync() -> object:
        with sf.Client(engine_url=ENGINE_URL, http_transport=transport, run_transport=port) as s:
            ref = s.prepare_router_definition(authored)
            value = authored.with_prepared_definition(ref) if bind else authored
            return s.evaluate(value, benchmark="fixture", progress=False)

    call: Callable[[], object] = (lambda: asyncio.run(run_async())) if mode == "async" else run_sync
    try:
        return call(), port
    except (Reached, sf.ScreamingFaceError) as raised:
        return raised, port


def after_put(log: list[str]) -> list[str]:
    return log[log.index(PUT_DEFINITION) + 1 :]


def _assert_drift(outcome: object) -> None:
    assert isinstance(outcome, sf.PlanningError), outcome
    assert (outcome.code, outcome.permanent, outcome.details) == (
        "invalid_request",
        True,
        {"field": "definition"},
    )


@MODES
def test_a_same_client_bound_vote_evaluation_refuses_a_definition_that_drifted(mode: str) -> None:
    engine = SameClient((operator_catalog(), drifted()), routes_of(vote_router()))

    outcome, port = evaluated(engine, mode)

    _assert_drift(outcome)
    assert after_put(engine.log) == [BENCHMARK, OPERATORS]
    assert engine.conditions == [None, '"v1"']
    assert port.candidates == ()


@MODES
def test_a_same_client_bound_vote_evaluation_revalidates_then_registers_by_reference(
    mode: str,
) -> None:
    engine = SameClient((operator_catalog(), operator_catalog(304)), routes_of(vote_router()))
    engine._answers[1] = document(ROUTER_ID, INPUT_REF_ID, "router-placement-v1")

    outcome, port = evaluated(engine, mode)

    assert isinstance(outcome, Reached), outcome
    assert after_put(engine.log)[:3] == [BENCHMARK, OPERATORS, CAPABILITIES]
    assert engine.conditions == [None, '"v1"']
    (registered,) = port.candidates
    assert '"definition_ref"' in registered.url4


@MODES
def test_an_unbound_vote_evaluation_after_preparing_reuses_the_warm_catalog(mode: str) -> None:
    engine = SameClient((operator_catalog(),), routes_of(vote_router()))
    engine._answers[1] = document(ROUTER_ID, INPUT_REF_ID, "router-placement-v1")

    outcome, _ = evaluated(engine, mode, bind=False)

    assert isinstance(outcome, Reached), outcome
    assert engine.log.count(OPERATORS) == 1
    assert after_put(engine.log)[:2] == [BENCHMARK, CAPABILITIES]


def mixed(engine: SameClient, mode: str) -> object:
    """Prepare a Vote Router and a Router with no Vote on one Client, then evaluate the Vote
    unbound beside the other bound to its prepared definition."""

    vote, plain = vote_router(name="voted"), router()
    port = Recording(engine.log)
    transport = httpx.MockTransport(engine)

    async def run_async() -> object:
        async with sf.AsyncClient(
            engine_url=ENGINE_URL, http_transport=transport, run_transport=AsyncPlaying(port)
        ) as session:
            await session.prepare_router_definition(vote)
            bound = plain.with_prepared_definition(await session.prepare_router_definition(plain))
            return await session.evaluate([vote, bound], benchmark="fixture", progress=False)

    def run_sync() -> object:
        with sf.Client(engine_url=ENGINE_URL, http_transport=transport, run_transport=port) as s:
            s.prepare_router_definition(vote)
            bound = plain.with_prepared_definition(s.prepare_router_definition(plain))
            return s.evaluate([vote, bound], benchmark="fixture", progress=False)

    try:
        return asyncio.run(run_async()) if mode == "async" else run_sync()
    except (Reached, sf.ScreamingFaceError) as raised:
        return raised


@MODES
def test_a_bound_router_with_no_vote_leaves_the_warm_catalog_to_an_unbound_vote(mode: str) -> None:
    # INVARIANT: only a bound Vote pins the catalog. A bound Router with no Vote has no catalog to
    # revalidate, so an unbound Vote in the same evaluation reuses the warm copy within max-age.
    routes = [*routes_of(vote_router()), *routes_of(router())]
    engine = SameClient((operator_catalog(), operator_catalog(304)), routes)
    engine._answers.append(document(ROUTER_ID, INPUT_REF_ID, "router-placement-v1"))

    outcome = mixed(engine, mode)

    assert isinstance(outcome, Reached), outcome
    assert engine.log.count(OPERATORS) == 1
    assert engine.conditions == [None]


class _ChatInputs(Inputs):
    """The prepared-input Engine fake that also answers ``POST /v1/chat/completions``."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/chat/completions":
            self.log.append(CHAT)
            return ok(request)
        return super().__call__(request)


def chatted(engine: _ChatInputs, mode: str, asynchronous: bool) -> object:
    """Prepare the Vote Router on one Client, then chat with it bound (or hand it out)."""

    authored = vote_router()

    async def run_async() -> object:
        async with async_client(engine) as session:
            ref = await session.prepare_router_definition(authored)
            return await _async_call(session, authored.with_prepared_definition(ref), mode)

    def run_sync() -> object:
        with client(engine) as session:
            ref = session.prepare_router_definition(authored)
            return _sync_call(session, authored.with_prepared_definition(ref), mode)

    try:
        return asyncio.run(run_async()) if asynchronous else run_sync()
    except sf.ScreamingFaceError as raised:
        return raised


_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_CHAT_MODES = pytest.mark.parametrize("mode", ["create", "endpoint"])


@_TWINS
@_CHAT_MODES
def test_a_same_client_bound_vote_chat_refuses_a_definition_that_drifted(
    asynchronous: bool, mode: str
) -> None:
    engine = _ChatInputs(operators=(operator_catalog(), drifted()))

    outcome = chatted(engine, mode, asynchronous)

    _assert_drift(outcome)
    assert after_put(engine.log) == [OPERATORS]
    assert engine.requests[-1].headers.get("if-none-match") == '"v1"'


@_TWINS
@_CHAT_MODES
def test_a_same_client_bound_vote_chat_revalidates_then_sends(
    asynchronous: bool, mode: str
) -> None:
    catalogs = (operator_catalog(), operator_catalog(304))
    both = document(ROUTER_ID, INPUT_REF_ID, "router-placement-v1")
    engine = _ChatInputs(operators=catalogs, capabilities=(document(ROUTER_ID, INPUT_REF_ID), both))

    outcome = chatted(engine, mode, asynchronous)

    assert not isinstance(outcome, Exception), outcome
    sent = [OPERATORS, CAPABILITIES] + ([] if mode == "endpoint" else [CHAT])
    assert after_put(engine.log) == sent
    (revalidated,) = [r for r in engine.requests if r.url.path == "/v1/operators"][1:]
    assert revalidated.headers.get("if-none-match") == '"v1"'


# --- a 304 is accepted only for a conditional read backed by a cached ETag ----------------------


def _uncached_then_304() -> _Engine:
    """A catalog sent with no ``ETag`` and no max-age, then a bare ``304``."""

    first = operator_catalog()
    headers = {"Cache-Control": "public, max-age=0, must-revalidate"}
    return _Engine(httpx.Response(200, json=first.json(), headers=headers), httpx.Response(304))


def _assert_contract_error(raised: BaseException, engine: _Engine) -> None:
    assert isinstance(raised, sf.PlanningError), raised
    assert (raised.code, raised.status, raised.permanent) == ("engine_contract_error", 304, True)
    assert "if-none-match" not in engine.requests[1].headers


@pytest.mark.parametrize("fresh", [False, True], ids=["expired", "fresh"])
def test_a_304_to_a_catalog_read_that_named_no_version_is_a_contract_error(fresh: bool) -> None:
    engine = _uncached_then_304()
    resource = _sync(engine, _Clock())
    resource.load()

    with pytest.raises(sf.PlanningError) as raised:
        resource.load(fresh=fresh)

    _assert_contract_error(raised.value, engine)


@pytest.mark.parametrize("fresh", [False, True], ids=["expired", "fresh"])
def test_an_async_304_to_a_catalog_read_that_named_no_version_is_a_contract_error(
    fresh: bool,
) -> None:
    engine = _uncached_then_304()
    resource = _async(engine, _Clock())

    async def run() -> Any:
        await resource.load()
        try:
            await resource.load(fresh=fresh)
        except sf.PlanningError as raised:
            return raised
        return None

    _assert_contract_error(asyncio.run(run()), engine)


# --- a 304 names the version the read sent, or none; an empty ETag names none ------------------
# INVARIANT: a 304 confirms the copy the read named. One naming another version contradicts the
# read, so it is refused and the kept copy is neither relabeled nor trusted under the new tag.


def _tagged(etag: str) -> httpx.Response:
    """The catalog sent with ``etag`` and no max-age, so every later read revalidates."""

    headers = {"ETag": etag, "Cache-Control": "public, max-age=0, must-revalidate"}
    return httpx.Response(200, json=operator_catalog().json(), headers=headers)


def _three_loads(engine: _Engine, asynchronous: bool) -> list[object]:
    """One catalog read, then two fresh ones; a refusal is kept as that read's result."""

    if asynchronous:
        resource = _async(engine, _Clock())

        async def run() -> list[object]:
            results: list[object] = []
            for fresh in (False, True, True):
                try:
                    results.append(await resource.load(fresh=fresh))
                except sf.PlanningError as raised:
                    results.append(raised)
            return results

        return asyncio.run(run())
    sync = _sync(engine, _Clock())
    results: list[object] = []
    for fresh in (False, True, True):
        try:
            results.append(sync.load(fresh=fresh))
        except sf.PlanningError as raised:
            results.append(raised)
    return results


def _sent_versions(engine: _Engine) -> list[str | None]:
    return [request.headers.get("if-none-match") for request in engine.requests]


def _assert_304_refused(outcome: object) -> None:
    assert isinstance(outcome, sf.PlanningError), outcome
    assert (outcome.code, outcome.status, outcome.permanent) == ("engine_contract_error", 304, True)


@_TWINS
@pytest.mark.parametrize("validator", ['"v2"', 'W/"v2"'], ids=["v2", "weak-v2"])
def test_a_304_naming_another_version_is_a_contract_error_and_keeps_the_copy(
    validator: str, asynchronous: bool
) -> None:
    engine = _Engine(
        _tagged('"v1"'), httpx.Response(304, headers={"ETag": validator}), httpx.Response(304)
    )

    first, refused, again = _three_loads(engine, asynchronous)

    _assert_304_refused(refused)
    assert _sent_versions(engine) == [None, '"v1"', '"v1"']
    assert again is first


@_TWINS
@pytest.mark.parametrize(
    "validator", ['"v1"', 'W/"v1"', "", " "], ids=["v1", "weak-v1", "empty", "blank"]
)
def test_a_304_naming_the_sent_version_or_none_keeps_the_copy_and_the_sent_tag(
    validator: str, asynchronous: bool
) -> None:
    engine = _Engine(
        _tagged('"v1"'), httpx.Response(304, headers={"ETag": validator}), httpx.Response(304)
    )

    first, second, third = _three_loads(engine, asynchronous)

    assert second is first
    assert third is first
    assert _sent_versions(engine) == [None, '"v1"', '"v1"']


@_TWINS
@pytest.mark.parametrize("blank", ["", " "], ids=["empty", "blank"])
def test_a_catalog_sent_with_an_empty_etag_names_no_version(blank: str, asynchronous: bool) -> None:
    engine = _Engine(_tagged(blank), httpx.Response(304), httpx.Response(304))

    first, refused, again = _three_loads(engine, asynchronous)

    assert not isinstance(first, Exception), first
    _assert_304_refused(refused)
    _assert_304_refused(again)
    assert _sent_versions(engine) == [None, None, None]


@MODES
def test_preparing_a_vote_again_refuses_a_304_naming_another_version(mode: str) -> None:
    engine = Inputs(operators=(operator_catalog(), operator_catalog(304, etag='"v2"')))
    vote = vote_router()

    outcome = prepare(engine, mode, "prepare_router_definition", vote, vote)

    _assert_304_refused(outcome)
    assert after_put(engine.log) == [OPERATORS]
    assert engine.requests[-1].headers.get("if-none-match") == '"v1"'


@MODES
def test_a_same_client_bound_vote_evaluation_refuses_a_304_naming_another_version(
    mode: str,
) -> None:
    catalogs = (operator_catalog(), operator_catalog(304, etag='"v2"'))
    engine = SameClient(catalogs, routes_of(vote_router()))

    outcome, port = evaluated(engine, mode)

    _assert_304_refused(outcome)
    assert after_put(engine.log) == [BENCHMARK, OPERATORS]
    assert engine.conditions == [None, '"v1"']
    assert port.candidates == ()
