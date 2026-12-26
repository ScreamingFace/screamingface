"""What a sf.Router at the end of a chain calls and reads when the compiled Candidate runs.

FEATURE: Router placement, the last stage of a Pipeline (C18; F1.4 and F8.5).
STORY: as a researcher, I let a Router choose the model that finishes the work of the stage before.
INVARIANT: a Router reads the stage before it as raw text; its answer, or its abstention, is the
result of the Candidate.
"""

from __future__ import annotations

import json
from collections.abc import Callable

import pytest
from _router_last_fixtures import DRAFT, combined_then, draft_then, pair, skipped_then
from _router_member_fixtures import llm_router
from _router_stage_world import QUESTION, World

import screamingface as sf

pytestmark = pytest.mark.asyncio

TEXT = 'T, not {"input": "json"}'
_FIRST = {"/first/selector": "code", "/first/code": TEXT, "/first/math": "never"}
_SECOND = {"/second/selector": "math", "/second/code": "never", "/second/math": "S"}
_FIRST_CALLS = ["/first/code", "/first/selector"]


@pytest.mark.parametrize("answer", ["Paris", ""])
async def test_the_answer_of_the_last_router_is_the_result(answer: str) -> None:
    world = World(_FIRST | {"/first/code": answer, f"/{DRAFT}": "draft"})

    assert await world.answer(draft_then(llm_router())) == answer

    assert world.reads("/first/selector") == ["draft"]
    assert world.reads("/first/code") == ["draft"]
    assert world.called() == [f"/{DRAFT}", *_FIRST_CALLS]


async def test_the_second_router_classifies_the_raw_text_of_the_first() -> None:  # F1.4
    world = World(_FIRST | _SECOND)

    assert await world.answer(pair()) == "S"

    assert world.reads("/second/selector") == [TEXT]
    assert world.reads("/second/math") == [TEXT]
    assert [(gate["branch"], gate["terminal"]["then"]) for gate in world.gates] == [
        ("then", "router_2")
    ]


@pytest.mark.parametrize(
    "build", [llm_router, lambda: sf.Pipeline([llm_router()])], ids=["root", "chain-of-one"]
)
async def test_a_router_with_no_stage_before_it_classifies_the_question(
    build: Callable[[], sf.Recipe],
) -> None:  # the control of F1.4
    world = World(_FIRST)

    assert await world.answer(build()) == TEXT

    assert world.reads("/first/selector") == [QUESTION]
    assert world.reads("/first/code") == [QUESTION]


async def test_an_abstaining_last_router_selects_no_model() -> None:
    world = World(_FIRST | {"/first/selector": "no label", f"/{DRAFT}": "draft"})

    assert await world.answer(draft_then(llm_router())) == ""

    assert world.called() == [f"/{DRAFT}", "/first/selector"]


@pytest.mark.parametrize(
    ("first", "last", "called"),
    [
        ("no label", "math", ["/first/selector"]),
        ("code", "no label", [*_FIRST_CALLS, "/second/selector"]),
    ],
    ids=["first-abstains", "last-abstains"],
)
async def test_an_abstention_of_either_router_is_the_result(
    first: str, last: str, called: list[str]
) -> None:
    world = World(_FIRST | _SECOND | {"/first/selector": first, "/second/selector": last})

    assert await world.answer(pair()) == ""

    assert world.called() == called


async def test_the_last_router_reads_the_combined_text_without_the_question() -> None:  # F8.5
    combine = "/ensemble/combine/v1"
    world = World(_FIRST | {f"/{DRAFT}": "one", "/acme/b": "two", combine: "one and two"})

    assert await world.answer(combined_then(llm_router())) == TEXT

    (read,) = world.reads(combine)
    assert json.loads(read) == {
        "input": QUESTION,
        "outputs": {"member_1": "one", "member_2": "two"},
    }
    assert world.reads("/first/selector") == ["one and two"]
    assert world.reads("/first/code") == ["one and two"]
    assert world.reads(f"/{DRAFT}") == [QUESTION]


async def test_the_last_router_after_skip_members_reads_their_answers() -> None:
    gates = {"/gate/selector": "code", "/gate/code": "member text", "/gate/math": "never"}
    world = World(_FIRST | gates)

    assert await world.answer(skipped_then(llm_router())) == TEXT

    (read,) = world.reads("/first/selector")
    assert "member text" in read
    assert world.called() == [*_FIRST_CALLS, "/gate/code", "/gate/selector"]
