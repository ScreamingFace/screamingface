"""The composition walk: a run's model identity as a dataflow tree.

FEATURE: E30 (OME-2195) — the model registry. Spec §3.2 and §3.3.

A call's children are the calls whose output it consumes. Children are a sorted multiset, so
fan-out order never matters; a later pipeline stage consumes the earlier one, so stage order stays.
`/benchmarks/...` checks pass their input through, `/blob/...` fetches add nothing.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from url4 import (
    Binding,
    Expression,
    Iteration,
    RelExpr,
    RelUrl,
    RemoteExpr,
    Source,
    StructObject,
    Text,
    Url,
    VarRef,
)
from url4.core.ensemble import find_references

from scoreboard.classification.recipe_shape import FILE_NAMESPACE, OPERATOR_NAMESPACE
from scoreboard.registry.walk import (
    GRADING_NAMESPACE,
    ProgramWalk,
    Scope,
    Tree,
    Unreadable,
    call_path,
    called_model,
    intent_reads,
    program_sources,
    read_in_group,
    route_segments,
    sorted_trees,
    source_name,
    source_value,
)


def _reducer(instruction: str) -> str:
    """The combine kind an operator's own instruction names (`"reducer": "vote"`), or ""."""
    try:
        spec = json.loads(instruction)
    except ValueError:
        return ""
    reducer = spec.get("reducer") if isinstance(spec, dict) else None
    return f":{reducer}" if isinstance(reducer, str) else ""


class CompositionWalk(ProgramWalk[list[Tree]]):
    """The dataflow tree: a call's children are the calls whose output it consumes."""

    def _compute(self, node: object, scope: Scope, depth: int) -> list[Tree]:
        return self.node(node, scope, depth)

    def node(self, node: object, scope: Scope, depth: int) -> list[Tree]:
        self.checked(depth)
        handlers: dict[type, Callable[[Any, Scope, int], list[Tree]]] = {
            Source: lambda n, s, d: self.node(n.value, s, d),
            Binding: lambda n, s, d: self.node(n.value, s, d),
            Expression: self.group,
            VarRef: lambda n, s, d: self.reads({n.name}, s, d),
            Text: lambda n, s, d: self.reads(find_references(n.value), s, d),
            StructObject: lambda n, s, d: self.reads(find_references(n.raw), s, d),
            Iteration: self.each,
            RelExpr: self.call,
            RelUrl: self.call,
            Url: _file_or_unreadable,
            RemoteExpr: _unreadable,
        }
        handler = handlers.get(type(node))
        return [] if handler is None else handler(node, scope, depth)

    def reads(self, names: set[str], scope: Scope, depth: int) -> list[Tree]:
        trees: list[Tree] = []
        for name in sorted(names):
            hit = scope.lookup(name)
            # WHY skip: `$input`, `$item` and the like are data, not calls.
            trees += [] if hit is None else self.resolved(hit, depth)
        return trees

    def group(self, expr: Expression, scope: Scope, depth: int) -> list[Tree]:
        inner = self.scope(expr, scope)
        reads = intent_reads(expr)
        if not reads:
            return [
                tree for source in program_sources(expr) for tree in self.node(source, inner, depth)
            ]
        trees = self.reads(reads, inner, depth)
        reached = {id(inner.names[name]) for name in reads if name in inner.names}
        for source in program_sources(expr):
            if id(source_value(source)) in reached or read_in_group(source_name(source), expr):
                continue
            # WHY: a call nothing reads is still made, and still costs and counts.
            trees += [["unref", tree] for tree in self.node(source, inner, depth)]
        return trees

    def each(self, node: Iteration, scope: Scope, depth: int) -> list[Tree]:
        collection = self.node(node.collection, scope, depth)
        body = self.group_text(node.body, node.intent)
        if body is None:
            raise Unreadable("iteration body")
        return [
            ["each", sorted_trees(collection), sorted_trees(self.group(body, scope, depth + 1))]
        ]

    def inputs(self, node: RelExpr | RelUrl, scope: Scope, depth: int) -> list[Tree]:
        if isinstance(node, RelUrl):
            return self.reads(find_references(node.value), scope, depth)
        group = self.group_text(node.context) if node.context else None
        if group is None:
            return self.reads(find_references(node.context or ""), scope, depth)
        return self.group(group, scope, depth)

    def call(self, node: RelExpr | RelUrl, scope: Scope, depth: int) -> list[Tree]:
        segments = route_segments(call_path(node))
        inputs = self.inputs(node, scope, depth)
        namespace = segments[0] if segments else GRADING_NAMESPACE
        if namespace == FILE_NAMESPACE:
            trees: list[Tree] = []
        elif namespace == GRADING_NAMESPACE:
            trees = inputs  # a check passes its input through
        elif namespace == OPERATOR_NAMESPACE:
            trees = [self.operator(node, segments, inputs, scope, depth)]
        else:
            prompt = self.prompt_reads(node, scope, depth)
            trees = [["m", called_model(segments), sorted_trees(inputs + prompt)]]
        return trees

    def prompt_reads(self, node: RelExpr | RelUrl, scope: Scope, depth: int) -> list[Tree]:
        if isinstance(node, RelExpr) and isinstance(node.intent, Text):
            return self.reads(find_references(node.intent.value), scope, depth)
        return []

    def operator(
        self,
        node: RelExpr | RelUrl,
        segments: list[str],
        inputs: list[Tree],
        scope: Scope,
        depth: int,
    ) -> Tree:
        kind = "/".join(segments[1:])
        trees = list(inputs)
        if isinstance(node, RelExpr) and isinstance(node.intent, Text):
            instruction = node.intent.value
            # WHY: the Client writes sub-programs (a corrective loop's member) into an operator's
            # instruction; any other instruction is data that may read named outputs.
            program = self.parse(instruction, program=True)
            trees += (
                self.group(program, scope, depth + 1)
                if program is not None
                else self.reads(find_references(instruction), scope, depth)
            )
            kind += _reducer(instruction)
        return ["op", kind, sorted_trees(trees)]


def _file_or_unreadable(node: Url, scope: Scope, depth: int) -> list[Tree]:
    parts = urlsplit(node.value)
    # WHY: `url4://<node>/blob/...` is a file fetch, as in `recipe_shape`; any other absolute URL
    # could be a model or not.
    if parts.scheme == "url4" and route_segments(parts.path)[:1] == [FILE_NAMESPACE]:
        return []
    raise Unreadable("absolute url")


def _unreadable(node: object, scope: Scope, depth: int) -> list[Tree]:
    raise Unreadable(type(node).__name__)
