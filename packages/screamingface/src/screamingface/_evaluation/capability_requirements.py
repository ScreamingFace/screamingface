"""The Engine capability IDs one submission needs, from its plan and mode (C12).

FEATURE: the capability gate for a standalone sf.Router (Unit 6), and for a sf.SimilarityVote
(OME-2183, contracts C7).
Every submitting path derives its IDs here, so a Recipe evaluation, a linked url4, a replay, a
re-grade and a chat call ask for the same IDs for the same plan. The Engine reader
(``_engine/capabilities.py``) checks them; this module sends no request.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Literal

from url4 import (
    Expression,
    Iteration,
    Node,
    RelExpr,
    RelUrl,
    Source,
    Text,
    Url4Error,
    build,
    walk,
)

from screamingface._evaluation.combine_spec import SIMILARITY_ROUTE
from screamingface._evaluation.router_ir import PREFIX
from screamingface._evaluation.router_topology import _block
from screamingface._evaluation.topology import (
    _has_source,
    _RecipeTopology,
    _RouterBelowRootError,
    _topology_from_expression,
)
from screamingface._operation_bindings import ROUTER_BLOCK
from screamingface.errors import PlanningError

ROUTER = "router-v1"
CLASSIFY_FROZEN_COPY = "classify-frozen-copy-v1"
ROUTER_INPUT_REF = "router-input-ref-v1"
# FEATURE (SyftHub route, PD42): a plan that reads a SyftHub source needs the Engine to run the
# route for a benchmark Candidate (spec D16.6).
SYFTHUB_SOURCE = "syfthub-source-v1"
# INVARIANT: the Engine's SIMILARITY_VOTE_CAPABILITY_ID (config.py); the wire conformance test binds
# the two.
SIMILARITY_VOTE = "similarity-vote-v1"
_ROUTER_ROUTE = PREFIX + "/"


def capabilities_for(
    kinds: Iterable[str],
    *,
    frozen_copy: bool,
    source: bool = False,
    prepared: bool = False,
    operation_kinds: Iterable[str] = (),
) -> frozenset[str]:
    """The IDs a plan of these root Candidate kinds and operation kinds needs; ``frozen_copy`` for
    capture or replay, ``prepared`` when a Router input is stored on the Engine or sent by
    reference (C14).

    INVARIANT (C12): only a Router, a SyftHub source and a similarity call (an operation of the
    kind ``similarity``, OME-2183 C7) need an ID today; every other plan is empty and asks the
    Engine nothing. ``classify-frozen-copy-v1`` and ``router-input-ref-v1`` are never required
    without ``router-v1``, the ID they depend on. A similarity call needs no frozen-copy ID
    (ST-S14): its capture and replay ride the frozen copy of every other call.
    """

    ids: set[str] = set()
    if "router" in set(kinds):
        ids.add(ROUTER)
        if frozen_copy:
            ids.add(CLASSIFY_FROZEN_COPY)
        if prepared:
            ids.add(ROUTER_INPUT_REF)
    if source:
        ids.add(SYFTHUB_SOURCE)
    if "similarity" in set(operation_kinds):
        ids.add(SIMILARITY_VOTE)
    return frozenset(ids)


def chat_capabilities(text: str) -> frozenset[str]:
    """The IDs one chat call of this Candidate url4 text or gateway model id needs.

    An authored Router is found by the Recipe metadata, and a similarity call (OME-2183 C7) by
    its route.
    WHY the Recipe metadata for a Router, not the routes the text calls: an authored Router is
    recognized by the same topology reader the evaluation paths use, so the two cannot disagree.
    Text with no readable metadata is not an authored Router; the Engine stays its authority, as
    for text that does not parse. A chat call is never a frozen-copy replay. A source node anywhere
    in the metadata (a member, a stage or the context of a model) asks for ``syfthub-source-v1``
    (PD42); hand-written URL4 text has no metadata, so it asks nothing for a source (D15). An
    authored Router whose ADMIT carries a prepared definition's reference asks for
    ``router-input-ref-v1`` too (C14).
    WHY the route for a similarity call: the Engine runs the calls, and the evaluation paths find
    the same call by its operation kind ``similarity``. Thus text with no readable metadata still
    asks for ``similarity-vote-v1`` when it calls the route.
    """

    root = _parsed(text)
    if root is None:
        return frozenset()
    topology = _root_topology(root)
    return capabilities_for(
        () if topology is None else (topology.kind,),
        frozen_copy=False,
        source=topology is not None and _has_source(topology),
        prepared=topology is not None and _by_reference(root),
        operation_kinds=_operation_kinds(root),
    )


def _root_topology(root: Expression) -> _RecipeTopology | None:
    try:
        return _topology_from_expression(root)
    except (ValueError, RecursionError):
        return None


def _by_reference(root: Expression) -> bool:
    # WHY lazy: that module imports `screamingface.url4`, whose evaluation readers import this one.
    from screamingface._evaluation.router_reference import holds_reference

    return holds_reference(root)


def check_chat_placement(text: str) -> None:
    """Refuse chat text that runs a sf.Router below the root of its Recipe, with no request.

    FEATURE: the C12 root-only rule on the chat route (Unit 6). Until Unit 7 adds
    router-placement-v1 a Router runs only at the root, and the Engine chat reader would run a
    nested one, so the SDK refuses it before any capability read, chat send or endpoint handoff.
    INVARIANT: text that does not parse, and parseable text with no Router below the root, pass
    unchanged; the Engine stays their authority.
    """

    if _router_below_root(text) is not None:
        raise PlanningError(
            "The chat route cannot run a sf.Router below the root of a recipe: "
            "a sf.Router runs only at the root",
            code="recipe_not_supported",
            permanent=True,
            hint="Use the sf.Router as the whole recipe.",
        )


def _router_below_root(text: str) -> Literal["metadata", "executable"] | None:
    """The rule that finds a Router below the root: the Recipe metadata, else the calls.

    WHY two rules: the metadata names an authored Router wherever it sits, and the closed topology
    reader already refuses one below the root; the Engine runs the calls whatever the metadata
    says, so a stripped or forged block is found by the routes it calls.
    """

    root = _parsed(text)
    if root is None:
        return None
    try:
        topology = _topology_from_expression(root)
        proved_subset = topology.router is not None and topology.router.synthesizer is not None
        if proved_subset:
            from screamingface.url4 import _decode_candidate

            # WHY: a proved root Model subset owns the panel's OPEN and FLOOR calls. Topology
            # alone cannot tell a supported subset from a forged panel or a held Router mode.
            _decode_candidate(text)
    except _RouterBelowRootError:
        return "metadata"
    except (PlanningError, ValueError, RecursionError):
        # WHY: any other metadata refusal says nothing on placement; inspect the calls.
        proved_subset = False
    return "executable" if not proved_subset and _router_call_below_root(root) else None


def _router_call_below_root(root: Expression) -> bool:
    own = _root_router_calls(root)
    try:
        return any(_router_call(node) and id(node) not in own for node in _executable(root))
    except RecursionError:
        return False  # WHY: as for text that does not parse, the Engine stays the authority.


def _root_router_calls(root: Expression) -> frozenset[int]:
    # WHY the rule 3 lookup: a root Router's own operations are the direct sources of the one
    # block its result names; a Router call anywhere else runs a Router below the root.
    intent = root.intent
    if not isinstance(intent, Text) or not intent.value.startswith("$"):
        return frozenset()
    binding = intent.value[1:]
    block = _block(root, binding) if ROUTER_BLOCK.fullmatch(binding) else None
    if block is None:
        return frozenset()
    return frozenset(id(node.value) for node in block.sources if isinstance(node, Source))


def _operation_kinds(root: Expression) -> tuple[str, ...]:
    try:
        return ("similarity",) if any(map(_similarity_call, _executable(root))) else ()
    except RecursionError:
        return ()  # WHY: as for text that does not parse, the Engine stays the authority.


def _similarity_call(node: Node) -> bool:
    if isinstance(node, RelExpr):
        return node.path == SIMILARITY_ROUTE
    return isinstance(node, RelUrl) and node.value.startswith(SIMILARITY_ROUTE)


def _router_call(node: Node) -> bool:
    if isinstance(node, RelExpr):
        return node.path.startswith(_ROUTER_ROUTE)
    return isinstance(node, RelUrl) and node.value.startswith(_ROUTER_ROUTE)


def _executable(node: Node) -> Iterator[Node]:
    """Static nodes plus the iterate bodies and nested Recipes they carry, as the Engine runs them.

    WHY not the evaluation walker (``url4._executable_nodes``): it refuses a body that does not
    parse, while the chat route re-parses each body per row at run time, so the other bodies
    still run; a carrier that does not parse is skipped here, as the Engine reader skips it.
    """

    for item in walk(node):
        yield item
        carried = _carried(item)
        if carried is not None:
            yield from _executable(carried)


def _carried(node: Node) -> Node | None:
    # WHY lazy: that module imports the evaluation readers, which import this one.
    from screamingface.url4 import _NESTED_RECIPE_ROUTES

    if isinstance(node, Iteration):
        text = f"({node.body})!{node.intent}" if node.intent else f"({node.body})"
    elif (
        isinstance(node, RelExpr)
        and node.path in _NESTED_RECIPE_ROUTES
        and isinstance(node.intent, Text)
    ):
        text = node.intent.value
    else:
        return None
    try:
        return build(text)
    except Url4Error:
        return None


def _parsed(text: str) -> Expression | None:
    # WHY "(" first: the chat rule of the Engine; any other text is a gateway model id.
    try:
        root = build(text) if text.lstrip().startswith("(") else None
    except (Url4Error, RecursionError):
        return None
    return root if isinstance(root, Expression) else None


__all__ = [
    "CLASSIFY_FROZEN_COPY",
    "ROUTER",
    "ROUTER_INPUT_REF",
    "SIMILARITY_VOTE",
    "SYFTHUB_SOURCE",
    "capabilities_for",
    "chat_capabilities",
    "check_chat_placement",
]
