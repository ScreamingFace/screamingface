"""How one raw start uses Routers, read before its admission with no I/O (C12, C15, C18, C19).

FEATURE: Router placement. ``POST /runs`` and the root ``GET /?q=`` take URL4 from any caller; this
reading is what each checks against the capabilities the Engine advertises. It names a use, not a
capability: the control plane maps one to the other.
WHY the run's own scan: the prepared inputs and the Router limits come from its one report, as the
run reads them. Only the use can need the start read again, at most twice.
INVARIANT: only a whole read proves a start free of Routers. One that runs a recipe this reading
does not have is a placement; one that can hold a Router and has a part url4 cannot read, or an
ADMIT its run would not count, is refused. Neither is ever `RouterUse.NONE`.
NOTE: a Benchmark step given only the Candidate is read as one that answers with it, as MedXpert's
does. In another answer the run's frozen declarations refuse a Router, but not a C19 mark.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Final

from screamingface_engine.benchmarks.contract import CANDIDATE_BINDING, CANDIDATE_ROUTE
from screamingface_engine.job_env import spells_router
from screamingface_engine.world.branch import KEYWORDS_ROUTE
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.gateway_endpoints import (
    _DECLARATION_EVALUATORS,
    _carriers,
    _only_source,
    _refers_to,
    _sole_call,
    inspect_router_declarations,
    is_router_block,
    prepared_get_sources,
    prepared_root_sources,
)
from screamingface_engine.world.prepared_marker import EXPRESSION_INTENT_ROUTES
from screamingface_engine.world.recipe_routes import (
    BENCHMARK_ROUTES,
    could_be_recipe_route,
    is_model_route,
    is_node_address,
    is_recipe_address,
    stated_recipe,
)
from screamingface_engine.world.router_definition_set import Declaration
from screamingface_engine.world.router_prepared_input import SourceBinding
from screamingface_engine.world.router_spec_ref import selects_one
from screamingface_engine.world.router_steps import (
    ROUTER_ADMIT_ROUTE,
    ROUTER_ANSWER_ROUTE,
    ROUTER_CLASSIFY_ROUTE,
    ROUTER_DECIDE_ROUTE,
    ROUTER_JOIN_ROUTE,
    ROUTER_OPEN_ROUTE,
    ROUTER_QUESTION_ROUTE,
)
from url4.core.at_most_one import is_at_most_one
from url4.core.errors import Url4Error
from url4.core.nodes import Expression, Iteration, Node, RelExpr, Source, StructObject, Text, VarRef
from url4.core.parser import build
from url4.dag import DagNode
from url4.dag import nodes as dag
from url4.dag.compiler import LoweringRegistry, default_registry
from url4.dag.execution_carriers import (
    DynamicCall,
    ExecutionCarrierReport,
    StaticCall,
    inspect_execution_carriers,
)

ROUTER_START_UNREADABLE: Final = "the sf.Router calls of this request cannot all be read"
"""The one message of a start that can hold a Router and cannot be read whole."""

_DESCRIPTION: Final = "_sf_recipe"
"""The source a Client puts its own description of the Recipe in: literal text no step reads."""
_SCORES: Final = "_scores"
_STEPS: Final[Mapping[str, str]] = {
    "": ROUTER_JOIN_ROUTE,
    "_admit": ROUTER_ADMIT_ROUTE,
    "_decide": ROUTER_DECIDE_ROUTE,
    _SCORES: ROUTER_CLASSIFY_ROUTE,
}
"""The one route of each step a block holds once, by its name after the binding (C4)."""
_OPEN_SLOT: Final = re.compile(r"_open_(s|d|c[0-9]+)")
_BRANCH_SLOT: Final = re.compile(r"_(sel|d|c[0-9]+)")

_IDLE = (Text, VarRef, StructObject)
"""The values that make no call: literal text, a read of another source, and a record of both."""

# WHY a list of what makes no answer: the value of every other node, known or new, is one that only
# the run has. A group's own value (ProcessNode) holds what its sources state, so it is not read as
# empty: the scan leaves what is built from it unread.
_WITHOUT_ANSWER = (
    dag.BarrierNode,
    dag.BindingNode,
    dag.ExpandNode,
    dag.GatherNode,
    dag.GuardNode,
    dag.InlineCollectionNode,
    dag.JoinNode,
    dag.LazyExprNode,
    dag.ProcessNode,
    dag.StructNode,
    dag.TextNode,
)
_FETCHES = (dag.WebFetchNode, dag.RemoteFetchNode, dag.HoldingsNode)
"""The work that is no call, so that no report lists it."""

# What url4 raises for a text it cannot read; RecursionError is a source nested too deep.
_UNREADABLE = (Url4Error, ValueError, RecursionError)

type _Call = StaticCall | DynamicCall


class RouterUse(Enum):
    """What a start asks of the Engine's Routers."""

    NONE = "none"
    """No Router call and no C19 mark."""
    ROOT = "root"
    """One Router and nothing beside it: a C15 root, a C13 answer, or a Benchmark of such a root."""
    PLACED = "placed"
    """Any other Router call, a C19 mark (a Fusion can hold one), or a recipe only the run knows."""


@dataclass(frozen=True, slots=True)
class StartReading:
    """One start's prepared inputs, None when it holds none, and its use of Routers."""

    sources: tuple[SourceBinding, ...] | None
    use: RouterUse


@dataclass(slots=True)
class _Seen:
    """What one scan compiles that its report does not list."""

    marked: bool = False
    fetches: bool = False
    built: list[str] = field(default_factory=list)
    """Each address with a reference in it, of a scan that reads answers as empty."""


def read_start(url4: str, *, marked: bool, question: bool, chat: bool = False) -> StartReading:
    """Read ``url4``. A ``marked`` start must hold a prepared input; ``question`` is
    `prepared_get_sources`'s own. A ``chat`` recipe reads the messages as its ``$input``, which only
    the run knows: a recipe or an address made of them can be a Router's.

    Raises:
        RouterLimitError: ``router_definition_invalid``, for the start's Router limits (C16).
        RunnerRequestError: ``invalid_request``, permanent: the start cannot be read whole.
    """
    seen = _Seen()
    try:
        report = _carriers(url4, chat=chat, registry=_reader(seen))
    except _UNREADABLE:
        raise _unreadable() from None
    read = prepared_get_sources if marked else prepared_root_sources
    sources = read(url4, question=question, report=report)
    return StartReading(sources, _use(url4, report, seen, chat=chat))


def _reader(seen: _Seen, *, again: bool = False, answers: bool = False) -> LoweringRegistry:
    """url4's own lowering, which notes in ``seen`` what it compiles. ``again`` reads each
    `_is_candidate_step` as the Candidate, and ``answers`` each answer as an empty text.

    WHY at lowering: url4 compiles only what can run, so a mark a prompt quotes is never seen.
    """
    reader = default_registry()
    plain = reader.lower

    # WHY the method and not a registered `Source` lowerer: a call's context is a text url4 parses
    # only as it lowers the call, so the reader itself must lower every nested part.
    def lower(node: Node, edges: Mapping[str, DagNode]) -> DagNode:
        seen.marked |= isinstance(node, Source) and is_at_most_one(node.annotations)
        made = plain(
            Text(f"${CANDIDATE_BINDING}") if again and _is_candidate_step(node) else node, edges
        )
        seen.fetches |= isinstance(made, _FETCHES)
        if not answers or isinstance(made, _WITHOUT_ANSWER):
            return made
        if isinstance(made, dag.RelUrlNode) and "$" in made.path:
            seen.built.append(made.path)
        # The scan reads the call, a dependency of the text, and then the text as its value.
        return dag.TextNode("", {"bind:answer": made})

    reader.lower = lower
    return reader


def _is_candidate_step(node: Node) -> bool:
    """Whether ``node`` is a Benchmark step given the Candidate and nothing else."""
    return (
        isinstance(node, RelExpr)
        and node.path.startswith(BENCHMARK_ROUTES)
        and node.path != CANDIDATE_ROUTE
        and (node.context, node.intent) == (f"${CANDIDATE_BINDING}", Text(""))
    )


def _use(url4: str, report: ExecutionCarrierReport, seen: _Seen, *, chat: bool) -> RouterUse:
    # WHY the report and never the text alone: a start can build a route or a mark from parts that
    # do not spell it, and url4 reads what they make.
    if report.root_malformed or report.malformed_carriers:
        raise _unreadable()
    calls = _calls(report)
    declared = inspect_router_declarations(url4, chat=chat, report=report).by_binding
    _refuse_uncounted(calls, declared)
    placed = seen.marked or any(_hides_recipe(call) and not _reads_ordinary(call) for call in calls)
    if any(map(_has_unread_recipe, calls)):
        calls, found = _again(url4, chat=chat)
        placed |= found
    if any(call.path is None or _has_unread_recipe(call) for call in calls):
        calls, found = _again(url4, answers=True, chat=chat)
        placed |= found
        _refuse_uncounted(calls, declared)
    if not (placed or any(spells_router(call.path or "") for call in calls)):
        return RouterUse.NONE
    # WHY no fetch beside a root: it is work of the start that is not its Router's.
    if placed or seen.fetches or len(declared) != 1:
        return RouterUse.PLACED
    [router] = declared.values()
    return RouterUse.ROOT if _is_recipe_root(url4, calls, router) else RouterUse.PLACED


def _calls(report: ExecutionCarrierReport) -> list[_Call]:
    return [entry for entry in report.entries if isinstance(entry, StaticCall | DynamicCall)]


def _has_unread_recipe(call: _Call) -> bool:
    """Whether ``call`` is given a recipe that the scan leaves unread: only the run knows it all."""
    return isinstance(call, DynamicCall) and call.path in EXPRESSION_INTENT_ROUTES


def _hides_recipe(call: _Call) -> bool:
    """Whether ``call`` runs a recipe that no scan reads: one of the node's own address, or one in
    the query of a read by address, which a scan reports as a path with no intent."""
    path = call.path or ""
    by_address = isinstance(call, StaticCall) and call.final_intent is None
    return is_node_address(path) or (by_address and is_recipe_address(path))


def _reads_ordinary(call: _Call) -> bool:
    """Whether ``call`` reads the node's own address for a whole recipe that needs no Router.

    WHY one level: a recipe that reads such an address too is a placement, so each is scanned once.
    """
    by_address = isinstance(call, StaticCall) and call.final_intent is None
    recipe = stated_recipe(call.path or "") if by_address else None
    calls, found = ([], True) if recipe is None else _again(recipe)
    return not (found or any(c.path is None or spells_router(c.path) for c in calls))


def _again(url4: str, *, answers: bool = False, chat: bool = False) -> tuple[list[_Call], bool]:
    """The calls of ``url4`` read with each step given only the Candidate as that Candidate, and
    whether that reading finds a C19 mark or a part that could run a Router.

    WHY ``answers``, which also reads every answer of the run as empty: url4 leaves a call unread
    when one answer is in it, however much of it the start itself states. An address is judged by
    what it states before its first reference, not by this reading: an answer can complete it.
    """
    seen = _Seen()
    try:
        # WHY the run's own evaluators: what they give a recipe, as its `$input`, is not known here.
        reader = _reader(seen, again=True, answers=answers)
        report = inspect_execution_carriers(
            url4,
            evaluator_routes=_DECLARATION_EVALUATORS,
            dynamic_env=("input",) if chat else (),
            registry=reader,
        )
    except _UNREADABLE:
        raise _unreadable() from None
    calls = _calls(report)
    unread = bool(report.malformed_carriers) or any(map(_has_unread_recipe, calls))
    hidden = any(map(_hides_recipe, calls)) or any(map(could_be_recipe_route, seen.built))
    # A `dynamic_path` is one of ``built``: another call with no address is one nothing here reads.
    unknown = any(call.path is None and call.cause != "dynamic_path" for call in calls)
    return calls, seen.marked or unread or hidden or unknown


def _refuse_uncounted(calls: Sequence[_Call], declared: Mapping[str, Declaration]) -> None:
    """Refuse an ADMIT that no declaration holds: its run counts no Router for it.

    WHY no intent compare: the freeze refuses a counted ADMIT whose intent is not its binding's."""
    for call in calls:
        if call.path == ROUTER_ADMIT_ROUTE:
            params = dict(call.params) if len(call.params) == 1 else {}
            has_spec = isinstance(call, StaticCall) and call.final_intent is not None
            if not has_spec or params.get("binding") not in declared:
                raise _unreadable()


def _is_recipe_root(url4: str, calls: Sequence[_Call], declaration: Declaration) -> bool:
    """Whether the start is exactly one of the three that run one Router as a root: its C15 root,
    its C13 answer, or a Benchmark linked to that C15 root (`link_candidate`).

    INVARIANT: a list of what may stand, never of what may not, down to each source of the block:
    any other source or call beside or inside the Router is a placement.
    """
    if not selects_one(declaration.exact_intent.decode()):
        return False
    binding = declaration.binding
    # The calls the start makes itself, outside every recipe it hands to a route.
    own = [call for call in calls if call.provenance.evaluator_path is None]
    answer = _sole_call(url4, ROUTER_ANSWER_ROUTE)
    if answer is not None:
        return _is_answer(answer.context, own, binding)
    root = _parsed(url4)
    return _is_root(root, binding) or _is_linked(root, own, binding)


def _is_answer(question: str | None, own: Sequence[_Call], binding: str) -> bool:
    """Whether a sole C13 answer runs the block for a ``question`` that is no work: its literal
    document, or the read of the prepared one."""
    match [call for call in own if call.path == ROUTER_ANSWER_ROUTE]:
        case [StaticCall(final_intent=block)]:
            asked = _is_idle(question) or _sole_call(question, ROUTER_QUESTION_ROUTE) is not None
            return asked and _is_block(_parsed(block), binding)
        case _:
            return False


def _is_linked(root: Node | None, own: Sequence[_Call], binding: str) -> bool:
    """Whether ``root`` binds the root recipe beside a protocol, as `link_candidate` does, whose
    ``own`` calls are Benchmark steps that run no other Candidate."""
    bound = _only_source(root, CANDIDATE_BINDING) if isinstance(root, Expression) else None
    recipe = bound.value.replace("$$", "$") if isinstance(bound, Text) else None
    return (
        _is_root(_parsed(recipe), binding)
        and all((call.path or "").startswith(BENCHMARK_ROUTES) for call in own)
        and all(
            isinstance(call, StaticCall) and call.final_intent == recipe
            for call in own
            if call.path == CANDIDATE_ROUTE
        )
    )


def _is_root(root: Node | None, binding: str) -> bool:
    """Whether ``root`` is the block and its own result, beside at most the Client's inert Recipe
    description: a recipe with work before or after the block is not."""
    block = f"{binding}_block"
    if not isinstance(root, Expression) or not _refers_to(root.intent, block):
        return False
    parts = _bound(root)
    description = parts.pop(_DESCRIPTION, Text(""))
    return [*parts] == [block] and _is_literal(description) and _is_block(parts[block], binding)


def _is_block(block: Node | None, binding: str) -> bool:
    """Whether ``block`` is Router ``binding``'s C4 block for one selected candidate: its steps,
    each under its own name, and values that make no call."""
    if not isinstance(block, Expression) or not is_router_block(block, binding):
        return False
    parts = _bound(block)
    classifiers = {f"{binding}_scores", f"{binding}_sel"} & parts.keys()
    return len(classifiers) == 1 and all(
        _is_step(name.removeprefix(binding), value, binding)
        if name == binding or name.startswith(f"{binding}_")
        else isinstance(value, _IDLE)
        for name, value in parts.items()
    )


def _bound(expression: Expression) -> dict[str, Node]:
    """The sources of ``expression`` by name; none when one has no name of its own or anything
    but weight 0, or when the expression itself has a param."""
    plain = {
        source.name: source.value
        for source in expression.sources
        if isinstance(source, Source)
        and source.name is not None
        and source == Source(source.value, source.name, 0.0)
    }
    whole = len(plain) == len(expression.sources)
    return plain if whole and not (expression.params or expression.broadcast) else {}


def _is_step(slot: str, value: Node, binding: str) -> bool:
    """Whether ``value`` is the step that the block holds under ``slot``, its name after the
    binding: one call of its own route, or the branch its own OPEN guards."""
    if isinstance(value, Iteration):
        return _is_branch(slot, value, binding)
    if not isinstance(value, RelExpr) or not isinstance(value.intent, Text):
        return False
    word = _OPEN_SLOT.fullmatch(slot)
    if word is not None:
        opens = {"s": "classify", "d": "default"}.get(word[1], word[1])
        step = (ROUTER_OPEN_ROUTE, ()) if value.intent.value == opens else None
    else:
        params = (("binding", binding),) if slot != _SCORES else ()
        step = (_STEPS.get(slot), params)
    return (value.path, value.params) == step and _is_idle(value.context)


def _is_branch(slot: str, branch: Iteration, binding: str) -> bool:
    """Whether ``branch`` runs one call, a Model's or a selector's, once its own OPEN opens it, for
    the question that ADMIT passes on and no answer of another step."""
    named = _BRANCH_SLOT.fullmatch(slot)
    body = _parsed(f"({branch.body})!{branch.intent}")
    if named is None or not isinstance(body, Expression):
        return False
    opener = VarRef(f"{binding}_open_{'s' if named[1] == 'sel' else named[1]}")
    match list(_bound(body).items()):
        case [(name, RelExpr(path=path, context=context, intent=Text() as intent))]:
            called = is_model_route(path) or (slot == "_sel" and path == KEYWORDS_ROUTE)
            asked = context == f"${binding}_admit.input" and _is_literal(intent)
            opened = branch.collection == opener and _refers_to(body.intent, name)
            return called and asked and opened
        case _:
            return False


def _is_idle(context: str | None) -> bool:
    """Whether a call's ``context`` only states or reads values: no call and no fetch in it."""
    parsed = _parsed(f"({context or "''"})!''")
    return isinstance(parsed, Expression) and all(
        isinstance(part.value if isinstance(part, Source) else part, _IDLE)
        for part in parsed.sources
    )


def _is_literal(value: Node) -> bool:
    """Whether ``value`` is text that reads no other source."""
    if not isinstance(value, Text | StructObject):
        return False
    text = value.value if isinstance(value, Text) else value.raw
    return "$" not in text.replace("$$", "")


def _parsed(text: str | None) -> Node | None:
    try:
        return build(text or "")
    except _UNREADABLE:
        return None


def _unreadable() -> RunnerRequestError:
    return RunnerRequestError(ROUTER_START_UNREADABLE, code="invalid_request", permanent=True)


__all__ = ["ROUTER_START_UNREADABLE", "RouterUse", "StartReading", "read_start"]
