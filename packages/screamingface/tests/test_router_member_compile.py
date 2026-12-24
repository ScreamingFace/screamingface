"""The compiled form of a sf.Router member (C18): its slot, its bindings and its metadata node.

FEATURE: Router placement, the direct root Fusion member.
INVARIANT: the expected slot and allocations are written here by hand from C15 and C18, never read
back from the compiler; the golden fixture then holds whole Candidates to the same bytes.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from _router_fixtures import CASES, sha256
from _router_member_fixtures import (
    GOLDENS,
    ORDERS,
    PANEL,
    SIBLING,
    WRITER,
    compiled,
    fusion,
    gate_pipeline,
    llm_router,
    recipe_node,
    regex_router,
    router_first,
    scoring_router,
    slot,
    sources_of,
)
from _router_mutations import _named, _top
from url4 import Expression, RelExpr, Text, render

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate

_FIXTURE = Path(__file__).parent / "data" / "router_member_goldens.json"

type Operations = list[tuple[str, str, tuple[str, ...]]]


def _operations(recipe: sf.Recipe) -> Operations:
    return [(op.id, op.kind, op.depends_on) for op in compile_candidate(recipe).operations]


def _router_ops(
    number: int, selector: str, first: str, second: str, *more: str
) -> list[tuple[str, str, tuple[str, ...]]]:
    answers = [first, second, *more]
    return [
        (f"op_{selector}", "selector", ()),
        *((f"op_{binding}", "model", ()) for binding in answers),
        (f"op_router_{number}", "router", tuple(f"op_{b}" for b in (selector, *answers))),
    ]


_ALLOCATION: dict[str, Operations] = {
    "router-model": [
        *_router_ops(1, "selector_1", "model_1", "model_2"),
        ("op_model_3", "model", ()),
        ("op_synthesis_1", "synthesis", ("op_router_1", "op_model_3")),
    ],
    "model-router": [
        ("op_model_1", "model", ()),
        *_router_ops(1, "selector_1", "model_2", "model_3"),
        ("op_synthesis_1", "synthesis", ("op_model_1", "op_router_1")),
    ],
    "router-router": [
        *_router_ops(1, "selector_1", "model_1", "model_2"),
        *_router_ops(2, "selector_2", "model_3", "model_4"),
        ("op_synthesis_1", "synthesis", ("op_router_1", "op_router_2")),
    ],
}


@pytest.mark.parametrize("order", sorted(ORDERS))
def test_the_members_take_their_bindings_in_author_order(order: str) -> None:
    assert _operations(ORDERS[order]()) == _ALLOCATION[order]


def test_the_candidate_is_a_fusion_whose_member_is_the_routers_join() -> None:
    candidate = compile_candidate(router_first())

    assert candidate.kind == "fusion"
    assert [(m.operation_id, m.name, m.kind, m.models) for m in candidate.members] == [
        ("op_router_1", "first", "router", ("first/code", "first/math")),
        ("op_model_3", "sibling", "model", (SIBLING,)),
    ]
    assert candidate.models == ("first/code", "first/math", SIBLING, WRITER)
    # Decision 2A: the selector's params are still preflighted, though it is no Candidate model.
    assert [item.operation_id for item in candidate.parameter_assignments] == ["op_selector_1"]


@pytest.mark.parametrize("quorum", ["all", 1])
@pytest.mark.parametrize("position", [1, 2])
def test_a_router_slot_is_the_block_and_its_member_read(position: int, quorum: Any) -> None:
    members: list[str | sf.Recipe] = [SIBLING, SIBLING]
    members[position - 1] = llm_router()
    top = _top(compiled(fusion(members, quorum=quorum)))

    panel = _named(top, PANEL).value
    assert isinstance(panel, Expression)
    assert isinstance(panel.intent, Text) and panel.intent.value == ""
    assert not panel.broadcast
    assert panel.params == (("quorum", str(2 if quorum == "all" else quorum)),)
    router = _named(panel, f"member_{position}")
    assert isinstance(router.value, Expression)
    block, read = sources_of(router.value)
    # C18, `router_N_member:0.0:/ensemble/router/v1/member?binding=router_N&q=($router_N_block)!''`
    assert (block.name, block.weight) == ("router_1_block", 0.0)
    assert (read.name, read.weight) == ("router_1_member", 0.0)
    assert read.value == RelExpr(
        path="/ensemble/router/v1/member",
        context="$router_1_block",
        intent=Text(""),
        params=(("binding", "router_1"),),
    )
    assert isinstance(router.value.intent, Text)
    assert router.value.intent.value == "$router_1_member"
    # The slot policy: always required, one answer at most, its list expanded.
    sibling = _named(panel, f"member_{3 - position}")
    assert (router.weight, router.expand) == (1.0, True)
    assert router.annotations == (("required", None), ("expand.at_most_one", "true"))
    assert (sibling.annotations, sibling.expand) == ((("required", None),), False)
    text = render(top)
    assert f"*member_{position}:1.0:(router_1_block:0.0:(" in text
    read_text = "router_1_member:0.0:/ensemble/router/v1/member?binding=router_1"
    assert f"{read_text}&q=($router_1_block)!'')!'$router_1_member';required;expand" in text


@pytest.mark.parametrize("order", sorted(ORDERS))
def test_the_writer_reads_the_text_panel_and_is_the_result(order: str) -> None:
    top = _top(compiled(ORDERS[order]()))

    assert isinstance(top.intent, Text) and top.intent.value == "$synthesis_1"
    call = _named(top, "synthesis_1").value
    assert isinstance(call, RelExpr)
    assert call.context == "{input: '$input', outputs: '$panel_1'}"
    assert call.params == ()


def test_the_metadata_member_is_the_closed_four_key_router_node() -> None:
    recipe = recipe_node(compiled(fusion([SIBLING, llm_router(default="first/other")])))

    assert recipe["kind"] == "fusion" and recipe["binding"] == "synthesis_1"
    assert recipe["members"][1] == {
        "binding": "router_1_block",
        "calls": {
            "candidates": ["model_2", "model_3"],
            "classifier": "selector_1",
            "default": "model_4",
            "synthesizer": None,
        },
        "kind": "router",
        "name": "first",
    }


def _keywords(url4: str, position: int, name: str) -> dict[str, Any]:
    block = sources_of(slot(url4, position))[0].value
    (found,) = [
        s for s in sources_of(block) if s.name == "router_1_sel" or s.name == "router_2_sel"
    ]
    text = render(found.value)
    assert f"{name}:0.0:/ensemble/select/v1/keywords" in text
    return {"text": text}


def test_each_regex_router_binds_its_own_keywords_and_no_selector() -> None:
    recipe = fusion([regex_router("first"), regex_router("second")])
    url4 = compiled(recipe)

    assert "sel_1" in _keywords(url4, 1, "keywords_1")["text"]
    # The key follows the classifier's value, as a Gate's does, so equal classifiers share it.
    assert "sel_1" in _keywords(url4, 2, "keywords_2")["text"]
    assert not any(kind == "selector" for _, kind, _ in _operations(recipe))


def test_a_scoring_router_makes_no_call_of_its_own() -> None:
    assert _operations(fusion([scoring_router(), SIBLING]))[:3] == [
        ("op_model_1", "model", ()),
        ("op_model_2", "model", ()),
        ("op_router_1", "router", ("op_model_1", "op_model_2")),
    ]


@pytest.mark.parametrize("router_position", [0, 1])
def test_a_sibling_gate_and_a_router_never_share_a_selector(router_position: int) -> None:
    members: list[str | sf.Recipe] = [gate_pipeline()]
    members.insert(router_position, llm_router())
    operations = _operations(fusion(members))

    selectors = [name for name, kind, _ in operations if kind == "selector"]
    assert sorted(selectors) == ["op_selector_1", "op_selector_2"]
    assert len({name for name, _, _ in operations}) == len(operations)


# INVARIANT: the root Candidates compiled before a Router could be a member; none may change.
_ROOTS = {
    "choice_scoring": "1343617278a7951956655ca460142effc1752b6d61eb2936cf5431c8caf0e789",
    "fixed_scoring_default": "d0138d2fdf87f762f6dca8f38897de03985f7316f2d02eb06451f8b27b866bc3",
    "llm_selector": "435ab1cf61f3b260104afce76b6580c012f78efb5237e4958ee7a0a0407d35af",
    "regex_keywords_named": "64bba8e30e3e57f1b9ad5497a44bbabd1036500d8497d435ba0feeb799137029",
    "llm_distinct_classifier_route": (
        "0c0c27d9c68b0498f1d2c7bdd2c3516d13b9781dec254a00783c83e2a02f125c"
    ),
    "llm_seeded_classifier": "b8e244b7cebc6f2e078e16700b2e1818e3e8036b696f8675da8d6cc0140ee2c7",
    "llm_seeded_candidate": "bd9b4b83a21f8da411b5a14ca044a43014345078e3348c6f396a19ab220959ee",
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_a_root_router_keeps_its_bytes(name: str) -> None:
    assert sha256(compiled(CASES[name]())) == _ROOTS[name]


@pytest.mark.parametrize("name", sorted(GOLDENS))
def test_a_member_candidate_equals_its_golden(name: str) -> None:
    golden = json.loads(_FIXTURE.read_text(encoding="utf-8"))["candidates"][name]

    assert sha256(golden["candidate"]) == golden["candidate_sha256"]
    assert compiled(GOLDENS[name]()) == golden["candidate"]


def _regex_gate() -> sf.Pipeline:
    choice = sf.RegexClassifier([("p", "p"), ("q", "q")])
    gate = sf.Gate(when=sf.label(choice) == "p", then="gate/p", otherwise="gate/q")
    return sf.Pipeline([sf.Model("gate/draft"), gate])


@pytest.mark.parametrize("router_position", [0, 1])
def test_a_sibling_gate_and_a_regex_router_never_share_a_keywords_call(
    router_position: int,
) -> None:
    members: list[str | sf.Recipe] = [_regex_gate()]
    members.insert(router_position, regex_router())
    url4 = compiled(fusion(members))

    calls = re.findall(r"(keywords_[0-9]+):0\.0:", url4)
    assert sorted(calls) == ["keywords_1", "keywords_2"]
    # The two classifiers differ, so each KEYWORDS intent has its own key.
    assert sorted(set(re.findall(r'"(sel_[0-9]+)\\?":', url4.replace("\\", "")))) == [
        "sel_1",
        "sel_2",
    ]
