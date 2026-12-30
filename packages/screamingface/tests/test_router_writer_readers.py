"""What reads a compiled Fusion that a sf.Router writes (C12, C16, C17, C18).

FEATURE: Router placement, the Fusion synthesizer (N-A to N-D, D16 and the site limit).
STORY: as a researcher, my Fusion with a Router as its writer runs only on an Engine that can run
it, its classifier is checked before a Run exists, and chat refuses it before any request.
WHY one case per reader: a reader that looks only at the members of a Fusion finds no Router here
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
from _router_fixtures import protocol
from _router_member_fixtures import scoring_router as label_router
from _router_mutations import with_node
from _router_stage_fixtures import compile_stage, vote_router, without_metadata
from _router_writer_fixtures import WRITES, block, writer_url4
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
from test_router_site_limit import LIMIT, _assert_not_sent, _assert_sent, _evaluation, _group
from test_router_site_limit import _router as limit_router
from test_router_vote_compile import OPERATORS, VoteEngine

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
_MEMBERS = ["provider/code", "provider/math"]
_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_CHAT_MODES = pytest.mark.parametrize("mode", ["create", "stream", "endpoint"])
_FORMS = pytest.mark.parametrize("raw", [False, True], ids=["recipe", "raw-url4"])


# --- N-A: the placement capability ---------------------------------------------------------------


@_TWINS
@_FORMS
@pytest.mark.parametrize(
    ("advertised", "missing"),
    [((), [PLACEMENT, ROUTER_ID]), ((ROUTER_ID,), [PLACEMENT]), ((PLACEMENT,), [ROUTER_ID])],
    ids=["none", "root-only", "placement-only"],
)
def test_a_router_that_writes_needs_the_placement_id_before_its_run(
    advertised: tuple[str, ...], missing: list[str], raw: bool, asynchronous: bool
) -> None:
    engine = Engine(document(*advertised))

    (refused,) = _submitted(
        engine, [submission(block(router(), _MEMBERS), raw=raw)], asynchronous=asynchronous
    )

    assert _missing(refused) == missing
    assert engine.log == ([CAPABILITIES] if raw else [BENCHMARK, CAPABILITIES])


@_TWINS
def test_the_advertised_ids_let_the_fusion_reach_registration(asynchronous: bool) -> None:
    engine = Engine(document(*_PLACED))

    (reached,) = _submitted(
        engine, [submission(block(router(), _MEMBERS), raw=False)], asynchronous=asynchronous
    )

    assert isinstance(reached, Reached), reached
    assert engine.log[:3] == [BENCHMARK, CAPABILITIES, MODELS]
    assert engine.log[-1] == "register"


@_TWINS
@pytest.mark.parametrize("form", ["unsubmitted-capture", "published-score", "regrade"])
def test_a_replay_of_the_fusion_needs_the_placement_id(form: str, asynchronous: bool) -> None:
    replay = _forms(block(router(), _MEMBERS))[form]
    short = ReplayEngine(document(ROUTER_ID, FROZEN_ID))
    full = ReplayEngine(document(*_PLACED, FROZEN_ID))

    refused = _outcome(short, replay, asynchronous=asynchronous)
    reached = _outcome(full, replay, asynchronous=asynchronous)

    assert _missing(refused) == [PLACEMENT]
    assert short.log == [*replay.planning, CAPABILITIES]
    assert isinstance(reached, Reached), reached


@pytest.mark.parametrize("name", sorted(WRITES))
def test_the_text_of_each_fusion_asks_for_placement(name: str) -> None:
    text = writer_url4(name)

    assert chat_capabilities(text) == set(_PLACED)
    assert _router_below_root(text) == "metadata"


@pytest.mark.parametrize("name", sorted(WRITES))
def test_the_router_is_found_with_no_metadata(name: str) -> None:
    # INVARIANT: the result names the Router block, as for a root Router; the context the block
    # reads tells them apart.
    assert _router_below_root(without_metadata(writer_url4(name))) == "executable"


# --- N-B and N-C: the classifier and the operator catalog ----------------------------------------


@_TWINS
@_FORMS
def test_a_scoring_router_that_writes_needs_its_catalogue_row(
    raw: bool, asynchronous: bool
) -> None:
    absent, listed = engine_of([]), engine_of([text_row()])
    value = submission(block(scoring_router(), _MEMBERS), raw=raw)

    refused = outcome(absent, value, asynchronous=asynchronous)
    reached = outcome(listed, value, asynchronous=asynchronous)

    assert type(refused) is PlanningError, refused
    assert (refused.code, refused.permanent) == ("routing_profile_not_found", True)
    assert refused.details == {"path": "/v1/classifiers", "classifier": SCORER}
    assert_stopped_at_the_catalogue(absent, raw=raw)
    assert isinstance(reached, Reached), reached
    assert listed.log[-2:] == [CLASSIFIERS, "register"]


def test_the_recipe_walks_find_the_router_that_writes() -> None:
    assert label_router() in recipe_routers([entry_recipe(block(label_router()))])
    assert recipes_need_operators([block(vote_router())])
    assert not recipes_need_operators([block(label_router())])


@_TWINS
def test_a_vote_that_writes_reads_the_operator_catalog_once(asynchronous: bool) -> None:
    engine = VoteEngine(document(*_PLACED))

    (reached,) = _submitted(
        engine, [submission(block(vote_router(), _MEMBERS), raw=False)], asynchronous=asynchronous
    )

    assert isinstance(reached, Reached), reached
    assert engine.log.count(OPERATORS) == 1


# --- N-D: chat -----------------------------------------------------------------------------------


_CHAT: dict[str, Callable[[], Any]] = {
    "recipe": lambda: block(router(), _MEMBERS),
    "vote-recipe": lambda: block(vote_router(), _MEMBERS),
    "candidate-url4": lambda: writer_url4("llm"),
    "evaluation-url4": lambda: linked(block(router(), _MEMBERS)),
    "inner-evaluation-url4": lambda: protocol(writer_url4("llm")),
    "no-metadata": lambda: without_metadata(writer_url4("llm")),
    "no-metadata-quorum": lambda: without_metadata(writer_url4("quorum")),
    "wrong-binding": lambda: with_node(
        writer_url4("llm"), lambda recipe: recipe.update(binding="model_1")
    ),
}


@_TWINS
@_CHAT_MODES
@pytest.mark.parametrize("name", _CHAT)
def test_chat_refuses_the_fusion_before_any_request(
    name: str, mode: str, asynchronous: bool
) -> None:
    engine = ChatEngine(document(*_PLACED))

    (refused,) = chat_outcomes(engine, [_CHAT[name]()], mode, asynchronous=asynchronous)

    assert type(refused) is PlanningError, refused
    assert (refused.code, refused.permanent) == ("recipe_not_supported", True)
    assert "a sf.Router runs only at the root" in refused.message
    assert engine.log == []


# --- D16 and the plan ----------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(WRITES))
def test_no_fusion_that_a_router_writes_is_rebuilt_as_code(name: str) -> None:  # D16
    text = writer_url4(name)

    for read in (rebuild, _to_python):
        with pytest.raises(ValueError, match=_CANNOT_REBUILD):
            read(text)


@pytest.mark.parametrize("name", sorted(WRITES))
def test_the_plan_declares_the_router_once(name: str) -> None:
    plan = compile_stage(WRITES[name].build())

    assert (sum(item.kind == "router" for item in plan.operations), plan.kind) == (1, "fusion")


# --- the site limit ------------------------------------------------------------------------------


def test_the_router_that_writes_counts_once() -> None:
    candidate = compile_candidate(block(limit_router())).url4

    _assert_sent(_evaluation(_group(LIMIT - 1), candidate=candidate, uses=2))
    _assert_not_sent(_evaluation(_group(LIMIT), candidate=candidate, uses=2), LIMIT + 1)
