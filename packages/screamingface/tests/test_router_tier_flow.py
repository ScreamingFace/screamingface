"""What a sf.Router in a Cascade tier calls and reads when the compiled Candidate runs (C18).

FEATURE: Router placement, the Cascade tier.
STORY: as a researcher, I pay for the next tier only on the Cases my Router gives no answer to.
INVARIANT: a tier that answered opens no later tier, and its text is the answer, byte for byte. A
tier with no answer (no candidate, a failed call, a blank text) opens the next one exactly once.
"""

from __future__ import annotations

from typing import Any

import pytest
from _router_member_fixtures import llm_router
from _router_stage_world import QUESTION
from _router_tier_fixtures import LINE, OTHER, SECOND
from _router_tier_world import TierWorld

import screamingface as sf

pytestmark = pytest.mark.asyncio

_FIRST = {"/first/selector": "code", "/first/code": "F", "/first/math": "never"}
_NEXT = {"/second/selector": "math", "/second/code": "never", "/second/math": "S"}
_MODELS = {f"/{OTHER}": "plain", f"/{SECOND}": "last"}
_ALL = _FIRST | _NEXT | _MODELS
_ROUTED = ["/first/code", "/first/selector"]


def _first() -> sf.Recipe:
    return sf.Cascade(llm_router(), LINE, OTHER)


# The replies that differ, the route that fails, and the routes called before the next tier.
NO_ANSWER: dict[str, tuple[dict[str, str], tuple[str, ...], list[str]]] = {
    "no-candidate": ({"/first/selector": "no label"}, (), ["/first/selector"]),
    "classifier-fails": ({}, ("/first/selector",), ["/first/selector"]),
    "candidate-fails": ({}, ("/first/code",), _ROUTED),
    "blank": ({"/first/code": ""}, (), _ROUTED),
    "white-space": ({"/first/code": " \n"}, (), _ROUTED),
}
_EACH = pytest.mark.parametrize("name", sorted(NO_ANSWER))


@_EACH
async def test_a_tier_with_no_answer_runs_the_next_tier_once(name: str) -> None:
    replies, down, called = NO_ANSWER[name]
    world = TierWorld(_ALL | replies, down=down)

    assert await world.answer(_first()) == "plain"

    assert world.reads(f"/{OTHER}") == [QUESTION]
    assert world.called() == sorted([f"/{OTHER}", *called])
    assert [gate["branch"] for gate in world.gates] == ["otherwise"]


@pytest.mark.parametrize("answer", ["F", "one\n\n  two  \n", '"12"', "caf\u00e9 'x' $y"])
async def test_the_answer_of_the_router_is_the_result_and_no_later_tier_runs(answer: str) -> None:
    world = TierWorld(_ALL | {"/first/code": answer})

    assert await world.answer(_first()) == answer

    assert world.reads("/first/selector") == [QUESTION]
    assert world.reads("/first/code") == [QUESTION]
    assert world.called() == _ROUTED


@_EACH
@pytest.mark.parametrize(
    ("outcome", "word"), [(sf.abstain(), "<abstain>"), (sf.fail(), "<fail_closed>")]
)
async def test_an_outcome_after_the_line_is_the_result_of_a_tier_with_no_answer(
    outcome: Any, word: str, name: str
) -> None:
    replies, down, called = NO_ANSWER[name]
    world = TierWorld(_ALL | replies, down=down)

    assert await world.answer(sf.Cascade(llm_router(), LINE, outcome)) == word

    assert world.called() == called


# --- a Router after other tiers ------------------------------------------------------------------


@pytest.mark.parametrize("tiers", [(OTHER,), (OTHER, SECOND)], ids=["second", "third"])
async def test_a_last_router_runs_when_each_tier_before_it_failed(tiers: tuple[str, ...]) -> None:
    models = [f"/{name}" for name in tiers]
    parts = [part for name in tiers for part in (name, LINE)]
    recipe = sf.Cascade(*parts, llm_router())

    answered = TierWorld(_ALL, down=models)
    assert await answered.answer(recipe) == "F"
    assert answered.reads("/first/selector") == [QUESTION]
    assert answered.called() == sorted([*models, *_ROUTED])

    abstained = TierWorld(_ALL | {"/first/selector": "no label"}, down=models)
    assert await abstained.answer(recipe) == ""
    assert abstained.called() == sorted([*models, "/first/selector"])


async def test_a_last_router_makes_no_call_when_the_tier_before_it_answered() -> None:
    world = TierWorld(_ALL)

    assert await world.answer(sf.Cascade(OTHER, LINE, llm_router())) == "plain"

    assert world.called() == [f"/{OTHER}"]


async def test_a_router_in_the_middle_runs_between_two_models() -> None:
    recipe = sf.Cascade(OTHER, LINE, llm_router(), LINE, SECOND)

    answered = TierWorld(_ALL, down=[f"/{OTHER}"])
    assert await answered.answer(recipe) == "F"
    assert answered.called() == sorted([f"/{OTHER}", *_ROUTED])

    failed = TierWorld(_ALL, down=[f"/{OTHER}", "/first/selector"])
    assert await failed.answer(recipe) == "last"
    assert failed.called() == sorted([f"/{OTHER}", f"/{SECOND}", "/first/selector"])


async def test_the_second_router_of_two_tiers_reads_the_question() -> None:
    recipe = sf.Cascade(llm_router(), LINE, llm_router("second"), LINE, OTHER)
    world = TierWorld(_ALL | {"/first/code": ""})

    assert await world.answer(recipe) == "S"

    assert world.reads("/second/selector") == [QUESTION]
    assert world.reads("/second/math") == [QUESTION]
    assert world.called() == sorted([*_ROUTED, "/second/math", "/second/selector"])
