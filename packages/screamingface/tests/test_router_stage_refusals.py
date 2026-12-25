"""Edited Candidates with a sf.Router before a stage: which rule refuses each edit (C15 2d to 6d).

FEATURE: Router placement, the stages after a Router (test-plan rows D1 to D15 and F4.10).
INVARIANT: each edit changes one part of a Candidate that both decoders accept, so the message says
which rule read that part. A rule that is gone lets the edit reach a later rule with other text.
"""

from __future__ import annotations

import functools
import json
import sys
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from _router_fixtures import DECODERS, refusal
from _router_member_fixtures import (
    BYTES,
    CALLS,
    DEFINITION,
    METADATA,
    SIBLING,
    Sources,
    compiled,
    fusion,
    regex_router,
    sources_of,
    with_top,
)
from _router_mutations import _named, _top, node, with_envelope, with_node
from _router_stage_fixtures import (
    GATE,
    gate_specs,
    last_stage,
    stage_url4,
    swapped,
    with_spec,
)
from test_router_capability_chat import _Engine, _outcomes
from url4 import Expression, Iteration, Source, Text, build, iterate

import screamingface as sf
from screamingface._evaluation.topology import _decode_node, _RouterBelowRootError
from screamingface.errors import PlanningError

type Node = dict[str, Any]
type Edit = Callable[[Node], None]

_BOTH = pytest.mark.parametrize("decoder", sorted(DECODERS))
_url4 = functools.cache(stage_url4)


def _model(binding: str, role: str = "model") -> Node:
    return {"binding": binding, "kind": "model", "name": "a", "named": False, "role": role}


def _refused(decoder: str, url4: str) -> str:
    return refusal(DECODERS[decoder], url4)[0]


def _below_root(url4: str) -> bool:
    """Whether the public decoder refuses ``url4`` as a Recipe with a Router below its root."""

    with pytest.raises(ValueError) as caught:
        DECODERS["public"](url4)
    return isinstance(caught.value, _RouterBelowRootError)


# --- rules 2d and 2e: the node -------------------------------------------------------------------


def _gate_edit(edit: Edit) -> Edit:
    return lambda recipe: edit(last_stage(recipe))


def _fusion_node(member: Node) -> Node:
    writer = _model("synthesis_9", "synthesis")
    value = {"binding": "synthesis_9", "kind": "fusion", "name": "f", "members": [member]}
    return {**value, "synthesizer": writer}


def _loop_node(*members: Node) -> Node:
    value = {"binding": "loop_candidate", "check_route": "/check", "kind": "corrective_loop"}
    value |= {"max_rounds": 1, "name": "loop", "protocol": "corrective-v1"}
    return {**value, "members": list(members), "judge": _model("judge_1")}


def _renumbered(recipe: Node, digit: str = "0") -> None:
    recipe["binding"] = last_stage(recipe)["binding"] = f"gate_{digit}_block"


# D3: each alone, on a Gate whose Router node is complete.
FORMS: dict[str, Edit] = {
    "panel-beside-decision": _gate_edit(lambda gate: gate.update(panel=_fusion_node(_model("x")))),
    "optional": _gate_edit(lambda gate: gate.update(optional=True)),
    "optional-false": _gate_edit(lambda gate: gate.update(optional=False)),
    "then-is-a-word": _gate_edit(lambda gate: gate.update(then="abstain")),
    "otherwise-fails": _gate_edit(lambda gate: gate.update(otherwise="fail_closed")),
    "otherwise-is-a-recipe": _gate_edit(lambda gate: gate.update(otherwise=_model("model_9"))),
    "no-selectors": _gate_edit(lambda gate: gate.update(selectors=[])),
    "gate-zero": _renumbered,
    "gate-digit-not-ascii": functools.partial(_renumbered, digit="1\u0661"),
    "another-name": _gate_edit(lambda gate: gate.update(name="other")),
    "one-more-key": _gate_edit(lambda gate: gate.update(more=1)),
    "a-key-less": _gate_edit(lambda gate: gate.pop("then")),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(FORMS))
def test_the_generated_gate_node_is_closed(name: str, decoder: str) -> None:
    url4 = with_node(_url4("v1"), FORMS[name])

    assert _refused(decoder, url4) == GATE
    assert _below_root(url4)


@_BOTH
@pytest.mark.parametrize(
    "decision",
    [
        _model("router_1_block"),
        _model("model_1"),
        _fusion_node(_model("model_1")),
        {"binding": "synthesis_1", "kind": "reducer", "name": "vote"},
        None,
        "router_1_block",
    ],
    ids=["model-named-as-a-block", "model", "fusion", "reducer", "null", "text"],
)
def test_a_decision_is_a_complete_router_node(decision: object, decoder: str) -> None:
    # D2
    url4 = with_node(_url4("v1"), _gate_edit(lambda gate: gate.update(decision=decision)))

    for tried in (url4, with_node(url4, _gate_alone)):
        assert _refused(decoder, tried) == GATE
        assert not _below_root(tried)


@_BOTH
def test_a_router_under_panel_is_refused_by_the_binding_check(decoder: str) -> None:
    # D1
    url4 = with_node(_url4("v1"), _gate_edit(lambda gate: gate.update(panel=gate.pop("decision"))))

    assert refusal(DECODERS[decoder], url4) == (METADATA, "_binding")
    assert _below_root(url4)


def _gate_as(place: Callable[[Node], Node]) -> Callable[[], str]:
    """A two-member Fusion whose second member is ``place`` of an accepted generated Gate."""

    def build_url4() -> str:
        gate = last_stage(node(_url4("v1")))
        plain = compiled(fusion(["acme/x", SIBLING]))
        return with_node(plain, lambda recipe: recipe["members"].__setitem__(1, place(gate)))

    return build_url4


def _plain_gate(gate: Node) -> Node:
    outer = {"binding": "gate_2_block", "kind": "gate", "name": "g", "then": _model("model_9")}
    return {**outer, "otherwise": gate}


def _chain(*stages: Node, **fields: object) -> Node:
    value = {"binding": stages[-1]["binding"], "kind": "pipeline", "name": "p", "named": False}
    return {**value, "stages": list(stages), **fields}


def _on_v3(edit: Edit) -> Callable[[], str]:
    return lambda: with_node(_url4("v3-two-routers"), edit)


def _then(edit: Edit) -> Edit:
    return lambda recipe: edit(last_stage(recipe)["then"])


def _gate_alone(recipe: Node) -> None:
    gate = last_stage(recipe)
    recipe.clear()
    recipe.update(gate)


# D4: the same node, each time in a place that takes none.
PLACES: dict[str, Callable[[], str]] = {
    "fusion-member": _gate_as(lambda gate: gate),
    "stage-of-a-member": _gate_as(_chain),
    "corrective-member": _gate_as(lambda gate: _loop_node(gate, _model("model_9"))),
    "otherwise-branch": _gate_as(_plain_gate),
    "root": lambda: with_node(_url4("v1"), _gate_alone),
    "optional-pipeline": lambda: with_node(
        _url4("v1"), lambda recipe: recipe.update(optional=True)
    ),
    "not-the-last-stage": lambda: with_node(
        _url4("v1"), lambda recipe: recipe["stages"].append(last_stage(recipe))
    ),
    "named-inner-pipeline": _on_v3(_then(lambda then: then.update(named=True))),
    "optional-inner-pipeline": _on_v3(_then(lambda then: then.update(optional=True))),
    "then-is-the-gate": _on_v3(
        lambda recipe: last_stage(recipe).update(then=last_stage(last_stage(recipe)["then"]))
    ),
}


@_BOTH
@pytest.mark.parametrize("place", sorted(PLACES))
def test_a_generated_gate_stands_in_its_two_places_only(place: str, decoder: str) -> None:
    url4 = PLACES[place]()

    assert _refused(decoder, url4) == GATE
    assert _below_root(url4)


# D15: a refusal of anything read after the Router node keeps its text and its Router type.
LATER: dict[str, tuple[Edit, str]] = {
    "then-keys": (
        _then(lambda then: then.pop("role")),
        "URL4 Candidate has invalid Model topology metadata",
    ),
    "then-binding": (_then(lambda then: then.update(binding="bad")), METADATA),
    "then-optional": (
        _then(lambda then: then.update(optional="yes")),
        "URL4 Candidate has invalid optional policy metadata",
    ),
    "selectors": (_gate_edit(lambda gate: gate.update(selectors=[1])), GATE),
    "pipeline-binding": (
        lambda recipe: recipe.update(binding="model_3"),
        "URL4 Candidate has invalid Pipeline topology metadata",
    ),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(LATER))
def test_a_later_metadata_error_still_says_where_the_router_is(name: str, decoder: str) -> None:
    edit, message = LATER[name]
    url4 = with_node(_url4("v1"), edit)

    assert _refused(decoder, url4) == message
    assert _below_root(url4)


def test_metadata_too_deep_after_a_decision_still_says_where_the_router_is() -> None:
    recipe, deep = node(_url4("v1")), _model("model_3")
    for _ in range(sys.getrecursionlimit()):
        deep = _chain(deep)
    last_stage(recipe)["then"] = deep
    with pytest.raises(_RouterBelowRootError, match=METADATA):
        _decode_node(recipe, root=True)


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("name", sorted(LATER))
def test_chat_refuses_a_later_metadata_error_with_no_request(name: str, asynchronous: bool) -> None:
    engine, value = _Engine(), sf.Url4(with_node(_url4("v1"), LATER[name][0]))

    (refused,) = _outcomes(engine, [value], "create", asynchronous=asynchronous)

    assert isinstance(refused, PlanningError), refused
    assert (refused.code, engine.log) == ("recipe_not_supported", [])


# --- rules 4d and 4e: the scope and the link -----------------------------------------------------


def _moved(url4: str, into: bool) -> str:
    """The Router block of ``url4`` moved into the first ``then``, or the inner one out of it."""

    name = "router_1_block" if into else "router_2_block"
    taken: list[Source] = []

    def without(sources: Sources) -> Sources:
        taken.extend(item for item in sources if item.name == name)
        return [item for item in sources if item.name != name]

    def body(sources: Sources) -> Sources:
        return [*taken, *sources] if into else without(sources)

    def gate(sources: Sources) -> Sources:
        return [
            _edited_then(item, body) if item.name == "gate_1_then" else item for item in sources
        ]

    def top(sources: Sources) -> Sources:
        kept = without(sources) if into else sources
        changed = [
            _edited_gate(item, gate) if item.name == "gate_1_block" else item for item in kept
        ]
        return changed if into else [*taken, *changed]

    return with_top(url4, top)


def _edited_gate(source: Source, edit: Callable[[Sources], Sources]) -> Source:
    assert isinstance(source.value, Expression)
    inner = tuple(edit(sources_of(source.value)))
    return replace(source, value=replace(source.value, sources=inner))


def _edited_then(source: Source, edit: Callable[[Sources], Sources]) -> Source:
    value = source.value
    assert isinstance(value, Iteration) and value.intent is not None
    sources = tuple(edit(sources_of(build(f"({value.body})!''"))))
    text = Text(value.intent.strip("'"))
    changed = iterate(value.collection, body=sources, intent=text, on_error="fail")
    return replace(source, value=replace(value, body=changed.body, intent=changed.intent))


def _one_router_name(recipe: Node) -> None:
    outer = last_stage(recipe)
    last_stage(outer["then"])["decision"] = outer["decision"]


def _block_twice(sources: Sources) -> Sources:
    return [*(item for item in sources if item.name == "router_1_block"), *sources]


def _panel(name: str) -> Edit:
    return lambda spec: spec.update(panel={"binding": name})


SCOPES: dict[str, Callable[[], str]] = {
    "one-router-in-two-nodes": lambda: with_node(_url4("v3-two-routers"), _one_router_name),
    "two-blocks-of-one-name": lambda: with_top(_url4("v1"), _block_twice),
    "block-moved-into-then": lambda: _moved(_url4("v1"), into=True),
    "block-moved-out-of-then": lambda: _moved(_url4("v3-two-routers"), into=False),
    "spec-names-another-router": lambda: with_spec(_url4("v3-two-routers"), _panel("router_2")),
    "spec-names-the-block": lambda: with_spec(_url4("v1"), _panel("router_1_block")),
    "decide-and-join-differ": lambda: with_spec(_url4("v1"), _panel("router_2"), both=False),
    "after-reads-the-join": lambda: swapped(
        _url4("v1"), "r1:0.0:$router_1_block", "r1:0.0:$router_1"
    ),
    "after-reads-another-name": lambda: swapped(
        _url4("v1"), "r1:0.0:$router_1_block", "r2:0.0:$router_1_block"
    ),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(SCOPES))
def test_a_gate_decides_on_the_router_of_its_own_scope(name: str, decoder: str) -> None:
    # D5 to D8. WHY the message is enough: rule 6 alone would say "does not match its metadata".
    assert _refused(decoder, SCOPES[name]()) == DEFINITION


# --- rules 4, 5 and 6 ----------------------------------------------------------------------------


def _reads_block(reads: str, stage: str) -> str:
    """Two stages before a Router, where the call ``stage`` reads its block, not ``reads``."""

    url4 = compiled(sf.Pipeline([SIBLING, SIBLING, regex_router(), SIBLING]))
    call = f"{stage}:0.0:/{SIBLING}("
    return swapped(url4, f"{call}{reads})", f"{call}$router_1_block)")


def _floors_exchanged() -> str:
    url4 = _url4("v5-two-votes")
    marked = swapped(url4, "router_floor=router_1&", "router_floor=router_9&")
    first = swapped(marked, "router_floor=router_2&", "router_floor=router_1&")
    return swapped(first, "router_floor=router_9&", "router_floor=router_2&")


def _candidate_model(envelope: Node) -> None:
    text = json.dumps(envelope["definition"])
    assert text.count("first/code") == 1
    envelope["definition"] = json.loads(text.replace("first/code", "first/other"))


def _budgeted() -> str:
    marker = _named(_top(compiled(sf.WithBudget(sf.Model(SIBLING), max_tokens=10))), "_sf_budget")
    return with_top(_url4("v1"), lambda sources: [*sources[:-1], marker, sources[-1]])


EDITS: dict[str, tuple[Callable[[], str], str]] = {
    # D9: `model_1` and `model_2` run before the Router, outside every `then`, so the reference
    # gives no edge. WHY two: only the first stage, with no edge of its own, shows a wrong one.
    "first-stage-reads-the-block": (lambda: _reads_block("$input", "model_1"), BYTES),
    "second-stage-reads-the-block": (lambda: _reads_block("$model_1", "model_2"), CALLS),
    "floors-exchanged": (_floors_exchanged, CALLS),  # D10
    "definition": (lambda: with_envelope(_url4("v1"), _candidate_model), DEFINITION),  # D11
    "definition-and-revision": (
        lambda: with_envelope(_url4("v1"), _candidate_model, recompute=True),
        BYTES,
    ),
    "chain-name": (
        lambda: with_node(_url4("v1"), lambda recipe: recipe.update(name="other")),
        BYTES,
    ),
    "budget": (_budgeted, BYTES),  # D14
}


@_BOTH
@pytest.mark.parametrize("name", sorted(EDITS))
def test_an_edited_call_definition_or_name_is_refused(name: str, decoder: str) -> None:
    build_url4, message = EDITS[name]

    assert _refused(decoder, build_url4()) == message


@_BOTH
def test_a_router_join_on_the_combine_route_is_refused(decoder: str) -> None:
    # D12
    url4 = swapped(
        _url4("v1"), "router_1:0.0:/ensemble/router/v1/join?", "router_1:0.0:/ensemble/combine/v1?"
    )

    refusal(DECODERS[decoder], url4)  # refusal() itself requires a ValueError


@_BOTH
def test_a_hidden_generated_gate_is_refused_as_a_router_below_the_root(decoder: str) -> None:
    # D13
    def hidden(recipe: Node) -> None:
        gate = last_stage(recipe)
        recipe.update(stages=[gate["decision"], gate["then"]], binding=gate["then"]["binding"])

    url4 = with_node(_url4("v1"), hidden)

    assert refusal(DECODERS[decoder], url4) == (METADATA, "_binding")
    assert _below_root(url4)


@_BOTH
@pytest.mark.parametrize("kind", ["corrective_loop", "self_corrective"])
def test_a_loop_as_a_stage_of_the_then_is_never_a_type_error(kind: str, decoder: str) -> None:
    # F4.10. WHY a loop in the place of a stage it can stand for: the walk then finds exactly the
    # parsed calls, with their edges, so only the constructor of rule 6d refuses it.
    def edit(recipe: Node) -> None:
        stages = last_stage(recipe)["then"]["stages"]
        loop = _loop_node(*stages[0].get("members", [])) | {"binding": stages[0]["binding"]}
        if kind == "self_corrective":
            loop = {key: loop[key] for key in loop if key not in ("members", "judge")}
            stages[0] = loop | {"kind": kind, "member": stages[0]}
        else:
            stages[0] = loop | {"judge": stages[0]["synthesizer"]}

    url4 = with_node(_url4("v4" if kind == "corrective_loop" else "v3-named-tail"), edit)

    assert refusal(DECODERS[decoder], url4) == (BYTES, "_routed_recipe")


def test_the_edits_start_from_accepted_candidates() -> None:
    for decode in DECODERS.values():
        for name in ("v1", "v2-unnamed", "v3-two-routers", "v3-named-tail", "v5-two-votes"):
            assert decode(_url4(name))
    assert len(gate_specs(_url4("v3-two-routers"))) == 2
