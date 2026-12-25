"""Check a sf.Router that is a direct member of the root sf.Fusion (C15 rules 4a to 4c, C18).

FEATURE: Router placement, the direct root Fusion member. The metadata reader only recognizes the
closed Router node; these rules then hold the url4 to it, for both readers:

4b. each Router's ADMIT, looked up in the slot of its own member position (``check_router_admit``);
4a. the enclosing shape: one panel, its slots, a plain writer and no source or skip member;
4c. the one form of a slot that depends on a Router's JOIN (``slot_dependencies``).

INVARIANT: a Router is found by its position, never by its name alone: a search over every slot
would accept two exchanged slot bodies. This module never imports ``url4.py``, which imports it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from url4 import Expression, RelExpr, Source, Text

from screamingface._evaluation.router_ir import MEMBER_ROUTE, rebuilt_router
from screamingface._evaluation.router_stored import rows_name_references
from screamingface._evaluation.router_topology import _DEFINITION, check_router_admit
from screamingface._evaluation.topology import _has_source, _is_skip_gate, _RecipeTopology
from screamingface._operation_bindings import (
    OPERATION_BINDING_PARAM,
    ROUTER_BLOCK,
    block_join,
    gate_join,
)
from screamingface.errors import ExecutionError

if TYPE_CHECKING:
    from screamingface._surface.router import Router
    from screamingface.operation import OperationInfo

_PANEL = re.compile(r"panel_[1-9][0-9]*")
_JOIN = re.compile(r"router_[1-9][0-9]*")


def has_router_member(topology: _RecipeTopology) -> bool:
    """Whether the root is a Fusion with a direct Router member."""

    return topology.kind == "fusion" and any(item.kind == "router" for item in topology.members)


def rows_name_members(
    candidate: Expression, topology: _RecipeTopology, rows: Sequence[Mapping[str, object]]
) -> bool:
    """Rule 4b: stored rows belong to a root Fusion only when it has a Router member and they name
    exactly the prepared ADMITs of the whole Candidate."""

    return has_router_member(topology) and rows_name_references(candidate, rows)


def checked_member_routers(
    candidate: Expression,
    topology: _RecipeTopology,
    routes: Mapping[str, str],
    rows: Sequence[Mapping[str, object]] = (),
) -> dict[str, Router]:
    """Rules 4b and 4a: the ``sf.Router`` of each Router member, by its block binding.

    Empty for a Candidate with no Router member. ``routes`` maps each call to its model route;
    ``rows`` are a stored result's trusted rows, already held to ``rows_name_members``.
    """

    if not has_router_member(topology):
        return {}
    envelopes = member_envelopes(candidate, topology, routes, rows)
    routers = {
        member.binding: _member_router(member, envelopes[member.binding]["definition"])
        for member in topology.members
        if member.kind == "router"
    }
    _shape(topology, _member_panel(candidate), len(routers))
    return routers


def member_envelopes(
    candidate: Expression,
    topology: _RecipeTopology,
    routes: Mapping[str, str],
    rows: Sequence[Mapping[str, object]] = (),
) -> dict[str, dict[str, Any]]:
    """Rule 4 in each Router member's own slot: its checked ADMIT envelope, by block binding.

    WHY only the member's own row goes with its slot: a member with no row is then held to the
    inline form, so a prepared ADMIT needs its row and no row proves another member.
    """

    panel = _member_panel(candidate)
    return {
        member.binding: check_router_admit(
            _slot(panel, position),
            member,
            routes,
            router_definitions=[
                row for row in rows if row.get("binding") == block_join(member.binding)
            ],
        )
        for position, member in enumerate(topology.members, 1)
        if member.kind == "router"
    }


def _member_router(member: _RecipeTopology, definition: dict[str, Any]) -> Router:
    """Rule 4b: the one-candidate form a member can have, as its authored ``sf.Router``."""

    if definition["policy"]["select"] != "one" or definition["synthesizer"] is not None:
        raise ValueError(_DEFINITION)
    try:
        return rebuilt_router(definition, member.name)
    except (TypeError, ValueError, ExecutionError):
        # WHY: as for a root Router, a checked D this SDK cannot author is not one it compiled.
        raise ValueError(_DEFINITION) from None


def _shape(topology: _RecipeTopology, panel: Expression, routers: int) -> None:
    """Rule 4a. WHY slot names with their count but not their order: the writer reads the members
    in panel order, so a changed order is the walk's refusal (rule 5)."""

    writer = topology.synthesizer
    count = len(topology.members)
    slots = [item.name if isinstance(item, Source) else None for item in panel.sources]
    expected = {f"member_{position}" for position in range(1, count + 1)}
    if (
        topology.optional
        or writer is None
        or writer.kind == "reducer"
        or _has_source(topology)
        or any(_is_skip_gate(member) for member in topology.members)
        or routers != sum(member.kind == "router" for member in topology.members)
        or len(slots) != count
        or set(slots) != expected
    ):
        raise ValueError(_DEFINITION)


def _member_panel(candidate: Expression) -> Expression:
    """The one top-level panel with a Router block in a slot; an empty one when it is not one,
    so the ADMIT lookup refuses it as a missing block."""

    panels = [
        item.value
        for item in candidate.sources
        if isinstance(item, Source)
        and _PANEL.fullmatch(item.name or "")
        and isinstance(item.value, Expression)
        and any(_named(slot, ROUTER_BLOCK) for slot in _expressions(item.value))
    ]
    return panels[0] if len(panels) == 1 else Expression(sources=())


def _expressions(panel: Expression) -> list[Expression]:
    return [
        item.value
        for item in panel.sources
        if isinstance(item, Source) and isinstance(item.value, Expression)
    ]


def _slot(panel: Expression, position: int) -> Expression:
    slots = [
        item.value
        for item in panel.sources
        if isinstance(item, Source) and item.name == f"member_{position}"
    ]
    value = slots[0] if len(slots) == 1 else None
    return value if isinstance(value, Expression) else Expression(sources=())


def _named(slot: Expression, pattern: re.Pattern[str]) -> list[Source]:
    return [
        item
        for item in slot.sources
        if isinstance(item, Source) and pattern.fullmatch(item.name or "")
    ]


def slot_dependencies(slot: Expression, references: Iterable[str]) -> list[str]:
    """The calls one panel slot depends on; ``references`` are the names its intent reads.

    Rule 4c. INVARIANT: only a slot's structure gives an edge to a Router's JOIN. The member read
    is not a reference form, and a slot that names ``$router_N`` itself is none the compiler
    writes, so its Router stays an edge the walk expects and does not find.
    """

    join = _member_read(slot)
    if join is not None:
        return [join]
    return [gate_join(name) for name in references if _JOIN.fullmatch(name) is None]


def _member_read(slot: Expression) -> str | None:
    """The JOIN a Router's slot answers for, when the slot is exactly a block and its read."""

    blocks = _named(slot, ROUTER_BLOCK)
    if len(blocks) != 1 or blocks[0].name is None:
        return None
    block = blocks[0].name
    join = block_join(block)
    reads = [
        item.value
        for item in slot.sources
        if isinstance(item, Source) and item.name == f"{join}_member"
    ]
    expected = RelExpr(
        path=MEMBER_ROUTE,
        context=f"${block}",
        intent=Text(""),
        params=((OPERATION_BINDING_PARAM, join),),
    )
    intent = slot.intent
    reads_answer = isinstance(intent, Text) and intent.value == f"${join}_member"
    return join if reads_answer and reads == [expected] else None


def router_selectors(operations: Iterable[OperationInfo]) -> frozenset[str]:
    """The classifier calls of every Router: decision 2A keeps them out of the Candidate's models
    and the run seed. WHY through the JOIN: a Gate's selector has the same kind and is neither."""

    items = tuple(operations)
    reads = {name for item in items if item.kind == "router" for name in item.depends_on}
    return frozenset(item.id for item in items if item.kind == "selector" and item.id in reads)


__all__ = [
    "checked_member_routers",
    "has_router_member",
    "member_envelopes",
    "router_selectors",
    "rows_name_members",
    "slot_dependencies",
]
