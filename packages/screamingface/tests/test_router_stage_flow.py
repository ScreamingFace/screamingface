"""What the stages after a Router call and read when the compiled Candidate runs.

FEATURE: Router placement, the stages after a Router (C18; F1.1 to F1.3, F1.5, F1.6, F4.5, F4.11,
F4.12 and F4.14).
STORY: as a researcher, I put stages after a Router and pay for them only when it answered.
INVARIANT: a selector after a Router reads the question; every other stage reads the Router's
answer. A Router that abstains is the last call of its Candidate.
"""

from __future__ import annotations

import json

import pytest
from _router_member_fixtures import llm_router
from _router_stage_fixtures import AFTER, draft_chain, label_gate, regex_gate, skip_block
from _router_stage_world import KEYWORDS, QUESTION, SOURCE, World

import screamingface as sf

pytestmark = pytest.mark.asyncio

ANSWER = "T from the Router"
_ROUTED = {"/first/selector": "code", "/first/code": ANSWER, "/first/math": "never"}
_ABSTAINS = _ROUTED | {"/first/selector": "no label"}
_ROUTER_CALLS = ["/first/code", "/first/selector"]
_GATE = {"/gate/selector": "code", "/gate/code": "code body", "/gate/math": "math body"}
_WRITER = _GATE | {"/acme/writer": "written"}
_NEWS = {"/acme/query": "search words", SOURCE: "news text", f"/{AFTER}": "done"}


def _selector_input(text: str) -> list[str]:
    return [json.dumps({"input": text})]


def _source_chain() -> sf.Recipe:
    news = sf.DataSource("syfthub/nasa/news", query=sf.Model("acme/query"))
    return llm_router() >> news >> sf.Model(AFTER)


@pytest.mark.parametrize("answer", ["Paris", ""])
async def test_the_next_stage_runs_once_with_the_exact_answer(answer: str) -> None:
    world = World(_ROUTED | {"/first/code": answer, f"/{AFTER}": "done"})

    assert await world.answer(llm_router() >> sf.Model(AFTER)) == "done"

    # An empty answer is an answer: only the Router's own record tells it from an abstention.
    assert world.reads(f"/{AFTER}") == [answer]


async def test_an_abstaining_router_is_the_last_call() -> None:
    world = World(_ABSTAINS | {f"/{AFTER}": "done"})

    assert await world.answer(llm_router() >> sf.Model(AFTER)) == ""

    assert world.called() == ["/first/selector"]


async def test_each_stage_of_a_longer_chain_reads_the_one_before() -> None:
    world = World(_ROUTED | {"/acme/a": "draft", "/acme/b": "second", "/acme/c": "third"})

    assert await world.answer(draft_chain()) == "third"

    assert world.reads("/first/code") == ["draft"]
    assert world.reads("/acme/b") == [ANSWER]
    assert world.reads("/acme/c") == ["second"]


async def test_a_second_router_reads_the_answer_of_the_first() -> None:
    second = {"/second/selector": "math", "/second/code": "never", "/second/math": "S"}
    chain = sf.Pipeline([llm_router(), llm_router("second"), AFTER])
    world = World(_ROUTED | second | {f"/{AFTER}": "done"})

    assert await world.answer(chain) == "done"

    assert world.reads("/second/selector") == [ANSWER]
    assert world.reads("/second/math") == [ANSWER]
    assert world.reads(f"/{AFTER}") == ["S"]


@pytest.mark.parametrize(
    ("first", "second", "called"),
    [
        ("no label", "math", ["/first/selector"]),
        ("code", "no label", [*_ROUTER_CALLS, "/second/selector"]),
    ],
)
async def test_the_first_abstention_ends_a_chain_of_two_routers(
    first: str, second: str, called: list[str]
) -> None:
    replies = {"/first/selector": first, "/second/selector": second, "/second/math": "S"}
    world = World(_ROUTED | replies | {f"/{AFTER}": "done"})

    assert await world.answer(sf.Pipeline([llm_router(), llm_router("second"), AFTER])) == ""

    assert world.called() == called


# --- a selector after a Router -------------------------------------------------------------------


async def test_a_selector_model_after_a_router_reads_the_question() -> None:  # F1.1, F1.6
    world = World(_ROUTED | _GATE)

    assert await world.answer(llm_router() >> label_gate()) == "code body"

    assert world.reads("/gate/selector") == _selector_input(QUESTION)
    assert world.reads("/gate/code") == [ANSWER]
    assert world.called() == [*_ROUTER_CALLS, "/gate/code", "/gate/selector"]
    # F1.6: with no regex selector the one keywords call still stands, for its input summary.
    assert world.reads(KEYWORDS) == [QUESTION]


@pytest.mark.parametrize(
    ("pattern", "branch"), [("from the Router", "/gate/miss"), ("asks", "/gate/hit")]
)
async def test_a_regex_selector_after_a_router_reads_the_question(  # F1.2
    pattern: str, branch: str
) -> None:
    world = World(_ROUTED | {"/gate/hit": "hit", "/gate/miss": "miss"})

    assert await world.answer(llm_router() >> regex_gate(pattern)) == branch.removeprefix("/gate/")

    assert world.reads(KEYWORDS) == [QUESTION]
    assert world.reads(branch) == [ANSWER]


async def test_an_abstaining_router_runs_no_selector_and_no_branch() -> None:  # F1.3
    world = World(_ABSTAINS | _GATE)

    assert await world.answer(llm_router() >> label_gate()) == ""

    assert world.called() == ["/first/selector"]
    assert world.reads(KEYWORDS) == [QUESTION]
    assert [(gate["branch"], gate["not_run"]) for gate in world.gates] == [(None, ["sel_1"])]


def _two_gates(first: sf.Recipe) -> sf.Recipe:
    choice = sf.LLMClassifier("gate/selector", labels=["code", "math"])
    one, two = (
        sf.Gate(when=sf.label(choice) == "code", then=f"{name}/code", otherwise=f"{name}/math")
        for name in ("one", "two")
    )
    return sf.Pipeline([first, one, two])


async def test_two_gates_after_a_router_share_one_selector_call() -> None:  # F1.5
    replies = {"/gate/selector": "code", "/one/code": "1", "/two/code": "2", "/acme/a": "draft"}
    routed, drafted = World(_ROUTED | replies), World(replies)

    assert await routed.answer(_two_gates(llm_router())) == "2"
    assert await drafted.answer(_two_gates(sf.Model("acme/a"))) == "2"

    # The whole `then` is one Gate tree; after a Model each Gate is a tree of its own.
    assert routed.reads("/gate/selector") == _selector_input(QUESTION)
    assert drafted.reads("/gate/selector") == _selector_input(QUESTION) * 2
    assert routed.reads("/two/code") == drafted.reads("/two/code") == ["1"]


# --- a source or skip members after a Router -----------------------------------------------------


async def test_a_source_after_a_router_is_queried_with_its_answer() -> None:
    world = World(_ROUTED | _NEWS)

    assert await world.answer(_source_chain()) == "done"

    assert world.reads("/acme/query") == [ANSWER]
    assert world.called() == ["/acme/after", "/acme/query", *_ROUTER_CALLS, SOURCE]


async def test_an_abstaining_router_queries_no_source() -> None:  # F4.5
    world = World(_ABSTAINS | _NEWS)

    assert await world.answer(_source_chain()) == ""

    assert world.called() == ["/first/selector"]


async def test_skip_members_after_a_router_run_one_member() -> None:  # F4.11
    world = World(_ROUTED | _WRITER)

    assert await world.answer(llm_router() >> skip_block()) == "written"

    assert world.called() == ["/acme/writer", *_ROUTER_CALLS, "/gate/code", "/gate/selector"]
    assert world.reads("/gate/selector") == _selector_input(QUESTION)
    assert world.reads("/gate/code") == [ANSWER]


async def test_an_abstaining_router_runs_no_skip_member() -> None:  # F4.12
    world = World(_ABSTAINS | _WRITER)

    assert await world.answer(llm_router() >> skip_block()) == ""

    assert world.called() == ["/first/selector"]


async def test_skip_members_with_no_match_end_as_they_do_without_a_router() -> None:  # F4.14
    unmatched = _WRITER | {"/gate/selector": "neither"}
    routed, alone = World(_ROUTED | unmatched), World(unmatched)

    assert await routed.answer(llm_router() >> skip_block()) == await alone.answer(skip_block())

    assert routed.called() == [
        *[name for name in alone.called() if name < "/first"],
        *_ROUTER_CALLS,
        *[name for name in alone.called() if name > "/first"],
    ]
    assert routed.reads("/acme/writer") == alone.reads("/acme/writer")
    # Each member's Gate chose no branch, and the outer Gate ends as the writer ends.
    assert [gate["branch"] for gate in alone.gates] == [None, None]
    assert sorted(str(gate["branch"]) for gate in routed.gates) == ["None", "None", "then"]
