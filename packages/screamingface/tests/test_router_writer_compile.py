"""The valid Candidates that a sf.Router writes: compile, decode, recompile (C15, C18).

FEATURE: Router placement, the Fusion synthesizer (test-plan rows F2.1, F2.2, F2.6, F2.7, F8.2).
INVARIANT: the public decoder and the evaluation replay accept exactly the bytes the compiler
writes, and the plan they give back is the compiled one.
"""

from __future__ import annotations

import pytest
from _router_decision_fixtures import source
from _router_fixtures import replayed
from _router_last_fixtures import LAST, last_url4, skipped_then
from _router_member_fixtures import SIBLING, WRITER, compiled, llm_router
from _router_mutations import node, with_node
from _router_stage_fixtures import compile_stage, without_metadata
from _router_writer_fixtures import PAIR, WRITES, block, combined, writer_url4
from url4 import build, render

import screamingface as sf
from screamingface._evaluation.candidate import entry_recipe
from screamingface._evaluation.fusion_layers import MAX_FUSION_LAYERS, NESTED_TOO_DEEP
from screamingface._evaluation.url4 import _candidate_text
from screamingface.fusion import FusionNode
from screamingface.url4 import _decode_candidate

_EACH = pytest.mark.parametrize("name", sorted(WRITES))
CONTEXT = "context_1:0.0:{input: '$input', outputs: {member_1: '$model_1', member_2: '$model_2'}}"


@_EACH
def test_the_public_decoder_accepts_the_compiled_bytes(name: str) -> None:  # F8.2
    value = compile_stage(WRITES[name].build())

    decoded = _decode_candidate(value.url4)

    assert render(decoded.candidate) == value.url4
    assert decoded.topology.kind == "fusion"
    assert decoded.topology.synthesizer is not None
    assert decoded.topology.synthesizer.kind == "router"


@_EACH
def test_the_replay_gives_the_compiled_plan(name: str) -> None:  # F8.2
    value = compile_stage(WRITES[name].build())

    back = replayed(value.url4).candidate

    assert _candidate_text(build(back.url4)) == value.url4
    assert (back.kind, back.models, back.members) == (value.kind, value.models, value.members)
    assert {item.id: item for item in back.operations} == {
        item.id: item for item in value.operations
    }


@_EACH
def test_the_name_and_the_models_are_the_ones_of_the_contract(name: str) -> None:
    case = WRITES[name]
    value = compile_stage(case.build())
    back = replayed(value.url4).candidate

    assert (entry_recipe(case.build()).name, back.name) == (case.name, case.name)
    assert (value.models, back.models) == (case.models, case.models)
    assert value.kind == back.kind == "fusion"


# --- the compiled form ---------------------------------------------------------------------------


def _renumbered(text: str) -> str:
    """The block of a root Router whose first two model names are taken by the members."""

    return text.replace("model_2", "model_4").replace("model_1", "model_3")


def test_the_router_is_the_block_of_a_root_router_that_reads_the_context() -> None:  # F2.1
    url4 = without_metadata(writer_url4("llm"))
    written = _renumbered(source(llm_router())).replace(
        "{input: '$input'}", "{input: '$context_1'}"
    )

    assert url4.endswith(f", {CONTEXT}, {written})!'$router_1_block'")
    assert url4.count("context_1:0.0:") == 1
    assert url4.count("$context_1") == 1


def test_a_quorum_panel_is_one_text_of_the_context() -> None:
    url4 = writer_url4("quorum")

    assert "context_1:0.0:{input: '$input', outputs: '$panel_1'}" in url4
    assert url4.count("({input: '$context_1'})") == 1


@pytest.mark.parametrize("name", sorted(LAST))
def test_a_chain_that_ends_in_a_router_binds_no_context(name: str) -> None:  # F2.2
    assert "context_1" not in last_url4(name)


def test_a_root_router_binds_no_context() -> None:  # F2.2
    url4 = compiled(llm_router())

    assert "context_" not in url4
    assert "({input: '$input'})" in url4


def test_after_a_narrow_step_no_context_is_bound() -> None:  # F8.5
    url4 = compile_stage(combined(llm_router())).url4

    assert url4 == last_url4("combined")


def test_the_metadata_has_the_closed_router_node_as_the_writer() -> None:
    recipe = node(writer_url4("llm"))
    writer = recipe["synthesizer"]

    assert recipe["binding"] == writer["binding"] == "router_1_block"
    assert set(recipe) == {"binding", "kind", "members", "name", "synthesizer"}
    assert set(writer) == {"binding", "calls", "kind", "name"}
    assert (writer["kind"], writer["name"]) == ("router", "first")
    assert writer["calls"]["candidates"] == ["model_3", "model_4"]


# --- the operations ------------------------------------------------------------------------------

OWN = ("op_selector_1", "op_model_3", "op_model_4")
JOINS: dict[str, tuple[str, ...]] = {
    "llm": ("op_model_1", "op_model_2", *OWN),
    "quorum": ("op_model_1", "op_model_2", *OWN),
    "regex": ("op_model_1", "op_model_2", "op_model_3", "op_model_4"),
    "chain-member": ("op_model_1", "op_model_3", "op_selector_1", "op_model_4", "op_model_5"),
}


@pytest.mark.parametrize("name", sorted(JOINS))
def test_the_join_depends_on_every_member_and_then_on_every_own_call(name: str) -> None:  # F2.7
    value = compile_stage(WRITES[name].build())
    back = replayed(value.url4).candidate

    for operations in (value.operations, back.operations):
        (join,) = [item for item in operations if item.kind == "router"]
        assert (join.id, tuple(join.depends_on)) == ("op_router_1", JOINS[name])


# --- depth ---------------------------------------------------------------------------------------


def _nested(depth: int) -> sf.Recipe:
    """``depth`` Fusions, each the writer of the one before; a Router writes the innermost one.

    WHY the attribute: a Fusion that holds a Router is refused as a writer, so no author can write
    this value. The compiler's own limit is the part under test.
    """

    recipe: sf.Recipe = FusionNode([f"prov/m{depth}"], synthesizer=llm_router())
    for index in range(depth - 1, 0, -1):
        outer = FusionNode([f"prov/m{index}"], synthesizer="prov/s")
        object.__setattr__(outer, "synthesizer", recipe)
        recipe = outer
    return recipe


def test_the_router_is_one_more_layer_of_the_nesting_limit() -> None:  # F2.6
    url4 = compiled(_nested(MAX_FUSION_LAYERS - 1))

    assert f"({{input: '$context_{MAX_FUSION_LAYERS - 1}'}})" in url4
    with pytest.raises(ValueError) as caught:
        compiled(_nested(MAX_FUSION_LAYERS))
    assert str(caught.value) == NESTED_TOO_DEEP


# --- the parts beside the writer -----------------------------------------------------------------


def test_the_members_are_the_ones_of_the_same_fusion_with_a_model_writer() -> None:
    plain = compile_stage(sf.Fanout([*PAIR]) >> sf.Synthesize(WRITER))
    routed = compile_stage(block(llm_router()))

    assert routed.members == plain.members
    assert routed.operations[:2] == plain.operations[:2]


def test_the_names_of_the_fusion_and_of_the_router_are_the_ones_the_author_wrote() -> None:
    written = sf.Fanout([SIBLING], name="mine") >> sf.Synthesize(llm_router())
    value = compile_stage(written)
    plain = compile_stage(sf.Fanout([SIBLING]) >> sf.Synthesize(llm_router()))

    renamed = with_node(plain.url4, lambda recipe: recipe.update(name="mine"))

    assert replayed(value.url4).candidate.name == "mine"
    assert node(value.url4)["synthesizer"]["name"] == "first"
    assert renamed == value.url4


def test_a_block_of_skip_members_makes_the_router_its_last_stage() -> None:
    choice = sf.LLMClassifier("gate/selector", labels=["code", "math"])
    members = [
        sf.Gate(when=sf.label(choice) == label, then=f"gate/{label}") for label in ("code", "math")
    ]

    written = sf.Fanout(members) >> sf.Synthesize(llm_router())

    assert compile_stage(written).url4 == compile_stage(skipped_then(llm_router())).url4


def test_a_member_that_reads_a_source_keeps_it() -> None:
    news = sf.DataSource("syfthub/nasa/news", query="fixed words")
    value = compile_stage(block(llm_router(), [sf.Model("acme/a", context=[news]), "acme/b"]))

    back = replayed(value.url4).candidate

    assert _candidate_text(build(back.url4)) == value.url4
    assert "source" in {item.kind for item in back.operations}
