"""What reads a compiled sf.Router that has a stage after it (C12, C15, C16, C17, C18).

FEATURE: Router placement, the stages after a Router (N-A to N-D, D16 and the site limit).
STORY: as a researcher, my chain with a Router runs only on an Engine that can run it, its
classifier is checked before a Run exists, and chat refuses it before any request.
WHY one case per reader: a reader that does not look at a Gate's decision finds no Router and says
nothing, so only a case of its own shows it.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from _inline_router_fixtures import CLASSIFIERS, SCORER, scoring_router, text_row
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
from _router_decision_fixtures import ANSWERED, recipe
from _router_fixtures import DECODERS, protocol, refusal
from _router_member_fixtures import compiled, llm_router, subset_router
from _router_member_fixtures import scoring_router as label_router
from _router_mutations import with_node
from _router_stage_fixtures import (
    AFTER,
    GATE,
    VALID,
    block_after,
    last_stage,
    stage_url4,
    without_metadata,
)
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
    ADMIT,
    CANDIDATE,
    LIMIT,
    MODEL,
    MODES,
    Mode,
    _assert_not_sent,
    _assert_refused,
    _assert_sent,
    _benchmark,
    _call,
    _carrier,
    _Engine,
    _evaluation,
    _group,
    _Submitted,
)
from test_router_site_limit import _router as limit_router
from test_router_vote_compile import OPERATORS, VoteEngine, vote_router

import screamingface as sf
from screamingface._evaluation.candidate import (
    _judge_routes,
    compile_candidate,
    entry_recipe,
    recipes_need_operators,
)
from screamingface._evaluation.capability_requirements import _router_below_root, chat_capabilities
from screamingface._evaluation.classifier_preflight import recipe_routers
from screamingface._surface.rebuild import rebuild, surface_value
from screamingface.branch import BranchNode
from screamingface.errors import PlanningError
from screamingface.url4 import _to_python

PLACEMENT = "router-placement-v1"
_PLACED = (ROUTER_ID, PLACEMENT)
_CANNOT_REBUILD = "URL4 Candidate has a recipe this SDK version cannot rebuild"
_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_CHAT_MODES = pytest.mark.parametrize("mode", ["create", "stream", "endpoint"])
_FORMS = pytest.mark.parametrize("raw", [False, True], ids=["recipe", "raw-url4"])


def _before_a_model(value: sf.Router) -> sf.Recipe:
    return value >> sf.Model("provider/code")


def _inside_then(value: sf.Router) -> sf.Recipe:
    """``value`` is the decision of the Gate inside the ``then`` of another Router's Gate."""

    return sf.Pipeline([router(), value, "provider/code"])


_PLACES = pytest.mark.parametrize("place", [_before_a_model, _inside_then], ids=["first", "inner"])


# --- N-A: the placement capability ---------------------------------------------------------------


@_TWINS
@_FORMS
@pytest.mark.parametrize(
    ("advertised", "missing"),
    [((), [PLACEMENT, ROUTER_ID]), ((ROUTER_ID,), [PLACEMENT]), ((PLACEMENT,), [ROUTER_ID])],
    ids=["none", "root-only", "placement-only"],
)
def test_a_chain_with_a_router_needs_the_placement_id_before_its_run(
    advertised: tuple[str, ...], missing: list[str], raw: bool, asynchronous: bool
) -> None:
    engine = Engine(document(*advertised))
    value = submission(_before_a_model(router()), raw=raw)

    (refused,) = _submitted(engine, [value], asynchronous=asynchronous)

    assert _missing(refused) == missing
    assert engine.log == ([CAPABILITIES] if raw else [BENCHMARK, CAPABILITIES])


@_TWINS
def test_the_advertised_ids_let_the_chain_reach_registration(asynchronous: bool) -> None:
    engine = Engine(document(*_PLACED))
    value = submission(_before_a_model(router()), raw=False)

    (reached,) = _submitted(engine, [value], asynchronous=asynchronous)

    assert isinstance(reached, Reached), reached
    assert engine.log[:3] == [BENCHMARK, CAPABILITIES, MODELS]
    assert engine.log[-1] == "register"


@_TWINS
@pytest.mark.parametrize("form", ["unsubmitted-capture", "published-score", "regrade"])
def test_a_replay_of_the_chain_needs_the_placement_id(form: str, asynchronous: bool) -> None:
    replay = _forms(_before_a_model(router()))[form]
    short = ReplayEngine(document(ROUTER_ID, FROZEN_ID))
    full = ReplayEngine(document(*_PLACED, FROZEN_ID))

    refused = _outcome(short, replay, asynchronous=asynchronous)
    reached = _outcome(full, replay, asynchronous=asynchronous)

    assert _missing(refused) == [PLACEMENT]
    assert short.log == [*replay.planning, CAPABILITIES]
    assert isinstance(reached, Reached), reached


@pytest.mark.parametrize("name", VALID)
def test_the_text_of_each_chain_asks_for_placement(name: str) -> None:
    text = stage_url4(name)

    assert chat_capabilities(text) == set(_PLACED)
    assert _router_below_root(text) == "metadata"
    assert _router_below_root(without_metadata(text)) == "executable"


# --- N-B and N-C: the classifier and the operator catalog ----------------------------------------


@_TWINS
@_FORMS
@_PLACES
def test_a_scoring_router_before_a_stage_needs_its_catalogue_row(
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
def test_the_recipe_walks_find_the_routers_of_an_authored_chain(
    place: Callable[[sf.Router], sf.Recipe],
) -> None:
    assert label_router() in recipe_routers([entry_recipe(place(label_router()))])
    assert recipes_need_operators([place(vote_router())])
    assert not recipes_need_operators([place(label_router())])


@_TWINS
@_PLACES
def test_a_vote_before_a_stage_reads_the_operator_catalog_once(
    place: Callable[[sf.Router], sf.Recipe], asynchronous: bool
) -> None:
    engine = VoteEngine(document(*_PLACED))

    (reached,) = _submitted(
        engine, [submission(place(vote_router()), raw=False)], asynchronous=asynchronous
    )

    assert isinstance(reached, Reached), reached
    assert engine.log.count(OPERATORS) == 1


# --- N-D: chat -----------------------------------------------------------------------------------

_CHAT: dict[str, Callable[[], Any]] = {
    "recipe": lambda: _before_a_model(router()),
    "vote-recipe": lambda: _before_a_model(vote_router()),
    "inner-recipe": lambda: _inside_then(llm_router()),
    "candidate-url4": lambda: stage_url4("v1"),
    "evaluation-url4": lambda: linked(_before_a_model(router())),
    "no-metadata": lambda: without_metadata(stage_url4("v1")),
    "inner-evaluation-url4": lambda: protocol(stage_url4("v3-two-routers")),
}


@_TWINS
@_CHAT_MODES
@pytest.mark.parametrize("name", _CHAT)
def test_chat_refuses_the_chain_before_any_request(
    name: str, mode: str, asynchronous: bool
) -> None:
    engine = ChatEngine(document(*_PLACED))

    (refused,) = chat_outcomes(engine, [_CHAT[name]()], mode, asynchronous=asynchronous)

    assert type(refused) is PlanningError, refused
    assert (refused.code, refused.permanent) == ("recipe_not_supported", True)
    assert "a sf.Router runs only at the root" in refused.message
    assert engine.log == []


# --- D16 and the other readers of the node -------------------------------------------------------


@pytest.mark.parametrize("decoder", sorted(DECODERS))
def test_a_renamed_router_node_is_the_chain_authored_with_that_name(decoder: str) -> None:
    # D11. Only the node holds a Router's name, so an edited one is the text of another valid chain
    # (as for a root Router), and rule 2 refuses a name that no Router can have.
    def named(name: str) -> str:
        return with_node(
            stage_url4("v1"), lambda recipe: last_stage(recipe)["decision"].update(name=name)
        )

    first = llm_router()
    renamed = sf.Router(
        classifier=first.classifier,
        policy=first.policy,
        select=first.select,
        candidates={label: {"model": model} for label, model, _ in first.candidates},
        name="renamed",
    )

    assert named("renamed") == compiled(renamed >> sf.Model(AFTER))
    assert DECODERS[decoder](named("renamed"))
    assert refusal(DECODERS[decoder], named(" renamed"))[0] == GATE


@pytest.mark.parametrize("name", VALID)
def test_no_chain_with_a_router_is_rebuilt_as_code(name: str) -> None:  # D16
    text = stage_url4(name)

    for read in (rebuild, _to_python):
        with pytest.raises(ValueError, match=_CANNOT_REBUILD):
            read(text)


def test_the_node_itself_has_no_surface_form() -> None:
    with pytest.raises(ValueError, match=_CANNOT_REBUILD):
        surface_value(recipe(llm_router()))


def test_the_text_of_the_node_names_its_decision() -> None:
    node = recipe(llm_router())

    assert repr(node) == (
        f"BranchNode(condition={node.condition!r}, decision={node.decision!r}, "
        f"then={node.then!r}, otherwise='abstain')"
    )


def test_a_decision_adds_no_judge_and_hides_none() -> None:
    block = sf.Fanout(["acme/a", "acme/b"]) >> sf.Judge("acme/judge", rubric="r")
    judged = entry_recipe(block >> sf.ArgMax("score:judge"))
    after = BranchNode(
        condition=ANSWERED, decision=subset_router(), then=judged, otherwise="abstain"
    )

    assert _judge_routes(recipe(subset_router())) == frozenset()
    assert _judge_routes(after) == {"acme/judge"}


def test_the_plan_of_a_chain_declares_each_router_once() -> None:
    plan = compile_candidate(block_after())
    routers = [item for item in plan.operations if item.kind == "router"]

    assert (len(routers), plan.kind) == (1, "pipeline")
    assert json.dumps(plan.url4).count(f"{ADMIT}?") == 1


# --- the site limit ------------------------------------------------------------------------------


def _chain(count: int) -> sf.Pipeline:
    return sf.Pipeline([*(limit_router() for _ in range(count)), sf.Model(MODEL)])


@pytest.mark.parametrize("count", [1, 2])
def test_each_decision_router_counts_once(count: int) -> None:
    candidate = compile_candidate(_chain(count)).url4

    _assert_sent(_evaluation(_group(LIMIT - count), candidate=candidate, uses=2))
    _assert_not_sent(_evaluation(_group(LIMIT - count + 1), candidate=candidate, uses=2), LIMIT + 1)


def test_the_routers_of_several_candidates_reach_the_limit() -> None:
    pair, single = (compile_candidate(_chain(count)).url4 for count in (2, 1))
    others = [_carrier(CANDIDATE, pair)] * (LIMIT // 2 - 1)

    _assert_sent(_evaluation(*others, candidate=pair))
    _assert_not_sent(_evaluation(*others, _carrier(CANDIDATE, single), candidate=pair), LIMIT + 1)


@pytest.mark.parametrize("mode", MODES)
def test_a_recipe_over_the_limit_is_refused_before_its_run(mode: Mode) -> None:
    def evaluate(count: int) -> tuple[Any, _Engine, Any]:
        engine = _Engine(_benchmark(_group(count)))
        error, urls = _call(mode, engine, lambda client: client.evaluate(_chain(2), benchmark="b"))
        return error, engine, urls

    error, _, urls = evaluate(LIMIT - 2)
    assert isinstance(error, _Submitted), repr(error)
    assert [text.count(f"{ADMIT}?") for text in urls] == [LIMIT]

    error, engine, urls = evaluate(LIMIT - 1)
    _assert_refused(error, LIMIT + 1)
    assert (engine.requests, urls) == ([("GET", "/v1/benchmarks/b")], ())
