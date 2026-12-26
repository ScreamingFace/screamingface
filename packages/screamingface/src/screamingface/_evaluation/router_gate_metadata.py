"""Read a sf.Router stage from the Recipe metadata (C15 rules 2d, 2e and 2f, C18).

FEATURE: Router placement, a stage of a Pipeline. ``router >> stages`` is one Gate node whose
``decision`` is the Router's node and whose ``then`` holds the stages::

    {"binding": "gate_G_block", "decision": RouterNode, "kind": "gate", "name": "gate",
     "otherwise": "abstain", "then": Node}

with ``selectors``, a non-empty list, as the one further key. It stands only as the last stage of
the root Pipeline, or of the unnamed Pipeline that is the ``then`` of another one. A Router with no
stage after it is its own closed node, as the last stage of such a Pipeline or as the whole
``then``.
INVARIANT: the raw node is what is closed, with any ``optional`` key still in it. A Gate node with
no ``decision`` keeps its own reader (``topology._decode_gate``), which refuses that key.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import cast

from screamingface._evaluation.router_topology import complete_router, read_router_node
from screamingface._evaluation.topology import (
    _GATE_INVALID,
    _decode_node,
    _decode_pipeline,
    _decode_selectors,
    _RecipeTopology,
    _RouterBelowRootError,
    _RouterSeen,
)

type _GateNode = Mapping[str, object]

_KEYS = frozenset({"binding", "decision", "kind", "name", "otherwise", "then"})
# INVARIANT (C15): one-based ASCII, as the compiler counts it; GATE_BLOCK also reads `gate_0_block`.
_BLOCK = re.compile(r"gate_[1-9][0-9]*_block")


def is_generated_gate(value: object) -> bool:
    """Whether a raw node claims to be a generated Gate: only that one has a ``decision``."""

    return isinstance(value, dict) and value.get("kind") == "gate" and "decision" in value


def misplaced_gate(value: Mapping[object, object]) -> ValueError:
    """The refusal of a generated Gate in a place that takes none (rules 2d and 2e)."""

    return (_RouterBelowRootError if _decides_on_router(value) else ValueError)(_GATE_INVALID)


def ends_in_router(value: Mapping[object, object]) -> bool:
    """Whether a raw Pipeline node has the binding of the complete Router node that ends it.

    WHY the binding too: a node that names another block keeps the refusal of the binding check.
    """

    stages = value.get("stages") if value.get("kind") == "pipeline" else None
    if not isinstance(stages, list) or not stages:
        return False
    end = cast("list[object]", stages)[-1]
    return _is_router(end) and cast("_GateNode", end)["binding"] == value.get("binding")


def _is_router(value: object) -> bool:
    return isinstance(value, dict) and complete_router(cast("_GateNode", value))


def decode_routed_pipeline(value: dict[object, object], name: str, binding: str) -> _RecipeTopology:
    """A Pipeline node whose last stage can be a generated Gate or a Router.

    INVARIANT (rule 2f): such a Router gives the node its ``router_N_block`` binding, which the
    shared pattern does not name; ``_decode_pipeline`` holds the two to be equal.
    """

    with _RouterSeen() as router:
        # WHY before the first stage: the binding check, which this node skips, saw the Router
        # there too, so a refusal of any earlier part still says where the Router is.
        router.seen = ends_in_router(value)

        def last(stage: object) -> _RecipeTopology:
            if _is_router(stage):
                router.seen = True
                return read_router_node(cast("_GateNode", stage))
            if not is_generated_gate(stage):
                return _decode_node(stage)
            gate = cast("_GateNode", stage)
            router.seen = _decides_on_router(gate)
            return _generated_gate(gate)

        return _decode_pipeline(value, name, binding, last=last)


def _decides_on_router(gate: Mapping[object, object] | _GateNode) -> bool:
    return _is_router(cast("_GateNode", gate).get("decision"))


def _generated_gate(gate: _GateNode) -> _RecipeTopology:
    binding, then = gate.get("binding"), gate.get("then")
    if (
        not _decides_on_router(gate)
        or not _KEYS <= set(gate) <= _KEYS | {"selectors"}
        or not isinstance(binding, str)
        or _BLOCK.fullmatch(binding) is None
        or gate["name"] != "gate"
        or gate["otherwise"] != "abstain"
        or isinstance(then, str)
        or gate.get("selectors") == []
    ):
        raise ValueError(_GATE_INVALID)
    return _RecipeTopology(
        kind="gate",
        name="gate",
        binding=binding,
        decision=read_router_node(cast("_GateNode", gate["decision"])),
        then_branch=(
            read_router_node(cast("_GateNode", then))
            if _is_router(then)
            else _decode_node(then, then=True)
        ),
        otherwise_branch="abstain",
        selectors=_decode_selectors(gate.get("selectors", [])),
    )


__all__ = ["decode_routed_pipeline", "ends_in_router", "is_generated_gate", "misplaced_gate"]
