"""Edited Candidates that end in a sf.Router: which rule refuses each edit (C15 2d, 2e, 2f to 6d).

FEATURE: Router placement, the last stage of a Pipeline.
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
from _router_last_fixtures import DRAFT, last_url4
from _router_member_fixtures import (
    BYTES,
    CALLS,
    DEFINITION,
    METADATA,
    SIBLING,
    compiled,
    fusion,
    with_top,
)
from _router_mutations import _named, _top, node, with_envelope, with_node
from _router_stage_fixtures import GATE, label_gate, last_stage, swapped
from test_router_stage_refusals import _below_root, _block_twice, _moved, _refused

import screamingface as sf
from screamingface._evaluation.capability_requirements import _router_below_root

type Node = dict[str, Any]
type Edit = Callable[[Node], None]

PIPELINE = "URL4 Candidate has invalid Pipeline topology metadata"
RESULT = "URL4 Candidate has an unsupported result binding"
_BOTH = pytest.mark.parametrize("decoder", sorted(DECODERS))
_url4 = functools.cache(last_url4)


def _then(edit: Edit) -> Edit:
    return lambda recipe: edit(last_stage(recipe)["then"])


def _bound(binding: str) -> Edit:
    return lambda value: value.update(binding=binding)


# --- rule 2f: the binding of a Pipeline that ends in a Router ------------------------------------

# The Candidate, the edit of its metadata, and the refusal.
BINDINGS: dict[str, tuple[str, Edit, str]] = {
    "the-stage-before": ("draft", _bound("model_1"), PIPELINE),
    "the-join": ("draft", _bound("router_1"), PIPELINE),
    "a-chain-of-one": ("alone", _bound("model_1"), PIPELINE),
    "the-inner-chain-names-its-gate": ("stage-between", _then(_bound("gate_1_block")), PIPELINE),
    "a-model-names-the-block": (
        "stage-between",
        _then(lambda then: then["stages"][0].update(binding="router_2_block")),
        METADATA,
    ),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(BINDINGS))
def test_only_the_pipeline_that_ends_in_the_router_has_its_binding(name: str, decoder: str) -> None:
    candidate, edit, message = BINDINGS[name]
    url4 = with_node(_url4(candidate), edit)

    assert _refused(decoder, url4) == message
    assert _below_root(url4)


@_BOTH
@pytest.mark.parametrize(
    ("name", "binding"),
    [
        ("two-routers", "router_1_block"),
        ("two-routers", "router_2_block"),
        ("draft", "router_2_block"),
    ],
)
def test_a_chain_never_has_the_binding_of_a_router_that_does_not_end_it(
    name: str, binding: str, decoder: str
) -> None:
    url4 = with_node(_url4(name), _bound(binding))

    assert _refused(decoder, url4) == METADATA
    # WHY not the type of the refusal: the binding is read before any Router node is.
    assert _router_below_root(url4) is not None


@_BOTH
def test_a_model_before_the_router_never_has_its_binding(decoder: str) -> None:
    url4 = with_node(
        _url4("draft"), lambda recipe: recipe["stages"][0].update(binding="router_1_block")
    )

    assert _refused(decoder, url4) == METADATA
    assert _router_below_root(url4) is not None


# --- rules 2d and 2e: the position ---------------------------------------------------------------


def _router_node() -> Node:
    return last_stage(node(_url4("draft")))


def _in_a_member(recipe: Node) -> None:
    recipe["members"][1] = node(_url4("draft"))


def _as_the_writer(recipe: Node) -> None:
    recipe.update(synthesizer=_router_node(), binding="router_1_block")


def _nested(recipe: Node) -> None:
    recipe["stages"] = [deepcopy(recipe)]


def _swapped_stages(recipe: Node) -> None:
    recipe["stages"].reverse()
    recipe["binding"] = last_stage(recipe)["binding"]


def _otherwise(recipe: Node) -> None:
    gate = last_stage(recipe)
    gate["otherwise"] = gate["then"]


PLACES: dict[str, tuple[Callable[[], str], str]] = {
    "optional-pipeline": (
        lambda: with_node(_url4("draft"), lambda recipe: recipe.update(optional=True)),
        METADATA,
    ),
    "named-inner-pipeline": (
        lambda: with_node(_url4("stage-between"), _then(lambda then: then.update(named=True))),
        METADATA,
    ),
    "optional-inner-pipeline": (
        lambda: with_node(_url4("stage-between"), _then(lambda then: then.update(optional=True))),
        METADATA,
    ),
    "optional-then": (
        lambda: with_node(_url4("two-routers"), _then(lambda then: then.update(optional=False))),
        METADATA,
    ),
    "a-then-with-one-more-key": (
        lambda: with_node(_url4("two-routers"), _then(lambda then: then.update(named=False))),
        METADATA,
    ),
    "not-the-last-stage": (lambda: with_node(_url4("draft"), _swapped_stages), METADATA),
    "a-pipeline-as-the-last-stage": (lambda: with_node(_url4("draft"), _nested), METADATA),
    "a-pipeline-of-a-member": (
        lambda: with_node(compiled(fusion(["acme/x", SIBLING])), _in_a_member),
        METADATA,
    ),
    "a-branch-of-a-gate": (
        lambda: with_node(
            compiled(sf.Pipeline([DRAFT, label_gate()])),
            lambda recipe: last_stage(recipe).update(then=_router_node()),
        ),
        METADATA,
    ),
    "the-otherwise-of-a-generated-gate": (
        lambda: with_node(_url4("two-routers"), _otherwise),
        GATE,
    ),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(PLACES))
def test_a_router_ends_a_recipe_in_its_two_places_only(name: str, decoder: str) -> None:
    build_url4, message = PLACES[name]
    url4 = build_url4()

    assert _refused(decoder, url4) == message
    assert _below_root(url4)


@_BOTH
def test_a_router_node_that_writes_a_fusion_needs_its_block(decoder: str) -> None:
    # The node is accepted there (rule 2f); the calls are the ones of a Model that writes (3f).
    url4 = with_node(compiled(fusion(["acme/x", SIBLING])), _as_the_writer)

    assert _refused(decoder, url4) == RESULT
    assert _router_below_root(url4) is not None


@_BOTH
@pytest.mark.parametrize("name", ["draft", "alone"])
@pytest.mark.parametrize("extra", [{"optional": False}, {"optional": True}, {"named": False}])
def test_the_router_node_is_closed(extra: Node, name: str, decoder: str) -> None:
    url4 = with_node(_url4(name), lambda recipe: last_stage(recipe).update(extra))

    assert _refused(decoder, url4) == METADATA


def _unreadable_draft(recipe: Node) -> None:
    recipe["stages"][0]["binding"] = "draft"


def _unreadable_draft_in_a_chain_before_the_model(recipe: Node) -> None:
    model, router = recipe["stages"]
    chain = {"binding": router["binding"], "kind": "pipeline", "name": "inner", "named": True}
    chain["stages"] = [model | {"binding": "draft"}, router]
    recipe.update(binding=model["binding"], stages=[chain, model])


@_BOTH
@pytest.mark.parametrize(
    "edit",
    [_unreadable_draft, _unreadable_draft_in_a_chain_before_the_model],
    ids=["root", "chain"],
)
def test_an_unreadable_stage_does_not_hide_the_router_that_ends_its_chain(
    edit: Edit, decoder: str
) -> None:
    url4 = with_node(_url4("draft"), edit)

    assert _refused(decoder, url4) == METADATA
    assert _below_root(url4)


# --- rule 3f: the scope and its result -----------------------------------------------------------


def _intent(name: str, block: str, other: str) -> Callable[[], str]:
    """The Candidate ``name`` whose one scope with the result ``block`` has the result ``other``."""

    return lambda: swapped(_url4(name), f"!'${block}'", f"!'${other}'")


def _one_router(recipe: Node) -> None:
    gate = last_stage(recipe)
    gate["then"] = gate["decision"]


SCOPES: dict[str, Callable[[], str]] = {
    "the-candidate-names-the-join": _intent("draft", "router_1_block", "router_1"),
    "the-candidate-names-the-stage-before": _intent("draft", "router_1_block", "model_1"),
    "the-candidate-names-another-block": _intent("draft", "router_1_block", "router_2_block"),
    "the-candidate-names-the-first-router": _intent(
        "two-routers", "gate_1_block", "router_1_block"
    ),
    "the-candidate-names-an-inner-block": _intent("two-routers", "gate_1_block", "router_2_block"),
    "the-then-names-the-outer-router": _intent("two-routers", "router_2_block", "router_1_block"),
    "the-then-names-the-join": _intent("two-routers", "router_2_block", "router_2"),
    "the-then-of-a-chain-names-its-stage": _intent("stage-between", "router_2_block", "model_3"),
    "two-blocks-of-one-name": lambda: with_top(_url4("draft"), _block_twice),
    "the-block-is-out-of-the-then": lambda: _moved(_url4("two-routers"), into=False),
    "the-block-is-out-of-the-chain": lambda: _moved(_url4("stage-between"), into=False),
    "one-router-in-two-nodes": lambda: with_node(_url4("two-routers"), _one_router),
}


# The result of a Candidate that ends in a Gate: the general result rule, not a Router's, reads it.
_GATE_RESULT = {"the-candidate-names-the-first-router", "the-candidate-names-an-inner-block"}


@_BOTH
@pytest.mark.parametrize("name", sorted(SCOPES))
def test_the_result_of_a_scope_is_the_router_that_ends_it(name: str, decoder: str) -> None:
    url4 = SCOPES[name]()
    general = decoder == "replay" and name in _GATE_RESULT

    assert _refused(decoder, url4) == (f"Evaluation {RESULT}" if general else RESULT)
    assert _router_below_root(url4) is not None


# --- rules 4d, 4e, 4, 5d and 6d ------------------------------------------------------------------


def _candidate_model(envelope: Node) -> None:
    text = json.dumps(envelope["definition"])
    assert text.count("first/code") == 1
    envelope["definition"] = json.loads(text.replace("first/code", "first/other"))


def _floors_exchanged() -> str:
    marked = swapped(_url4("two-votes"), "router_floor=router_1&", "router_floor=router_9&")
    first = swapped(marked, "router_floor=router_2&", "router_floor=router_1&")
    return swapped(first, "router_floor=router_9&", "router_floor=router_2&")


def _budgeted(name: str) -> str:
    marker = _named(_top(compiled(sf.WithBudget(sf.Model(SIBLING), max_tokens=10))), "_sf_budget")
    return with_top(_url4(name), lambda sources: [*sources[:-1], marker, sources[-1]])


EDITS: dict[str, tuple[Callable[[], str], str]] = {
    "definition": (lambda: with_envelope(_url4("draft"), _candidate_model), DEFINITION),
    "definition-and-revision": (
        lambda: with_envelope(_url4("draft"), _candidate_model, recompute=True),
        BYTES,
    ),
    "definition-of-the-inner-router": (
        lambda: swapped(_url4("two-routers"), '"second/code"', '"second/other"'),
        DEFINITION,
    ),
    "the-first-router-moves-into-the-then": (
        lambda: _moved(_url4("two-routers"), into=True),
        DEFINITION,
    ),
    "floors-exchanged": (_floors_exchanged, CALLS),
    "the-router-reads-the-question": (
        lambda: swapped(_url4("draft"), "{input: '$model_1'}", "{input: '$input'}"),
        BYTES,
    ),
    "the-inner-router-reads-the-question": (
        lambda: swapped(_url4("two-routers"), "{input: '$router_1_block'}", "{input: '$input'}"),
        BYTES,
    ),
    "chain-name": (
        lambda: with_node(_url4("draft"), lambda recipe: recipe.update(name="other")),
        BYTES,
    ),
    "router-name": (
        lambda: with_node(_url4("draft"), lambda recipe: last_stage(recipe).update(name="renamed")),
        BYTES,
    ),
    # Rule 5 finds the stage before the Router, a call no Gate holds; only the bytes tell the rest.
    "budget-over-an-open-stage": (lambda: _budgeted("draft"), CALLS),
    "budget": (lambda: _budgeted("two-routers"), BYTES),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(EDITS))
def test_an_edited_definition_call_or_name_is_refused(name: str, decoder: str) -> None:
    build_url4, message = EDITS[name]

    assert _refused(decoder, build_url4()) == message


@_BOTH
@pytest.mark.parametrize("name", ["draft", "alone", "two-routers", "stage-between", "two-votes"])
def test_the_edits_start_from_accepted_candidates(name: str, decoder: str) -> None:
    assert DECODERS[decoder](_url4(name))
