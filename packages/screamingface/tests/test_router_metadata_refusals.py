"""Each C15 Router refusal comes from its own rule, on both decoders, before the recompile.

FEATURE: sf.Router, root ``select="one"`` slice (Unit 6, C15 rules 1-6). Every negative is one
edit of a compiled positive that both decoders accept, so a refusal can come only from the rule
the edit breaks; the raising function is that rule's own site.
STORY: as a reader of a stored url4, I see a hand-edited Router refused with the rule it broke.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from _router_fixtures import CASES, DECODERS, refusal
from _router_mutations import (
    ADMIT,
    BLOCK,
    JOIN,
    RECIPE,
    with_block,
    with_body,
    with_both_calls,
    with_call,
    with_envelope,
    with_node,
)
from url4 import Expression, RelExpr, RelUrl, Source, Text, build, render

from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.router_definitions import check_definition

# (message part, raising function or functions) of each rule.
RULES: dict[str, tuple[str, frozenset[str]]] = {
    "R1": ("Recipe", frozenset({"_topology_from_expression"})),
    "R2": ("has invalid Router metadata", frozenset({"read_router_node"})),
    "R3": ("has an unsupported result binding", frozenset({"router_final_binding"})),
    "R4": ("has an invalid Router definition", frozenset({"check_router_admit"})),
    "ALL": ("selects all candidates", frozenset({"check_router_select"})),
    "R5": (
        "Recipe topology does not match its model calls",
        frozenset({"_validate_topology", "_require_call_kind"}),
    ),
}
BYOM = "byom_0123456789abcdef0123456789abcdef"

type Mutation = Callable[[str], str]


def _positive(case: str) -> str:
    return compile_candidate(CASES[case]()).url4


def _set(**fields: Any) -> Callable[[dict[str, Any]], None]:
    def edit(value: dict[str, Any]) -> None:
        value.update(fields)

    return edit


def _drop(key: str) -> Callable[[dict[str, Any]], None]:
    def edit(value: dict[str, Any]) -> None:
        del value[key]

    return edit


def _calls(**fields: Any) -> Callable[[dict[str, Any]], None]:
    def edit(value: dict[str, Any]) -> None:
        value["calls"].update(fields)

    return edit


def _misplaced(value: dict[str, Any]) -> None:
    value["candidates"] = value["calls"].pop("candidates")


def _unwrapped(url4: str) -> str:
    top = build(url4)
    assert isinstance(top, Expression)
    (block,) = [s for s in top.sources if isinstance(s, Source) and s.name == BLOCK]
    (recipe,) = [s for s in top.sources if isinstance(s, Source) and s.name == RECIPE]
    assert isinstance(block.value, Expression)
    return render(replace(top, sources=(*block.value.sources, recipe), intent=Text(f"${JOIN}")))


def _second_admit(sources: list[Source]) -> list[Source]:
    (admit,) = [s for s in sources if s.name == ADMIT]
    return [*sources[:1], replace(admit, name=f"{ADMIT}_2"), *sources[1:]]


def _admit(edit: Callable[[RelExpr], RelExpr]) -> Mutation:
    return lambda url4: with_call(url4, ADMIT, edit)


def _repeated_router_name(url4: str) -> str:
    def edit(call: RelExpr) -> RelExpr:
        assert isinstance(call.intent, Text)
        text = call.intent.value.replace(
            '"router":"router_1"', '"router":"router_1","router":"router_1"'
        )
        assert text != call.intent.value
        return replace(call, intent=Text(text))

    return with_call(url4, ADMIT, edit)


def _changed_revision(value: dict[str, Any]) -> None:
    digit = value["revision"][-1]
    value["revision"] = value["revision"][:-1] + ("0" if digit != "0" else "1")


def _undescribed(value: dict[str, Any]) -> None:
    del value["definition"]["candidates"][0]["description"]


def _select_all(synthesizer: dict[str, Any]) -> Callable[[dict[str, Any]], None]:
    def edit(value: dict[str, Any]) -> None:
        definition = value["definition"]
        definition["policy"]["select"] = "all"
        definition["synthesizer"] = synthesizer
        definition["quorum"] = "all"
        value["calls"]["synthesizer"] = "synthesis_1"

    return edit


def _select_all_router(synthesizer: dict[str, Any]) -> Mutation:
    def mutate(url4: str) -> str:
        edited = with_envelope(url4, _select_all(synthesizer), recompute=True)
        return with_node(edited, _calls(synthesizer="synthesis_1"))

    return mutate


_MODEL_SYNTHESIZER = {
    "kind": "model",
    "model": {"model": f"{BYOM}/general", "prompt": None, "params": {}},
}
_VOTE_SYNTHESIZER = {"kind": "vote", "extract": None, "normalize": None}


def _keywords_as_selector(url4: str) -> str:
    def rename(sources: list[Source]) -> list[Source]:
        return [replace(s, name="selector_1") if s.name == "keywords_1" else s for s in sources]

    return with_body(url4, "router_1_sel", rename, intent="$selector_1")


def _join_on_gate_route(call: RelExpr) -> RelExpr:
    return replace(call, path="/ensemble/branch/v1/join")


_C, _L, _R = "choice_scoring", "llm_selector", "regex_keywords_named"
# id: (paired positive, mutation, rule).
CATALOGUE: dict[str, tuple[str, Mutation, str]] = {
    "N01": (_C, lambda u: u.replace(", _sf_recipe:0.0:", ", _sf_other:0.0:"), "R1"),
    "N02": (_C, lambda u: u.replace(", _sf_recipe:", ", _sf_recipe:0.0:'{}', _sf_recipe:"), "R1"),
    "N03": (_C, lambda u: with_node(u, _set(binding="router_1")), "R2"),
    "N04": (_C, lambda u: with_node(u, _set(binding="router_0_block")), "R2"),
    "N05": (_C, lambda u: with_node(u, _set(binding="gate_1_block")), "R2"),
    "N06": (_C, lambda u: with_node(u, _set(revision="sha256:" + "0" * 64)), "R2"),
    "N07": (_C, lambda u: with_node(u, _set(optional=True)), "R2"),
    "N08": (_C, lambda u: with_node(u, _calls(quorum=None)), "R2"),
    "N09": (_C, lambda u: with_node(u, lambda n: n["calls"].pop("default")), "R2"),
    "N10": (_C, lambda u: with_node(u, _calls(candidates=["selector_1", "model_2"])), "R2"),
    "N11": (_C, lambda u: with_node(u, _set(name=" ")), "R2"),
    "N23": (_C, lambda u: with_node(u, _calls(candidates=["model_0", "model_2"])), "R2"),
    "N24": (_C, lambda u: with_node(u, _calls(candidates=["model_01", "model_2"])), "R2"),
    "N25": (_C, lambda u: with_node(u, _calls(candidates=["model_١", "model_2"])), "R2"),
    "N26": (_C, lambda u: with_node(u, _calls(candidates=["model_1", "model_1"])), "R2"),
    "N27": (_C, lambda u: with_node(u, _calls(default="model_1")), "R2"),
    "N28": (_C, lambda u: with_node(u, _calls(candidates=[])), "R2"),
    "N29": (
        _C,
        lambda u: with_node(u, _calls(candidates=[f"model_{i}" for i in range(1, 34)])),
        "R2",
    ),
    "N30": (_C, lambda u: with_node(u, _calls(classifier="model_3")), "R2"),
    "N31": (_C, lambda u: with_node(u, _calls(synthesizer="model_3")), "R2"),
    "N32": (_C, lambda u: with_node(u, _set(binding="router_١_block")), "R2"),
    "N33": (_C, lambda u: with_node(u, _set(binding="router_01_block")), "R2"),
    "N45": (_C, lambda u: with_node(u, _drop("name")), "R2"),
    "N46": (_C, lambda u: with_node(u, _misplaced), "R2"),
    "N12": (_C, lambda u: with_node(u, _set(binding="router_2_block")), "R3"),
    "N13": (_C, _unwrapped, "R3"),
    "N14": (_C, lambda u: with_node(u, _calls(candidates=["model_2", "model_1"])), "R4"),
    "N15": (_C, lambda u: with_node(u, _calls(classifier="selector_1")), "R4"),
    "N16": (_C, lambda u: with_envelope(u, _changed_revision), "R4"),
    "N17": (_C, lambda u: with_envelope(u, _set(router="router_2")), "R4"),
    "N19": (_L, lambda u: with_node(u, _calls(classifier=None)), "R4"),
    "N34": (_C, lambda u: with_envelope(u, _set(schema="screamingface.router-spec.v2")), "R4"),
    "N35": (_C, lambda u: with_envelope(u, _set(revision_scheme="router-definition-v2")), "R4"),
    "N36": (_C, lambda u: with_envelope(u, _set(extra=1)), "R4"),
    "N37": (_C, _repeated_router_name, "R4"),
    "N38": (_C, _admit(lambda c: replace(c, params=(("binding", "router_2"),))), "R4"),
    "N39": (_C, lambda u: with_envelope(u, _undescribed, recompute=True), "R4"),
    "N40": (
        _C,
        lambda u: with_envelope(
            u, lambda e: e["definition"].update(policy={"type": "unique-argmax-v1"}), recompute=True
        ),
        "R4",
    ),
    "N41": (_C, lambda u: with_both_calls(u, _set(classifier="selector_1")), "R4"),
    "N42": (_C, lambda u: with_block(u, _second_admit), "R4"),
    "PREP": (_C, _admit(lambda c: replace(c, intent=RelUrl("/inputs/v1/router-spec"))), "R4"),
    "VOTE": (_L, _select_all_router(_VOTE_SYNTHESIZER), "R4"),
    "ALL": (_L, _select_all_router(_MODEL_SYNTHESIZER), "R5"),
    "N43": (_R, _keywords_as_selector, "R5"),
    "N44": (_C, lambda u: with_call(u, JOIN, _join_on_gate_route), "R5"),
}


@pytest.mark.parametrize("decoder", sorted(DECODERS))
@pytest.mark.parametrize("identifier", sorted(CATALOGUE))
def test_each_negative_is_refused_by_its_own_rule(identifier: str, decoder: str) -> None:
    case, mutate, rule = CATALOGUE[identifier]
    positive = _positive(case)
    # INVARIANT: the paired positive passes first, so nothing earlier masks a rule.
    for check in DECODERS.values():
        check(positive)
    negative = mutate(positive)
    assert negative != positive

    message, site = refusal(DECODERS[decoder], negative)

    part, sites = RULES[rule]
    assert part in message, (identifier, message, site)
    assert site in sites, (identifier, message, site)


@pytest.mark.parametrize("identifier", ["VOTE", "ALL"])
def test_the_select_all_definitions_pass_the_definition_check(identifier: str) -> None:
    # Rule 4's D check accepts both: VOTE is refused for its synthesizer, and ALL, whose body has
    # no synthesis call, by the topology walk (rule 5).
    case, mutate, _ = CATALOGUE[identifier]
    from _router_mutations import envelope

    value = envelope(mutate(_positive(case)))

    check_definition(value["definition"], "definition")
    assert value["definition"]["policy"]["select"] == "all"
