"""How ``sf.Synthesize(router)`` is written, lowered and refused (C18).

FEATURE: Router placement, the Fusion synthesizer (test-plan rows F8.3, F8.4 and F8.5).
STORY: as a researcher, I let a Router choose the model that writes the answer of my Fusion; a
place a Router still cannot take tells me so while I write the recipe.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from _prepared_input_fixtures import Inputs, prepare
from _router_member_fixtures import SIBLING, WRITER, llm_router
from _router_stage_fixtures import AFTER, compile_stage
from _router_writer_fixtures import PAIR, WRITES, block, combined

import screamingface as sf
from screamingface._surface.lowering import lower
from screamingface.fusion import FusionNode

UNSUPPORTED = "cannot hold a sf.Router: this placement is not supported in this version"


# --- accepted and lowered ------------------------------------------------------------------------


def test_the_block_lowers_to_a_fusion_that_the_router_writes() -> None:  # F2.1
    lowered = lower(block(llm_router()))

    assert isinstance(lowered, FusionNode)
    assert lowered.synthesizer == llm_router()
    assert lowered.members == (sf.Model("acme/a"), sf.Model("acme/b"))


def test_after_a_narrow_step_the_router_is_the_last_stage() -> None:  # F8.5
    lowered = lower(combined(llm_router()))

    assert isinstance(lowered, sf.Pipeline)
    assert lowered._stage_values()[-1] == llm_router()
    assert compile_stage(lowered).kind == "pipeline"


@pytest.mark.parametrize("name", sorted(WRITES))
def test_a_second_lowering_returns_the_same_value(name: str) -> None:
    once = lower(WRITES[name].build())

    assert lower(once) is once


def test_the_block_keeps_its_equality_and_its_text() -> None:
    assert block(llm_router()) == block(llm_router())
    assert block(llm_router()) != block(llm_router("second"))
    assert "Router" in repr(block(llm_router()))


def test_a_model_writer_is_unchanged() -> None:  # the control
    lowered = lower(sf.Fanout(PAIR) >> sf.Synthesize(WRITER))

    assert isinstance(lowered, FusionNode)
    assert lowered.synthesizer == sf.Model(WRITER)


# --- still refused -------------------------------------------------------------------------------


def test_a_router_writer_takes_no_prompt() -> None:  # F8.3
    with pytest.raises(ValueError) as caught:
        sf.Synthesize(llm_router(), prompt="p")

    assert str(caught.value) == (
        "sf.Synthesize prompt= needs a model route or a sf.Model: "
        "a recipe writer uses its own prompts"
    )


def _prepared() -> sf.Router:
    router = llm_router()
    ref = prepare(Inputs(), "sync", "prepare_router_definition", router)
    assert isinstance(ref, sf.PreparedRouterDefinition), ref
    return router.with_prepared_definition(ref)


def _gate() -> sf.Gate:
    choice = sf.RegexClassifier([("x", "x")])
    return sf.Gate(when=sf.label(choice) == "x", then=llm_router(), otherwise=SIBLING)


WRITERS: dict[str, Callable[[], sf.Recipe]] = {
    "prepared": _prepared,
    "router-then-model": lambda: llm_router() >> sf.Model(AFTER),  # F8.4
    "model-then-router": lambda: sf.Model(AFTER) >> llm_router(),
    "chain-of-one": lambda: sf.Pipeline([llm_router()]),
    "block": lambda: block(llm_router()),
    "member-block": lambda: sf.Fanout([llm_router(), SIBLING]) >> sf.Synthesize(WRITER),
    "gate-branch": _gate,
}


@pytest.mark.parametrize("name", sorted(WRITERS))
def test_a_prepared_router_or_a_recipe_that_holds_one_is_no_writer(name: str) -> None:
    writer = WRITERS[name]()

    with pytest.raises(TypeError) as caught:
        sf.Synthesize(writer)

    assert str(caught.value) == f"sf.Synthesize model {UNSUPPORTED}"


@pytest.mark.parametrize("name", ["prepared", "router-then-model", "chain-of-one"])
def test_a_direct_fusion_node_refuses_the_same_writers(name: str) -> None:
    with pytest.raises(TypeError) as caught:
        FusionNode(PAIR, synthesizer=WRITERS[name]())

    assert str(caught.value) == f"the writer {UNSUPPORTED}"


@pytest.mark.parametrize("router_at", [0, 1])
def test_a_block_with_a_router_member_takes_no_router_writer(router_at: int) -> None:
    members: list[str | sf.Recipe] = [SIBLING]
    members.insert(router_at, llm_router())

    with pytest.raises(TypeError) as caught:
        block(llm_router("last"), members)
    with pytest.raises(TypeError) as direct:
        FusionNode(members, synthesizer=llm_router("last"))

    assert str(caught.value) == f"sf.Synthesize model {UNSUPPORTED}"
    assert str(direct.value) == f"the writer {UNSUPPORTED}"


POSITIONS: dict[str, Callable[[sf.Recipe], object]] = {
    "sf.Fanout member": lambda value: sf.Fanout([value, SIBLING]),
    "sf.Gate then=": lambda value: sf.Gate(
        when=sf.label(sf.RegexClassifier([("x", "x")])) == "x", then=value, otherwise=SIBLING
    ),
    "sf.Cascade tier": lambda value: sf.Cascade(value, sf.escalate_if(sf.unanswered()), SIBLING),
    "sf.WithBudget recipe": lambda value: sf.WithBudget(value, max_tokens=10),
}


@pytest.mark.parametrize("position", sorted(POSITIONS))
def test_no_other_position_takes_a_block_that_a_router_writes(position: str) -> None:
    with pytest.raises(TypeError) as caught:
        POSITIONS[position](block(llm_router()))

    assert str(caught.value) == f"{position} {UNSUPPORTED}"


CHAINS: dict[str, Callable[[], object]] = {
    "before-a-stage": lambda: block(llm_router()) >> sf.Model(AFTER),
    "after-a-stage": lambda: sf.Model(AFTER) >> block(llm_router()),
    "in-a-pipeline": lambda: sf.Pipeline([AFTER, block(llm_router())]),
    "optional": lambda: sf.Pipeline([block(llm_router())], optional=True),
}


@pytest.mark.parametrize("name", sorted(CHAINS))
def test_a_block_that_a_router_writes_stands_beside_no_stage(name: str) -> None:
    with pytest.raises(TypeError) as caught:
        CHAINS[name]()

    assert str(caught.value) == f"Pipeline stage {UNSUPPORTED}"
