"""What reads a budgeted Candidate with a sf.Router (C12, C15 rule 6d, C16, C17, C18 Budget).

FEATURE: Router placement, the budget.
STORY: as a researcher, my capped Router runs only on an Engine that can run it, and a url4 whose
budget somebody edited is refused.
INVARIANT: the Engine takes a Router for the root only when the Candidate is its block and an inert
description. The budget marker is one more source, so a budgeted root Router needs the placement ID.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from _inline_router_fixtures import SCORER, scoring_router, text_row
from _router_branch_fixtures import OTHER, input_gate, llm_gate
from _router_capability_fixtures import (
    BENCHMARK,
    CAPABILITIES,
    FROZEN_ID,
    ROUTER_ID,
    Engine,
    Reached,
    document,
    linked,
    model,
    router,
)
from _router_fixtures import DECODERS
from _router_member_fixtures import (
    BYTES,
    CALLS,
    compiled,
    llm_router,
    router_first,
    subset_router,
    with_top,
)
from _router_member_fixtures import scoring_router as label_router
from _router_mutations import _named, _top
from _router_stage_fixtures import compile_stage, gate_specs, swapped, vote_router
from test_router_capability_chat import _Engine as ChatEngine
from test_router_capability_chat import _outcomes as chat_outcomes
from test_router_capability_gate import _missing, _submitted
from test_router_capability_replay import _Engine as ReplayEngine
from test_router_capability_replay import _forms, _outcome
from test_router_evaluation_classifier import engine_of, outcome, submission
from test_router_stage_refusals import _refused
from test_router_vote_compile import OPERATORS, VoteEngine

import screamingface as sf
from screamingface._evaluation.capability_requirements import chat_capabilities
from screamingface.errors import PlanningError

PLACEMENT = "router-placement-v1"
_PLACED = (ROUTER_ID, PLACEMENT)
_TWINS = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
_FORMS = pytest.mark.parametrize("raw", [False, True], ids=["recipe", "raw-url4"])
_CHAT_MODES = pytest.mark.parametrize("mode", ["create", "stream", "endpoint"])
_BOTH = pytest.mark.parametrize("decoder", sorted(DECODERS))


def _capped(recipe: sf.Recipe) -> sf.Recipe:
    return sf.WithBudget(recipe, budget_usd=0.5)


# --- the placement capability --------------------------------------------------------------------


@_TWINS
@_FORMS
@pytest.mark.parametrize(
    ("advertised", "missing"),
    [((), [PLACEMENT, ROUTER_ID]), ((ROUTER_ID,), [PLACEMENT]), ((PLACEMENT,), [ROUTER_ID])],
    ids=["none", "root-only", "placement-only"],
)
def test_a_budgeted_root_router_needs_both_ids_before_its_run(
    advertised: tuple[str, ...], missing: list[str], raw: bool, asynchronous: bool
) -> None:
    engine = Engine(document(*advertised))

    (refused,) = _submitted(
        engine, [submission(_capped(router()), raw=raw)], asynchronous=asynchronous
    )

    assert _missing(refused) == missing
    assert engine.log == ([CAPABILITIES] if raw else [BENCHMARK, CAPABILITIES])


@_TWINS
@_FORMS
def test_the_two_ids_let_a_budgeted_root_router_reach_registration(
    raw: bool, asynchronous: bool
) -> None:
    engine = Engine(document(*_PLACED))

    (reached,) = _submitted(
        engine, [submission(_capped(router()), raw=raw)], asynchronous=asynchronous
    )

    assert isinstance(reached, Reached), reached
    assert engine.log[-1] == "register"


@_TWINS
@_FORMS
@pytest.mark.parametrize("build_it", [router_first, lambda: input_gate(router())])
def test_a_budgeted_router_below_the_root_still_needs_both_ids(
    build_it: Callable[[], Any], raw: bool, asynchronous: bool
) -> None:
    engine = Engine(document(ROUTER_ID))

    (refused,) = _submitted(
        engine, [submission(_capped(build_it()), raw=raw)], asynchronous=asynchronous
    )

    assert _missing(refused) == [PLACEMENT]
    assert "register" not in engine.log


@_TWINS
@_FORMS
def test_a_root_router_with_no_budget_still_needs_one_id(raw: bool, asynchronous: bool) -> None:
    engine = Engine(document(ROUTER_ID))

    (reached,) = _submitted(engine, [submission(router(), raw=raw)], asynchronous=asynchronous)

    assert isinstance(reached, Reached), reached


@_TWINS
@_FORMS
def test_a_budget_with_no_router_asks_the_engine_nothing(raw: bool, asynchronous: bool) -> None:
    engine = Engine(document())

    (reached,) = _submitted(
        engine, [submission(_capped(model()), raw=raw)], asynchronous=asynchronous
    )

    assert isinstance(reached, Reached), reached
    assert CAPABILITIES not in engine.log


@_TWINS
@pytest.mark.parametrize("form", ["unsubmitted-capture", "published-score", "regrade"])
def test_a_replay_of_a_budgeted_root_router_needs_the_placement_id(
    form: str, asynchronous: bool
) -> None:
    replay = _forms(_capped(router()))[form]
    short = ReplayEngine(document(ROUTER_ID, FROZEN_ID))
    full = ReplayEngine(document(*_PLACED, FROZEN_ID))

    refused = _outcome(short, replay, asynchronous=asynchronous)
    reached = _outcome(full, replay, asynchronous=asynchronous)

    assert _missing(refused) == [PLACEMENT]
    assert short.log == [*replay.planning, CAPABILITIES]
    assert isinstance(reached, Reached), reached


@pytest.mark.parametrize("build_it", [llm_router, label_router, subset_router, router_first])
def test_the_text_of_a_budgeted_router_asks_for_both_ids(build_it: Callable[[], Any]) -> None:
    assert chat_capabilities(compiled(_capped(build_it()))) == set(_PLACED)


def test_the_text_with_no_budget_or_no_router_asks_for_what_it_did() -> None:
    assert chat_capabilities(compiled(llm_router())) == {ROUTER_ID}
    assert chat_capabilities(compiled(_capped(model()))) == frozenset()


# --- the classifier and the operator catalog -----------------------------------------------------


@_TWINS
@_FORMS
def test_a_budgeted_scoring_router_needs_its_catalogue_row(raw: bool, asynchronous: bool) -> None:
    absent, listed = engine_of([]), engine_of([text_row()])
    value = submission(_capped(scoring_router()), raw=raw)

    refused = outcome(absent, value, asynchronous=asynchronous)
    reached = outcome(listed, value, asynchronous=asynchronous)

    assert type(refused) is PlanningError, refused
    assert refused.code == "routing_profile_not_found"
    assert refused.details == {"path": "/v1/classifiers", "classifier": SCORER}
    assert isinstance(reached, Reached), reached


@_TWINS
def test_a_budgeted_vote_router_reads_the_operator_catalog_once(asynchronous: bool) -> None:
    engine = VoteEngine(document(*_PLACED))

    (reached,) = _submitted(
        engine, [submission(_capped(vote_router()), raw=False)], asynchronous=asynchronous
    )

    assert isinstance(reached, Reached), reached
    assert engine.log.count(OPERATORS) == 1


# --- chat ----------------------------------------------------------------------------------------


_CHAT: dict[str, Callable[[], Any]] = {
    "root": lambda: _capped(router()),
    "member": lambda: _capped(router_first()),
    "branch": lambda: _capped(input_gate(router())),
    "member-url4": lambda: compiled(_capped(router_first())),
    "branch-url4": lambda: compiled(_capped(input_gate(router()))),
    "evaluation-url4": lambda: linked(_capped(input_gate(router()))),
}


@_TWINS
@_CHAT_MODES
@pytest.mark.parametrize("name", _CHAT)
def test_chat_refuses_a_budgeted_router_before_any_request(
    name: str, mode: str, asynchronous: bool
) -> None:
    engine = ChatEngine(document(*_PLACED))

    (refused,) = chat_outcomes(engine, [_CHAT[name]()], mode, asynchronous=asynchronous)

    assert type(refused) is PlanningError, refused
    assert (refused.code, refused.permanent) == ("recipe_not_supported", True)
    assert engine.log == []


# --- rule 6d: the edited budget ------------------------------------------------------------------


def _marked(url4: str, budgeted: str) -> str:
    marker = _named(_top(budgeted), "_sf_budget")
    return with_top(url4, lambda sources: [*sources[:-1], marker, sources[-1]])


def _without_marker(url4: str) -> str:
    return with_top(url4, lambda sources: [item for item in sources if item.name != "_sf_budget"])


def _stage(value: sf.Router) -> sf.Recipe:
    return value >> sf.Model("acme/after")


@_BOTH
def test_a_marker_added_by_hand_is_valid_only_as_the_text_the_compiler_writes(
    decoder: str,
) -> None:
    same, other = input_gate(llm_router(), OTHER), llm_gate(llm_router(), OTHER)

    # A Gate that reads the question alone has no call before it, so the marker is the whole change.
    edited = _marked(compiled(same), compiled(_capped(same)))
    assert edited == compiled(_capped(same))
    assert DECODERS[decoder](edited)
    # The selector call comes before this Gate: its decision must count that call.
    assert _refused(decoder, _marked(compiled(other), compiled(_capped(other)))) == BYTES


@_BOTH
def test_a_budget_taken_away_from_a_router_stage_is_refused(decoder: str) -> None:
    url4 = _without_marker(compiled(_capped(_stage(label_router()))))

    assert _refused(decoder, url4) in {BYTES, CALLS}


def _no_classify(url4: str) -> str:
    entry = '["/ensemble/router/v1/classify",[["binding","router_1"]]],'
    return swapped(url4, entry, "", count=2)


def _other_router(url4: str) -> str:
    entry = '"/ensemble/router/v1/classify",[["binding","router_{}"]]'
    return swapped(url4, entry.format(1), entry.format(2), count=2)


@_BOTH
@pytest.mark.parametrize("edit", [_no_classify, _other_router])
def test_a_decision_that_does_not_count_the_classify_call_is_refused(
    edit: Callable[[str], str], decoder: str
) -> None:
    url4 = compiled(_capped(_stage(label_router())))
    assert DECODERS[decoder](url4)

    assert _refused(decoder, edit(url4)) == BYTES


@_BOTH
@pytest.mark.parametrize("cap", ["0", "-1"])
def test_a_cap_no_author_can_write_is_a_metadata_refusal(cap: str, decoder: str) -> None:
    url4 = compiled(_capped(llm_router()))

    edited = swapped(url4, "_sf_budget:0.0:usd=0.5:", f"_sf_budget:0.0:usd={cap}:")

    assert _refused(decoder, edited) == BYTES


@_BOTH
def test_an_estimate_with_no_budget_is_refused(decoder: str) -> None:
    gate = input_gate(sf.Estimate(llm_router(), usd=0.01), OTHER)
    url4 = compile_stage(_capped(gate)).url4
    (spec,) = gate_specs(url4)
    assert '"usd":0.01' in spec

    assert _refused(decoder, _without_marker(url4))
