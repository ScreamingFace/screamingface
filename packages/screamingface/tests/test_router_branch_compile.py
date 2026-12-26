"""The valid Candidates with a sf.Router as a Gate branch: compile, decode, recompile (C15, C18).

FEATURE: Router placement, the Gate branch.
INVARIANT: the public decoder and the evaluation replay accept exactly the bytes the compiler
writes, and the plan they give back is the compiled one.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from _router_branch_fixtures import (
    BRANCH,
    OTHER,
    VALID,
    branch_url4,
    input_gate,
    panel_gate,
)
from _router_decision_fixtures import source
from _router_fixtures import replayed
from _router_member_fixtures import compiled, llm_router, regex_router
from _router_mutations import node
from _router_stage_fixtures import compile_stage, default_subset_router, gate_specs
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


# --- the compiled form ---------------------------------------------------------------------------


def test_a_branch_is_the_block_of_a_root_router_and_its_result() -> None:
    url4 = compiled(input_gate(llm_router()))

    # C15 rule 3f: the body holds the block alone, and its result is the block.
    body = f"gate_1_then:0.0:$gate_1_open_then*({source(llm_router())})!'$router_1_block'"
    assert url4.count(f"{body};iteration.on_error=fail") == 1
    assert url4.count("$router_1_block") == 1


def test_an_otherwise_is_in_its_own_body() -> None:
    url4 = compiled(input_gate(OTHER, regex_router()))

    assert url4.count("gate_1_else:0.0:$gate_1_open_else*(router_1_block:0.0:(") == 1
    assert url4.count("!'$router_1_block';iteration.on_error=fail") == 1


def test_the_node_of_a_branch_is_the_closed_router_node() -> None:
    recipe = node(branch_url4("input-both"))

    assert (recipe["binding"], recipe["kind"]) == ("gate_1_block", "gate")
    for branch, number, name in (("then", 1, "first"), ("otherwise", 2, "second")):
        router = recipe[branch]
        assert set(router) == {"binding", "calls", "kind", "name"}
        assert (router["binding"], router["name"]) == (f"router_{number}_block", name)


@pytest.mark.parametrize(
    ("build_gate", "terminal"),
    [
        (lambda: input_gate(llm_router()), {"then": "router_1", "otherwise": "model_3"}),
        (
            lambda: input_gate(llm_router(), llm_router("second")),
            {"then": "router_1", "otherwise": "router_2"},
        ),
        (
            lambda: panel_gate(sf.Vote(), llm_router()),
            {"then": "synthesis_1", "otherwise": "router_1"},
        ),
    ],
    ids=["then", "both", "panel-otherwise"],
)
def test_the_terminal_of_a_branch_is_the_join_of_its_router(
    build_gate: Callable[[], sf.Recipe], terminal: dict[str, str]
) -> None:
    (spec,) = gate_specs(compile_stage(build_gate()).url4)

    assert json.loads(spec)["terminal"] == terminal


@pytest.mark.parametrize("branch", ["then", "otherwise"])
@pytest.mark.parametrize(
    ("router", "low", "high"),
    [
        (regex_router(), 0, 1),
        (llm_router(), 1, 2),
        (llm_router(default="first/default"), 2, 2),
        (default_subset_router(), 2, 4),
    ],
    ids=["regex", "llm", "llm-default", "subset-default"],
)
def test_the_call_range_of_a_branch_is_the_one_of_its_router(
    router: sf.Router, low: int, high: int, branch: str
) -> None:
    gate = input_gate(router) if branch == "then" else input_gate(OTHER, router)
    (spec,) = gate_specs(compiled(gate))

    calls: dict[str, Any] = json.loads(spec)["calls"]
    assert calls[branch] == {"min": low, "max": high}


# --- the operations ------------------------------------------------------------------------------

_FIRST = ("op_selector_1", "op_model_1", "op_model_2")
_AFTER_PANEL = ("op_selector_1", "op_model_4", "op_model_5")

# The JOIN of each Router and Gate: a branch reads the question, so its Router follows no call.
JOINS: dict[str, dict[str, tuple[str, ...]]] = {
    "input-then": {"op_router_1": _FIRST, "op_gate_1": ("op_router_1", "op_model_3")},
    "input-both": {
        "op_router_1": _FIRST,
        "op_router_2": ("op_selector_2", "op_model_3", "op_model_4"),
        "op_gate_1": ("op_router_1", "op_router_2"),
    },
    "input-abstain": {"op_router_1": _FIRST, "op_gate_1": ("op_router_1",)},
    "panel-otherwise": {
        "op_router_1": _AFTER_PANEL,
        "op_gate_1": ("op_synthesis_1", "op_router_1"),
    },
    "inner-then": {
        "op_router_1": ("op_selector_1", "op_model_2", "op_model_3"),
        "op_gate_1": ("op_model_1", "op_gate_2"),
        "op_gate_2": ("op_router_1", "op_model_4"),
    },
}


@pytest.mark.parametrize("name", sorted(JOINS))
def test_a_gate_depends_on_the_join_of_its_router_branch(name: str) -> None:
    value = compile_stage(VALID[name].build())

    for operations in (value.operations, replayed(value.url4).candidate.operations):
        joins = {
            item.id: tuple(item.depends_on)
            for item in operations
            if item.kind in ("router", "gate")
        }
        assert joins == JOINS[name]


def test_a_gate_with_a_router_branch_is_one_recipe_in_both_spellings() -> None:
    panel = sf.Fanout(["a/b", "a/c"])
    gate = sf.Gate(when=sf.answered(), then=llm_router(), otherwise=sf.Vote())

    assert compile_stage(panel >> gate) == compile_stage(sf.Pipeline([panel, gate]))


@pytest.mark.parametrize("name", sorted(BRANCH))
def test_the_compile_makes_the_same_bytes_twice(name: str) -> None:
    assert branch_url4(name) == branch_url4(name)
