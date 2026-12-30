"""What a sf.Router in a Gate branch calls and reads when the compiled Candidate runs (C18).

FEATURE: Router placement, the Gate branch.
STORY: as a researcher, I pay for the Router, its classifier included, only on the questions that
the Gate sends to it.
INVARIANT: the branch that is not taken makes no call; the taken Router reads the question.
"""

from __future__ import annotations

import json

import pytest
from _router_branch_fixtures import OTHER, input_gate, llm_gate
from _router_member_fixtures import llm_router
from _router_stage_world import QUESTION, World

pytestmark = pytest.mark.asyncio

_FIRST = {"/first/selector": "code", "/first/code": "F", "/first/math": "never"}
_SECOND = {"/second/selector": "math", "/second/code": "never", "/second/math": "S"}
_OTHER = {f"/{OTHER}": "plain"}
_ROUTED = ["/first/code", "/first/selector"]


# The question holds the word "code", so the Gate reads the label "code".
@pytest.mark.parametrize("answer", ["Paris", ""])
async def test_the_answer_of_the_taken_router_is_the_result(answer: str) -> None:
    world = World(_FIRST | _OTHER | {"/first/code": answer})

    assert await world.answer(input_gate(llm_router())) == answer

    assert world.reads("/first/selector") == [QUESTION]
    assert world.reads("/first/code") == [QUESTION]
    assert world.called() == _ROUTED
    assert [gate["branch"] for gate in world.gates] == ["then"]


async def test_a_router_in_otherwise_answers_when_the_condition_is_false() -> None:
    world = World(_FIRST | _OTHER)

    assert await world.answer(input_gate(OTHER, llm_router(), label="math")) == "F"

    assert world.reads("/first/selector") == [QUESTION]
    assert world.called() == _ROUTED


@pytest.mark.parametrize("side", ["then", "otherwise"])
async def test_the_router_of_the_other_branch_makes_no_call(side: str) -> None:
    gate = (
        input_gate(llm_router(), label="math")
        if side == "then"
        else input_gate(OTHER, llm_router())
    )
    world = World(_FIRST | _OTHER)

    assert await world.answer(gate) == "plain"

    assert world.called() == [f"/{OTHER}"]


@pytest.mark.parametrize(
    ("label", "answer", "called"),
    [("code", "F", _ROUTED), ("math", "S", ["/second/math", "/second/selector"])],
)
async def test_only_one_of_two_routers_runs(label: str, answer: str, called: list[str]) -> None:
    world = World(_FIRST | _SECOND)

    assert await world.answer(input_gate(llm_router(), llm_router("second"), label=label)) == answer

    assert world.called() == called


async def test_an_abstaining_router_of_the_taken_branch_selects_no_model() -> None:
    world = World(_FIRST | _OTHER | {"/first/selector": "no label"})

    assert await world.answer(input_gate(llm_router())) == ""

    assert world.called() == ["/first/selector"]


async def test_the_gate_reads_its_own_classifier_before_the_router() -> None:
    world = World(_FIRST | _OTHER | {"/gate/selector": "code"})

    assert await world.answer(llm_gate(llm_router())) == "F"

    assert world.reads("/gate/selector") == [json.dumps({"input": QUESTION})]
    assert world.called() == [*_ROUTED, "/gate/selector"]
