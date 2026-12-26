"""The valid Candidates that end in a sf.Router: compile, decode, recompile (C15, C18).

FEATURE: Router placement, the last stage of a Pipeline (test-plan rows V9 and F8.5).
INVARIANT: the public decoder and the evaluation replay accept exactly the bytes the compiler
writes, and the plan they give back is the compiled one.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from _router_decision_fixtures import gate, second, source
from _router_fixtures import replayed
from _router_last_fixtures import DRAFT, LAST, combined_then, draft_then, last_url4, skipped_then
from _router_member_fixtures import compiled, llm_router, regex_router
from _router_mutations import node
from _router_stage_fixtures import (
    AFTER,
    compile_stage,
    default_subset_router,
    gate_specs,
    last_stage,
    without_metadata,
)
from url4 import build, render

import screamingface as sf
from screamingface._evaluation.candidate import entry_recipe
from screamingface._evaluation.url4 import _candidate_text
from screamingface.url4 import _decode_candidate

BUILDS = {name: case.build for name, case in LAST.items()} | {
    "skip-members": lambda: skipped_then(llm_router()),
    "default": lambda: draft_then(llm_router(default="first/default")),
}
_EACH = pytest.mark.parametrize("name", sorted(BUILDS))


@_EACH
def test_the_public_decoder_accepts_the_compiled_bytes(name: str) -> None:
    value = compile_stage(BUILDS[name]())

    decoded = _decode_candidate(value.url4)

    assert render(decoded.candidate) == value.url4
    assert decoded.topology.kind == "pipeline"


@_EACH
def test_the_replay_gives_the_compiled_plan(name: str) -> None:
    value = compile_stage(BUILDS[name]())

    back = replayed(value.url4).candidate

    assert _candidate_text(build(back.url4)) == value.url4
    assert (back.kind, back.models, back.members) == (value.kind, value.models, value.members)
    assert {item.id: item for item in back.operations} == {
        item.id: item for item in value.operations
    }


@pytest.mark.parametrize("name", sorted(LAST))
def test_the_name_and_the_models_are_the_ones_of_the_contract(name: str) -> None:
    case = LAST[name]
    value = compile_stage(case.build())
    back = replayed(value.url4).candidate

    assert (entry_recipe(case.build()).name, back.name) == (case.name, case.name)
    assert (value.models, back.models) == (case.models, case.models)
    assert value.kind == back.kind == "pipeline"


# --- the compiled form ---------------------------------------------------------------------------


def _renumbered(text: str) -> str:
    """The block of a root Router whose first model name is taken by a stage before it."""

    return text.replace("model_2", "model_3").replace("model_1", "model_2")


def test_a_last_router_is_the_block_of_a_root_router_that_reads_the_stage() -> None:
    url4 = without_metadata(compiled(draft_then(llm_router())))
    draft = f"model_1:0.0:/{DRAFT}($input)!'"

    # WHY the revision is unchanged: it names D alone, which holds no call binding.
    block = _renumbered(source(llm_router())).replace("{input: '$input'}", "{input: '$model_1'}")

    assert url4.startswith(f"({draft}")
    assert url4.endswith(f", {block})!'$router_1_block'")


def test_a_chain_of_one_router_runs_the_text_of_the_router() -> None:
    chain, alone = last_url4("alone"), compiled(llm_router())

    assert without_metadata(chain) == without_metadata(alone)
    assert node(chain) == {
        "binding": "router_1_block",
        "kind": "pipeline",
        "name": "first",
        "named": False,
        "stages": [node(alone)],
    }


def test_the_second_of_two_routers_is_the_body_of_the_generated_gate() -> None:
    url4 = last_url4("two-routers")
    (spec,) = gate_specs(url4)
    inner = second(source(llm_router("second"))).replace("$input", "$router_1_block")

    written = f"({source(llm_router())}, {gate(inner, 'router_2_block', decide=spec)})"

    assert without_metadata(url4) == render(build(f"{written}!'$gate_1_block'"))


def test_the_metadata_of_two_routers_has_the_router_as_then() -> None:
    recipe = node(last_url4("two-routers"))
    then = last_stage(recipe)["then"]

    assert (recipe["binding"], last_stage(recipe)["binding"]) == ("gate_1_block", "gate_1_block")
    assert set(then) == {"binding", "calls", "kind", "name"}
    assert (then["binding"], then["kind"], then["name"]) == ("router_2_block", "router", "second")
    assert then["calls"]["candidates"] == ["model_3", "model_4"]


def test_each_pipeline_that_ends_in_the_router_has_its_binding() -> None:
    draft = node(last_url4("draft"))
    between = last_stage(node(last_url4("stage-between")))

    # Rule 2f: the Gate between them keeps its own block name.
    assert draft["binding"] == last_stage(draft)["binding"] == "router_1_block"
    assert between["binding"] == "gate_1_block"
    assert between["then"]["binding"] == last_stage(between["then"])["binding"] == "router_2_block"


def _spec(recipe: sf.Recipe) -> dict[str, Any]:
    return json.loads(gate_specs(compile_stage(recipe).url4)[0])


@pytest.mark.parametrize("name", ["two-routers", "stage-between"])
def test_the_terminal_of_the_then_is_the_join_of_the_last_router(name: str) -> None:
    assert _spec(LAST[name].build())["terminal"] == {"then": "router_2", "otherwise": None}


@pytest.mark.parametrize(
    ("last", "low", "high"),
    [
        (regex_router("second"), 0, 1),
        (llm_router("second"), 1, 2),
        (llm_router("second", default="second/default"), 2, 2),
        (default_subset_router("second"), 2, 4),
    ],
    ids=["regex", "llm", "llm-default", "subset-default"],
)
def test_the_call_range_of_the_then_is_the_one_of_the_last_router(
    last: sf.Router, low: int, high: int
) -> None:
    assert _spec(llm_router() >> last)["calls"]["then"] == {"min": low, "max": high}


def test_the_last_router_reads_the_combined_text() -> None:
    url4 = last_url4("combined")

    # F8.5: the question is in the combine call alone.
    assert url4.count("({input: '$synthesis_1'})") == 1
    assert "({input: '$input'})" not in url4


# --- the operations ------------------------------------------------------------------------------


def _joins(recipe: sf.Recipe) -> dict[str, tuple[str, ...]]:
    value = compile_stage(recipe)
    compiled_joins = {
        item.id: tuple(item.depends_on) for item in value.operations if item.kind == "router"
    }
    back = replayed(value.url4).candidate.operations
    assert compiled_joins == {
        item.id: tuple(item.depends_on) for item in back if item.kind == "router"
    }
    return compiled_joins


OWN = ("op_selector_1", "op_model_2", "op_model_3")


@pytest.mark.parametrize("after", [(AFTER,), ()], ids=["before-a-stage", "last"])
def test_a_router_after_a_stage_depends_on_that_stage_first(after: tuple[str, ...]) -> None:
    # `a >> router >> b`, written directly: the Router's JOIN follows `a`, then its own calls.
    recipe = sf.Pipeline([DRAFT, llm_router(), *after])

    assert _joins(recipe) == {"op_router_1": ("op_model_1", *OWN)}


def test_the_last_of_two_routers_depends_on_the_first() -> None:
    second_own = ("op_selector_2", "op_model_3", "op_model_4")

    assert _joins(LAST["two-routers"].build()) == {
        "op_router_1": ("op_selector_1", "op_model_1", "op_model_2"),
        "op_router_2": ("op_router_1", *second_own),
    }


def test_the_last_router_depends_on_the_combine_call() -> None:
    own = ("op_selector_1", "op_model_3", "op_model_4")

    assert _joins(combined_then(llm_router())) == {"op_router_1": ("op_synthesis_1", *own)}


def test_the_calls_of_the_then_read_the_first_router() -> None:
    decoded = _decode_candidate(
        compile_stage(sf.Pipeline([llm_router(), "acme/b", llm_router("second")])).url4
    )

    assert decoded.calls["model_3"].dependencies == ("router_1",)


# --- depth ---------------------------------------------------------------------------------------


def test_a_last_router_is_no_gate_level() -> None:
    routers = [regex_router(f"r{number}") for number in range(1, 11)]

    value = compile_stage(sf.Pipeline(routers[:9]))

    assert replayed(value.url4).candidate.models == value.models
    with pytest.raises(ValueError, match="sf.Gate nests at most 8 deep"):
        compile_stage(sf.Pipeline(routers))
