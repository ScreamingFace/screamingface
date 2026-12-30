"""What a sf.Router that writes a Fusion calls and reads when the compiled Candidate runs.

FEATURE: Router placement, the Fusion synthesizer (C18; test-plan rows F2.1, F8.1 and F8.5).
STORY: as a researcher, I let a Router read my question with the answers of the members and choose
the model that writes the result.
INVARIANT: the classifier and the selected model read one text, which is JSON with the question and
the answers; the members run whatever the Router selects.
"""

from __future__ import annotations

import json

import pytest
from _router_member_fixtures import fusion, llm_router
from _router_stage_world import QUESTION, World
from _router_writer_fixtures import block, combined

import screamingface as sf

pytestmark = pytest.mark.asyncio

ONE, TWO = 'one, "quoted"\nand a new line', "$input and $model_1"
_MEMBERS = {"/acme/a": ONE, "/acme/b": TWO}
_ROUTER = {"/first/selector": "code", "/first/code": "written", "/first/math": "never"}


@pytest.mark.parametrize("answer", ["written", ""])
async def test_the_router_reads_the_question_and_every_answer(answer: str) -> None:  # F2.1
    world = World(_MEMBERS | _ROUTER | {"/first/code": answer})

    assert await world.answer(block(llm_router())) == answer

    (classified,) = world.reads("/first/selector")
    assert json.loads(classified) == {
        "input": QUESTION,
        "outputs": {"member_1": ONE, "member_2": TWO},
    }
    assert world.reads("/first/code") == [classified]
    assert world.called() == ["/acme/a", "/acme/b", "/first/code", "/first/selector"]


async def test_each_member_reads_the_question_alone() -> None:
    world = World(_MEMBERS | _ROUTER)

    await world.answer(block(llm_router()))

    assert world.reads("/acme/a") == world.reads("/acme/b") == [QUESTION]


async def test_a_model_writer_reads_the_same_text() -> None:  # the control
    routed, plain = World(_MEMBERS | _ROUTER), World(_MEMBERS | {"/acme/writer": "written"})

    await routed.answer(block(llm_router()))
    await plain.answer(fusion(["acme/a", "acme/b"]))

    assert list(map(json.loads, routed.reads("/first/code"))) == list(
        map(json.loads, plain.reads("/acme/writer"))
    )


async def test_an_abstaining_writer_selects_no_model_after_every_member() -> None:  # F8.1
    world = World(_MEMBERS | _ROUTER | {"/first/selector": "no label"})

    assert await world.answer(block(llm_router())) == ""

    assert world.called() == ["/acme/a", "/acme/b", "/first/selector"]


async def test_the_answers_of_a_quorum_block_are_one_text() -> None:
    world = World(_MEMBERS | _ROUTER)

    assert await world.answer(block(llm_router(), quorum=1)) == "written"

    (classified,) = world.reads("/first/selector")
    assert json.loads(classified) == {
        "input": QUESTION,
        "outputs": f"member_1: {ONE}\nmember_2: {TWO}",
    }


async def test_a_member_chain_gives_its_last_answer() -> None:
    world = World(_MEMBERS | _ROUTER | {"/acme/c": "draft"})

    await world.answer(block(llm_router(), ["acme/a", sf.Pipeline(["acme/c", "acme/b"])]))

    (classified,) = world.reads("/first/selector")
    assert json.loads(classified)["outputs"] == {"member_1": ONE, "member_2": TWO}
    assert world.reads("/acme/b") == ["draft"]


async def test_after_a_narrow_step_the_router_reads_no_question() -> None:  # F8.5
    world = World(_MEMBERS | _ROUTER | {"/ensemble/combine/v1": "one and two"})

    assert await world.answer(combined(llm_router())) == "written"

    assert world.reads("/first/selector") == ["one and two"]
    assert world.reads("/first/code") == ["one and two"]
