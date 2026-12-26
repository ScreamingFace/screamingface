"""The Engine capability IDs one submission needs, from its plan and mode (C12).

FEATURE: the capability gate for a standalone sf.Router (Unit 6).
Every submitting path derives its IDs here, so a Recipe evaluation, a linked url4, a replay, a
re-grade and a chat call ask for the same IDs for the same plan. The Engine reader
(``_engine/capabilities.py``) checks them; this module sends no request.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import TYPE_CHECKING, Literal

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

from screamingface._evaluation.branch import _eager_references
from screamingface._evaluation.router_ir import PREFIX
from screamingface._evaluation.router_places import has_placed_router, places_router
from screamingface._evaluation.router_topology import _block
from screamingface._evaluation.topology import (
    _has_source,
    _RecipeTopology,
    _RouterBelowRootError,
    _topology_from_expression,
)
from screamingface._operation_bindings import ROUTER_BLOCK
from screamingface.errors import PlanningError

if TYPE_CHECKING:
    from screamingface._evaluation.model import Candidate

ROUTER = "router-v1"
CLASSIFY_FROZEN_COPY = "classify-frozen-copy-v1"
ROUTER_INPUT_REF = "router-input-ref-v1"
# C12: a Router that is not the root: a direct member of the root Fusion, a Gate's decision, the
# last stage of a Pipeline, a whole branch of a Gate, or a tier of a Cascade. A root Router under a
# sf.WithBudget needs it too (`_has_budget`).
ROUTER_PLACEMENT = "router-placement-v1"
# FEATURE (SyftHub route, PD42): a plan that reads a SyftHub source needs the Engine to run the
# route for a benchmark Candidate (spec D16.6).
SYFTHUB_SOURCE = "syfthub-source-v1"
_ROUTER_ROUTE = PREFIX + "/"


def capabilities_for(
    kinds: Iterable[str],
    *,
    frozen_copy: bool,
    source: bool = False,
    prepared: bool = False,
    placed: bool = False,
) -> frozenset[str]:
    """The IDs a plan of these root Candidate kinds needs; ``frozen_copy`` for capture or replay,
    ``prepared`` when a Router input is stored on the Engine or sent by reference (C14), and
    ``placed`` when a Router is below the root (``router_places``) or under a sf.WithBudget.

    INVARIANT (C12): only a Router and a SyftHub source need an ID today; every other plan is empty
    and asks the Engine nothing. ``classify-frozen-copy-v1``, ``router-input-ref-v1`` and
    ``router-placement-v1`` are never required without ``router-v1``, the ID they depend on.
    """

    ids: set[str] = set()
    if placed:
        ids.add(ROUTER_PLACEMENT)
    if placed or "router" in set(kinds):
        ids.add(ROUTER)
        if frozen_copy:
            ids.add(CLASSIFY_FROZEN_COPY)
        if prepared:
            ids.add(ROUTER_INPUT_REF)
    if source:
        ids.add(SYFTHUB_SOURCE)
    return frozenset(ids)


def chat_capabilities(text: str) -> frozenset[str]:
    """The IDs one chat call of this Candidate url4 text or gateway model id needs.

    WHY the Recipe metadata, not the routes the text calls: an authored Router is recognized by
    the same topology reader the evaluation paths use, so the two cannot disagree. Text with no
    readable metadata is not an authored Router; the Engine stays its authority, as for text that
    does not parse. A chat call is never a frozen-copy replay. A source node anywhere in the
    metadata (a member, a stage or the context of a model) asks for ``syfthub-source-v1`` (PD42);
    hand-written URL4 text has no metadata, so it asks nothing (D15). An authored Router whose
    ADMIT carries a prepared definition's reference asks for ``router-input-ref-v1`` too (C14).
    """

    root = _parsed(text)
    if root is None:
        return frozenset()
    topology = _root_topology(root)
    if topology is None:
        return frozenset()
    return capabilities_for(
        (topology.kind,),
        frozen_copy=False,
        source=_has_source(topology),
        prepared=_by_reference(root),
        placed=has_placed_router(topology) or (topology.kind == "router" and _has_budget(root)),
    )


def needs_placement(candidate: Candidate) -> bool:
    """Whether a compiled or decoded Candidate needs ``router-placement-v1``: a Router below its
    root, or a root Router under a sf.WithBudget."""

    if candidate.kind != "router":
        return places_router(candidate)
    # WHY lazy: `screamingface.url4` imports the evaluation readers, which import this module.
    from screamingface.url4 import _candidate_expression

    return _has_budget(_candidate_expression(build(candidate.url4))[0])


def _has_budget(root: Expression) -> bool:
    """Whether the Recipe is under a sf.WithBudget.

    INVARIANT (C12): the Engine takes a Router for the root only when the Candidate is its block
    and an inert description. The budget is one more source, so the Engine asks for the placement
    ID even at the root, and an Engine without it must be refused before a Run exists.
    """

    # WHY lazy: as in `needs_placement`.
    from screamingface.url4 import _budget_source

    return _budget_source(root) is not None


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

    FEATURE: the C12 root-only rule on the chat route. Chat runs a Router only at the root, a
    member of a root Fusion included, and the Engine chat reader would run a nested one, so the SDK
    refuses it before any capability read, chat send or endpoint handoff.
    INVARIANT: text that does not parse, and parseable text with no Router below the root, pass
    unchanged; the Engine stays their authority.
    """

    if _router_below_root(text) is not None:
        raise below_root_refused()


def below_root_refused() -> PlanningError:
    """The one chat refusal of a Router below the root, for URL4 text and an authored recipe."""

    return PlanningError(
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
    proved_subset = False
    try:
        topology = _topology_from_expression(root)
        # WHY before any call check: the reader accepts a placed Router, and chat runs none.
        member = has_placed_router(topology)
        if topology.router is not None and topology.router.synthesizer is not None:
            from screamingface.url4 import _decode_candidate

            # WHY: a proved root Model subset owns the panel's OPEN and FLOOR calls. Topology
            # alone cannot tell a supported subset from a forged panel or a held Router mode.
            _decode_candidate(text)
            proved_subset = True
    except _RouterBelowRootError:
        member = True
    except (PlanningError, ValueError, RecursionError):
        # WHY: any other metadata refusal says nothing on placement; inspect the calls.
        member = False
    if member:
        return "metadata"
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
    # INVARIANT: a Router that ends a Pipeline is named by the result too, but its block reads the
    # stage before it, another source of the Candidate; a root Router reads only the Case input.
    if block is None or not _source_names(root).isdisjoint(_eager_references(block)):
        return frozenset()
    return frozenset(id(node.value) for node in block.sources if isinstance(node, Source))


def _source_names(root: Expression) -> frozenset[str]:
    return frozenset(
        node.name for node in root.sources if isinstance(node, Source) and node.name is not None
    )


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
    "ROUTER_PLACEMENT",
    "below_root_refused",
    "capabilities_for",
    "chat_capabilities",
    "check_chat_placement",
    "needs_placement",
]
