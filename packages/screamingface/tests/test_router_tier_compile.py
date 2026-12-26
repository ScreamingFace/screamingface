"""The valid Candidates with a sf.Router as a Cascade tier: compile, decode, recompile (C15, C18).

FEATURE: Router placement, the Cascade tier.
INVARIANT: the public decoder and the evaluation replay accept exactly the bytes the compiler
writes, and the plan they give back is the compiled one.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from _router_decision_fixtures import source
from _router_fixtures import replayed
from _router_member_fixtures import llm_router, regex_router
from _router_mutations import node
from _router_stage_fixtures import compile_stage, default_subset_router, gate_specs
from _router_tier_fixtures import LAST, LINE, OTHER, SECOND, TIERS, VALID, tier_url4
from url4 import build, render

import screamingface as sf
from screamingface._evaluation.candidate import entry_recipe
from screamingface._evaluation.url4 import _candidate_text
from screamingface.url4 import _decode_candidate

_EACH = pytest.mark.parametrize("name", sorted(VALID))


@_EACH
def test_the_public_decoder_accepts_the_compiled_bytes(name: str) -> None:
    value = compile_stage(VALID[name].build())

    decoded = _decode_candidate(value.url4)

    assert render(decoded.candidate) == value.url4
    assert decoded.topology.kind == "gate"


@_EACH
def test_the_replay_gives_the_compiled_plan(name: str) -> None:
    value = compile_stage(VALID[name].build())

    back = replayed(value.url4).candidate

    assert _candidate_text(build(back.url4)) == value.url4
    assert (back.kind, back.models, back.members) == (value.kind, value.models, value.members)
    assert {item.id: item for item in back.operations} == {
        item.id: item for item in value.operations
    }


@_EACH
def test_the_name_and_the_models_are_the_ones_of_the_contract(name: str) -> None:
    case = VALID[name]
    value = compile_stage(case.build())
    back = replayed(value.url4).candidate

    assert (entry_recipe(case.build()).name, back.name) == ("gate", "gate")
    assert (value.models, back.models) == (case.models, case.models)
    assert value.kind == back.kind == "gate"


@_EACH
def test_the_compile_makes_the_same_bytes_twice(name: str) -> None:
    assert tier_url4(name) == tier_url4(name)


# --- the compiled form ---------------------------------------------------------------------------


def test_the_slot_of_a_tier_is_the_member_slot_with_the_optional_mark() -> None:
    url4 = tier_url4("first")

    read = "router_1_member:0.0:/ensemble/router/v1/member?binding=router_1&q=($router_1_block)!''"
    slot = f"*member_1:1.0:({source(llm_router())}, {read})!'$router_1_member'"
    panel = f"panel_1:0.0:({slot};optional;expand.at_most_one=true)!*'';quorum=0"
    assert url4.count(panel) == 1
    assert ";required" not in url4


def test_the_node_of_a_tier_is_the_closed_router_node_with_one_key() -> None:
    recipe = node(tier_url4("first"))

    calls = {"candidates": ["model_1", "model_2"], "classifier": "selector_1"}
    member = {
        "binding": "router_1_block",
        "calls": {**calls, "default": None, "synthesizer": None},
        "kind": "router",
        "name": "first",
        "optional": True,
    }
    assert recipe["panel"] == {
        "binding": "synthesis_1",
        "kind": "fusion",
        "members": [member],
        "name": "first",
        "quorum": 0,
        "synthesizer": {"binding": "synthesis_1", "kind": "reducer", "name": "vote"},
    }
    assert recipe["then"] == "step"


@pytest.mark.parametrize("name", sorted(LAST))
def test_a_last_tier_is_the_node_and_the_body_of_a_gate_branch(name: str) -> None:
    url4 = tier_url4(name)
    gate = node(url4)
    while gate["otherwise"]["kind"] == "gate":
        gate = gate["otherwise"]

    assert set(gate["otherwise"]) == {"binding", "calls", "kind", "name"}
    # C15 rule 3f: the body holds the block alone, and its result is the block.
    assert url4.count("_else*(router_1_block:0.0:(") == 1
    assert url4.count("!'$router_1_block';iteration.on_error=fail") == 1


@pytest.mark.parametrize("name", sorted(TIERS))
def test_the_optional_mark_is_on_each_router_of_a_tier_and_on_no_other(name: str) -> None:
    gate, marks = node(tier_url4(name)), []
    while isinstance(gate, dict):
        members = gate.get("panel", {}).get("members", [])
        marks += [item.get("optional") for item in members if item["kind"] == "router"]
        assert "optional" not in gate
        gate = gate.get("otherwise")

    assert marks == [True] * (2 if name == "two-tiers" else 1)


def test_the_gate_of_a_tier_reads_its_vote() -> None:
    (spec,) = gate_specs(tier_url4("first"))

    value = json.loads(spec)
    assert value["when"] == {"cmp": "eq", "observe": "answered", "value": True}
    assert (value["then"], value["otherwise"]) == ("step", "recipe")
    assert value["panel"] == {"binding": "synthesis_1"}
    assert value["terminal"] == {"then": "synthesis_1", "otherwise": "model_3"}


# --- the operations ------------------------------------------------------------------------------

_FIRST = ("op_selector_1", "op_model_1", "op_model_2")
_AFTER_ONE = ("op_selector_1", "op_model_2", "op_model_3")

# The JOIN, vote and Gate of each tier: a tier reads the question, so its Router follows no call.
JOINS: dict[str, dict[str, tuple[str, ...]]] = {
    "first": {
        "op_router_1": _FIRST,
        "op_synthesis_1": ("op_router_1",),
        "op_gate_1": ("op_synthesis_1", "op_model_3"),
    },
    "abstain": {
        "op_router_1": _FIRST,
        "op_synthesis_1": ("op_router_1",),
        "op_gate_1": ("op_synthesis_1",),
    },
    "middle": {
        "op_synthesis_1": ("op_model_1",),
        "op_router_1": _AFTER_ONE,
        "op_synthesis_2": ("op_router_1",),
        "op_gate_2": ("op_synthesis_2", "op_model_4"),
        "op_gate_1": ("op_synthesis_1", "op_gate_2"),
    },
    "tier-then-last": {
        "op_router_1": _FIRST,
        "op_synthesis_1": ("op_router_1",),
        "op_router_2": ("op_selector_2", "op_model_3", "op_model_4"),
        "op_gate_1": ("op_synthesis_1", "op_router_2"),
    },
    "last": {
        "op_synthesis_1": ("op_model_1",),
        "op_router_1": _AFTER_ONE,
        "op_gate_1": ("op_synthesis_1", "op_router_1"),
    },
    "third": {
        "op_synthesis_1": ("op_model_1",),
        "op_synthesis_2": ("op_model_2",),
        "op_router_1": ("op_selector_1", "op_model_3", "op_model_4"),
        "op_gate_2": ("op_synthesis_2", "op_router_1"),
        "op_gate_1": ("op_synthesis_1", "op_gate_2"),
    },
}


@pytest.mark.parametrize("name", sorted(JOINS))
def test_the_vote_depends_on_the_join_and_the_gate_on_the_vote(name: str) -> None:
    value = compile_stage(VALID[name].build())

    for operations in (value.operations, replayed(value.url4).candidate.operations):
        joins = {
            item.id: tuple(item.depends_on)
            for item in operations
            if item.kind in ("router", "gate", "combine")
        }
        assert joins == JOINS[name]


# The Router's own range, then the one call of the last tier that runs only without an answer.
@pytest.mark.parametrize(
    ("router", "low", "high"),
    [
        (regex_router(), 0, 1),
        (llm_router(), 1, 2),
        (llm_router(default="first/default"), 2, 2),
    ],
    ids=["regex", "llm", "llm-default"],
)
def test_the_call_range_of_a_gate_counts_the_tier_in_its_otherwise(
    router: sf.Router, low: int, high: int
) -> None:
    outer, inner = gate_specs(compile_stage(sf.Cascade(OTHER, LINE, router, LINE, SECOND)).url4)

    assert json.loads(inner)["calls"]["otherwise"] == {"min": 1, "max": 1}
    assert json.loads(outer)["calls"]["otherwise"] == {"min": low, "max": high + 1}


@pytest.mark.parametrize(
    ("router", "low", "high"), [(llm_router(), 1, 2), (default_subset_router(), 2, 4)]
)
def test_the_call_range_of_a_last_tier_is_the_one_of_its_router(
    router: sf.Router, low: int, high: int
) -> None:
    (spec,) = gate_specs(compile_stage(sf.Cascade(OTHER, LINE, router)).url4)

    calls: dict[str, Any] = json.loads(spec)["calls"]
    assert calls == {"then": {"min": 0, "max": 0}, "otherwise": {"min": low, "max": high}}
