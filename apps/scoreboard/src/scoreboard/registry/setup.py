"""The setup walk: everything in a run that shapes a result, names left out.

FEATURE: E30 (OME-2195) — the model registry. Spec §3.2: prompts, model parameters, quorum and
iteration settings count; names, the provider, grading checks and file fetches do not. Each `$name`
is replaced by a digest of what it names, so renaming a binding changes nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from url4 import (
    Binding,
    Expression,
    Iteration,
    RelExpr,
    RelUrl,
    Source,
    StructObject,
    Text,
    VarRef,
)

from scoreboard.classification.recipe_shape import FILE_NAMESPACE, OPERATOR_NAMESPACE
from scoreboard.registry.references import rename_references
from scoreboard.registry.walk import (
    GRADING_NAMESPACE,
    NAME_PARAMS,
    ProgramWalk,
    Scope,
    Tree,
    Unreadable,
    call_path,
    called_model,
    digest,
    program_sources,
    route_segments,
    sorted_trees,
)


class SetupWalk(ProgramWalk[str]):
    """Everything that shapes a result, with each `$name` replaced by a digest of what it names."""

    def _compute(self, node: object, scope: Scope, depth: int) -> str:
        return digest(self.node(node, scope, depth))

    def node(self, node: object, scope: Scope, depth: int) -> Tree:
        self.checked(depth)
        handlers: dict[type, Callable[[Any, Scope, int], Tree]] = {
            Binding: lambda n, s, d: ["bind", self.node(n.value, s, d)],
            Source: self.source,
            Expression: self.group,
            VarRef: self.var,
            Text: lambda n, s, d: ["txt", self.rename(n.value, s, d)],
            StructObject: lambda n, s, d: ["obj", self.rename(n.raw, s, d)],
            Iteration: self.each,
            RelExpr: self.call,
            RelUrl: self.call,
        }
        handler = handlers.get(type(node))
        return [type(node).__name__] if handler is None else handler(node, scope, depth)

    def rename(self, text: str, scope: Scope, depth: int) -> str:
        def lookup(name: str, path: str) -> str | None:
            hit = scope.lookup(name)
            return None if hit is None else f"$<{self.resolved(hit, depth)}>{path}"

        return rename_references(text, lookup)

    def source(self, node: Source, scope: Scope, depth: int) -> Tree:
        value = self.node(node.value, scope, depth)
        return ["src", node.weight, node.budgets, node.annotations, node.expand, value]

    def group(self, expr: Expression, scope: Scope, depth: int) -> Tree:
        inner = self.scope(expr, scope)
        sources = sorted_trees(self.node(source, inner, depth) for source in program_sources(expr))
        intent = None if expr.intent is None else self.node(expr.intent, inner, depth)
        return ["grp", sources, intent, expr.broadcast, expr.params]

    def var(self, node: VarRef, scope: Scope, depth: int) -> Tree:
        hit = scope.lookup(node.name)
        return ["ref", node.name if hit is None else self.resolved(hit, depth), node.path]

    def each(self, node: Iteration, scope: Scope, depth: int) -> Tree:
        body = self.group_text(node.body, node.intent)
        if body is None:
            raise Unreadable("iteration body")
        collection = self.node(node.collection, scope, depth)
        return [
            "each",
            collection,
            self.node(body, scope, depth + 1),
            node.reducer,
            node.directives,
        ]

    def params(self, pairs: Iterable[tuple[str, str | None]], scope: Scope, depth: int) -> Tree:
        return sorted_trees(
            [key, None if value is None else self.rename(value, scope, depth)]
            for key, value in pairs
            if key not in NAME_PARAMS
        )

    def context(self, node: RelExpr | RelUrl, scope: Scope, depth: int) -> Tree:
        if isinstance(node, RelUrl):
            query = parse_qsl(urlsplit(node.value).query, keep_blank_values=True)
            return self.params(query, scope, depth)
        group = self.group_text(node.context) if node.context else None
        if group is None:
            return None if node.context is None else self.rename(node.context, scope, depth)
        return self.node(group, scope, depth)

    def instruction(self, node: RelExpr | RelUrl, operator: bool, scope: Scope, depth: int) -> Tree:
        intent = node.intent if isinstance(node, RelExpr) else None
        if not isinstance(intent, Text):
            return None if intent is None else self.node(intent, scope, depth)
        program = self.parse(intent.value, program=True) if operator else None
        if program is None:
            return self.rename(intent.value, scope, depth)
        return self.node(program, scope, depth + 1)

    def call(self, node: RelExpr | RelUrl, scope: Scope, depth: int) -> Tree:
        segments = route_segments(call_path(node))
        namespace = segments[0] if segments else GRADING_NAMESPACE
        context = self.context(node, scope, depth)
        if namespace == FILE_NAMESPACE:
            tree: Tree = ["file"]
        elif namespace == GRADING_NAMESPACE:
            tree = ["check", context]  # which check runs is the benchmark's, not the model's
        else:
            operator = namespace == OPERATOR_NAMESPACE
            route = "/".join(segments[1:]) if operator else called_model(segments)
            params = self.params(node.params, scope, depth) if isinstance(node, RelExpr) else []
            instruction = self.instruction(node, operator, scope, depth)
            tree = ["op" if operator else "call", route, params, context, instruction]
        return tree
