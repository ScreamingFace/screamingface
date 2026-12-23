"""What the composition and setup walks share: scopes, parsing, one memo per named value.

FEATURE: E30 (OME-2195) — the model registry. Spec §3.3. Used by `composition.py` and `setup.py`.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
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
    VarRef,
    walk,
)
from url4.core.ensemble import find_references

from scoreboard.classification.recipe_shape import (
    EMPTY_INTENT,
    MAX_DEPTH,
    parse_expression,
    parse_program,
)
from scoreboard.registry.routes import model_key

GRADING_NAMESPACE = "benchmarks"
RECIPE_LABEL = "_sf_recipe"
# WHY: these call parameters carry binding names (`?binding=synthesis_1`, `?gate=gate_1`), not
# settings, so they stay out of the setup.
NAME_PARAMS = frozenset({"binding", "gate"})
type Tree = Any  # a JSON-able nested list
type Hit = tuple[object, "Scope"]


class Unreadable(Exception):
    """The program holds something this cannot place: a cycle, a remote node, too deep a nest."""


@dataclass(eq=False)
class Scope:
    names: dict[str, object]
    parent: Scope | None

    def lookup(self, name: str) -> Hit | None:
        scope: Scope | None = self
        while scope is not None and name not in scope.names:
            scope = scope.parent
        return None if scope is None else (scope.names[name], scope)


def digest(tree: Tree) -> str:
    canonical = json.dumps(tree, sort_keys=True, separators=(",", ":"), default=_plain)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _plain(value: object) -> object:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    raise TypeError(type(value).__name__)


def sorted_trees(trees: Iterable[Tree]) -> list[Tree]:
    # WHY sorted: fan-out members and group sources are a multiset; their order never matters.
    return sorted(trees, key=digest)


def route_segments(path: str) -> list[str]:
    return [segment for segment in path.lower().split("/") if segment]


def call_path(node: RelExpr | RelUrl) -> str:
    return node.path if isinstance(node, RelExpr) else urlsplit(node.value).path


def source_name(source: object) -> str | None:
    return source.name if isinstance(source, (Source, Binding)) else None


def source_value(source: object) -> object:
    return source.value if isinstance(source, (Source, Binding)) else source


def program_sources(expr: Expression) -> list[object]:
    return [source for source in expr.sources if source_name(source) != RECIPE_LABEL]


def intent_reads(expr: Expression) -> set[str]:
    return find_references(expr.intent.value) if isinstance(expr.intent, Text) else set()


def called_model(segments: list[str]) -> str:
    route = "/".join(segments)
    # WHY the route as a fallback: a route without a publisher is still a model call; it is its own
    # model rather than blocking the submit (spec §3.1).
    return model_key(route) or route


_READERS: dict[type, Callable[[Any], set[str]]] = {
    Text: lambda node: find_references(node.value),
    RelExpr: lambda node: find_references(node.context or ""),
    RemoteExpr: lambda node: find_references(node.context or ""),
    StructObject: lambda node: find_references(node.raw),
    VarRef: lambda node: {node.name},
    Iteration: lambda node: find_references(node.body) | find_references(node.intent or ""),
}


def read_in_group(name: str | None, expr: Expression) -> bool:
    """Does some source of `expr` read `name`? Then the call is reached through that source."""
    if name is None:
        return False
    return any(
        name in _READERS.get(type(node), lambda _: set())(node)
        for source in expr.sources
        for node in walk(source)
    )


class ProgramWalk[T]:
    """What both walks share: scopes, parsing, and one memo per named value."""

    def __init__(self) -> None:
        self._memo: dict[tuple[int, int], T] = {}
        self._active: set[tuple[int, int]] = set()
        # WHY: memo keys are ids; every parsed sub-program and scope is kept alive so a freed
        # object's id is never reused by a later parse (that returned a stale memo entry once).
        self._keep: list[object] = []

    def node(self, node: object, scope: Scope, depth: int) -> Tree:
        raise NotImplementedError

    def _compute(self, node: object, scope: Scope, depth: int) -> T:
        raise NotImplementedError

    def scope(self, expr: Expression, parent: Scope) -> Scope:
        names = {
            name: source_value(source) for source in expr.sources if (name := source_name(source))
        }
        scope = Scope(names, parent)
        self._keep.append(scope)
        return scope

    def parse(self, text: str, *, program: bool = False) -> Expression | None:
        parsed = parse_program(text) if program else parse_expression(text)
        self._keep.append(parsed)
        return parsed

    def group_text(self, body: str, intent: str | None = None) -> Expression | None:
        # WHY wrapped as a group: url4 reads a call's input and a row body as a source list.
        return self.parse(f"({body})!{intent or EMPTY_INTENT}")

    def resolved(self, hit: Hit, depth: int) -> T:
        value, owner = hit
        key = (id(value), id(owner))
        if key in self._active:
            raise Unreadable("cycle")
        if key not in self._memo:
            self._active.add(key)
            self._memo[key] = self._compute(value, owner, depth)
            self._active.discard(key)
        return self._memo[key]

    def checked(self, depth: int) -> None:
        if depth > MAX_DEPTH:
            raise Unreadable("depth")
