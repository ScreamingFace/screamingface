"""What reads a compiled Gate with a sf.Router branch (C12, C16, C17, C18).

FEATURE: Router placement, the Gate branch.
STORY: as a researcher, my Gate that sends some questions to a Router runs only on an Engine that
can run it, its classifier is checked before a Run exists, and chat refuses it before any request.
WHY one case per reader: a reader that looks at the stages of a Pipeline alone finds no Router here
and says nothing, so only a case of its own shows it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from _inline_router_fixtures import CLASSIFIERS, SCORER, scoring_router, text_row
from _router_branch_fixtures import OTHER, VALID, branch_url4, input_gate, panel_gate
from _router_capability_fixtures import (
    BENCHMARK,
    CAPABILITIES,
    FROZEN_ID,
    MODELS,
    ROUTER_ID,
    Engine,
    Reached,
    document,
    linked,
    router,
)
from _router_fixtures import protocol
from _router_member_fixtures import scoring_router as label_router
from _router_mutations import with_node
from _router_stage_fixtures import compile_stage, vote_router, without_metadata
from test_router_capability_chat import _Engine as ChatEngine
from test_router_capability_chat import _outcomes as chat_outcomes
from test_router_capability_gate import _missing, _submitted
from test_router_capability_replay import _Engine as ReplayEngine
from test_router_capability_replay import _forms, _outcome
from test_router_evaluation_classifier import (
    assert_stopped_at_the_catalogue,
    engine_of,
    outcome,
    submission,
)
from test_router_site_limit import (
    LIMIT,
    _assert_not_sent,
    _assert_sent,
    _evaluation,
    _group,
)
from test_router_site_limit import _router as limit_router
from test_router_vote_compile import OPERATORS, VoteEngine

import screamingface as sf
from screamingface._evaluation.candidate import (
    compile_candidate,
    entry_recipe,
    recipes_need_operators,
)
from screamingface._evaluation.capability_requirements import _router_below_root, chat_capabilities
from screamingface._evaluation.classifier_preflight import recipe_routers
from screamingface._surface.rebuild import rebuild
from screamingface.errors import PlanningError
from screamingface.url4 import _to_python

PLACEMENT = "router-placement-v1"
_PLACED = (ROUTER_ID, PLACEMENT)
_CANNOT_REBUILD = "URL4 Candidate has a recipe this SDK version cannot rebuild"
_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_CHAT_MODES = pytest.mark.parametrize("mode", ["create", "stream", "endpoint"])
_FORMS = pytest.mark.parametrize("raw", [False, True], ids=["recipe", "raw-url4"])


def _then(value: sf.Router) -> sf.Recipe:
    return input_gate(value)


def _otherwise(value: sf.Router) -> sf.Recipe:
    return input_gate(OTHER, value)


_PLACES = pytest.mark.parametrize("place", [_then, _otherwise], ids=["then", "otherwise"])


# --- the placement capability --------------------------------------------------------------------


@_TWINS
@_FORMS
@_PLACES
@pytest.mark.parametrize(
    ("advertised", "missing"),
    [((), [PLACEMENT, ROUTER_ID]), ((ROUTER_ID,), [PLACEMENT]), ((PLACEMENT,), [ROUTER_ID])],
    ids=["none", "root-only", "placement-only"],
)
def test_a_gate_with_a_router_branch_needs_the_placement_id_before_its_run(
    advertised: tuple[str, ...],
    missing: list[str],
    place: Callable[[sf.Router], sf.Recipe],
    raw: bool,
    asynchronous: bool,
) -> None:
    engine = Engine(document(*advertised))

    (refused,) = _submitted(
        engine, [submission(place(router()), raw=raw)], asynchronous=asynchronous
    )

    assert _missing(refused) == missing
    assert engine.log == ([CAPABILITIES] if raw else [BENCHMARK, CAPABILITIES])


@_TWINS
@_PLACES
def test_the_advertised_ids_let_the_gate_reach_registration(
    place: Callable[[sf.Router], sf.Recipe], asynchronous: bool
) -> None:
    engine = Engine(document(*_PLACED))

    (reached,) = _submitted(
        engine, [submission(place(router()), raw=False)], asynchronous=asynchronous
    )

    assert isinstance(reached, Reached), reached
    assert engine.log[:3] == [BENCHMARK, CAPABILITIES, MODELS]
    assert engine.log[-1] == "register"


@_TWINS
@pytest.mark.parametrize("form", ["unsubmitted-capture", "published-score", "regrade"])
def test_a_replay_of_the_gate_needs_the_placement_id(form: str, asynchronous: bool) -> None:
    replay = _forms(_then(router()))[form]
    short = ReplayEngine(document(ROUTER_ID, FROZEN_ID))
    full = ReplayEngine(document(*_PLACED, FROZEN_ID))

    refused = _outcome(short, replay, asynchronous=asynchronous)
    reached = _outcome(full, replay, asynchronous=asynchronous)

    assert _missing(refused) == [PLACEMENT]
    assert short.log == [*replay.planning, CAPABILITIES]
    assert isinstance(reached, Reached), reached


@pytest.mark.parametrize("name", sorted(VALID))
def test_the_text_of_each_gate_asks_for_placement(name: str) -> None:
    text = branch_url4(name)

    assert set(_PLACED) <= chat_capabilities(text)
    assert _router_below_root(text) == "metadata"
    assert _router_below_root(without_metadata(text)) == "executable"


# --- the classifier and the operator catalog -----------------------------------------------------


@_TWINS
@_FORMS
@_PLACES
def test_a_scoring_router_of_a_branch_needs_its_catalogue_row(
    place: Callable[[sf.Router], sf.Recipe], raw: bool, asynchronous: bool
) -> None:
    absent, listed = engine_of([]), engine_of([text_row()])
    value = submission(place(scoring_router()), raw=raw)

    refused = outcome(absent, value, asynchronous=asynchronous)
    reached = outcome(listed, value, asynchronous=asynchronous)

    assert type(refused) is PlanningError, refused
    assert (refused.code, refused.permanent) == ("routing_profile_not_found", True)
    assert refused.details == {"path": "/v1/classifiers", "classifier": SCORER}
    assert_stopped_at_the_catalogue(absent, raw=raw)
    assert isinstance(reached, Reached), reached
    assert listed.log[-2:] == [CLASSIFIERS, "register"]


@_PLACES
def test_the_recipe_walks_find_the_router_of_a_branch(
    place: Callable[[sf.Router], sf.Recipe],
) -> None:
    plain, voting = entry_recipe(place(label_router())), entry_recipe(place(vote_router()))

    assert recipe_routers([plain]) == (label_router(),)
    assert recipes_need_operators([voting])
    assert not recipes_need_operators([plain])


@_TWINS
@_PLACES
def test_a_vote_router_of_a_branch_reads_the_operator_catalog_once(
    place: Callable[[sf.Router], sf.Recipe], asynchronous: bool
) -> None:
    engine = VoteEngine(document(*_PLACED))

    (reached,) = _submitted(
        engine, [submission(place(vote_router()), raw=False)], asynchronous=asynchronous
    )

    assert isinstance(reached, Reached), reached
    assert engine.log.count(OPERATORS) == 1


# --- chat ----------------------------------------------------------------------------------------


def _with_name(name: str) -> str:
    return with_node(branch_url4("input-then"), lambda gate: gate.update(name=name))


_CHAT: dict[str, Callable[[], Any]] = {
    "then": lambda: _then(router()),
    "otherwise": lambda: _otherwise(router()),
    "vote": lambda: _then(vote_router()),
    "panel": lambda: panel_gate(router(), router()),
    "candidate-url4": lambda: branch_url4("input-then"),
    "evaluation-url4": lambda: linked(_then(router())),
    "inner-evaluation-url4": lambda: protocol(branch_url4("panel-otherwise")),
    "last-tier": lambda: branch_url4("cascade-last"),
    "no-metadata": lambda: without_metadata(branch_url4("input-then")),
    "no-metadata-otherwise": lambda: without_metadata(branch_url4("panel-otherwise")),
    "no-metadata-last-tier": lambda: without_metadata(branch_url4("cascade-last")),
    "refused-metadata": lambda: _with_name(" "),
}


@_TWINS
@_CHAT_MODES
@pytest.mark.parametrize("name", _CHAT)
def test_chat_refuses_the_gate_before_any_request(name: str, mode: str, asynchronous: bool) -> None:
    engine = ChatEngine(document(*_PLACED))

    (refused,) = chat_outcomes(engine, [_CHAT[name]()], mode, asynchronous=asynchronous)

    assert type(refused) is PlanningError, refused
    assert (refused.code, refused.permanent) == ("recipe_not_supported", True)
    assert "a sf.Router runs only at the root" in refused.message
    assert engine.log == []


# --- the other readers of the node ---------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(VALID))
def test_no_gate_with_a_router_branch_is_rebuilt_as_code(name: str) -> None:
    text = branch_url4(name)

    for read in (rebuild, _to_python):
        with pytest.raises(ValueError, match=_CANNOT_REBUILD):
            read(text)


def test_the_plan_of_a_gate_declares_each_router_once() -> None:
    plan = compile_stage(VALID["input-both"].build())

    assert (sum(item.kind == "router" for item in plan.operations), plan.kind) == (2, "gate")


@pytest.mark.parametrize("count", [1, 2])
def test_each_router_of_the_gate_counts_once_at_the_site_limit(count: int) -> None:
    gate = input_gate(limit_router(), limit_router() if count == 2 else OTHER)
    candidate = compile_candidate(gate).url4

    _assert_sent(_evaluation(_group(LIMIT - count), candidate=candidate, uses=2))
    _assert_not_sent(_evaluation(_group(LIMIT - count + 1), candidate=candidate, uses=2), LIMIT + 1)
