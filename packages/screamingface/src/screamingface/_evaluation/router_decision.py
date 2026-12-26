"""Read a sf.Router that is a stage of a Pipeline (C15 rules 3f and 4d to 4g, C18).

FEATURE: Router placement, a stage of a Pipeline. ``router >> stages`` compiles to the Router
block and one generated Gate, whose ``then`` holds the stages; a Router with no stage after it is
its block alone, the result of its source list. Both are a *decision* in the names here. These
readers answer four questions for every consumer:

- where a Router can be in a checked Candidate (``routers_with_position``, ``has_placed_router``,
  ``places_router``);
- which url4 source list, the scope, holds the block of each decision (``decision_envelopes``,
  ``checked_decisions``);
- which stored rows a Candidate can take (``rows_name_routers``);
- which calls can read a Router block (``scoped_nodes``, ``call_dependencies``).

INVARIANT: a scope is one source list, walked from the Candidate into each ``gate_G_then`` body. A
search of the whole Candidate would accept a block moved to another scope. This module never
imports ``url4.py``, which imports it.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import replace
from functools import cache
from typing import TYPE_CHECKING, Any

from url4 import Expression, Iteration, Node, RelExpr, Source, Text, Url4Error, build
from url4.core.nodes import children

from screamingface._evaluation.branch import AFTER_ROUTE, DECIDE_ROUTE, JOIN_ROUTE
from screamingface._evaluation.fusion_layers import context_references
from screamingface._evaluation.router_admits import references
from screamingface._evaluation.router_fields import strict_json
from screamingface._evaluation.router_stored import rows_name_references
from screamingface._evaluation.router_topology import (
    _DEFINITION,
    _block,
    check_router_admit,
    checked_router,
    router_final_binding,
)
from screamingface._evaluation.topology import (
    _has_router,
    _RecipeTopology,
    _topology_children,
)
from screamingface._operation_bindings import (
    GATE_BLOCK,
    REFERENCE_END,
    ROUTER_BLOCK,
    block_join,
    gate_join,
)
from screamingface.errors import ExecutionError

if TYPE_CHECKING:
    from screamingface._evaluation.model import Candidate
    from screamingface._surface.router import Router

type _Walk = Callable[[Node], Iterator[Node]]
type _Scoped = tuple[Node, frozenset[str]]
type _Opened = tuple[str, Expression, Source, Expression]

_BLOCK_NAME = r"router_[1-9][0-9]*_block"


# --- positions -----------------------------------------------------------------------------------


def routers_with_position(topology: _RecipeTopology) -> tuple[_RecipeTopology, ...]:
    """The Router nodes in the places a Router can have: the root, a direct member of the root
    Fusion, the decision of a Gate, the whole ``then`` of such a Gate and the last stage of a
    Pipeline; a node outside them is none of these."""

    if topology.kind == "router":
        return (topology,)
    members = topology.members if topology.kind == "fusion" else ()
    direct = tuple(member for member in members if member.kind == "router")
    return (*direct, *_decisions(topology))


def _decisions(node: _RecipeTopology) -> Iterator[_RecipeTopology]:
    if node.decision is not None:
        yield node.decision
    then = () if node.decision is None else (node.then_branch,)
    for last in (*node.stages[-1:], *then):
        if isinstance(last, _RecipeTopology) and last.kind == "router":
            yield last
    for child in _topology_children(node):
        yield from _decisions(child)


def has_placed_router(topology: _RecipeTopology) -> bool:
    """Whether the topology holds a Router below its root, at any depth (C12)."""

    return topology.kind != "router" and _has_router(topology)


def places_router(candidate: Candidate) -> bool:
    """``has_placed_router`` for a compiled Candidate, which keeps no topology.

    WHY the operations and not the members: only a root Fusion has members, and each Router, at
    any depth, has one JOIN operation of kind ``router``.
    """

    return candidate.kind != "router" and any(
        operation.kind == "router" for operation in candidate.operations
    )


# --- the scope and the link of a decision ---------------------------------------------------------


def rows_name_routers(
    candidate: Expression, topology: _RecipeTopology, rows: Sequence[Mapping[str, object]]
) -> bool:
    """Rules 4b and 4g: each prepared ADMIT of the whole Candidate is the only one of its binding
    and is the ADMIT of a placed Router, and the stored rows name exactly those ADMITs.

    WHY no row can pass here: a Router whose prepared ADMIT has no row is refused as a bare url4
    is, by the inline check of that ADMIT.
    """

    if not has_placed_router(topology):
        return not rows
    prepared = [binding for binding, _, _ in references(candidate)]
    placed = {block_join(node.binding) for node in routers_with_position(topology)}
    if len(set(prepared)) != len(prepared) or not placed.issuperset(prepared):
        return False
    return not rows or rows_name_references(candidate, rows)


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
        for scope, node in _decision_scopes(candidate, topology, routes)
    }
    nodes = {binding: node for binding, (_, node) in checked.items()}
    routers = {binding: router for binding, (router, _) in checked.items()}
    return routers, _with_decisions(topology, nodes)


def _with_decisions(
    node: _RecipeTopology, decisions: Mapping[str, _RecipeTopology]
) -> _RecipeTopology:
    if node.kind == "router":
        return decisions[node.binding]
    end = _ending(node)
    if end is None:
        return node
    if end.decision is None:
        end = decisions[end.binding]
    else:
        then = end.then_branch
        inner = isinstance(then, _RecipeTopology)
        end = replace(
            end,
            decision=decisions[end.decision.binding],
            then_branch=_with_decisions(then, decisions) if inner else then,
        )
    return replace(node, stages=(*node.stages[:-1], end))


def decision_envelopes(
    candidate: Expression, topology: _RecipeTopology, routes: Mapping[str, str]
) -> dict[str, dict[str, Any]]:
    """The checked ADMIT envelope of each decision, by its block binding."""

    return {
        node.binding: check_router_admit(scope, node, routes)
        for scope, node in _decision_scopes(candidate, topology, routes)
    }


def _decision_scopes(
    candidate: Expression, topology: _RecipeTopology, routes: Mapping[str, str]
) -> list[tuple[Expression, _RecipeTopology]]:
    """Each stage Router with its scope: a decision with the one source list that holds its Gate
    (rule 4d), linked (4e), and the Router that ends the stages with the source list whose result
    it is (3f).

    INVARIANT: every stage Router of the topology is found on the one path of generated Gates,
    once; one anywhere else has no scope and is refused, never skipped.
    """

    found: list[tuple[Expression, _RecipeTopology]] = []
    scope: Expression | None = candidate
    end = _ending(topology)
    while end is not None:
        if scope is None:
            raise ValueError(_DEFINITION)
        if end.decision is None:
            router_final_binding(scope, end, routes)
            found.append((scope, end))
            break
        if _linked_router(scope, end.binding) != end.decision.binding:
            raise ValueError(_DEFINITION)
        found.append((scope, end.decision))
        opened = _then_body(_block(scope, end.binding), end.binding)
        scope = None if opened is None else opened[1]
        end = _then_ending(end.then_branch)
    bindings = [node.binding for _, node in found]
    if len(set(bindings)) != len(bindings) or len(bindings) != len(list(_decisions(topology))):
        raise ValueError(_DEFINITION)
    return found


def _ending(node: _RecipeTopology) -> _RecipeTopology | None:
    """The generated Gate or the Router a pipeline ends in, or None."""

    if node.kind != "pipeline" or node.optional or not node.stages:
        return None
    last = node.stages[-1]
    return last if last.kind == "router" or last.decision is not None else None


def _then_ending(then: object) -> _RecipeTopology | None:
    """``_ending`` for the ``then`` of a generated Gate, which can be the Router itself."""

    if not isinstance(then, _RecipeTopology) or then.named:
        return None
    return then if then.kind == "router" else _ending(then)


def _linked_router(scope: Expression, gate_block: str) -> str | None:
    """The Router block that the Gate decides on in this ``scope``, or None (rule 4e).

    The Router block and the Gate block are each the only one of their name in the scope, AFTER
    reads the Router block first, and DECIDE and JOIN carry one spec that names the Router.
    """

    block = _block(scope, gate_block)
    if block is None:
        return None
    gate = gate_join(gate_block)
    decide = _call(block, f"{gate}_decide", DECIDE_ROUTE)
    join = _call(block, gate, JOIN_ROUTE)
    router = _spec_router(_spec(decide))
    linked = (
        router is not None
        and decide is not None
        and join is not None
        and decide.intent == join.intent
        and _block(scope, router) is not None
        and _reads_first(_call(block, f"{gate}_after", AFTER_ROUTE), router)
    )
    return router if linked else None


def _call(block: Expression, name: str, route: str) -> RelExpr | None:
    calls = [item.value for item in block.sources if isinstance(item, Source) and item.name == name]
    call = calls[0] if len(calls) == 1 else None
    return call if isinstance(call, RelExpr) and call.path == route else None


def _reads_first(after: RelExpr | None, router: str) -> bool:
    reads = [] if after is None else (after.context or "").split(", ")
    return [item for item in reads if item.startswith("r1:")] == [f"r1:0.0:${router}"] == reads[:1]


def _spec(decide: RelExpr | None) -> dict[str, Any]:
    """The Gate spec of a DECIDE call; an empty one, which names no Router, when it has none."""

    if decide is None or not isinstance(decide.intent, Text):
        return {}
    try:
        spec = strict_json(decide.intent.value, "Gate spec")
    except (ValueError, ExecutionError, RecursionError):
        return {}
    return spec if isinstance(spec, dict) else {}


def _spec_router(spec: Mapping[str, Any]) -> str | None:
    """The Router block that the spec of a generated Gate names, or None for any other spec."""

    form = [spec.get(key) for key in ("kind", "then", "otherwise")]
    panel = spec.get("panel")
    names = panel if isinstance(panel, dict) and set(panel) == {"binding"} else {}
    block = f"{names.get('binding')}_block"
    if form != ["panel", "recipe", "abstain"] or not _answered(spec.get("when")):
        return None
    return block if ROUTER_BLOCK.fullmatch(block) else None


def _answered(when: object) -> bool:
    # WHY `is True`: 1 == True, and a spec with 1 is not the one the compiler writes.
    return (
        isinstance(when, dict)
        and when == {"cmp": "eq", "observe": "answered", "value": True}
        and when["value"] is True
    )


def _then_body(block: Expression | None, gate_block: str) -> tuple[Source, Expression] | None:
    """The ``gate_G_then`` source of a Gate block and its parsed body, or None.

    WHY None and not an error for a body that does not parse: the shared walk of the url4 reads it
    next and refuses it with its own message.
    """

    name = f"{gate_join(gate_block)}_then"
    sources = () if block is None else block.sources
    found = [item for item in sources if isinstance(item, Source) and item.name == name]
    iterate = found[0].value if len(found) == 1 else None
    if not isinstance(iterate, Iteration) or iterate.intent is None:
        return None
    try:
        body = build(f"({iterate.body})!{iterate.intent}")
    except Url4Error:
        return None
    return (found[0], body) if isinstance(body, Expression) else None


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
    router, then = _linked_router(scope, gate), _then_body(block, gate)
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
    "places_router",
    "routers_with_position",
    "rows_name_routers",
    "scoped_nodes",
]
