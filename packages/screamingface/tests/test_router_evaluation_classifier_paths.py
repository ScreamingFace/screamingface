"""Which evaluation paths read the classifier catalogue, and what each read may rely on (C13, C17).

FEATURE: the evaluation preflight of a scoring classifier. A capture reads the catalogue as an
ordinary run does; a replay or a re-grade from a pinned cache never does, since it answers from
the classifier's sealed scores. A Router bound to a prepared definition is checked like its inline
twin, each submission reads afresh, and a runner with no reader refuses instead of registering.
STORY: as a researcher, I can still replay a Router run after its classifier has been withdrawn.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from _inline_router_fixtures import CLASSIFIERS, SCORER, Root, scoring_router, text_row
from _prepared_input_fixtures import INPUT_REF_ID, MODES
from _router_capability_fixtures import (
    BENCHMARK,
    CAPABILITIES,
    FROZEN_ID,
    ROUTER_ID,
    Port,
    Reached,
    async_client,
    client,
    document,
    linked,
)
from _router_member_fixtures import fusion
from _run_transport import AsyncPlaying
from test_router_capability_gate import _submitted
from test_router_capability_replay import _Engine as ReplayEngine
from test_router_capability_replay import _forms, _outcome
from test_router_prepare_registered import evaluated, prepared

import screamingface as sf
import screamingface._evaluation.runner as runner
import screamingface._evaluation.url4 as url4_runner
from screamingface.errors import PlanningError

PLACEMENT_ID = "router-placement-v1"
_ALL = (ROUTER_ID, FROZEN_ID, PLACEMENT_ID)
_CATALOG = {"path": "/v1/classifiers", "classifier": SCORER}
_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_FORMS = pytest.mark.parametrize("raw", [False, True], ids=["recipe", "raw-url4"])


def _member() -> sf.Recipe:
    return fusion([scoring_router(), "provider/general"], "provider/code")


_PLACED = pytest.mark.parametrize("build", [scoring_router, _member], ids=["root", "member"])


# --- a replay answers from the sealed scores -----------------------------------------------------


@_TWINS
@_PLACED
@pytest.mark.parametrize("form", ["unsubmitted-capture", "published-score", "regrade"])
def test_a_replay_of_a_scoring_router_reads_no_catalogue(
    build: Any, form: str, asynchronous: bool
) -> None:
    replay = _forms(build())[form]
    engine = ReplayEngine(document(*_ALL))

    reached = _outcome(engine, replay, asynchronous=asynchronous)

    assert isinstance(reached, Reached), reached
    assert engine.log == [*replay.planning, CAPABILITIES, "register"]


# --- a prepared definition is checked like its inline twin ---------------------------------------


@MODES
def test_a_router_bound_to_a_prepared_definition_needs_its_row(mode: str) -> None:
    bound = scoring_router().with_prepared_definition(prepared(scoring_router()))
    ids = document(ROUTER_ID, INPUT_REF_ID)
    refused_engine = Root([], capabilities=(ids,))
    passed_engine = Root([text_row()], capabilities=(ids,))

    refused, _ = evaluated(refused_engine, bound, mode)
    reached, port = evaluated(passed_engine, bound, mode)

    assert isinstance(refused, PlanningError), refused
    assert (refused.code, refused.details) == ("routing_profile_not_found", _CATALOG)
    assert "register" not in refused_engine.log
    assert isinstance(reached, Reached), reached
    assert passed_engine.log[-2:] == [CLASSIFIERS, "register"]
    assert len(port.candidates) == 1


# --- one fresh read per submission ---------------------------------------------------------------


class _Changing(Root):
    """An Engine whose catalogue changes: each read takes the next listing."""

    def __init__(self, *listings: list[dict[str, object]]) -> None:
        super().__init__([], capabilities=tuple(document(*_ALL) for _ in listings))
        self.listings = list(listings)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/classifiers":
            self.rows = self.listings.pop(0)
        return super().__call__(request)


@_TWINS
@_FORMS
def test_each_submission_reads_afresh_and_a_withdrawn_classifier_refuses_the_next(
    raw: bool, asynchronous: bool
) -> None:
    engine = _Changing([text_row()], [], [text_row()])
    value: dict[str, Any] = (
        {"candidates": linked(scoring_router())}
        if raw
        else {"candidates": scoring_router(), "benchmark": "fixture"}
    )

    first, second, third = _submitted(engine, [value] * 3, asynchronous=asynchronous)

    assert isinstance(first, Reached) and isinstance(third, Reached)
    assert isinstance(second, PlanningError) and second.code == "routing_profile_not_found"
    assert engine.log.count(CLASSIFIERS) == 3
    assert engine.log.count("register") == 2


# --- the runner fails closed when it has no reader -----------------------------------------------


def _assert_closed(refused: PlanningError, engine: Root) -> None:
    assert (refused.code, refused.permanent) == ("routing_profile_not_found", True)
    assert refused.details == _CATALOG
    assert "register" not in engine.log


@_FORMS
def test_a_scoring_router_with_no_catalogue_reader_fails_closed(raw: bool) -> None:
    engine = Root([text_row()])

    with client(engine) as session, pytest.raises(PlanningError) as caught:
        if raw:
            url4_runner.evaluate_url4_sync(
                Port(engine.log),
                linked(scoring_router()),
                None,
                False,
                require_capabilities=session._capabilities.require,
            )
        else:
            runner.evaluate_sync(
                session._benchmark_resources.load,
                Port(engine.log),
                session.models._load,
                session.models.get,
                scoring_router(),
                "fixture",
                None,
                None,
                False,
                require_capabilities=session._capabilities.require,
            )

    _assert_closed(caught.value, engine)


@_FORMS
def test_an_async_scoring_router_with_no_catalogue_reader_fails_closed(raw: bool) -> None:
    engine = Root([text_row()])

    async def submitted() -> None:
        async with async_client(engine) as session:
            port = AsyncPlaying(Port(engine.log))
            if raw:
                await url4_runner.evaluate_url4_async(
                    port,
                    linked(scoring_router()),
                    None,
                    False,
                    require_capabilities=session._capabilities.require,
                )
            else:
                await runner.evaluate_async(
                    session._benchmark_resources.load,
                    port,
                    session.models._load,
                    session.models.get,
                    scoring_router(),
                    "fixture",
                    None,
                    None,
                    False,
                    require_capabilities=session._capabilities.require,
                )

    with pytest.raises(PlanningError) as caught:
        asyncio.run(submitted())

    _assert_closed(caught.value, engine)
    assert (BENCHMARK in engine.log) is not raw
