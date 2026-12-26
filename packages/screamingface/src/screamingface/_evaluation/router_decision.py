"""Check a sf.Router below the root of a Candidate, and read its block (C15 rules 4b and 4d to 4g).

FEATURE: Router placement, a stage of a Pipeline, the writer of the root Fusion, a branch of a Gate
and a tier of a Cascade. Each Router that is not the root or a member of the root Fusion has a scope
of its own (``router_scopes``) and is a *decision* in the names here. These readers answer three
questions for every consumer:

- which ``sf.Router`` or ADMIT envelope each decision has (``checked_decisions``,
  ``checked_decision_routers``, ``decision_envelopes``);
- which stored rows a Candidate can take (``rows_name_routers``);
- which calls can read a Router block (``scoped_nodes``, ``call_dependencies``).

Where a Router can be is ``router_places``. INVARIANT: this module never imports ``url4.py``, which
imports it.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import replace
from functools import cache
from typing import TYPE_CHECKING, Any

from url4 import Expression, Node, Source
from url4.core.nodes import children

from screamingface._evaluation.fusion_layers import context_references
from screamingface._evaluation.router_admits import references
from screamingface._evaluation.router_places import (
    has_placed_router,
    routers_with_position,
    writer_routers,
)
from screamingface._evaluation.router_scopes import (
    branch_body,
    ending,
    linked_router,
    router_scopes,
)
from screamingface._evaluation.router_stored import rows_name_references
from screamingface._evaluation.router_topology import (
    _DEFINITION,
    check_router_admit,
    checked_router,
)
from screamingface._evaluation.topology import _BranchWord, _RecipeTopology
from screamingface._operation_bindings import GATE_BLOCK, REFERENCE_END, block_join

if TYPE_CHECKING:
    from screamingface._surface.router import Router

type _Walk = Callable[[Node], Iterator[Node]]
type _Scoped = tuple[Node, frozenset[str]]
type _Opened = tuple[str, Expression, Source, Expression]
type _Branch = _RecipeTopology | _BranchWord | None

_BLOCK_NAME = r"router_[1-9][0-9]*_block"


# --- the checked Routers --------------------------------------------------------------------------


def rows_name_routers(
    candidate: Expression, topology: _RecipeTopology, rows: Sequence[Mapping[str, object]]
) -> bool:
    """Rules 4b and 4g: each prepared ADMIT of the whole Candidate is the only one of its binding
    and is the ADMIT of a placed Router, and the stored rows name exactly those ADMITs. A root Gate
    takes no row, whichever branch or tier holds the Router.

    WHY no row can pass here: a Router whose prepared ADMIT has no row is refused as a bare url4
    is, by the inline check of that ADMIT.
    """

    if not has_placed_router(topology):
        return not rows
    prepared = [binding for binding, _, _ in references(candidate)]
    placed = {block_join(node.binding) for node in routers_with_position(topology)}
    if len(set(prepared)) != len(prepared) or not placed.issuperset(prepared):
        return False
    return not rows or (topology.kind != "gate" and rows_name_references(candidate, rows))


def checked_decision_routers(
    candidate: Expression, topology: _RecipeTopology, routes: Mapping[str, str]
) -> dict[str, Router]:
    """Rules 3f, 4d, 4e, then rule 4: the ``sf.Router`` of each decision, by its block binding."""

    return checked_decisions(candidate, topology, routes)[0]


def checked_decisions(
    candidate: Expression,
    topology: _RecipeTopology,
    routes: Mapping[str, str],
    rows: Sequence[Mapping[str, object]] = (),
) -> tuple[dict[str, Router], _RecipeTopology]:
    """``checked_decision_routers``, and the topology with the synthesizer kind each ``D`` names.

    ``rows`` are a stored result's trusted rows, already held to ``rows_name_routers``. WHY only a
    Router's own row goes with it: one with no row is then held to the inline form.
    """

    checked = {
        node.binding: checked_router(
            scope,
            node,
            routes,
            router_definitions=[
                row for row in rows if row.get("binding") == block_join(node.binding)
            ],
        )
        for scope, node in router_scopes(candidate, topology, routes)
    }
    # INVARIANT (C18): the Router of a Cascade tier, the only marked node, selects one candidate.
    if any(node.optional and router.select != "one" for router, node in checked.values()):
        raise ValueError(_DEFINITION)
    nodes = {binding: node for binding, (_, node) in checked.items()}
    routers = {binding: router for binding, (router, _) in checked.items()}
    return routers, _with_decisions(topology, nodes)


def _with_decisions(
    node: _RecipeTopology, decisions: Mapping[str, _RecipeTopology]
) -> _RecipeTopology:
    if node.kind == "router":
        return decisions[node.binding]
    if node.kind == "gate":
        return _with_branches(node, decisions)
    for writer in writer_routers(node):
        node = replace(node, synthesizer=decisions[writer.binding])
    end = ending(node)
    last = () if end is None else (_with_decisions(end, decisions),)
    return replace(node, stages=(*node.stages[: len(node.stages) - len(last)], *last))


def _with_branches(
    gate: _RecipeTopology, decisions: Mapping[str, _RecipeTopology]
) -> _RecipeTopology:
    def branch(value: _Branch) -> _Branch:
        return _with_decisions(value, decisions) if isinstance(value, _RecipeTopology) else value

    return replace(
        gate,
        decision=None if gate.decision is None else decisions[gate.decision.binding],
        then_branch=branch(gate.then_branch),
        otherwise_branch=branch(gate.otherwise_branch),
    )


def decision_envelopes(
    candidate: Expression, topology: _RecipeTopology, routes: Mapping[str, str]
) -> dict[str, dict[str, Any]]:
    """The checked ADMIT envelope of each decision, by its block binding."""

    return {
        node.binding: check_router_admit(scope, node, routes)
        for scope, node in router_scopes(candidate, topology, routes)
    }


# --- the reads of a Router block ------------------------------------------------------------------


def scoped_nodes(
    scope: Expression, walk: _Walk, readable: frozenset[str] = frozenset()
) -> Iterator[_Scoped]:
    """The nodes ``walk(scope)`` yields, in its order, each with the Router blocks it can read.

    Rule 4f. A block is readable at any depth of the ``then`` of the Gate that decides on it, and
    nowhere else. ``walk`` is the decoder's own walk of executable nodes, passed in so there is one.
    """

    yield scope, readable
    for child in children(scope):
        opened = _opened(scope, child)
        if opened is None:
            for node in walk(child):
                yield node, readable
        else:
            yield child, readable
            yield from _gate_nodes(opened, walk, readable)


def _opened(scope: Expression, child: Node) -> _Opened | None:
    """A generated Gate of the scope: its Router block, its own block, its ``then`` and the body."""

    if not isinstance(child, Source) or GATE_BLOCK.fullmatch(child.name or "") is None:
        return None
    gate, block = child.name, child.value
    if gate is None or not isinstance(block, Expression):
        return None
    router, then = linked_router(scope, gate), branch_body(block, gate, "then")
    return None if router is None or then is None else (router, block, *then)


def _gate_nodes(opened: _Opened, walk: _Walk, readable: frozenset[str]) -> Iterator[_Scoped]:
    router, block, then, body = opened
    yield block, readable
    for child in children(block):
        if child is not then:
            for node in walk(child):
                yield node, readable
            continue
        yield then, readable
        yield then.value, readable
        for collection in children(then.value):
            for node in walk(collection):
                yield node, readable
        yield from scoped_nodes(body, walk, readable | {router})


def call_dependencies(
    nodes: Sequence[_Scoped], references: re.Pattern[str], panels: Mapping[str, tuple[str, ...]]
) -> Callable[[str, frozenset[str]], tuple[str, ...]]:
    """What a call's text depends on, given the Router blocks the call can read.

    A ``$context_N`` stands for what that context reads (OME-1741), a panel for its slots, and a
    Gate or Router block for its JOIN.
    """

    @cache
    def reader(readable: frozenset[str]):
        read = _block_reader(references, readable)
        return read, context_references((node for node, _ in nodes), read)

    def dependencies(text: str, readable: frozenset[str]) -> tuple[str, ...]:
        read, contexts = reader(readable)
        names = (name for item in read(text) for name in contexts.get(item, (item,)))
        return tuple(
            dict.fromkeys(edge for name in names for edge in panels.get(name, (block_join(name),)))
        )

    return dependencies


def _block_reader(
    references: re.Pattern[str], readable: Iterable[str]
) -> Callable[[str], list[str]]:
    """The names ``references`` finds, with each readable Router block in its place in the text.

    WHY one combined scan: two scans lose the text order, and only one scan from the left reads the
    ``$$`` escape as url4 does. INVARIANT (C15): the shared pattern itself never names the block,
    so a call outside ``then`` that reads it gets no edge.
    """

    pattern = re.compile(
        rf"{references.pattern}|\$(?P<block>{_BLOCK_NAME}){REFERENCE_END}", references.flags
    )
    allowed = frozenset(readable)

    def read(text: str) -> list[str]:
        found = ((match.group(1), match.group("block")) for match in pattern.finditer(text))
        return [name or block for name, block in found if name or block in allowed]

    return read


__all__ = [
    "call_dependencies",
    "checked_decision_routers",
    "checked_decisions",
    "decision_envelopes",
    "has_placed_router",
    "routers_with_position",
    "rows_name_routers",
    "scoped_nodes",
]
