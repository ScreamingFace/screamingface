"""The one walk over a url4's Router ADMIT calls: find them, or rewrite their literal intents.

FEATURE: prepared Router read-back (contracts C2, C12, C15). The binding set of the stored rows,
the two carriers and ``router-input-ref-v1`` all depend on the same ADMIT calls, so they share it.
INVARIANT: the walk enters each ``iterate`` body, which url4 keeps as text. A body that does not
parse holds no ADMIT here and stays as written: the Engine parses it once per row, and every reader
that needs a proof recompiles the whole Candidate.
INVARIANT: this module never imports ``url4.py``, whose readers import it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace

from url4 import (
    Binding,
    Expression,
    Iteration,
    Node,
    RelExpr,
    Source,
    Text,
    Url4Error,
    build,
    iterate,
)

from screamingface._evaluation.router_fields import strict_json
from screamingface._evaluation.router_ir import ADMIT_ROUTE, REFERENCE_SCHEMA
from screamingface._operation_bindings import OPERATION_BINDING_PARAM
from screamingface.errors import ExecutionError


def references(tree: Node) -> Iterator[tuple[str | None, str, Mapping[str, object]]]:
    """Each ADMIT whose literal intent is a ``router-spec-ref.v1`` reference: binding, text, value.

    WHY only the discriminator here: any other intent stays as written, for the inline checks.
    """

    for binding, text in _admits(tree):
        try:
            literal = strict_json(text, "Router envelope")
        except ExecutionError:
            continue
        if isinstance(literal, dict) and literal.get("schema") == REFERENCE_SCHEMA:
            yield binding, text, literal


def with_admits(node: Node, change: Callable[[str | None, str], str]) -> Node:
    """``node`` with each ADMIT's literal intent replaced by ``change(binding, text)``; all else,
    an ``iterate`` body with no changed ADMIT included, as parsed."""

    result = node
    if isinstance(node, RelExpr):
        if node.path == ADMIT_ROUTE and isinstance(node.intent, Text):
            result = replace(node, intent=Text(change(_binding(node), node.intent.value)))
    elif isinstance(node, Source | Binding):
        result = replace(node, value=with_admits(node.value, change))
    elif isinstance(node, Expression):
        result = replace(node, sources=tuple(with_admits(item, change) for item in node.sources))
    elif isinstance(node, Iteration):
        collection = with_admits(node.collection, change)
        result = replace(node, collection=collection, body=_changed_body(node, change))
    return result


def _admits(node: Node) -> Iterator[tuple[str | None, str]]:
    """The binding and the literal intent of each ADMIT, in the places a Router compiles to."""

    if isinstance(node, RelExpr):
        if node.path == ADMIT_ROUTE and isinstance(node.intent, Text):
            yield _binding(node), node.intent.value
    elif isinstance(node, Source | Binding):
        yield from _admits(node.value)
    elif isinstance(node, Expression):
        for item in node.sources:
            yield from _admits(item)
    elif isinstance(node, Iteration):
        yield from _admits(node.collection)
        body = _body(node)
        if body is not None:
            yield from _admits(body)


def _binding(call: RelExpr) -> str | None:
    return dict(call.params).get(OPERATION_BINDING_PARAM)


def _body(node: Iteration) -> Expression | None:
    try:
        body = build(f"({node.body})!{node.intent}" if node.intent else f"({node.body})")
    except Url4Error:
        return None
    return body if isinstance(body, Expression) else None


def _changed_body(node: Iteration, change: Callable[[str | None, str], str]) -> str:
    body = _body(node)
    if body is None:
        return node.body
    changed = with_admits(body, change)
    if changed == body or not isinstance(changed, Expression):
        return node.body
    # WHY url4's own builder: it writes a body's sources as the compiler's gated bodies are written.
    return iterate(node.collection, body=tuple(changed.sources), intent=node.intent or "").body


__all__ = ["references", "with_admits"]
