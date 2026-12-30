"""Edited Candidates that a sf.Router writes: which rule refuses each edit (C15 2d to 6d).

FEATURE: Router placement, the Fusion synthesizer.
INVARIANT: each edit changes one part of a Candidate that both decoders accept, so the message says
which rule read that part. A rule that is gone lets the edit reach a later rule with other text.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Callable
from copy import deepcopy
from typing import Any

import pytest
from _router_fixtures import DECODERS
from _router_last_fixtures import last_url4
from _router_member_fixtures import (
    BYTES,
    CALLS,
    DEFINITION,
    METADATA,
    SIBLING,
    compiled,
    fusion,
    router_first,
    with_top,
)
from _router_mutations import _named, _top, node, with_envelope, with_node
from _router_stage_fixtures import label_gate, last_stage, swapped
from _router_writer_fixtures import PAIR, writer_url4
from test_router_stage_refusals import _below_root, _block_twice, _refused

import screamingface as sf
from screamingface._evaluation.capability_requirements import _router_below_root

type Node = dict[str, Any]
type Edit = Callable[[Node], None]

FUSION = "URL4 Candidate has invalid fusion topology metadata"
RESULT = "URL4 Candidate has an unsupported result binding"
_BOTH = pytest.mark.parametrize("decoder", sorted(DECODERS))
_url4 = functools.cache(writer_url4)


def _writer(name: str = "llm") -> Node:
    """The Router node that writes the Candidate ``name``."""

    return node(_url4(name))["synthesizer"]


# --- rule 2f: the binding of a Fusion that a Router writes ---------------------------------------


@_BOTH
@pytest.mark.parametrize("binding", ["model_1", "router_1", "synthesis_1"])
def test_the_fusion_has_the_binding_of_its_writer(binding: str, decoder: str) -> None:
    url4 = with_node(_url4("llm"), lambda recipe: recipe.update(binding=binding))

    assert _refused(decoder, url4) == METADATA
    assert _below_root(url4)


@_BOTH
def test_the_fusion_never_has_the_binding_of_another_router(decoder: str) -> None:
    url4 = with_node(_url4("llm"), lambda recipe: recipe.update(binding="router_2_block"))

    assert _refused(decoder, url4) == METADATA
    # WHY not the type of the refusal: the binding is read before any Router node is.
    assert _router_below_root(url4) is not None


@_BOTH
def test_a_member_never_has_the_binding_of_the_writer(decoder: str) -> None:
    url4 = with_node(
        _url4("llm"), lambda recipe: recipe["members"][0].update(binding="router_1_block")
    )

    assert _refused(decoder, url4) == METADATA
    assert _below_root(url4)


# --- rules 2d and 2e: the position ---------------------------------------------------------------


def _beside_a_router_member(recipe: Node) -> None:
    recipe.update(synthesizer=_writer() | {"binding": "router_2_block"}, binding="router_2_block")


def _as_a_member(recipe: Node) -> None:
    recipe["members"][1] = node(_url4("llm"))


def _as_a_stage(recipe: Node) -> None:
    recipe["stages"][-1] = node(_url4("llm"))
    recipe["binding"] = "router_1_block"


def _as_a_writer(recipe: Node) -> None:
    recipe.update(synthesizer=node(_url4("llm")), binding="router_1_block")


def _chain_as_the_writer(recipe: Node) -> None:
    recipe["synthesizer"] = node(last_url4("alone"))


def _as_a_branch(recipe: Node) -> None:
    last_stage(recipe).update(then=node(_url4("llm")))


def _as_the_then_of_a_router_gate(recipe: Node) -> None:
    last_stage(recipe)["then"] = node(_url4("llm")) | {"binding": "router_2_block"}
    last_stage(recipe)["then"]["synthesizer"]["binding"] = "router_2_block"


PLACES: dict[str, Callable[[], str]] = {
    "optional-fusion": lambda: with_node(_url4("llm"), lambda recipe: recipe.update(optional=True)),
    "beside-a-router-member": lambda: with_node(compiled(router_first()), _beside_a_router_member),
    "a-member": lambda: with_node(compiled(fusion(["acme/x", SIBLING])), _as_a_member),
    "a-stage": lambda: with_node(compiled(sf.Pipeline(["acme/x", SIBLING])), _as_a_stage),
    "a-writer": lambda: with_node(compiled(fusion(["acme/x", SIBLING])), _as_a_writer),
    "a-chain-as-the-writer": lambda: with_node(_url4("llm"), _chain_as_the_writer),
    "a-branch": lambda: with_node(compiled(sf.Pipeline(["acme/x", label_gate()])), _as_a_branch),
    "the-then-of-a-router": lambda: with_node(
        last_url4("two-routers"), _as_the_then_of_a_router_gate
    ),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(PLACES))
def test_a_router_writes_the_root_fusion_only(name: str, decoder: str) -> None:
    url4 = PLACES[name]()

    assert _refused(decoder, url4) == METADATA
    assert _below_root(url4)


@_BOTH
@pytest.mark.parametrize("extra", [{"optional": False}, {"optional": True}, {"named": False}])
def test_the_writer_node_is_closed(extra: Node, decoder: str) -> None:
    url4 = with_node(_url4("llm"), lambda recipe: recipe["synthesizer"].update(extra))

    assert _refused(decoder, url4) == METADATA


def _unreadable_member(recipe: Node) -> None:
    recipe["members"][0]["binding"] = "draft"


def _unreadable_quorum(recipe: Node) -> None:
    recipe["quorum"] = 9


UNREADABLE: dict[str, tuple[Edit, str]] = {
    "member": (_unreadable_member, METADATA),
    "one-more-key": (lambda recipe: recipe.update(named=True), FUSION),
    "quorum": (
        _unreadable_quorum,
        "sf.Fanout quorum must be between zero and the member count",
    ),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(UNREADABLE))
def test_an_unreadable_part_does_not_hide_the_router_that_writes(name: str, decoder: str) -> None:
    edit, message = UNREADABLE[name]
    url4 = with_node(_url4("llm"), edit)

    assert _refused(decoder, url4) == message
    assert _below_root(url4)


# --- rule 3f: the Candidate and its result -------------------------------------------------------


def _with_the_node_alone(recipe: Node) -> None:
    recipe.update(synthesizer=deepcopy(_writer()), binding="router_1_block")


def _intent(other: str) -> Callable[[], str]:
    return lambda: swapped(_url4("llm"), "!'$router_1_block'", f"!'${other}'")


SCOPES: dict[str, Callable[[], str]] = {
    "the-join": _intent("router_1"),
    "a-member": _intent("model_1"),
    "the-context": _intent("context_1"),
    "another-block": _intent("router_2_block"),
    "two-blocks-of-one-name": lambda: with_top(_url4("llm"), _block_twice),
    # The metadata names a Router that writes, and the calls are the ones of a Model that writes.
    "no-block": lambda: with_node(compiled(fusion([*PAIR])), _with_the_node_alone),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(SCOPES))
def test_the_result_of_the_candidate_is_the_router_that_writes(name: str, decoder: str) -> None:
    url4 = SCOPES[name]()

    assert _refused(decoder, url4) == RESULT
    assert _router_below_root(url4) is not None


# --- rules 4, 5 and 6 ----------------------------------------------------------------------------


def _candidate_model(envelope: Node) -> None:
    text = json.dumps(envelope["definition"])
    assert text.count("first/code") == 1
    envelope["definition"] = json.loads(text.replace("first/code", "first/other"))


def _budgeted() -> str:
    marker = _named(_top(compiled(sf.WithBudget(sf.Model(SIBLING), max_tokens=10))), "_sf_budget")
    return with_top(_url4("llm"), lambda sources: [*sources[:-1], marker, sources[-1]])


def _without_the_context() -> str:
    """The Router reads the raw text of the context, which ADMIT would accept (F2.1)."""

    text = "{input: '$input', outputs: {member_1: '$model_1', member_2: '$model_2'}}"
    bare = swapped(_url4("llm"), f"context_1:0.0:{text}, ", "")
    return swapped(bare, "{input: '$context_1'}", f"{{input: {text}}}")


EDITS: dict[str, tuple[Callable[[], str], str]] = {
    "definition": (lambda: with_envelope(_url4("llm"), _candidate_model), DEFINITION),
    "definition-and-revision": (
        lambda: with_envelope(_url4("llm"), _candidate_model, recompute=True),
        BYTES,
    ),
    "the-context-has-one-member": (
        lambda: swapped(_url4("llm"), ", member_2: '$model_2'}}", "}}"),
        BYTES,
    ),
    "the-raw-context": (_without_the_context, BYTES),
    "the-router-reads-the-question": (
        lambda: swapped(_url4("llm"), "{input: '$context_1'}", "{input: '$input'}"),
        BYTES,
    ),
    "quorum": (lambda: with_node(_url4("llm"), lambda recipe: recipe.update(quorum=1)), BYTES),
    "members-exchanged": (
        lambda: with_node(_url4("llm"), lambda recipe: recipe["members"].reverse()),
        BYTES,
    ),
    # Rule 5 finds the members, calls that no Gate holds.
    "budget": (_budgeted, CALLS),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(EDITS))
def test_an_edited_definition_call_or_name_is_refused(name: str, decoder: str) -> None:
    build_url4, message = EDITS[name]

    assert _refused(decoder, build_url4()) == message


@_BOTH
def test_the_edits_start_from_an_accepted_candidate(decoder: str) -> None:
    assert DECODERS[decoder](_url4("llm"))
