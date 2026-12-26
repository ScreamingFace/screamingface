"""Read a sf.Router stage, Gate branch or Cascade tier from the Recipe metadata (C15 rule 2, C18).

FEATURE: Router placement, a stage of a Pipeline. ``router >> stages`` is one Gate node whose
``decision`` is the Router's node and whose ``then`` holds the stages::

    {"binding": "gate_G_block", "decision": RouterNode, "kind": "gate", "name": "gate",
     "otherwise": "abstain", "then": Node}

with ``selectors``, a non-empty list, as the one further key. It stands only as the last stage of
the root Pipeline, or of the unnamed Pipeline that is the ``then`` of another one. A Router with no
stage after it is its own closed node, as the last stage of such a Pipeline or as the whole
``then``.

FEATURE: Router placement, the Gate branch. A *chained* Gate is the root Gate or the whole
``otherwise`` of a chained Gate, as a sf.Cascade lowers to one Gate per line. The closed node of a
Router can be the whole ``then`` or ``otherwise`` of such a Gate.

FEATURE: Router placement, the Cascade tier. The ``panel`` of a chained Gate can be a Fusion whose
one member is a Router; its ``quorum`` is 0 and a reducer ends it. Only there the closed node of the
Router carries one further key, ``"optional": true``.
INVARIANT: the raw node is what is closed, with any other ``optional`` key still in it. A Gate with
no ``decision`` keeps its own reader (``topology._decode_gate``), which refuses that key.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace
from typing import cast

from screamingface._evaluation.router_topology import complete_router, read_router_node
from screamingface._evaluation.topology import (
    _GATE_INVALID,
    _binding,
    _BranchWord,
    _decode_branch,
    _decode_fusion,
    _decode_gate,
    _decode_node,
    _decode_pipeline,
    _decode_selectors,
    _RecipeTopology,
    _RouterBelowRootError,
    _RouterSeen,
    _text,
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


def is_chained_gate(value: Mapping[object, object]) -> bool:
    """Whether a raw node in the place of a chained Gate is one: a Gate that runs no ``decision``
    (the caller has refused that one) and has no ``optional`` key."""

    return value.get("kind") == "gate" and "optional" not in value


def decode_chained_gate(value: dict[object, object]) -> _RecipeTopology:
    """The root Gate, or the Gate that is the whole ``otherwise`` of a chained Gate.

    Each of its branches can be a Router, its ``panel`` can be the block of a Router tier, and its
    ``otherwise`` can be the next chained Gate. Any other recipe is read as a part of any Gate is,
    so it holds no Router.
    """

    with _RouterSeen() as router:
        router.seen = _has_router_part(value)
        name = _text(value.get("name"))
        return _decode_gate(
            value,
            name,
            _binding(value.get("binding")),
            read_panel=_read_panel,
            read_then=_read_branch,
            read_otherwise=_read_otherwise,
        )


def _has_router_part(value: object) -> bool:
    """Whether a raw chained Gate, or one after it, has a complete Router node as a branch or as
    its tier.

    WHY all of them before the first is read: rule 2e holds for a refusal of any part of the
    metadata, and the outer Gate is read around the inner one.
    """

    gate = value
    while isinstance(gate, dict) and gate.get("kind") == "gate":
        node = cast("_GateNode", gate)
        if (
            _is_router(node.get("then"))
            or _is_router(node.get("otherwise"))
            or _tier_router(node.get("panel")) is not None
        ):
            return True
        gate = node.get("otherwise")
    return False


def _tier_router(panel: object) -> _GateNode | None:
    """The closed Router node of a raw tier block, without its ``optional`` key; None for any
    other panel.

    WHY neither the quorum nor the vote is read here: a block with a wrong one still holds a Router
    below the root, and its refusal says so (rule 2e).
    """

    members = panel.get("members") if isinstance(panel, dict) else None
    member = members[0] if isinstance(members, list) and len(members) == 1 else None
    if not isinstance(member, dict) or member.get("optional") is not True:
        return None
    node = {key: item for key, item in member.items() if key != "optional"}
    return cast("_GateNode", node) if _is_router(node) else None


def _read_panel(panel: object) -> _RecipeTopology:
    """The panel of a chained Gate: a Router tier, or a block as any Gate has."""

    router = _tier_router(panel)
    if router is None:
        return _decode_node(panel)
    value = cast("dict[object, object]", panel)
    if value.get("kind") != "fusion":
        raise ValueError(_GATE_INVALID)
    fusion = _decode_fusion(
        value,
        _text(value.get("name")),
        _binding(value.get("binding")),
        member=lambda _: replace(read_router_node(router), optional=True),
    )
    vote = fusion.synthesizer
    if fusion.quorum != 0 or vote is None or vote.kind != "reducer":
        raise ValueError(_GATE_INVALID)
    return fusion


def _read_branch(branch: object) -> _RecipeTopology | _BranchWord:
    if _is_router(branch):
        return read_router_node(cast("_GateNode", branch))
    return _decode_branch(branch)


def _read_otherwise(branch: object) -> _RecipeTopology | _BranchWord:
    if isinstance(branch, dict) and not _is_router(branch):
        return _decode_node(branch, chained=True)
    return _read_branch(branch)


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


__all__ = [
    "decode_chained_gate",
    "decode_routed_pipeline",
    "ends_in_router",
    "is_chained_gate",
    "is_generated_gate",
    "misplaced_gate",
]
