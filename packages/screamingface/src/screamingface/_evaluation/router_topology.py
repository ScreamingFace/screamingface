"""Read a root Router's C15 node and check its ADMIT envelope, before the recompile (rules 2-4).

FEATURE: sf.Router, root ``select="one"`` slice (Unit 6, C15). Both readers (the public url4
decoder and the replay) run the same rules in the same order:

1. the Recipe metadata source (``_topology_from_expression``);
2. the closed Router node (``read_router_node``);
3. the result binding, the Router block (``router_final_binding``);
4. the ADMIT envelope: its one call, its strict JSON, its ``D`` (``check_router_admit``); then a
   ``select="all"`` ``D`` is refused (``check_router_select``);
5. the general binding and call-kind check (public url4 ``_validate_topology``);
6. the byte-for-byte recompile of the Router rebuilt from ``D`` and the node name.

INVARIANT: each rule raises from its own function, so a refusal names the rule a
hand edit broke; the inner checks are wrapped, never left to raise from a helper's frame.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, cast

from url4 import Expression, RelExpr, Source, Text

from screamingface._evaluation.router_definitions import (
    MAX_DEFINITION_BYTES,
    REVISION_SCHEME,
    check_definition,
    definition_revision,
)
from screamingface._evaluation.router_fields import strict_json
from screamingface._evaluation.router_ir import (
    ADMIT_ROUTE,
    CALLS_KEYS,
    ENVELOPE_KEYS,
    ENVELOPE_SCHEMA,
    POLICY_TYPE,
    rebuilt_router,
)
from screamingface._evaluation.topology import _RecipeTopology, _RouterCalls
from screamingface._operation_bindings import OPERATION_BINDING_PARAM, ROUTER_BLOCK, block_join
from screamingface.errors import ExecutionError

if TYPE_CHECKING:
    from screamingface._surface.router import Router

_NODE_KEYS = frozenset({"binding", "calls", "kind", "name"})
# INVARIANT (C15): one-based ASCII numbers, as the Engine reads them; `\d` would admit other digits.
_MODEL = re.compile(r"model_[1-9][0-9]*")
_SELECTOR = re.compile(r"selector_[1-9][0-9]*")
_SYNTHESIS = re.compile(r"synthesis_[1-9][0-9]*")
_REVISION = re.compile(r"sha256:[0-9a-f]{64}")
_MAX_CANDIDATES = 32
_NODE = "URL4 Candidate has invalid Router metadata"
_RESULT = "URL4 Candidate has an unsupported result binding"
_DEFINITION = "URL4 Candidate has an invalid Router definition"
_SELECT_ALL = (
    "URL4 Candidate Router selects all candidates with unsupported synthesis parameters "
    "or a numeric-quorum default"
)


def read_router_node(payload: Mapping[str, Any]) -> _RecipeTopology:
    """Rule 2: the closed root Router node ``{binding, calls, kind, name}``."""

    try:
        calls = _node_calls(payload)
        name = _node_name(payload["name"])
    except (KeyError, TypeError, ValueError):
        raise ValueError(_NODE) from None
    return _RecipeTopology(kind="router", name=name, binding=payload["binding"], router=calls)


def router_below_root(node: Mapping[str, object]) -> bool:
    """C12: a node the binding check refused is a complete Router node, or ends in one.

    WHY the result position: a Pipeline's last stage and a Fusion's synthesizer share the
    parent's binding, so a Router there makes the parent's binding a Router block and the parent
    is refused first. INVARIANT: only a node ``read_router_node`` accepts counts, so a
    Router-shaped node it refuses stays an ordinary metadata refusal; a loop, not recursion, so
    the binding check that calls it never raises anything but its ValueError.
    """

    current: Mapping[str, object] | None = node
    while current is not None:
        if current.get("kind") == "router":
            return _complete_router(current)
        current = _result_child(current)
    return False


def _result_child(node: Mapping[str, object]) -> Mapping[str, object] | None:
    kind = node.get("kind")
    if kind == "pipeline":
        stages = node.get("stages")
        child = cast("list[object]", stages)[-1] if isinstance(stages, list) and stages else None
    else:
        child = node.get("synthesizer") if kind == "fusion" else None
    if not isinstance(child, Mapping):
        return None
    selected = cast("Mapping[str, object]", child)
    return selected if selected.get("binding") == node.get("binding") else None


def _complete_router(node: Mapping[str, object]) -> bool:
    try:
        read_router_node(node)
    except ValueError:
        return False
    return True


def _node_calls(payload: Mapping[str, Any]) -> _RouterCalls:
    if set(payload) != _NODE_KEYS or payload["kind"] != "router":
        raise ValueError(_NODE)
    binding, calls = payload["binding"], payload["calls"]
    if not isinstance(binding, str) or ROUTER_BLOCK.fullmatch(binding) is None:
        raise ValueError(_NODE)
    if not isinstance(calls, dict) or set(calls) != set(CALLS_KEYS):
        raise ValueError(_NODE)
    candidates = calls["candidates"]
    if not isinstance(candidates, list) or not 1 <= len(candidates) <= _MAX_CANDIDATES:
        raise ValueError(_NODE)
    value = _RouterCalls(
        candidates=tuple(_binding(item, _MODEL) for item in candidates),
        classifier=_optional(calls["classifier"], _SELECTOR),
        default=_optional(calls["default"], _MODEL),
        synthesizer=_optional(calls["synthesizer"], _SYNTHESIS),
    )
    named = [*value.opened, value.classifier, value.synthesizer]
    present = [item for item in named if item is not None]
    if len(set(present)) != len(present):
        raise ValueError(_NODE)
    return value


def _binding(value: object, pattern: re.Pattern[str]) -> str:
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise ValueError(_NODE)
    return value


def _optional(value: object, pattern: re.Pattern[str]) -> str | None:
    return None if value is None else _binding(value, pattern)


def _node_name(value: object) -> str:
    # WHY the Recipe name rule itself: a name the rebuild would trim or refuse is not a node name.
    from screamingface.recipe import _name

    if _name(value, "router name") != value:
        raise ValueError(_NODE)
    assert isinstance(value, str)  # _name refuses anything else
    return value


def router_final_binding(
    candidate: Expression, topology: _RecipeTopology, calls: Mapping[str, object]
) -> str:
    """Rule 3: the Candidate's result is the node's Router block, and the block ends in its JOIN."""

    binding = topology.binding
    intent = candidate.intent
    if not isinstance(intent, Text) or intent.value != f"${binding}":
        raise ValueError(_RESULT)
    if _block(candidate, binding) is None or block_join(binding) not in calls:
        raise ValueError(_RESULT)
    return binding


def _block(candidate: Expression, binding: str) -> Expression | None:
    blocks = [
        node.value
        for node in candidate.sources
        if isinstance(node, Source) and node.name == binding
    ]
    return blocks[0] if len(blocks) == 1 and isinstance(blocks[0], Expression) else None


def check_router_admit(candidate: Expression, topology: _RecipeTopology) -> dict[str, Any]:
    """Rule 4: the one ADMIT call holds a C2 envelope that agrees with the node; returns it."""

    try:
        envelope = _admitted_envelope(candidate, topology)
        _check_envelope(envelope, topology)
    except (KeyError, TypeError, ValueError, ExecutionError):
        raise ValueError(_DEFINITION) from None
    return envelope


def _admitted_envelope(candidate: Expression, topology: _RecipeTopology) -> dict[str, Any]:
    join = block_join(topology.binding)
    block = _block(candidate, topology.binding)
    if block is None:
        raise ValueError(_DEFINITION)
    admits = [
        node
        for node in block.sources
        if isinstance(node, Source) and isinstance(node.value, RelExpr)
        if node.value.path == ADMIT_ROUTE
    ]
    if len(admits) != 1 or admits[0].name != f"{join}_admit":
        raise ValueError(_DEFINITION)
    call = admits[0].value
    assert isinstance(call, RelExpr)
    # INVARIANT (C4): the envelope is ADMIT's inline intent, never a prepared source.
    if call.params != ((OPERATION_BINDING_PARAM, join),) or not isinstance(call.intent, Text):
        raise ValueError(_DEFINITION)
    text = call.intent.value
    if len(text.encode("utf-8")) > MAX_DEFINITION_BYTES:
        raise ValueError(_DEFINITION)
    envelope = strict_json(text, "Router envelope")
    if not isinstance(envelope, dict) or set(envelope) != set(ENVELOPE_KEYS):
        raise ValueError(_DEFINITION)
    return envelope


def _check_envelope(envelope: dict[str, Any], topology: _RecipeTopology) -> None:
    calls = topology.router
    assert calls is not None
    revision, definition = envelope["revision"], envelope["definition"]
    if (
        envelope["schema"] != ENVELOPE_SCHEMA
        or envelope["revision_scheme"] != REVISION_SCHEME
        or envelope["router"] != block_join(topology.binding)
        or not isinstance(revision, str)
        or _REVISION.fullmatch(revision) is None
        or envelope["calls"] != calls.payload()
    ):
        raise ValueError(_DEFINITION)
    check_definition(definition, "definition")
    synthesizer = definition["synthesizer"]
    if (
        definition["policy"]["type"] != POLICY_TYPE
        or (calls.classifier is not None) != (definition["classifier"]["source"] == "llm")
        or len(calls.candidates) != len(definition["candidates"])
        or (calls.default is None) != (definition["default"] is None)
        or (calls.synthesizer is None) != (synthesizer is None)
        or definition_revision(definition) != revision
        # WHY: this SDK authors no Vote synthesizer, so a stored one cannot rebuild.
        or (synthesizer is not None and synthesizer["kind"] == "vote")
    ):
        raise ValueError(_DEFINITION)


def check_router_select(envelope: Mapping[str, Any]) -> None:
    """Rule 4 has already checked the Model synthesizer; hold its parameters here."""

    definition = envelope["definition"]
    if definition["policy"]["select"] == "all" and (
        definition["synthesizer"]["model"]["params"]
        or (definition["default"] is not None and definition["quorum"] != "all")
    ):
        raise ValueError(_SELECT_ALL)


def checked_router(candidate: Expression, topology: _RecipeTopology) -> Router:
    """Rules 4 and select, then the ``sf.Router`` that ``D`` and the node name describe."""

    envelope = check_router_admit(candidate, topology)
    check_router_select(envelope)
    try:
        return rebuilt_router(envelope["definition"], topology.name)
    except (TypeError, ValueError, ExecutionError):
        # WHY: a checked D this SDK cannot author (a route it refuses) is not one it compiled.
        raise ValueError(_DEFINITION) from None


__all__ = [
    "check_router_admit",
    "check_router_select",
    "checked_router",
    "read_router_node",
    "rebuilt_router",
    "router_below_root",
    "router_final_binding",
]
