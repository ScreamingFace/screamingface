"""What reads a compiled Recipe that ends in a sf.Router (C12, C16, C17, C18).

FEATURE: Router placement, the last stage of a Pipeline (N-A to N-D, D16 and the site limit).
STORY: as a researcher, my chain that ends in a Router runs only on an Engine that can run it, its
classifier is checked before a Run exists, and chat refuses it before any request.
WHY one case per reader: a reader that looks only at the decision of a Gate finds no Router here
and says nothing, so only a case of its own shows it.
"""

from __future__ import annotations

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
from _router_fixtures import DECODERS, protocol, refusal
from _router_last_fixtures import LAST, combined_then, last_url4
from _router_member_fixtures import BYTES, compiled, llm_router
from _router_member_fixtures import scoring_router as label_router
from _router_mutations import with_node
from _router_stage_fixtures import (
    compile_stage,
    last_stage,
    swapped,
    vote_router,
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


def _after_a_model(value: sf.Router) -> sf.Recipe:
    return sf.Model("provider/code") >> value


def _alone(value: sf.Router) -> sf.Recipe:
    return sf.Pipeline([value])


def _after_a_router(value: sf.Router) -> sf.Recipe:
    """``value`` is the whole ``then`` of the Gate that another Router decides."""

    return router() >> value


_PLACES = pytest.mark.parametrize(
    "place", [_after_a_model, _alone, _after_a_router], ids=["last", "alone", "then"]
)


# --- N-A: the placement capability ---------------------------------------------------------------


@_TWINS
@_FORMS
@_PLACES
@pytest.mark.parametrize(
    ("advertised", "missing"),
    [((), [PLACEMENT, ROUTER_ID]), ((ROUTER_ID,), [PLACEMENT]), ((PLACEMENT,), [ROUTER_ID])],
    ids=["none", "root-only", "placement-only"],
)
def test_a_chain_that_ends_in_a_router_needs_the_placement_id_before_its_run(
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
def test_the_advertised_ids_let_the_chain_reach_registration(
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
def test_a_replay_of_the_chain_needs_the_placement_id(form: str, asynchronous: bool) -> None:
    replay = _forms(_after_a_model(router()))[form]
    short = ReplayEngine(document(ROUTER_ID, FROZEN_ID))
    full = ReplayEngine(document(*_PLACED, FROZEN_ID))

    refused = _outcome(short, replay, asynchronous=asynchronous)
    reached = _outcome(full, replay, asynchronous=asynchronous)

    assert _missing(refused) == [PLACEMENT]
    assert short.log == [*replay.planning, CAPABILITIES]
    assert isinstance(reached, Reached), reached


@pytest.mark.parametrize("name", sorted(LAST))
def test_the_text_of_each_chain_asks_for_placement(name: str) -> None:
    text = last_url4(name)

    assert chat_capabilities(text) == set(_PLACED)
    assert _router_below_root(text) == "metadata"


# --- the calls of a text with no metadata --------------------------------------------------------


@pytest.mark.parametrize("name", sorted(set(LAST) - {"alone", "alone-named"}))
def test_a_router_that_reads_a_stage_is_found_with_no_metadata(name: str) -> None:
    # INVARIANT: the result names the Router block, as for a root Router; what the block reads
    # tells them apart.
    assert _router_below_root(without_metadata(last_url4(name))) == "executable"


@pytest.mark.parametrize("name", ["alone", "alone-named"])
def test_a_chain_of_one_with_no_metadata_is_the_text_of_the_root_router(name: str) -> None:
    text = without_metadata(last_url4(name))

    assert text == without_metadata(compiled(llm_router()))
    assert _router_below_root(text) is None


def test_a_root_router_that_reads_only_the_question_stays_allowed() -> None:
    # A name that is only text, or that no source of the Candidate has, is no stage.
    url4 = without_metadata(compiled(llm_router()))
    escaped = swapped(url4, "{input: '$input'}", "{input: '$$model_1 $input $other'}")

    assert _router_below_root(url4) is None
    assert _router_below_root(escaped) is None


# --- N-B and N-C: the classifier and the operator catalog ----------------------------------------


@_TWINS
@_FORMS
@_PLACES
def test_a_last_scoring_router_needs_its_catalogue_row(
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
def test_the_recipe_walks_find_the_last_router_of_an_authored_chain(
    place: Callable[[sf.Router], sf.Recipe],
) -> None:
    assert label_router() in recipe_routers([entry_recipe(place(label_router()))])
    assert recipes_need_operators([place(vote_router())])
    assert not recipes_need_operators([place(label_router())])


@_TWINS
@_PLACES
def test_a_last_vote_reads_the_operator_catalog_once(
    place: Callable[[sf.Router], sf.Recipe], asynchronous: bool
) -> None:
    engine = VoteEngine(document(*_PLACED))

    (reached,) = _submitted(
        engine, [submission(place(vote_router()), raw=False)], asynchronous=asynchronous
    )

    assert isinstance(reached, Reached), reached
    assert engine.log.count(OPERATORS) == 1


# --- N-D: chat -----------------------------------------------------------------------------------


def _with_binding(binding: str) -> str:
    return with_node(last_url4("draft"), lambda recipe: recipe.update(binding=binding))


_CHAT: dict[str, Callable[[], Any]] = {
    "recipe": lambda: _after_a_model(router()),
    "vote-recipe": lambda: _after_a_model(vote_router()),
    "chain-of-one": lambda: _alone(router()),
    "two-routers": lambda: _after_a_router(router()),
    "candidate-url4": lambda: last_url4("draft"),
    "evaluation-url4": lambda: linked(_after_a_model(router())),
    "inner-evaluation-url4": lambda: protocol(last_url4("two-routers")),
    "no-metadata": lambda: without_metadata(last_url4("draft")),
    "no-metadata-combined": lambda: without_metadata(last_url4("combined")),
    "wrong-binding": lambda: _with_binding("model_1"),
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


@pytest.mark.parametrize("name", sorted(LAST))
def test_no_chain_that_ends_in_a_router_is_rebuilt_as_code(name: str) -> None:  # D16
    text = last_url4(name)

    for read in (rebuild, _to_python):
        with pytest.raises(ValueError, match=_CANNOT_REBUILD):
            read(text)


@pytest.mark.parametrize("decoder", sorted(DECODERS))
def test_the_name_of_a_chain_of_one_is_the_name_of_its_router(decoder: str) -> None:
    def named(chain: str, only: str) -> str:
        def edit(recipe: dict[str, Any]) -> None:
            recipe["name"] = chain
            last_stage(recipe)["name"] = only

        return with_node(last_url4("alone"), edit)

    assert DECODERS[decoder](named("renamed", "renamed"))
    assert refusal(DECODERS[decoder], named("first", "renamed"))[0] == BYTES


def test_the_plan_of_a_chain_declares_the_last_router_once() -> None:
    plan = compile_stage(combined_then(llm_router()))

    assert (sum(item.kind == "router" for item in plan.operations), plan.kind) == (1, "pipeline")


# --- the site limit ------------------------------------------------------------------------------


@pytest.mark.parametrize("count", [1, 2])
def test_each_router_of_the_chain_counts_once(count: int) -> None:
    chain = sf.Pipeline([limit_router() for _ in range(count)])
    candidate = compile_candidate(chain).url4

    _assert_sent(_evaluation(_group(LIMIT - count), candidate=candidate, uses=2))
    _assert_not_sent(_evaluation(_group(LIMIT - count + 1), candidate=candidate, uses=2), LIMIT + 1)
