"""A root sf.Router compiles to a closed C15 node that both decoders accept and replay rebuilds.

FEATURE: sf.Router, root ``select="one"`` slice (Unit 6, C4 and C15). The compiled Candidate is
the RED pin of its case with only the F1-F4 intent changes, and it keeps the pin's definition,
revision and calls. Both decoders run rules 1-6; replay recovers the compiled Candidate.
STORY: as a benchmark author, I compile a Router, store its url4 and get back the same Candidate,
operations and models when I replay it.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

import pytest
from _router_fixtures import CASES, CONTROLS, DATA, DECODERS, refusal, replayed, sha256
from _router_mutations import envelope, f_transform, node
from url4 import Expression, Node, RelExpr, Source, build, render

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.model import _compiled_candidate
from screamingface._evaluation.router_definitions import definition_revision
from screamingface._evaluation.runner import _own_seed_calls
from screamingface.url4 import _decode_candidate

POSITIVES = DATA["positives"]
# The F1-F4 intents each case changes; every other byte is equal.
F_COUNTS = {
    "choice_scoring": {"F1": 1, "F4": 2},
    "fixed_scoring_default": {"F1": 1, "F4": 4},
    "llm_selector": {"F1": 1, "F3": 1, "F4": 3},
    "regex_keywords_named": {"F1": 1, "F2": 1, "F4": 3},
    "llm_distinct_classifier_route": {"F1": 1, "F3": 1, "F4": 3},
    "llm_seeded_classifier": {"F1": 1, "F3": 1, "F4": 3},
    "llm_seeded_candidate": {"F1": 1, "F3": 1, "F4": 3},
}
RULE_6 = ("does not match its Recipe metadata", "_require_recompiles")
MODEL_CALLS = "URL4 Candidate Recipe topology does not match its model calls"


def _operations(candidate) -> list[list[object]]:
    return [[op.id, op.kind, op.label, list(op.depends_on)] for op in candidate.operations]


@pytest.fixture(params=sorted(CASES))
def case(request: pytest.FixtureRequest) -> str:
    return request.param


def test_router_root_compiles_to_the_expected_operations_and_models(case: str) -> None:
    compiled = compile_candidate(CASES[case]())
    expected = POSITIVES[case]["expected"]

    assert compiled.kind == "router"
    assert list(compiled.models) == expected["models"]
    assert _operations(compiled) == expected["operations"]
    assert node(compiled.url4) == {
        "binding": "router_1_block",
        "calls": envelope(compiled.url4)["calls"],
        "kind": "router",
        "name": "triage",
    }


def test_both_decoders_accept_the_compiled_router(case: str) -> None:
    url4 = compile_candidate(CASES[case]()).url4

    decoded = _decode_candidate(url4)

    assert decoded.topology.kind == "router"
    assert decoded.topology.binding == "router_1_block"
    assert replayed(url4).candidate.kind == "router"


def test_router_replay_recovers_the_compiled_candidate(case: str) -> None:
    compiled = compile_candidate(CASES[case]())

    back = replayed(compiled.url4).candidate

    expected = POSITIVES[case]["expected"]
    assert (back.kind, back.name) == ("router", expected["name"])
    assert back.models == compiled.models
    assert back.operations == compiled.operations
    assert _operations(back) == expected["operations"]


def test_compiled_bytes_are_the_red_pin_with_only_f1_to_f4(case: str) -> None:
    recipe = CASES[case]()
    pin = POSITIVES[case]["candidate"]
    assert sha256(pin) == POSITIVES[case]["candidate_sha256"]

    transformed, counts = f_transform(pin, recipe.classifier)

    assert transformed == compile_candidate(recipe).url4
    assert counts == Counter(F_COUNTS[case])


def test_definition_revision_and_calls_equal_the_red_pin(case: str) -> None:
    old = envelope(POSITIVES[case]["candidate"])
    new = envelope(compile_candidate(CASES[case]()).url4)

    assert new == old
    assert new["revision"] == definition_revision(new["definition"])
    assert list(new["calls"]) == ["candidates", "classifier", "default", "synthesizer"]
    assert node(POSITIVES[case]["candidate"])["calls"] == new["calls"]


def test_a_rebuilt_router_recompiles_byte_for_byte(case: str) -> None:
    from screamingface._evaluation.router_topology import rebuilt_router

    url4 = compile_candidate(CASES[case]()).url4

    rebuilt = rebuilt_router(envelope(url4)["definition"], node(url4)["name"])

    assert rebuilt == CASES[case]()
    assert compile_candidate(rebuilt).url4 == url4


@pytest.mark.parametrize("decoder", sorted(DECODERS))
def test_every_red_pin_is_refused_only_by_the_recompile(case: str, decoder: str) -> None:
    # The pins pass rules 1-5 (same node, envelope values and calls); only their bytes differ.
    assert refusal(DECODERS[decoder], POSITIVES[case]["candidate"]) == (
        f"URL4 Candidate {RULE_6[0]}",
        RULE_6[1],
    )


def test_the_seed_warning_names_a_seeded_candidate_and_not_the_classifier() -> None:
    for case in ("llm_seeded_classifier", "llm_seeded_candidate"):
        compiled = compile_candidate(CASES[case]())
        candidate = _compiled_candidate(
            name="triage",
            kind=compiled.kind,
            models=compiled.models,
            url4=compiled.url4,
            operations=compiled.operations,
            parameter_assignments=compiled.parameter_assignments,
        )
        expected = tuple(POSITIVES[case]["expected"]["seeded"])

        assert replayed(compiled.url4).seeded == expected
        assert _own_seed_calls(candidate) == expected
    assert expected == ("op_model_1 (triage answer)",)


def test_a_regex_router_keeps_its_keywords_call_out_of_the_operations() -> None:
    compiled = compile_candidate(CASES["regex_keywords_named"]())

    decoded = _decode_candidate(compiled.url4)

    assert "keywords_1" not in decoded.calls
    assert envelope(compiled.url4)["calls"]["classifier"] is None
    assert not any(op.kind == "selector" for op in compiled.operations)


def test_the_classifier_parameters_stay_in_preflight_and_out_of_the_models() -> None:
    compiled = compile_candidate(CASES["llm_distinct_classifier_route"]())

    assert "standin/llm-selector" not in compiled.models
    assignments = {a.operation_id: a for a in compiled.parameter_assignments}
    assert assignments["op_selector_1"].model == "standin/llm-selector"
    assert dict(assignments["op_selector_1"].params) == {"max_tokens": 16}


@pytest.mark.parametrize("kind", sorted(CONTROLS))
def test_router_free_controls_keep_their_bytes_decode_and_replay(kind: str) -> None:
    control = DATA["controls"][kind]
    url4 = compile_candidate(CONTROLS[kind]()).url4

    decoded = _decode_candidate(url4)
    back = replayed(url4).candidate

    assert sha256(url4) == control["candidate_sha256"]
    assert (list(decoded.calls), decoded.topology.kind) == (
        control["decode_calls"],
        control["decode_kind"],
    )
    assert {
        "kind": back.kind,
        "name": back.name,
        "models": list(back.models),
        "operations": _operations(back),
    } == control["replay"]


@pytest.mark.parametrize("decoder", sorted(DECODERS))
def test_an_ungated_model_call_with_a_binding_param_is_still_refused(decoder: str) -> None:
    # The Model control's one call outside a Gate or a Router, with binding=model_1 first.
    url4 = compile_candidate(CONTROLS["model"]()).url4
    top = build(url4)
    assert isinstance(top, Expression)

    def bound(source: Node) -> Node:
        if not isinstance(source, Source) or source.name != "model_1":
            return source
        assert isinstance(source.value, RelExpr)
        params = (("binding", "model_1"), *source.value.params)
        return replace(source, value=replace(source.value, params=params))

    mutated = render(replace(top, sources=tuple(bound(s) for s in top.sources)))

    assert refusal(DECODERS[decoder], mutated) == (MODEL_CALLS, "_require_call_kind")


@pytest.mark.parametrize("decoder", sorted(DECODERS))
def test_a_pre_compiler_router_that_ends_a_pipeline_is_refused_by_the_recompile(
    decoder: str,
) -> None:
    # C15 rule 2f reads N20's Router node; its ADMIT envelope has the key order from before the
    # compiler, so rule 6 refuses the bytes.
    entry = DATA["nonroot"]["N20"]
    assert sha256(entry["candidate"]) == entry["candidate_sha256"]

    message, site = refusal(DECODERS[decoder], entry["candidate"])

    assert (message, site) == (f"URL4 Candidate {RULE_6[0]}", RULE_6[1])


@pytest.mark.parametrize("decoder", sorted(DECODERS))
@pytest.mark.parametrize("mutation", sorted(DATA["nonroot"].keys() - {"N20", "N22"}))
def test_a_non_root_router_node_is_still_refused_by_the_binding_check(
    decoder: str, mutation: str
) -> None:
    entry = DATA["nonroot"][mutation]
    assert sha256(entry["candidate"]) == entry["candidate_sha256"]

    message, site = refusal(DECODERS[decoder], entry["candidate"])

    assert (message, site) == ("URL4 Candidate has invalid Recipe topology metadata", "_binding")


@pytest.mark.parametrize(
    ("decoder", "message"),
    [
        ("public", "URL4 Candidate has an unsupported result binding"),
        ("replay", "Evaluation URL4 Candidate has an unsupported result binding"),
    ],
)
def test_the_block_of_a_fusion_member_is_never_the_result(decoder: str, message: str) -> None:
    # C15 rule 2a accepts N22's Router node; rule 3 then refuses its Router block as the result.
    entry = DATA["nonroot"]["N22"]
    assert sha256(entry["candidate"]) == entry["candidate_sha256"]

    assert refusal(DECODERS[decoder], entry["candidate"]) == (message, "_final_binding")


@pytest.mark.parametrize("decoder", sorted(DECODERS))
def test_params_in_any_author_order_compile_in_the_definition_order(decoder: str) -> None:
    # INVARIANT (rule 6): D holds params in canonical key order, and the compiled calls follow D, so
    # a Router this SDK authors always recompiles from its own envelope (finding P).
    router = sf.Router(
        classifier=sf.LLMClassifier(
            "provider/selector", labels=["general", "code"], params={"temperature": 0.0, "seed": 7}
        ),
        policy=sf.RoutingPolicy(match="exact"),
        select="one",
        candidates={
            "general": {
                "model": sf.Model("provider/general", params={"temperature": 0.2, "max_tokens": 64})
            },
            "code": {"model": "provider/code"},
        },
    )
    url4 = compile_candidate(router).url4

    DECODERS[decoder](url4)
    assert "?binding=selector_1&max_tokens=16&seed=7&temperature=0.0&q=" in url4
    assert "?binding=model_1&max_tokens=64&temperature=0.2&q=" in url4


def test_to_python_refuses_a_router_with_the_cannot_rebuild_error() -> None:
    # The code rendering of a sf.Router is not in this slice: a clear refusal, never an assert.
    url4 = compile_candidate(CASES["llm_selector"]()).url4

    with pytest.raises(ValueError, match="this SDK version cannot rebuild"):
        sf.Url4(url4).to_python()
