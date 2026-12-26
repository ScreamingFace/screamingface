"""Edited Candidates with a sf.Router as a Gate branch: which rule refuses each edit (C15 2e to 6d).

FEATURE: Router placement, the Gate branch.
INVARIANT: each edit changes one part of a Candidate that both decoders accept, so the message says
which rule read that part. A rule that is gone lets the edit reach a later rule with other text.
"""

from __future__ import annotations

import dataclasses
import functools
import json
import sys
from collections.abc import Callable
from copy import deepcopy
from typing import Any

import pytest
from _router_branch_fixtures import OTHER, VALID, branch_url4, input_gate
from _router_fixtures import DECODERS, refusal
from _router_last_fixtures import last_url4
from _router_member_fixtures import BYTES, CALLS, DEFINITION, METADATA, SIBLING, compiled, with_top
from _router_mutations import _named, _top, node, with_node
from _router_stage_fixtures import GATE, last_stage, swapped
from _stored_member_fixtures import admit_text, with_admit
from test_router_stage_refusals import (
    _below_root,
    _block_twice,
    _chain,
    _edited_gate,
    _edited_then,
    _fusion_node,
    _loop_node,
    _model,
    _refused,
)

import screamingface as sf
from screamingface._evaluation.capability_requirements import _router_below_root
from screamingface._evaluation.combine_spec import canonical_json
from screamingface._evaluation.router_definitions import definition_revision
from screamingface._evaluation.router_places import chained_gates
from screamingface._evaluation.router_scopes import router_scopes
from screamingface._evaluation.topology import (
    _decode_node,
    _RouterBelowRootError,
    _topology_from_expression,
)

type Node = dict[str, Any]
type Edit = Callable[[Node], None]

RESULT = "URL4 Candidate has an unsupported result binding"
_BOTH = pytest.mark.parametrize("decoder", sorted(DECODERS))
_SIDES = pytest.mark.parametrize("side", ["then", "otherwise"])
_url4 = functools.cache(branch_url4)


def _gate(**fields: object) -> Node:
    value = {"binding": "gate_9_block", "kind": "gate", "name": "gate"}
    return {**value, "then": _model("model_8"), "otherwise": "abstain", **fields}


def _router() -> Node:
    return deepcopy(node(_url4("input-then"))["then"])


# --- the positions of the node -------------------------------------------------------------------


def _as_root(value: Node) -> Edit:
    def edit(recipe: Node) -> None:
        recipe.clear()
        recipe.update(value)

    return edit


def _writer(router: Node) -> Node:
    fusion = _fusion_node(_model("model_7"))
    return {**fusion, "binding": router["binding"], "synthesizer": router}


# Each is a whole Recipe or a branch of the root Gate that holds the complete node of a Router.
BRANCHES: dict[str, Callable[[Node], Node]] = {
    "chain-that-ends-in-it": lambda router: _chain(_model("model_9"), router),
    "chain-of-one": lambda router: _chain(router),
    "chain-that-starts-with-it": lambda router: _chain(router, _model("model_9")),
    "fusion-member": _fusion_node,
    "writer": _writer,
    "loop-member": lambda router: _loop_node(router, _model("model_9")),
}
ROOTS: dict[str, Callable[[Node], Node]] = {
    "gate-as-a-stage": lambda router: _chain(_gate(then=router)),
    "gate-as-a-stage-otherwise": lambda router: _chain(_gate(otherwise=router)),
    "gate-as-a-member": lambda router: _fusion_node(_gate(then=router)),
    "gate-as-a-then": lambda router: _gate(binding="gate_1_block", then=_gate(then=router)),
    "gate-in-the-then-of-an-inner-gate": lambda router: _gate(
        binding="gate_1_block", otherwise=_gate(then=_gate(binding="gate_3_block", then=router))
    ),
    "gate-under-the-panel": lambda router: _gate(
        binding="gate_1_block", panel=_fusion_node(_gate(then=router))
    ),
    "router-under-the-panel": lambda router: _gate(binding="gate_1_block", panel=router),
    "optional-gate": lambda router: _gate(binding="gate_1_block", then=router, optional=True),
    "optional-inner-gate": lambda router: _gate(
        binding="gate_1_block", otherwise=_gate(then=router, optional=True)
    ),
}


@_BOTH
@_SIDES
@pytest.mark.parametrize("name", sorted(BRANCHES))
def test_a_branch_that_only_holds_a_router_is_refused(name: str, side: str, decoder: str) -> None:
    holder = BRANCHES[name](_router())
    url4 = with_node(_url4("input-then"), lambda recipe: recipe.update({side: holder}))

    assert _refused(decoder, url4) == METADATA
    assert _below_root(url4)


@_BOTH
@pytest.mark.parametrize("name", sorted(ROOTS))
def test_only_a_chained_gate_has_a_router_branch(name: str, decoder: str) -> None:
    url4 = with_node(_url4("input-then"), _as_root(ROOTS[name](_router())))

    assert _refused(decoder, url4) == METADATA
    assert _below_root(url4)


@_BOTH
@_SIDES
def test_a_generated_gate_has_no_place_in_a_branch(side: str, decoder: str) -> None:
    generated = last_stage(node(last_url4("two-routers")))
    url4 = with_node(_url4("input-then"), lambda recipe: recipe.update({side: generated}))

    assert _refused(decoder, url4) == GATE
    assert _below_root(url4)


@_BOTH
@pytest.mark.parametrize("side", ["then", "otherwise"])
@pytest.mark.parametrize("extra", [{"optional": False}, {"optional": True}, {"named": False}])
def test_the_router_node_of_a_branch_is_closed(extra: Node, side: str, decoder: str) -> None:
    url4 = with_node(_url4("input-both"), lambda recipe: recipe[side].update(extra))

    assert _refused(decoder, url4) == METADATA


# --- rule 2e: a refusal of anything else in the Gate ---------------------------------------------

_MODEL = "URL4 Candidate has invalid Model topology metadata"

# The Candidate, the edit of its metadata, and the refusal that stays.
AROUND: dict[str, tuple[str, Edit, str]] = {
    "otherwise-keys": ("input-then", lambda gate: gate["otherwise"].pop("role"), _MODEL),
    "then-keys": ("input-otherwise", lambda gate: gate["then"].pop("role"), _MODEL),
    "no-otherwise": ("input-then", lambda gate: gate.pop("otherwise"), GATE),
    "one-more-key": ("input-then", lambda gate: gate.update(more=1), GATE),
    "a-word": ("input-then", lambda gate: gate.update(otherwise="maybe"), GATE),
    "a-step-with-no-panel": ("input-then", lambda gate: gate.update(otherwise="step"), GATE),
    "selectors": ("input-then", lambda gate: gate.update(selectors=[1]), GATE),
    "panel": ("panel-then", lambda gate: gate.update(panel=_model("model_9")), GATE),
    "panel-binding": ("panel-then", lambda gate: gate["panel"].update(binding="bad"), METADATA),
    "name": ("input-then", lambda gate: gate.update(name=" "), METADATA),
    "binding": ("input-then", lambda gate: gate.update(binding="gate_1"), GATE),
    "binding-of-the-router": (
        "input-then",
        lambda gate: gate.update(binding="router_1_block"),
        METADATA,
    ),
    "outer-selectors": ("inner-then", lambda gate: gate.update(selectors=[1]), GATE),
    "outer-then": ("inner-otherwise", lambda gate: gate["then"].pop("role"), _MODEL),
    "inner-otherwise-keys": (
        "inner-then",
        lambda gate: gate["otherwise"]["otherwise"].pop("role"),
        _MODEL,
    ),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(AROUND))
def test_a_refusal_around_the_router_still_says_where_it_is(name: str, decoder: str) -> None:
    candidate, edit, message = AROUND[name]
    url4 = with_node(_url4(candidate), edit)

    assert _refused(decoder, url4) == message
    assert _router_below_root(url4) == "metadata"


def test_metadata_too_deep_beside_a_router_branch_still_says_where_the_router_is() -> None:
    deep = _model("model_3")
    for _ in range(sys.getrecursionlimit()):
        deep = _gate(otherwise=deep)

    with pytest.raises(_RouterBelowRootError, match=METADATA):
        _decode_node(_gate(then=_router(), otherwise=deep), root=True)


@_BOTH
def test_a_gate_with_no_router_keeps_its_refusals(decoder: str) -> None:
    plain = compiled(input_gate("acme/a", "acme/b"))
    url4 = with_node(plain, lambda gate: gate.update(more=1))

    assert DECODERS[decoder](plain)
    assert _refused(decoder, url4) == GATE
    assert not _below_root(url4)


# --- rule 3f: the body and its result ------------------------------------------------------------


def _intent(name: str, block: str, other: str) -> Callable[[], str]:
    return lambda: swapped(_url4(name), f"!'${block}'", f"!'${other}'")


def _bodies_exchanged() -> str:
    marked = swapped(_url4("input-both"), "gate_1_then:", "gate_1_held:")
    first = swapped(marked, "gate_1_else:", "gate_1_then:")
    openers = swapped(first, "$gate_1_open_then*(", "$gate_1_open_held*(")
    opened = swapped(openers, "$gate_1_open_else*(", "$gate_1_open_then*(")
    return swapped(
        swapped(opened, "gate_1_held:", "gate_1_else:"),
        "$gate_1_open_held*(",
        "$gate_1_open_else*(",
    )


def _nodes_exchanged(gate: Node) -> None:
    gate["then"], gate["otherwise"] = gate["otherwise"], gate["then"]


def _in_the_body(name: str, *, out: bool) -> str:
    """The Candidate ``name`` with its Router block moved out of the ``then``, or in it twice."""

    taken: list[Any] = []

    def body(sources: Any) -> Any:
        taken.extend(item for item in sources if item.name == "router_1_block")
        kept = [item for item in sources if item.name != "router_1_block"]
        # A body with no source is no url4, so another binding stands in the place of the block.
        return [*kept, _named(_top(compiled(sf.Model(SIBLING))), "model_1")] if out else sources

    def gate(sources: Any) -> Any:
        edit = body if out else _block_twice
        return [
            _edited_then(item, edit) if item.name == "gate_1_then" else item for item in sources
        ]

    def top(sources: Any) -> Any:
        changed = [
            _edited_gate(item, gate) if item.name == "gate_1_block" else item for item in sources
        ]
        return [*taken, *changed]

    return with_top(_url4(name), top)


SCOPES: dict[str, Callable[[], str]] = {
    "the-body-names-the-join": _intent("input-then", "router_1_block", "router_1"),
    "the-body-names-another-block": _intent("input-then", "router_1_block", "router_2_block"),
    "the-otherwise-names-the-then": _intent("input-both", "router_2_block", "router_1_block"),
    "the-then-names-the-otherwise": _intent("input-both", "router_1_block", "router_2_block"),
    "the-inner-body-names-the-gate": _intent("inner-then", "router_1_block", "gate_1_block"),
    "the-panel-body-names-the-panel": _intent("panel-then", "router_1_block", "synthesis_1"),
    "bodies-exchanged": _bodies_exchanged,
    "nodes-exchanged": lambda: with_node(_url4("input-both"), _nodes_exchanged),
    "the-router-of-the-then-in-both-nodes": lambda: with_node(
        _url4("input-both"), lambda gate: gate.update(otherwise=gate["then"])
    ),
    "the-block-twice": lambda: _in_the_body("input-then", out=False),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(SCOPES))
def test_the_result_of_a_body_is_the_router_of_its_branch(name: str, decoder: str) -> None:
    url4 = SCOPES[name]()

    assert _refused(decoder, url4) == RESULT
    assert _router_below_root(url4) is not None


@_BOTH
@pytest.mark.parametrize(
    ("name", "body"), [("input-then", "gate_1_then"), ("input-otherwise", "gate_1_else")]
)
def test_a_gate_block_has_one_body_for_each_branch(name: str, body: str, decoder: str) -> None:
    def gate(sources: Any) -> Any:
        return [item for source in sources for item in [source] * (1 + (source.name == body))]

    def top(sources: Any) -> Any:
        return [
            _edited_gate(item, gate) if item.name == "gate_1_block" else item for item in sources
        ]

    url4 = with_top(_url4(name), top)

    assert url4.count(f"{body}:") == 2
    assert _refused(decoder, url4) == DEFINITION


@_BOTH
def test_a_router_block_out_of_its_body_is_no_branch(decoder: str) -> None:
    url4 = _in_the_body("input-then", out=True)

    assert url4.index("router_1_block:") < url4.index("gate_1_then:")
    assert _refused(decoder, url4) == RESULT


@_BOTH
def test_the_result_of_the_candidate_is_the_gate(decoder: str) -> None:
    url4 = swapped(_url4("input-then"), "!'$gate_1_block'", "!'$router_1_block'")

    assert RESULT.removeprefix("URL4 ") in _refused(decoder, url4)


# --- one Router, one node ------------------------------------------------------------------------


def _second_block_named_as_the_first(url4: str, node_of_second: Callable[[Node], Node]) -> str:
    """``url4`` with the block of ``router_2`` named ``router_1_block`` in its body and node."""

    source = swapped(url4, "router_2_block:0.0:", "router_1_block:0.0:")
    named = swapped(source, "!'$router_2_block'", "!'$router_1_block'")
    return with_node(named, lambda recipe: node_of_second(recipe).update(binding="router_1_block"))


SAME_NAME: dict[str, Callable[[], str]] = {
    "two-stages": lambda: _second_block_named_as_the_first(
        last_url4("two-routers"), lambda recipe: last_stage(recipe)["then"]
    ),
    "two-branches": lambda: _second_block_named_as_the_first(
        _url4("input-both"), lambda recipe: recipe["otherwise"]
    ),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(SAME_NAME))
def test_no_two_router_nodes_share_one_block_name(name: str, decoder: str) -> None:
    # WHY the site too: the ADMIT of the second Router names `router_2`, so with no check of the
    # names the next rule would refuse this text with the same message.
    assert refusal(DECODERS[decoder], SAME_NAME[name]()) == (DEFINITION, "router_scopes")


def test_a_router_outside_its_places_is_refused_and_never_skipped() -> None:
    # WHY built by hand: the metadata reader refuses both forms before the scopes are read.
    top = _top(_url4("input-then"))
    gate = _topology_from_expression(top)
    chain = _topology_from_expression(_top(last_url4("alone")))
    generated = _topology_from_expression(_top(last_url4("two-routers"))).stages[-1]
    routes = {"router_1": "unused"}

    assert [found.binding for _, found in router_scopes(top, gate, routes)] == ["router_1_block"]
    with pytest.raises(ValueError, match=f"^{DEFINITION}$"):
        router_scopes(top, dataclasses.replace(gate, then_branch=chain), routes)
    assert generated.decision is not None
    assert list(chained_gates(generated)) == []


# --- rules 4, 5 and 6 ----------------------------------------------------------------------------


def _other_model(url4: str, *, recompute: bool) -> str:
    """The definition of ``router_1`` with another candidate, and its revision if ``recompute``."""

    text = admit_text(url4, "router_1")
    assert text.count("first/code") == 1
    envelope = json.loads(text.replace("first/code", "first/other"))
    if recompute:
        envelope["revision"] = definition_revision(envelope["definition"])
    return with_admit(url4, "router_1", canonical_json(envelope))


def _floors_exchanged() -> str:
    marked = swapped(_url4("two-votes"), "router_floor=router_1&", "router_floor=router_9&")
    first = swapped(marked, "router_floor=router_2&", "router_floor=router_1&")
    return swapped(first, "router_floor=router_9&", "router_floor=router_2&")


def _budgeted(name: str) -> str:
    marker = _named(_top(compiled(sf.WithBudget(sf.Model(SIBLING), max_tokens=10))), "_sf_budget")
    return with_top(_url4(name), lambda sources: [*sources[:-1], marker, sources[-1]])


_EDITED = ("input-then", "input-otherwise", "panel-then", "panel-otherwise", "inner-then")
EDITS: dict[str, tuple[Callable[[], str], str]] = {
    **{
        f"definition-{name}": (
            functools.partial(lambda name: _other_model(_url4(name), recompute=False), name),
            DEFINITION,
        )
        for name in _EDITED
    },
    **{
        f"definition-and-revision-{name}": (
            functools.partial(lambda name: _other_model(_url4(name), recompute=True), name),
            BYTES,
        )
        for name in _EDITED
    },
    "floors-exchanged": (_floors_exchanged, CALLS),
    "optional-false": (
        lambda: with_node(_url4("input-then"), lambda gate: gate.update(optional=False)),
        METADATA,
    ),
    "budget": (lambda: _budgeted("input-then"), BYTES),
    # Rule 5 finds the members of the panel, calls no Gate holds; only the bytes tell the rest.
    "budget-over-an-open-panel": (lambda: _budgeted("panel-otherwise"), CALLS),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(EDITS))
def test_an_edited_definition_or_call_is_refused(name: str, decoder: str) -> None:
    build_url4, message = EDITS[name]

    assert _refused(decoder, build_url4()) == message


@_BOTH
@_SIDES
def test_another_router_name_is_the_candidate_of_that_name(side: str, decoder: str) -> None:
    renamed = sf.Router(
        classifier=sf.LLMClassifier("first/selector", labels=["code", "math"]),
        policy=sf.RoutingPolicy(match="exact"),
        select="one",
        candidates={"code": {"model": "first/code"}, "math": {"model": "first/math"}},
        name="renamed",
    )
    routed = input_gate(renamed) if side == "then" else input_gate(OTHER, renamed)
    edited = with_node(_url4(f"input-{side}"), lambda gate: gate[side].update(name="renamed"))

    # WHY no refusal: the name of a Router is in its node alone, so this is what the author writes.
    assert edited == compiled(routed)
    assert DECODERS[decoder](edited)


@_BOTH
@pytest.mark.parametrize("name", sorted(VALID))
def test_the_edits_start_from_accepted_candidates(name: str, decoder: str) -> None:
    assert DECODERS[decoder](_url4(name))
