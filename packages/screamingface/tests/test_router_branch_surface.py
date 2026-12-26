"""How a sf.Router is written as a branch of a sf.Gate, and what still refuses it (C18).

FEATURE: Router placement, the Gate branch.
STORY: as a researcher, I send the hard questions of my benchmark to a Router and the rest to one
model; a place that still takes no Router tells me so while I write the recipe.
INVARIANT: only the sf.Router itself, with an inline definition, is a branch. A Recipe that holds
one is none, and a Gate with such a branch is the whole Recipe or it is refused.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from _prepared_input_fixtures import Inputs, prepare
from _router_branch_fixtures import BRANCH, OTHER, PANEL, input_gate, panel_gate
from _router_last_fixtures import draft_then, pair
from _router_member_fixtures import llm_router, router_first
from _router_stage_fixtures import AFTER, compile_stage, vote_router

import screamingface as sf
from screamingface._surface.lowering import lower
from screamingface.branch import BranchNode

UNSUPPORTED = "cannot hold a sf.Router: this placement is not supported in this version"
_GATES: dict[str, Callable[[Any, Any], sf.Recipe]] = {"input": input_gate, "panel": panel_gate}
_FORMS = pytest.mark.parametrize("form", sorted(_GATES))
_SIDES = pytest.mark.parametrize("side", ["then", "otherwise"])


def _routed(form: str, side: str, value: object) -> sf.Recipe:
    other = OTHER if form == "input" else sf.Vote()
    branches = (value, other) if side == "then" else (other, value)
    return _GATES[form](*branches)


# --- accepted and lowered ------------------------------------------------------------------------


@_FORMS
@_SIDES
@pytest.mark.parametrize("build", [llm_router, vote_router], ids=["one", "all"])
def test_a_branch_is_the_router_itself(
    build: Callable[[], sf.Router], side: str, form: str
) -> None:
    lowered = lower(_routed(form, side, build()))

    assert isinstance(lowered, BranchNode)
    assert lowered.body("then" if side == "then" else "otherwise") == build()
    assert lowered.decision is None
    assert (lowered.panel is None) == (form == "input")


@_FORMS
def test_both_branches_can_be_routers(form: str) -> None:
    lowered = lower(_GATES[form](llm_router(), llm_router("second")))

    assert isinstance(lowered, BranchNode)
    assert (lowered.then, lowered.otherwise) == (llm_router(), llm_router("second"))


def test_an_estimate_stands_on_a_router_branch() -> None:
    gate = input_gate(sf.Estimate(llm_router(), usd=0.01, tokens=100))
    lowered = lower(gate)

    assert isinstance(lowered, BranchNode)
    assert lowered.then == llm_router()
    assert lowered.estimates == ({"usd": 0.01, "tokens": 100}, None)
    # An estimate needs a budget, and sf.WithBudget takes no Router yet: the compile says so.
    with pytest.raises(ValueError, match="sf.Estimate needs sf.WithBudget"):
        compile_stage(gate)


@pytest.mark.parametrize("name", sorted(BRANCH))
def test_the_gate_can_be_shown_and_lowered_again(name: str) -> None:
    gate = BRANCH[name].build()
    once = lower(gate)

    assert repr(gate)
    assert lower(once) is once


# --- a branch that is not the bare Router --------------------------------------------------------


def _prepared() -> sf.Router:
    router = llm_router()
    return router.with_prepared_definition(
        prepare(Inputs(), "sync", "prepare_router_definition", router)
    )


HOLDERS: dict[str, Callable[[], sf.Recipe]] = {
    "prepared": _prepared,
    "chain-that-ends-in-it": lambda: draft_then(llm_router()),
    "chain-of-one": lambda: sf.Pipeline([llm_router()]),
    "chain-of-two-routers": pair,
    "chain-that-starts-with-it": lambda: llm_router() >> sf.Model(AFTER),
    "fusion-member": router_first,
    "gate-that-has-it-as-then": lambda: input_gate(llm_router()),
    "panel-gate-that-has-it-as-otherwise": lambda: panel_gate(sf.Vote(), llm_router()),
}


@_FORMS
@_SIDES
@pytest.mark.parametrize("holder", sorted(HOLDERS))
def test_a_prepared_router_and_a_recipe_that_holds_a_router_are_no_branch(
    holder: str, side: str, form: str
) -> None:
    value = HOLDERS[holder]()

    with pytest.raises(TypeError) as caught:
        _routed(form, side, value)

    assert str(caught.value) == f"sf.Gate {side}= {UNSUPPORTED}"


# --- a place that takes no Gate with a Router branch ---------------------------------------------


_LINE = sf.escalate_if(sf.unanswered())
PLACES: dict[str, tuple[Callable[[sf.Recipe], object], str]] = {
    "stage-after": (lambda gate: sf.Model("a/b") >> gate, "Pipeline stage"),
    "stage-before": (lambda gate: gate >> sf.Model("a/b"), "Pipeline stage"),
    "stage-before-a-router": (lambda gate: gate >> llm_router("second"), "Pipeline stage"),
    "stage-after-a-router": (lambda gate: llm_router("second") >> gate, "Pipeline stage"),
    "named-chain": (lambda gate: sf.Pipeline([gate], name="mine"), "Pipeline stage"),
    "optional-chain": (lambda gate: sf.Pipeline([gate], optional=True), "Pipeline stage"),
    "member": (lambda gate: sf.Fanout([gate, OTHER]), "sf.Fanout member"),
    "writer": (
        lambda gate: sf.Fanout(["a/b", "a/c"]) >> sf.Synthesize(gate),
        "sf.Synthesize model",
    ),
    "tier": (lambda gate: sf.Cascade(gate, _LINE, OTHER), "sf.Cascade tier"),
    "last-tier": (lambda gate: sf.Cascade(OTHER, _LINE, gate), "sf.Cascade tier"),
    "budget": (lambda gate: sf.WithBudget(gate, max_tokens=10), "sf.WithBudget recipe"),
    "loop-member": (
        lambda gate: sf.CorrectiveLoop([gate, "a/b"], judge="a/j"),
        "CorrectiveLoop member",
    ),
    "loop-judge": (
        lambda gate: sf.CorrectiveLoop(["a/b", "a/c"], judge=gate),
        "CorrectiveLoop judge",
    ),
    "self-corrective": (sf.SelfCorrective, "SelfCorrective model"),
}


@_FORMS
@_SIDES
@pytest.mark.parametrize("place", sorted(PLACES))
def test_a_gate_with_a_router_branch_is_the_whole_recipe(place: str, side: str, form: str) -> None:
    build, position = PLACES[place]
    gate = _routed(form, side, llm_router())

    with pytest.raises(TypeError) as caught:
        build(gate)

    assert str(caught.value) == f"{position} {UNSUPPORTED}"


def test_a_skip_gate_with_a_router_is_no_member() -> None:
    with pytest.raises(TypeError) as caught:
        sf.Fanout([input_gate(llm_router(), None), OTHER])

    assert str(caught.value) == f"sf.Fanout member {UNSUPPORTED}"


def test_the_same_gates_with_no_router_keep_their_places() -> None:
    gate = input_gate("a/b")

    assert sf.Model("a/a") >> gate >> sf.Model(AFTER)
    assert input_gate(OTHER, gate)
    assert sf.Fanout([input_gate("a/b", None), *PANEL])
