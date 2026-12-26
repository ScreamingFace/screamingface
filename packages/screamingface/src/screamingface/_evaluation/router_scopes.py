"""Which url4 source list, the scope, holds the block of a sf.Router (C15 rules 3f, 4d and 4e).

FEATURE: Router placement. ``router >> stages`` compiles to the Router block and one generated Gate,
whose ``then`` holds the stages; a Router with no stage after it is its block alone, the result of
its source list, and so is a Router that writes the root Fusion; a Router that is a branch of a
chained Gate is the same in the body of that branch; a Router that is a Cascade tier is in the one
slot of a panel beside its Gate.
INVARIANT: a scope is one source list, walked from the Candidate into each ``gate_G_then`` and
``gate_G_else`` body. A search of the whole Candidate would accept a block moved to another scope.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, Literal

from url4 import Expression, Iteration, RelExpr, Source, Text, Url4Error, build

from screamingface._evaluation.branch import AFTER_ROUTE, DECIDE_ROUTE, JOIN_ROUTE
from screamingface._evaluation.router_fields import strict_json
from screamingface._evaluation.router_member import tier_slot
from screamingface._evaluation.router_places import (
    branch_routers,
    chained_gates,
    scoped_routers,
    tier_routers,
    writer_routers,
)
from screamingface._evaluation.router_topology import _DEFINITION, _block, router_final_binding
from screamingface._evaluation.topology import _has_router, _RecipeTopology
from screamingface._operation_bindings import ROUTER_BLOCK, gate_join
from screamingface.errors import ExecutionError

# The body source of a Gate branch, by the Gate's own block name in the url4.
type _Body = Literal["then", "else"]
type _Scoped = tuple[Expression, _RecipeTopology]


def router_scopes(
    candidate: Expression, topology: _RecipeTopology, routes: Mapping[str, str]
) -> list[_Scoped]:
    """Each Router that is not the root or a member, with its scope.

    INVARIANT: every such Router of the topology is found once, as the writer of the root Fusion or
    on the one path of its Gates; one anywhere else has no scope and is refused, never skipped.
    """

    found = [
        # The decoder held the result of the Candidate to this block before it asks (rule 3f).
        *((candidate, router) for router in writer_routers(topology)),
        *_branch_scopes(candidate, topology, routes),
        *_stage_scopes(candidate, topology, routes),
    ]
    bindings = [node.binding for _, node in found]
    if len(set(bindings)) != len(bindings) or len(bindings) != len(scoped_routers(topology)):
        raise ValueError(_DEFINITION)
    return found


def _branch_scopes(
    candidate: Expression, topology: _RecipeTopology, routes: Mapping[str, str]
) -> Iterator[_Scoped]:
    """Each Router tier of the chained Gates with its slot in the source list of its Gate, and each
    Router branch with the body whose result it is (rule 3f)."""

    scope = candidate
    for gate in chained_gates(topology):
        if not _has_router(gate):
            return  # WHY: the rest of the chain has no Router, so no body of it is parsed.
        for router in tier_routers(gate):
            yield tier_slot(scope), router
        block = _block(scope, gate.binding)
        for router in branch_routers(gate):
            side: _Body = "then" if router is gate.then_branch else "else"
            body = _parsed_body(block, gate.binding, side)
            router_final_binding(body, router, routes)
            yield body, router
        if isinstance(gate.otherwise_branch, _RecipeTopology) and _has_router(
            gate.otherwise_branch
        ):
            scope = _parsed_body(block, gate.binding, "else")


def _parsed_body(block: Expression | None, gate_block: str, side: _Body) -> Expression:
    opened = branch_body(block, gate_block, side)
    if opened is None:
        raise ValueError(_DEFINITION)
    return opened[1]


def _stage_scopes(
    candidate: Expression, topology: _RecipeTopology, routes: Mapping[str, str]
) -> Iterator[_Scoped]:
    """Each stage Router: a decision with the one source list that holds its Gate (rule 4d), linked
    (4e), and the Router that ends the stages with the source list whose result it is (3f)."""

    scope: Expression | None = candidate
    end = ending(topology)
    while end is not None:
        if scope is None:
            raise ValueError(_DEFINITION)
        if end.decision is None:
            router_final_binding(scope, end, routes)
            yield scope, end
            return
        if linked_router(scope, end.binding) != end.decision.binding:
            raise ValueError(_DEFINITION)
        yield scope, end.decision
        opened = branch_body(_block(scope, end.binding), end.binding, "then")
        scope = None if opened is None else opened[1]
        end = _then_ending(end.then_branch)


def ending(node: _RecipeTopology) -> _RecipeTopology | None:
    """The generated Gate or the Router a pipeline ends in, or None."""

    if node.kind != "pipeline" or node.optional or not node.stages:
        return None
    last = node.stages[-1]
    return last if last.kind == "router" or last.decision is not None else None


def _then_ending(then: object) -> _RecipeTopology | None:
    """``ending`` for the ``then`` of a generated Gate, which can be the Router itself."""

    if not isinstance(then, _RecipeTopology) or then.named:
        return None
    return then if then.kind == "router" else ending(then)


def linked_router(scope: Expression, gate_block: str) -> str | None:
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


def branch_body(
    block: Expression | None, gate_block: str, side: _Body
) -> tuple[Source, Expression] | None:
    """The ``gate_G_then`` or ``gate_G_else`` source of a Gate block and its parsed body, or None.

    WHY None and not an error for a body that does not parse: the shared walk of the url4 reads it
    next and refuses it with its own message.
    """

    name = f"{gate_join(gate_block)}_{side}"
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


__all__ = ["branch_body", "ending", "linked_router", "router_scopes"]
