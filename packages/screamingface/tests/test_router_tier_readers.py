"""What reads a compiled sf.Cascade with a sf.Router tier (C12, C16, C17, C18).

FEATURE: Router placement, the Cascade tier.
STORY: as a researcher, my Cascade that tries a Router first runs only on an Engine that can run
it, its classifier is checked before a Run exists, and chat refuses it before any request.
WHY one case per reader: a reader that looks at the branches of a Gate alone finds no Router under
its panel and says nothing, so only a case of its own shows it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from _combine_contract import operators_wire
from _inline_router_fixtures import CLASSIFIERS, SCORER, Root, scoring_router, text_row
from _router_capability_fixtures import (
    BENCHMARK,
    CAPABILITIES,
    FROZEN_ID,
    MODELS,
    ROUTER_ID,
    Reached,
    document,
    router,
)
from _router_fixtures import protocol
from _router_member_fixtures import scoring_router as label_router
from _router_mutations import with_node
from _router_stage_fixtures import compile_stage, vote_router, without_metadata
from _router_tier_fixtures import LINE, OTHER, SECOND, VALID, tier_url4
from test_router_capability_chat import _Engine as ChatEngine
from test_router_capability_chat import _outcomes as chat_outcomes
from test_router_capability_gate import _missing, _submitted
from test_router_capability_replay import (
    _OLD,
    DRACO,
    LOOKUP,
    PUBLIC,
    _draco,
    _Form,
    _lookup,
    _outcome,
    _source,
)
from test_router_capability_replay import _Engine as ReplayEngine
from test_router_evaluation_classifier import assert_stopped_at_the_catalogue
from test_router_site_limit import (
    LIMIT,
    _assert_not_sent,
    _call,
    _evaluation,
    _group,
    _Submitted,
)
from test_router_site_limit import _Engine as LimitEngine
from test_router_site_limit import _router as limit_router
from test_router_vote_compile import OPERATORS, RULES, VoteEngine

import screamingface as sf
from screamingface._evaluation.candidate import entry_recipe
from screamingface._evaluation.capability_requirements import _router_below_root, chat_capabilities
from screamingface._evaluation.classifier_preflight import recipe_routers
from screamingface._evaluation.linking import _prepare_benchmark
from screamingface._surface.rebuild import rebuild
from screamingface.errors import PlanningError
from screamingface.url4 import _to_python

PLACEMENT = "router-placement-v1"
_PLACED = (ROUTER_ID, PLACEMENT)
_CANNOT_REBUILD = "URL4 Candidate has a recipe this SDK version cannot rebuild"
_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_CHAT_MODES = pytest.mark.parametrize("mode", ["create", "stream", "endpoint"])
_FORMS = pytest.mark.parametrize("raw", [False, True], ids=["recipe", "raw-url4"])


def _first(value: sf.Router) -> sf.Recipe:
    return sf.Cascade(value, LINE, OTHER)


def _middle(value: sf.Router) -> sf.Recipe:
    return sf.Cascade(OTHER, LINE, value, LINE, SECOND)


def _last(value: sf.Router) -> sf.Recipe:
    return sf.Cascade(OTHER, LINE, value)


_PLACES = pytest.mark.parametrize(
    "place", [_first, _middle, _last], ids=["first", "middle", "last"]
)


def _submission(recipe: sf.Recipe, *, raw: bool) -> dict[str, Any]:
    if raw:
        return {"candidates": protocol(compile_stage(recipe).url4)}
    return {"candidates": recipe, "benchmark": "fixture"}


# --- the placement capability --------------------------------------------------------------------


@_TWINS
@_FORMS
@_PLACES
@pytest.mark.parametrize(
    ("advertised", "missing"),
    [((), [PLACEMENT, ROUTER_ID]), ((ROUTER_ID,), [PLACEMENT]), ((PLACEMENT,), [ROUTER_ID])],
    ids=["none", "root-only", "placement-only"],
)
def test_a_cascade_with_a_router_needs_the_placement_id_before_its_run(
    advertised: tuple[str, ...],
    missing: list[str],
    place: Callable[[sf.Router], sf.Recipe],
    raw: bool,
    asynchronous: bool,
) -> None:
    engine = VoteEngine(document(*advertised))

    (refused,) = _submitted(
        engine, [_submission(place(router()), raw=raw)], asynchronous=asynchronous
    )

    assert _missing(refused) == missing
    assert "register" not in engine.log
    assert engine.log[-1] == CAPABILITIES


@_TWINS
@_PLACES
def test_the_advertised_ids_let_the_cascade_reach_registration(
    place: Callable[[sf.Router], sf.Recipe], asynchronous: bool
) -> None:
    engine = VoteEngine(document(*_PLACED))

    (reached,) = _submitted(
        engine, [_submission(place(router()), raw=False)], asynchronous=asynchronous
    )

    assert isinstance(reached, Reached), reached
    assert {BENCHMARK, CAPABILITIES, MODELS} <= set(engine.log)
    assert engine.log.count(OPERATORS) == 1
    assert engine.log[-1] == "register"


@pytest.mark.parametrize("name", sorted(VALID))
def test_the_text_of_each_cascade_asks_for_placement(name: str) -> None:
    text = tier_url4(name)

    assert set(_PLACED) <= chat_capabilities(text)
    assert _router_below_root(text) == "metadata"
    assert _router_below_root(without_metadata(text)) == "executable"


# --- the classifier and the walks ----------------------------------------------------------------


@_PLACES
def test_the_recipe_walks_find_the_router_of_a_tier(
    place: Callable[[sf.Router], sf.Recipe],
) -> None:
    assert recipe_routers([entry_recipe(place(label_router()))]) == (label_router(),)


def test_the_recipe_walks_find_the_router_of_each_tier() -> None:
    routers = recipe_routers([entry_recipe(VALID["two-tiers"].build())])

    assert [item.name for item in routers] == ["first", "second"]


# --- chat ----------------------------------------------------------------------------------------


def _with_name(name: str) -> str:
    return with_node(tier_url4("first"), lambda gate: gate.update(name=name))


_CHAT: dict[str, Callable[[], Any]] = {
    "first": lambda: _first(router()),
    "middle": lambda: _middle(router()),
    "last": lambda: _last(router()),
    "last-vote": lambda: _last(vote_router()),
    "candidate-url4": lambda: tier_url4("first"),
    "evaluation-url4": lambda: protocol(tier_url4("first")),
    "last-evaluation-url4": lambda: protocol(tier_url4("third")),
    "no-metadata": lambda: without_metadata(tier_url4("first")),
    "no-metadata-middle": lambda: without_metadata(tier_url4("middle")),
    "no-metadata-last": lambda: without_metadata(tier_url4("third")),
    "refused-metadata": lambda: _with_name(" "),
}


@_TWINS
@_CHAT_MODES
@pytest.mark.parametrize("name", _CHAT)
def test_chat_refuses_the_cascade_before_any_request(
    name: str, mode: str, asynchronous: bool
) -> None:
    engine = ChatEngine(document(*_PLACED))

    (refused,) = chat_outcomes(engine, [_CHAT[name]()], mode, asynchronous=asynchronous)

    assert type(refused) is PlanningError, refused
    assert (refused.code, refused.permanent) == ("recipe_not_supported", True)
    assert "a sf.Router runs only at the root" in refused.message
    assert engine.log == []


# --- the other readers of the node ---------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(VALID))
def test_no_cascade_with_a_router_is_rebuilt_as_code(name: str) -> None:
    text = tier_url4(name)

    for read in (rebuild, _to_python):
        with pytest.raises(ValueError, match=_CANNOT_REBUILD):
            read(text)


def test_the_plan_of_a_cascade_declares_each_router_once() -> None:
    plan = compile_stage(VALID["two-tiers"].build())

    assert (sum(item.kind == "router" for item in plan.operations), plan.kind) == (2, "gate")


class _OperatorLimitEngine(LimitEngine):
    """The Engine of the site-limit tests with the operator catalog, which a tier's vote reads."""

    def _answers(self) -> dict[str, dict[str, Any]]:
        return {**super()._answers(), "/v1/operators": operators_wire(RULES)}


@pytest.mark.parametrize("count", [1, 2])
def test_each_router_of_the_cascade_counts_once_at_the_site_limit(count: int) -> None:
    last = limit_router() if count == 2 else OTHER
    candidate = compile_stage(sf.Cascade(limit_router(), LINE, last)).url4
    full = _evaluation(_group(LIMIT - count), candidate=candidate, uses=2)

    error, urls = _call(
        "sync", _OperatorLimitEngine(), lambda client: client.evaluate(sf.Url4(full))
    )

    assert isinstance(error, _Submitted), repr(error)
    assert urls == (full,)
    _assert_not_sent(_evaluation(_group(LIMIT - count + 1), candidate=candidate, uses=2), LIMIT + 1)


# --- replay and the classifier catalogue ---------------------------------------------------------


def _replay(form: str, recipe: sf.Recipe) -> _Form:
    text = compile_stage(recipe).url4
    if form == "regrade":
        published = _prepare_benchmark(_draco(_OLD)).bind(text).url4
        return _Form({PUBLIC: _source(published)}, None, (PUBLIC, DRACO), regrade=True)
    if form == "published-score":
        return _Form({LOOKUP: _lookup(protocol(text))}, None, (LOOKUP,))
    return _Form({}, protocol(text), (LOOKUP,))


@_TWINS
@_PLACES
@pytest.mark.parametrize("form", ["unsubmitted-capture", "published-score", "regrade"])
def test_a_replay_of_the_cascade_needs_the_placement_id(
    form: str, place: Callable[[sf.Router], sf.Recipe], asynchronous: bool
) -> None:
    replay = _replay(form, place(router()))
    short = ReplayEngine(document(ROUTER_ID, FROZEN_ID))
    full = ReplayEngine(document(*_PLACED, FROZEN_ID))

    refused = _outcome(short, replay, asynchronous=asynchronous)
    reached = _outcome(full, replay, asynchronous=asynchronous)

    assert _missing(refused) == [PLACEMENT]
    assert short.log == [*replay.planning, CAPABILITIES]
    assert isinstance(reached, Reached), reached


class _Catalogues(VoteEngine, Root):
    """The Engine that serves the operator catalog, which a tier's vote reads, and classifiers."""


@_TWINS
@_FORMS
@_PLACES
def test_a_scoring_router_of_a_tier_needs_its_catalogue_row(
    place: Callable[[sf.Router], sf.Recipe], raw: bool, asynchronous: bool
) -> None:
    ids = (document(*_PLACED),)
    absent, listed = _Catalogues([], capabilities=ids), _Catalogues([text_row()], capabilities=ids)
    value = _submission(place(scoring_router()), raw=raw)

    (refused,) = _submitted(absent, [value], asynchronous=asynchronous)
    (reached,) = _submitted(listed, [value], asynchronous=asynchronous)

    assert type(refused) is PlanningError, refused
    assert (refused.code, refused.permanent) == ("routing_profile_not_found", True)
    assert refused.details == {"path": "/v1/classifiers", "classifier": SCORER}
    # The vote of a tier also reads the operator catalog; the other requests are the usual ones.
    absent.log.remove(OPERATORS)
    assert_stopped_at_the_catalogue(absent, raw=raw)
    assert isinstance(reached, Reached), reached
    assert listed.log[-2:] == [CLASSIFIERS, "register"]
