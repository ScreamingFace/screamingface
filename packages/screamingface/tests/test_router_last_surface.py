"""How a chain that ends in a sf.Router is written, lowered and refused (C18).

FEATURE: Router placement, the last stage of a Pipeline.
STORY: as a researcher, I write ``model >> router`` and the Router classifies the model's answer; a
place a Router still cannot take tells me so while I write the recipe.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from _prepared_input_fixtures import Inputs, prepare
from _router_decision_fixtures import ANSWERED
from _router_last_fixtures import DRAFT, LAST, combined_then, draft_then, pair
from _router_member_fixtures import SIBLING, llm_router, router_first
from _router_stage_fixtures import AFTER, compile_stage

import screamingface as sf
from screamingface._surface.lowering import lower
from screamingface.branch import BranchNode

UNSUPPORTED = "cannot hold a sf.Router: this placement is not supported in this version"


def _stages(value: object) -> tuple[sf.Recipe, ...]:
    assert isinstance(value, sf.Pipeline)
    return value._stage_values()


def _generated(value: object) -> tuple[object, object]:
    assert isinstance(value, BranchNode)
    assert (value.condition, value.panel, value.otherwise) == (ANSWERED, None, "abstain")
    return value.decision, value.then


# --- accepted and lowered ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "build",
    [
        lambda: draft_then(llm_router()),
        lambda: sf.Pipeline([llm_router()]),
        lambda: sf.Pipeline([llm_router()], name="mine"),
        lambda: combined_then(llm_router()),
    ],
    ids=["draft", "alone", "alone-named", "combined"],
)
def test_a_last_router_with_no_router_before_it_makes_no_gate(
    build: Callable[[], sf.Pipeline],
) -> None:
    chain = build()

    assert lower(chain) is chain
    assert _stages(chain)[-1] == llm_router()


def test_the_second_of_two_routers_is_the_whole_then() -> None:
    (gate,) = _stages(lower(pair()))

    # INVARIANT (C18): the `then` is the Router itself, with no Pipeline around it.
    assert _generated(gate) == (llm_router(), llm_router("second"))


def test_a_stage_between_two_routers_makes_the_then_a_pipeline() -> None:
    (gate,) = _stages(lower(LAST["stage-between"].build()))

    decision, then = _generated(gate)
    assert decision == llm_router()
    assert isinstance(then, sf.Pipeline)
    assert not then._is_named
    assert _stages(then) == (sf.Model("acme/b"), llm_router("second"))


def test_the_last_of_three_routers_is_in_the_innermost_then() -> None:
    (outer,) = _stages(lower(LAST["three-routers"].build()))

    first, chain = _generated(outer)
    (inner,) = _stages(chain)
    assert first == llm_router()
    assert _generated(inner) == (llm_router("second"), llm_router("third"))


@pytest.mark.parametrize("name", sorted(LAST))
def test_a_second_lowering_returns_the_same_value(name: str) -> None:
    once = lower(LAST[name].build())

    assert lower(once) is once


def test_both_spellings_give_one_chain() -> None:
    assert sf.Model(DRAFT) >> llm_router() == draft_then(llm_router())
    assert pair() == sf.Pipeline([llm_router(), llm_router("second")])
    assert sf.Pipeline([sf.Pipeline([llm_router()])]) == sf.Pipeline([llm_router()])


def test_a_chain_that_ends_in_a_router_can_go_on() -> None:
    chain = sf.Model(DRAFT) >> llm_router()

    assert chain >> sf.Model(AFTER) == sf.Pipeline([DRAFT, llm_router(), AFTER])
    assert pair() >> sf.Model(AFTER) == sf.Pipeline([llm_router(), llm_router("second"), AFTER])


def test_a_chain_of_one_router_is_not_the_router() -> None:
    chain, alone = sf.Pipeline([llm_router()]), llm_router()

    assert (compile_stage(chain).kind, compile_stage(alone).kind) == ("pipeline", "router")


# --- still refused -------------------------------------------------------------------------------


def _prepared() -> sf.Router:
    router = llm_router()
    return router.with_prepared_definition(
        prepare(Inputs(), "sync", "prepare_router_definition", router)
    )


STAGES: dict[str, Callable[[], object]] = {
    "prepared": lambda: sf.Model(DRAFT) >> _prepared(),
    "prepared-alone": lambda: sf.Pipeline([_prepared()]),
    "prepared-after-a-router": lambda: llm_router("other") >> _prepared(),
    "optional": lambda: sf.Pipeline([DRAFT, llm_router()], optional=True),
    "named-chain-as-the-last-stage": lambda: (
        sf.Model(DRAFT) >> sf.Pipeline(["acme/b", llm_router()], name="tail")
    ),
    "named-chain-before-a-stage": lambda: (
        sf.Pipeline([DRAFT, llm_router()], name="head") >> sf.Model(AFTER)
    ),
    "named-chain-alone": lambda: sf.Pipeline([sf.Pipeline([llm_router()], name="one")]),
    "member-block-then-router": lambda: router_first() >> llm_router("last"),
}


@pytest.mark.parametrize("name", sorted(STAGES))
def test_a_chain_position_that_takes_no_router_stays_refused(name: str) -> None:
    with pytest.raises(TypeError) as caught:
        STAGES[name]()

    assert str(caught.value) == f"Pipeline stage {UNSUPPORTED}"


def _gate(then: sf.Recipe | str = SIBLING, otherwise: sf.Recipe | str = SIBLING) -> sf.Gate:
    choice = sf.RegexClassifier([("x", "x")])
    return sf.Gate(when=sf.label(choice) == "x", then=then, otherwise=otherwise)


POSITIONS: dict[str, Callable[[sf.Recipe], object]] = {
    "sf.Fanout member": lambda chain: sf.Fanout([chain, SIBLING]),
    "sf.Synthesize model": lambda chain: sf.Fanout([SIBLING, "a/b"]) >> sf.Synthesize(chain),
    "sf.Gate then=": lambda chain: _gate(then=chain),
    "sf.Gate otherwise=": lambda chain: _gate(otherwise=chain),
    "sf.Cascade tier": lambda chain: sf.Cascade(chain, sf.escalate_if(sf.unanswered()), SIBLING),
    "sf.WithBudget recipe": lambda chain: sf.WithBudget(chain, max_tokens=10),
}


@pytest.mark.parametrize("position", sorted(POSITIONS))
def test_every_other_position_refuses_a_chain_that_ends_in_a_router(position: str) -> None:
    with pytest.raises(TypeError) as caught:
        POSITIONS[position](draft_then(llm_router()))

    assert str(caught.value) == f"{position} {UNSUPPORTED}"
