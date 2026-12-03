"""The capability gate of a Router evaluation (C12): Recipe and linked raw url4, sync and async.

FEATURE: the capability gate for the first authored sf.Router (root ``select="one"``, Unit 6). A
submission with a Router reads ``GET /v1/capabilities`` once, fresh, after it compiled or decoded
locally and before the Model listing, the operator catalog, the mint and registration. A Router
needs ``router-v1``; a captured one needs ``classify-frozen-copy-v1`` as well.
STORY: as a researcher, a Router my Engine fleet cannot run is refused before it costs anything,
and a Model or Gate evaluation pays no extra request.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from typing import Any

import httpx
import pytest
from _router_capability_fixtures import (
    BENCHMARK,
    CAPABILITIES,
    FROZEN_ID,
    MODELS,
    ROUTER_ID,
    Engine,
    Port,
    Reached,
    async_client,
    client,
    document,
    gate,
    linked,
    model,
    router,
    signature,
)
from _run_transport import AsyncPlaying

import screamingface as sf
import screamingface._evaluation.runner as runner
from screamingface.errors import EngineCapabilityError

_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_BOTH = (ROUTER_ID, FROZEN_ID)


def _submitted(engine: Engine, submissions: list[dict[str, Any]], *, asynchronous: bool) -> list:
    """Each submission's outcome through one Client: a refusal, or `Reached` at registration."""

    if asynchronous:
        return asyncio.run(_submitted_async(engine, submissions))
    outcomes: list[object] = []
    with client(engine) as sync_client:
        for submission in submissions:
            try:
                outcomes.append(sync_client.evaluate(progress=False, **submission))
            except (Reached, sf.ScreamingFaceError) as exc:
                outcomes.append(exc)
    return outcomes


async def _submitted_async(engine: Engine, submissions: list[dict[str, Any]]) -> list:
    outcomes: list[object] = []
    async with async_client(engine) as aclient:
        for submission in submissions:
            try:
                outcomes.append(await aclient.evaluate(progress=False, **submission))
            except (Reached, sf.ScreamingFaceError) as exc:
                outcomes.append(exc)
    return outcomes


def _recipe(*, capture: bool = False, detach: bool = False) -> dict[str, Any]:
    return {"candidates": router(), "benchmark": "fixture", "capture": capture, "detach": detach}


def _raw(*, capture: bool = False, detach: bool = False) -> dict[str, Any]:
    return {"candidates": linked(router()), "capture": capture, "detach": detach}


def _missing(refused: object) -> object:
    """The IDs a capability refusal names; any other outcome fails the test."""

    assert isinstance(refused, EngineCapabilityError), refused
    assert isinstance(refused.details, Mapping)
    assert refused.details["path"] == "/v1/capabilities"
    return refused.details["missing"]


# --- the required-ID matrix ----------------------------------------------------------------------

_MATRIX = pytest.mark.parametrize(
    ("capture", "advertised", "missing"),
    [
        (False, (), [ROUTER_ID]),
        (False, (FROZEN_ID,), [ROUTER_ID]),
        (True, (), [FROZEN_ID, ROUTER_ID]),
        (True, (ROUTER_ID,), [FROZEN_ID]),
    ],
    ids=["none", "dependent-only", "capture-none", "capture-base-only"],
)


@_TWINS
@_MATRIX
def test_a_recipe_router_missing_an_id_stops_after_compiling_and_before_the_model_listing(
    asynchronous: bool, capture: bool, advertised: tuple[str, ...], missing: list[str]
) -> None:
    engine = Engine(document(*advertised))

    (refused,) = _submitted(engine, [_recipe(capture=capture)], asynchronous=asynchronous)

    assert _missing(refused) == missing
    assert engine.log == [BENCHMARK, CAPABILITIES]


@_TWINS
@_MATRIX
def test_a_raw_router_url4_missing_an_id_stops_before_the_operator_catalog_and_registration(
    asynchronous: bool, capture: bool, advertised: tuple[str, ...], missing: list[str]
) -> None:
    engine = Engine(document(*advertised))

    (refused,) = _submitted(engine, [_raw(capture=capture)], asynchronous=asynchronous)

    assert _missing(refused) == missing
    assert engine.log == [CAPABILITIES]


@_TWINS
@pytest.mark.parametrize(
    ("capture", "advertised"),
    [(False, (ROUTER_ID,)), (True, _BOTH), (False, (*_BOTH, "e4c-branch-v1"))],
    ids=["base", "capture-both", "unknown-id-ignored"],
)
def test_the_advertised_ids_let_a_recipe_router_reach_registration_after_one_read(
    asynchronous: bool, capture: bool, advertised: tuple[str, ...]
) -> None:
    engine = Engine(document(*advertised))

    (reached,) = _submitted(engine, [_recipe(capture=capture)], asynchronous=asynchronous)

    assert isinstance(reached, Reached)
    assert engine.log[:3] == [BENCHMARK, CAPABILITIES, MODELS]
    assert engine.log.count(CAPABILITIES) == 1
    assert engine.log[-1] == "register"


@_TWINS
@pytest.mark.parametrize(("capture", "advertised"), [(False, (ROUTER_ID,)), (True, _BOTH)])
def test_the_advertised_ids_let_a_raw_router_url4_reach_registration_after_one_read(
    asynchronous: bool, capture: bool, advertised: tuple[str, ...]
) -> None:
    engine = Engine(document(*advertised))

    (reached,) = _submitted(engine, [_raw(capture=capture)], asynchronous=asynchronous)

    assert isinstance(reached, Reached)
    assert engine.log == [CAPABILITIES, "register"]


@_TWINS
@pytest.mark.parametrize("raw", [False, True], ids=["recipe", "raw-url4"])
def test_a_detached_router_is_checked_before_its_detached_registration(
    asynchronous: bool, raw: bool
) -> None:
    submission = _raw(detach=True) if raw else _recipe(detach=True)
    refused_engine = Engine(document())
    passed_engine = Engine(document(ROUTER_ID))

    (refused,) = _submitted(refused_engine, [submission], asynchronous=asynchronous)
    (reached,) = _submitted(passed_engine, [submission], asynchronous=asynchronous)

    assert _missing(refused) == [ROUTER_ID]
    assert "register detached" not in refused_engine.log
    assert isinstance(reached, Reached)
    assert passed_engine.log[-1] == "register detached"
    assert passed_engine.log.count(CAPABILITIES) == 1


@_TWINS
def test_a_router_beside_a_model_needs_the_id_for_the_whole_submission(asynchronous: bool) -> None:
    engine = Engine(document())
    submission = {"candidates": [model(), router()], "benchmark": "fixture"}

    (refused,) = _submitted(engine, [submission], asynchronous=asynchronous)

    assert _missing(refused) == [ROUTER_ID]
    assert engine.log == [BENCHMARK, CAPABILITIES]


# --- one fresh read per submission ---------------------------------------------------------------


@_TWINS
def test_each_submission_reads_afresh_and_a_withdrawn_id_refuses_the_next(
    asynchronous: bool,
) -> None:
    engine = Engine(document(ROUTER_ID), document(), document(*_BOTH), document(ROUTER_ID))
    submissions = [_recipe(), _recipe(), _raw(capture=True), _raw(capture=True)]

    first, second, third, fourth = _submitted(engine, submissions, asynchronous=asynchronous)

    assert isinstance(first, Reached) and isinstance(third, Reached)
    assert _missing(second) == [ROUTER_ID]
    assert _missing(fourth) == [FROZEN_ID]
    assert engine.log.count(CAPABILITIES) == 4
    assert engine.log.count("register") == 2
    assert engine.log[-1] == CAPABILITIES


# --- a failed discovery keeps the reader's own diagnostic and stops before registration ----------

_UNSORTED = {
    "object": "engine_capabilities",
    "contract": "engine-capabilities-v1",
    "capabilities": [ROUTER_ID, FROZEN_ID],
}
_DISCOVERY = pytest.mark.parametrize(
    "answer",
    [
        lambda: httpx.Response(200, content=b"{not json"),
        lambda: httpx.Response(200, json={"object": "engine_capabilities", "capabilities": []}),
        lambda: httpx.Response(200, json=_UNSORTED),
        lambda: httpx.Response(404),
        lambda: httpx.Response(401),
        lambda: httpx.Response(403),
        lambda: httpx.Response(503),
        lambda: httpx.ConnectError("refused"),
    ],
    ids=["not-json", "open-object", "unsorted", "404", "401", "403", "503", "offline"],
)


def _reader_refusal(answer: Callable[[], httpx.Response | Exception]) -> BaseException:
    """The refusal the Client's reader gives for this answer when it is asked directly."""

    with client(Engine(answer())) as sync_client, pytest.raises(sf.ScreamingFaceError) as caught:
        sync_client._capabilities.require(frozenset({ROUTER_ID}))
    return caught.value


@_TWINS
@_DISCOVERY
@pytest.mark.parametrize("raw", [False, True], ids=["recipe", "raw-url4"])
def test_a_failed_discovery_is_the_readers_refusal_before_any_registration(
    asynchronous: bool, answer: Callable[[], httpx.Response | Exception], raw: bool
) -> None:
    engine = Engine(answer())

    (refused,) = _submitted(engine, [_raw() if raw else _recipe()], asynchronous=asynchronous)

    assert isinstance(refused, sf.ScreamingFaceError)
    assert signature(refused) == signature(_reader_refusal(answer))
    assert engine.log == ([CAPABILITIES] if raw else [BENCHMARK, CAPABILITIES])


# --- the runner fails closed when it has no reader for a Router ----------------------------------


def test_a_router_with_no_capability_reader_fails_closed() -> None:
    engine = Engine()

    with client(engine) as sync_client, pytest.raises(EngineCapabilityError) as caught:
        runner.evaluate_sync(
            sync_client._benchmark_resources.load,
            Port(engine.log),
            sync_client.models._load,
            sync_client.models.get,
            router(),
            "fixture",
            None,
            None,
            False,
        )

    assert caught.value.details == {"missing": [ROUTER_ID]}
    assert engine.log == [BENCHMARK]


def test_an_async_router_with_no_capability_reader_fails_closed() -> None:
    engine = Engine()

    async def evaluated() -> None:
        async with async_client(engine) as aclient:
            await runner.evaluate_async(
                aclient._benchmark_resources.load,
                AsyncPlaying(Port(engine.log)),
                aclient.models._load,
                aclient.models.get,
                router(),
                "fixture",
                None,
                None,
                False,
            )

    with pytest.raises(EngineCapabilityError) as caught:
        asyncio.run(evaluated())

    assert caught.value.details == {"missing": [ROUTER_ID]}
    assert engine.log == [BENCHMARK]


# --- the plans that need no capability never ask -------------------------------------------------


@_TWINS
@pytest.mark.parametrize("recipe", [model, gate], ids=["model", "gate"])
@pytest.mark.parametrize("raw", [False, True], ids=["recipe", "raw-url4"])
def test_a_model_or_gate_makes_no_capability_request(
    asynchronous: bool, recipe: Any, raw: bool
) -> None:
    engine = Engine()
    submission = (
        {"candidates": linked(recipe()), "capture": True}
        if raw
        else {"candidates": recipe(), "benchmark": "fixture", "capture": True}
    )

    (reached,) = _submitted(engine, [submission], asynchronous=asynchronous)

    assert isinstance(reached, Reached)
    assert CAPABILITIES not in engine.log
    assert engine.log[-1] == "register"
