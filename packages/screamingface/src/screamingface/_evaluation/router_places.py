"""Where a sf.Router can be in a checked Recipe topology (C15, C18).

FEATURE: Router placement. The one list of the positions, for every reader that walks a topology:
the root, a direct member of the root Fusion or its writer, the decision of a generated Gate, the
end of a Pipeline or of the ``then`` of such a Gate, and, of a chained Gate, a whole branch or the
one member of its panel.
INVARIANT: this module reads the topology alone. Which url4 source list holds the block of a Router
is ``router_scopes``.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING

from screamingface._evaluation.topology import (
    _has_router,
    _RecipeTopology,
    _topology_children,
)

if TYPE_CHECKING:
    from screamingface._evaluation.model import Candidate


def routers_with_position(topology: _RecipeTopology) -> tuple[_RecipeTopology, ...]:
    """The Router nodes in the places a Router can have; a node outside them is none of these."""

    if topology.kind == "router":
        return (topology,)
    members = topology.members if topology.kind == "fusion" else ()
    direct = tuple(member for member in members if member.kind == "router")
    return (*direct, *scoped_routers(topology))


def scoped_routers(topology: _RecipeTopology) -> tuple[_RecipeTopology, ...]:
    """The Routers with a scope of their own: each one that is not the root or a member."""

    gates = chained_gates(topology)
    held = (router for gate in gates for router in (*tier_routers(gate), *branch_routers(gate)))
    return (*held, *writer_routers(topology), *_decisions(topology))


def writer_routers(topology: _RecipeTopology) -> tuple[_RecipeTopology, ...]:
    """The Router that writes the root Fusion, or none."""

    writer = topology.synthesizer if topology.kind == "fusion" else None
    return () if writer is None or writer.kind != "router" else (writer,)


def chained_gates(topology: _RecipeTopology) -> Iterator[_RecipeTopology]:
    """The root Gate and each Gate that is the whole ``otherwise`` of the one before it, as a
    sf.Cascade lowers to one Gate per line."""

    gate: object = topology
    while isinstance(gate, _RecipeTopology) and gate.kind == "gate" and gate.decision is None:
        yield gate
        gate = gate.otherwise_branch


def tier_routers(gate: _RecipeTopology) -> tuple[_RecipeTopology, ...]:
    """The Router that is the one member of this Gate's panel, a tier of a sf.Cascade; or none."""

    members = () if gate.panel is None else gate.panel.members
    return tuple(member for member in members if member.kind == "router")


def branch_routers(gate: _RecipeTopology) -> tuple[_RecipeTopology, ...]:
    """The Routers that are a whole branch of this one Gate, ``then`` first."""

    branches = (gate.then_branch, gate.otherwise_branch)
    return tuple(
        item for item in branches if isinstance(item, _RecipeTopology) and item.kind == "router"
    )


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


__all__ = [
    "branch_routers",
    "chained_gates",
    "has_placed_router",
    "places_router",
    "routers_with_position",
    "scoped_routers",
    "tier_routers",
    "writer_routers",
]
