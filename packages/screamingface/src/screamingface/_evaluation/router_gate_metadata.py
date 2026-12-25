"""Read the generated Gate of a sf.Router stage from the Recipe metadata (C15 rules 2d and 2e, C18).

FEATURE: Router placement, the stages after a Router. ``router >> stages`` is one Gate node whose
``decision`` is the Router's node and whose ``then`` holds the stages::

    {"binding": "gate_G_block", "decision": RouterNode, "kind": "gate", "name": "gate",
     "otherwise": "abstain", "then": Node}

with ``selectors``, a non-empty list, as the one further key. It stands only as the last stage of
the root Pipeline, or of the unnamed Pipeline that is the ``then`` of another one.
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


def decode_routed_pipeline(value: dict[object, object], name: str, binding: str) -> _RecipeTopology:
    """A Pipeline node whose last stage can be a generated Gate."""

    with _RouterSeen() as router:

        def last(stage: object) -> _RecipeTopology:
            if not is_generated_gate(stage):
                return _decode_node(stage)
            gate = cast("_GateNode", stage)
            router.seen = _decides_on_router(gate)
            return _generated_gate(gate)

        return _decode_pipeline(value, name, binding, last=last)


def _decides_on_router(gate: Mapping[object, object] | _GateNode) -> bool:
    decision = cast("_GateNode", gate).get("decision")
    return isinstance(decision, dict) and complete_router(decision)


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
        then_branch=_decode_node(then, then=True),
        otherwise_branch="abstain",
        selectors=_decode_selectors(gate.get("selectors", [])),
    )


__all__ = ["decode_routed_pipeline", "is_generated_gate", "misplaced_gate"]
