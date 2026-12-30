"""The valid Candidates with a sf.Router before a stage: compile, decode, recompile (C15, C18).

FEATURE: Router placement, the stages after a Router (test-plan rows V1 to V8, F4.1 to F4.4, F4.6
to F4.9, F4.13 and F4.15).
INVARIANT: the public decoder and the evaluation replay accept exactly the bytes the compiler
writes, and the plan they give back is the compiled one.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from _router_decision_fixtures import gate, source
from _router_fixtures import replayed
from _router_member_fixtures import (
    SIBLING,
    compiled,
    gate_pipeline,
    llm_router,
    regex_router,
    sources_of,
)
from _router_mutations import _top, node
from _router_stage_fixtures import (
    AFTER,
    VALID,
    compile_stage,
    gate_specs,
    label_gate,
    last_stage,
    regex_gate,
    skip_block,
    stage_url4,
    without_metadata,
)
from url4 import build, render

import screamingface as sf
from screamingface._evaluation.candidate import _CandidateCompiler, entry_recipe
from screamingface._evaluation.url4 import _candidate_text
from screamingface.url4 import _decode_candidate

NEWS = "syfthub/nasa/news"
BINDING_PARAM = "binding="


def _query() -> sf.DataSource:
    return sf.DataSource(NEWS, query=sf.Model("acme/query"))


def _text() -> sf.DataSource:
    return sf.DataSource(NEWS, query="fixed words")


# Further chains that compile: a selector, a source or a skip member inside the generated `then`.
TAILS: dict[str, Callable[[], sf.Recipe]] = {
    "selector-gate": lambda: llm_router() >> label_gate(),
    "regex-gate": lambda: llm_router() >> regex_gate("hit"),
    "two-gates-one-selector": lambda: llm_router() >> label_gate("one") >> label_gate("two"),
    "regex-router-then-regex-gate": lambda: regex_router() >> regex_gate("hit"),
    "query-source": lambda: llm_router() >> _query() >> sf.Model(AFTER),
    "context-query-source": lambda: llm_router() >> sf.Model(AFTER, context=[_query()]),
    "context-text-source": lambda: llm_router() >> sf.Model(AFTER, context=[_text()]),
    "shared-source": lambda: sf.Pipeline(
        [
            sf.Model("acme/a", context=[_text()]),
            llm_router(),
            sf.Model(AFTER, context=[_text()]),
        ]
    ),
    "skip-members": lambda: llm_router() >> skip_block(),
    "nested-fusion": lambda: (
        llm_router()
        >> (sf.Fanout(["acme/b", gate_pipeline()]) >> sf.Synthesize("acme/writer"))
        >> sf.Model(AFTER)
    ),
    "vote-block": lambda: llm_router() >> (sf.Fanout(["a/b", "a/c", "a/d"]) >> sf.Vote()),
}
RECIPES = {name: case.build for name, case in VALID.items()} | TAILS
_EACH = pytest.mark.parametrize("name", sorted(RECIPES))


@_EACH
def test_the_public_decoder_accepts_the_compiled_bytes(name: str) -> None:
    value = compile_stage(RECIPES[name]())

    decoded = _decode_candidate(value.url4)

    assert render(decoded.candidate) == value.url4
    assert decoded.topology.name == entry_recipe(RECIPES[name](), warn_judge_writers=False).name


@_EACH
def test_the_replay_gives_the_compiled_plan(name: str) -> None:
    value = compile_stage(RECIPES[name]())

    back = replayed(value.url4).candidate

    assert _candidate_text(build(back.url4)) == value.url4
    assert (back.kind, back.models, back.members) == (value.kind, value.models, value.members)
    assert {item.id: item for item in back.operations} == {
        item.id: item for item in value.operations
    }


@pytest.mark.parametrize("name", sorted(VALID))
def test_the_name_and_the_models_are_the_ones_of_the_contract(name: str) -> None:
    case = VALID[name]
    value = compile_stage(case.build())
    back = replayed(value.url4).candidate

    assert (entry_recipe(case.build()).name, back.name) == (case.name, case.name)
    assert (value.models, back.models) == (case.models, case.models)
    assert value.kind == back.kind == "pipeline"


# --- the compiled form ---------------------------------------------------------------------------


def test_the_compiled_text_is_the_form_of_the_contract() -> None:
    # INVARIANT: the Router block is byte for byte the one a root Router compiles to.
    url4 = compiled(llm_router() >> sf.Model(AFTER, prompt="p"))
    (spec,) = gate_specs(url4)

    call = f"model_3:0.0:/{AFTER}?binding=model_3&q=($router_1_block)!'p'"
    written = f"({source(llm_router())}, {gate(call, 'model_3', decide=spec)})!'$gate_1_block'"

    assert without_metadata(url4) == render(build(written))


def test_the_gate_spec_links_the_gate_to_its_router() -> None:
    (spec,) = gate_specs(stage_url4("v1"))

    value = json.loads(spec)

    assert value["when"] == {"cmp": "eq", "observe": "answered", "value": True}
    assert value["when"]["value"] is True
    assert (value["kind"], value["panel"]) == ("panel", {"binding": "router_1"})
    assert (value["then"], value["otherwise"]) == ("recipe", "abstain")
    assert value["terminal"] == {"then": "model_3", "otherwise": None}
    assert value["calls"] == {"then": {"min": 1, "max": 1}, "otherwise": {"min": 0, "max": 0}}
    assert (value["ancestors"], value["selectors"]) == ([], {})


def test_the_metadata_node_is_closed() -> None:
    recipe = node(stage_url4("v1"))
    root = node(compiled(llm_router()))

    assert {key: recipe[key] for key in ("binding", "kind", "name")} == {
        "binding": "gate_1_block",
        "kind": "pipeline",
        "name": "gate",
    }
    assert last_stage(recipe) == {
        "binding": "gate_1_block",
        "decision": root,
        "kind": "gate",
        "name": "gate",
        "otherwise": "abstain",
        "then": {
            "binding": "model_3",
            "kind": "model",
            "name": "after",
            "named": False,
            "role": "model",
        },
    }


def test_the_second_router_is_inside_the_then_of_the_first() -> None:
    url4 = stage_url4("v3-two-routers")
    outer = last_stage(node(url4))
    inner = outer["then"]

    assert (inner["kind"], inner.get("named")) == ("pipeline", False)
    assert (last_stage(inner)["decision"]["binding"], outer["binding"]) == (
        "router_2_block",
        "gate_1_block",
    )
    # The counters are Candidate-wide: the second Router takes the next names.
    assert last_stage(inner)["decision"]["calls"]["candidates"] == ["model_3", "model_4"]
    first, second = (json.loads(spec) for spec in gate_specs(url4))
    assert (first["terminal"]["then"], second["panel"]) == ("gate_2", {"binding": "router_2"})
    # The second Router reads the first one's answer, never the Case input.
    assert "router_2_admit:0.0:/ensemble/router/v1/admit?binding=router_2&q=(" in url4
    assert "({input: '$router_1_block'})" in url4
    assert url4.count("({input: '$input'})") == 1


def test_two_subset_routers_never_share_a_name() -> None:
    url4 = stage_url4("v5-two-votes")
    outer = last_stage(node(url4))
    calls = [outer["decision"]["calls"], last_stage(outer["then"])["decision"]["calls"]]

    assert [item["synthesizer"] for item in calls] == ["synthesis_1", "synthesis_2"]
    assert url4.count("panel_1:0.0:(") == url4.count("panel_2:0.0:(") == 1
    assert [url4.count(f"router_floor=router_{number}&") for number in (1, 2)] == [1, 1]


def test_a_stage_before_the_router_is_what_the_router_classifies() -> None:
    url4 = stage_url4("v2-unnamed")

    assert url4.count("({input: '$model_1'})") == 1
    assert "({input: '$input'})" not in url4


def test_the_gate_tree_opens_before_its_decision() -> None:
    url4 = compiled(regex_router() >> regex_gate("hit"))

    # The tree's own keywords read the Case input at the top; the Router's are the second ones.
    assert "keywords_1:0.0:/ensemble/select/v1/keywords($input)" in url4
    assert "keywords_2:0.0:/ensemble/select/v1/keywords($router_1_admit.input)" in url4


def test_one_gate_tree_spans_the_whole_then() -> None:
    after_router = compiled(llm_router() >> label_gate("one") >> label_gate("two"))
    after_model = compiled(sf.Model("acme/a") >> label_gate("one") >> label_gate("two"))

    # F1.5: the Router's own classifier has another route.
    assert after_router.count("/gate/selector?") == 1
    assert after_model.count("/gate/selector?") == 2


def test_the_llm_selector_is_placed_inside_the_generated_then() -> None:
    url4 = stage_url4("v7")
    inner_then = url4.index("gate_2_then:0.0:")

    # V7: r1 and r2 have a selector each; the last Gate's call is after `gate_2_then` opens.
    assert url4.index("/gate/selector?") > inner_then
    # F1.6: KEYWORDS stays at the tree top, and is there with LLMClassifiers alone.
    assert "keywords_1" in [item.name for item in sources_of(_top(url4))]
    assert "({input: '$input'})" in url4[inner_then:]


# --- sources and skip members inside the generated then ------------------------------------------


def _spec(recipe: sf.Recipe) -> dict[str, Any]:
    return json.loads(gate_specs(compile_stage(recipe).url4)[0])


@pytest.mark.parametrize("first", [lambda: sf.Model("acme/a"), llm_router], ids=["model", "router"])
def test_a_source_is_not_the_answer_of_a_chain(first: Callable[[], sf.Recipe]) -> None:
    with pytest.raises(ValueError) as caught:
        compile_stage(first() >> _query())

    assert str(caught.value) == (
        "a sf.DataSource is not an answer: a recipe must end with a model step or a block"
    )


def test_a_source_with_a_text_query_after_a_router_is_never_read() -> None:
    with pytest.raises(ValueError) as after_model:
        _ = sf.Model("acme/a") >> _text() >> sf.Model(AFTER)
    with pytest.raises(ValueError) as after_router:
        _ = llm_router() >> _text() >> sf.Model(AFTER)

    assert str(after_router.value) == str(after_model.value)


def test_a_source_call_is_no_model_call() -> None:
    text = _spec(TAILS["context-text-source"]())
    query = _spec(TAILS["query-source"]())

    # F4.6, S3: the source's own call does not count; its query model does.
    assert text["calls"]["then"] == {"min": 1, "max": 1}
    assert query["calls"]["then"] == {"min": 2, "max": 2}


@pytest.mark.parametrize("name", ["query-source", "context-query-source", "context-text-source"])
def test_a_source_call_never_carries_the_binding_parameter(name: str) -> None:
    url4 = compile_stage(TAILS[name]()).url4
    start = url4.index("source_1:0.0:")

    assert BINDING_PARAM not in url4[start : url4.index(")!'", start)]


def test_a_source_before_the_router_is_reused_after_it() -> None:
    url4 = compile_stage(TAILS["shared-source"]()).url4

    assert url4.count("/syfthub?") == 1
    assert url4.index("source_1:0.0:") < url4.index("router_1_block:")


def test_a_source_of_the_then_is_readable_in_the_then_only() -> None:
    compiler = _CandidateCompiler()
    twice = llm_router() >> sf.Model("acme/b", context=[_text()])
    value = compiler.compile(entry_recipe(twice >> sf.Model(AFTER, context=[_text()])))

    assert value.url4.count("/syfthub?") == 1
    assert value.url4.index("source_1:0.0:") > value.url4.index("gate_1_then:")
    # WHY the compiler's own memo: nothing compiles after a generated Gate, so no Recipe shows a
    # source that stays readable outside the `then` that runs it.
    assert compiler._source_memo == [{}]


def test_the_selectors_of_skip_members_stand_on_the_generated_gate_only() -> None:
    gate_node = last_stage(node(compile_stage(TAILS["skip-members"]()).url4))

    assert [item["binding"] for item in gate_node["selectors"]] == ["selector_2"]
    assert '"selectors"' not in json.dumps(gate_node["then"])


# --- depth ---------------------------------------------------------------------------------------


def _nest(levels: int) -> sf.Recipe:
    value: sf.Recipe = sf.Model("acme/deep")
    for level in range(levels):
        choice = sf.RegexClassifier([(f"l{level}", f"l{level}")])
        value = sf.Gate(when=sf.label(choice) == f"l{level}", then=value, otherwise=SIBLING)
    return value


def test_the_generated_gate_is_one_of_the_eight_levels() -> None:
    assert compile_stage(_nest(8))
    assert compile_stage(llm_router() >> _nest(7))

    with pytest.raises(ValueError, match="sf.Gate nests at most 8 deep"):
        compile_stage(llm_router() >> _nest(8))


def test_eight_routers_before_a_stage_are_the_most_one_chain_holds() -> None:
    routers = [regex_router(f"r{number}") for number in range(1, 10)]

    value = compile_stage(sf.Pipeline([*routers[:8], AFTER]))

    assert replayed(value.url4).candidate.models == value.models
    with pytest.raises(ValueError, match="sf.Gate nests at most 8 deep"):
        compile_stage(sf.Pipeline([*routers, AFTER]))
