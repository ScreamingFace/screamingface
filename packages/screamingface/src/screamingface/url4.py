"""A first-class, string-compatible ScreamingFace URL4 value."""

from __future__ import annotations

import contextlib
import json
import math
import re
import warnings
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, cast

from url4 import (
    Binding,
    Expression,
    Iteration,
    Node,
    RelExpr,
    RelUrl,
    Source,
    Text,
    Url4Error,
    build,
    render,
    walk,
)
from url4.core.nodes import children

from screamingface import _candidate_policy
from screamingface import reducer as reducer_module
from screamingface._benchmark_identity import benchmark_id as _flat_benchmark_id
from screamingface._evaluation.branch import JOIN_ROUTE
from screamingface._evaluation.combine_spec import (
    COMBINE_MODEL,
    decode_combine_spec,
    spec_operator_pairs,
)
from screamingface._evaluation.operators import Stage, _OperatorCatalog
from screamingface._evaluation.policy import role_default_prompt
from screamingface._evaluation.reducer_signals import _ProjectionReducer
from screamingface._evaluation.router_decision import (
    call_dependencies,
    checked_decisions,
    rows_name_routers,
    scoped_nodes,
)
from screamingface._evaluation.router_ir import JOIN_MODEL as _ROUTER_JOIN_MODEL
from screamingface._evaluation.router_member import (
    checked_member_routers,
    slot_dependencies,
)
from screamingface._evaluation.router_places import routers_with_position
from screamingface._evaluation.router_stored import with_reference_carriers
from screamingface._evaluation.router_topology import (
    _DEFINITION as _ROUTER_DEFINITION,
)
from screamingface._evaluation.router_topology import (
    checked_router,
    router_final_binding,
    router_vote_call,
)
from screamingface._evaluation.topology import (
    _SIGNAL_ROLES,
    _has_gate,
    _has_source,
    _RecipeTopology,
    _SignalTopology,
    _topology_bindings,
    _topology_from_expression,
    _writer_key,
)
from screamingface._operation_bindings import (
    FINAL_BINDING,
    GATE_BLOCK,
    GATE_BLOCK_NAME,
    OPERATION_BINDING,
    OPERATION_BINDING_PARAM,
    REFERENCE_END,
    ROUTER_BLOCK,
    SOURCE_BINDING,
    SOURCE_BINDING_NAME,
    block_join,
)
from screamingface._signals import JUDGE_SIGNAL
from screamingface.blocks import ReduceNode
from screamingface.reducer import (
    _JUDGE_CALL_KEYS,
    _JUDGE_KEY,
    _NARROW_SELECTS,
    Reducer,
    _ModelSignal,
    _narrowed,
    _op_name,
)
from screamingface.signal_sources import (
    SignalSource,
    declared_from_spec,
    injected_member_params,
)
from screamingface.warnings import DuplicateMembersWarning, JudgeWriterWarning

if TYPE_CHECKING:
    from screamingface._evaluation.benchmark import _CheckSurface
    from screamingface.combine_evidence import GateCmp
    from screamingface.model import Model
    from screamingface.recipe import Recipe
    from screamingface.source import DataSource, _Request

_BINDING = OPERATION_BINDING
# A quorum panel (OME-1557) gathers member results; it is a reference, never an operation. So is
# a nested Fusion's bound context (OME-1741, `context_N`), expanded by `context_references`.
# INVARIANT (C15): url4's scanner reads `$$` as one literal dollar, left to right, before any
# reference, so the escape comes first here too and `$$router_7` names nothing. It reads a name
# as an ASCII identifier, so the scan is ASCII (`\d` is 0-9) while `_BINDING` keeps its grammar.
# PD38: a source call (`source_N`) is a dependency too; it is not an operation binding.
_REFERENCE = re.compile(
    r"\$\$|"
    rf"\$({OPERATION_BINDING.pattern.strip('^$')}|panel_\d+|context_\d+|{GATE_BLOCK_NAME}"
    rf"|{SOURCE_BINDING_NAME}){REFERENCE_END}",
    re.ASCII,
)
_BENCHMARK_ROUTE = re.compile(
    r"/benchmarks/([A-Za-z0-9._~/-]+?)/"
    r"(?:cases|tasks|aggregate|criterion-verdict|criterion-evaluation|case-evaluation)\b"
)
_INTEGER = re.compile(r"-?(?:0|[1-9]\d*)")
_FLOAT = re.compile(r"-?(?:(?:0|[1-9]\d*)\.\d+|(?:0|[1-9]\d*)[eE][+-]?\d+)")
_NESTED_RECIPE_ROUTES = frozenset(
    {
        "/ensemble/corrective/v1/member",
        "/ensemble/corrective/v1/role",
    }
)
_DEFAULT_CORRECTIVE_ROUNDS = 3
_MODEL_CALLS = "URL4 Candidate Recipe topology does not match its model calls"
_METADATA = "URL4 Candidate does not match its Recipe metadata"
# The optional spec keys whose url4 must recompile byte for byte (see ``_validate_topology``).
_PROVED_SPEC_KEYS = frozenset({"signals", "narrow", "gate"})
# E4c: the model name of a Gate's JOIN call (``gate_N``).
_JOIN_MODEL = JOIN_ROUTE.removeprefix("/")
# WHY the optional sources tail: the combine context is {input, outputs or panel, samples,
# signals, sources} (E4b part 7 writes `samples` before `signals`), and `signals` holds only
# '$judge_N'/'$writer_N' values (no braces), so the first `}` ends it.
_CONTEXT_SIGNALS = re.compile(r"signals: \{([^{}]*)\}(?:, sources: \{.*\})?\}\Z", re.DOTALL)
_SIGNAL_KEY = re.compile(r"([A-Za-z0-9_]+): '")
# A call that reads a quorum Fusion's broadcast panel (OME-1289 unit 13).
_PANEL_CONTEXT = re.compile(r"\bpanel: '\$panel_\d+'")


class Url4(str):
    """An immutable URL4 expression that can produce an editable Python fork."""

    def __new__(cls, value: str) -> Url4:
        if not isinstance(value, str):
            raise TypeError("URL4 must be a string")
        if not value.strip():
            raise ValueError("URL4 must be a non-empty string")
        return super().__new__(cls, value)

    def to_python(self) -> str:
        """Return editable ScreamingFace Python for a compiled Candidate or Evaluation."""

        return _to_python(self)


@dataclass(frozen=True, slots=True)
class _Call:
    binding: str
    model: str
    dependencies: tuple[str, ...]
    context: str
    prompt: str
    params: tuple[tuple[str, str], ...]
    raw_intent: str


@dataclass(frozen=True, slots=True)
class _DecodedCandidate:
    """A checked url4: its root, its Candidate expression, its calls and its Recipe topology."""

    root: Node
    candidate: Expression
    linked: bool
    calls: dict[str, _Call]
    topology: _RecipeTopology


def _decode_candidate(
    value: str, *, router_definitions: Sequence[Mapping[str, object]] = ()
) -> _DecodedCandidate:
    """Decode and check a url4: the ONE decode path of ``to_python`` and the new-surface rebuild
    (``S/_surface/rebuild.py``).

    ``router_definitions``: the trusted rows of the stored result this url4 came from (C15).
    INVARIANT: only a caller that read them from a stored result passes them; every other
    reader passes none, so a prepared Router stays refused (bare url4).
    """

    try:
        root = build(value)
    except Url4Error as exc:
        raise ValueError(f"URL4 must be valid URL4: {exc}") from exc
    candidate, linked = _candidate_expression(root)
    calls = _calls(candidate)
    topology = _topology_from_expression(candidate)
    # C15 rules 3 and 3f: the result of a Router, or of a Pipeline that ends in one, is the Router's
    # block, which FINAL_BINDING does not name.
    final = (
        router_final_binding(candidate, topology, calls)
        if ROUTER_BLOCK.fullmatch(topology.binding)
        else _final_binding(candidate, calls, topology)
    )
    topology = _validate_topology(
        candidate, topology, calls, final, router_definitions=router_definitions
    )
    return _DecodedCandidate(root, candidate, linked, calls, topology)


def _to_python(value: str) -> str:
    # WHY lazy: the rebuild imports the recipe surface, which imports the compiler and this module
    from screamingface._surface.rebuild import rebuild_decoded
    from screamingface._surface.render import code

    decoded = _decode_candidate(value)
    source = ["import screamingface as sf", "", code(rebuild_decoded(decoded).value, "candidate")]
    if decoded.linked:
        root = decoded.root
        benchmark = _benchmark_id(root)
        if benchmark is not None:
            source.extend(["", *_evaluation_call(benchmark, _limit(root))])
    return "\n".join(source)


def _candidate_expression(root: Node) -> tuple[Expression, bool]:
    if not isinstance(root, Expression):
        raise ValueError("URL4 must contain a compiled ScreamingFace Candidate")
    for node in root.sources:
        if isinstance(node, Source) and node.name == "candidate" and isinstance(node.value, Text):
            try:
                candidate = build(node.value.value)
            except Url4Error as exc:
                raise ValueError("URL4 contains an invalid embedded Candidate") from exc
            if not isinstance(candidate, Expression):
                raise ValueError("URL4 contains an invalid embedded Candidate")
            return candidate, True
    return root, False


def _calls(candidate: Expression) -> dict[str, _Call]:
    calls: dict[str, _Call] = {}
    # C15 rule 4f: only a call inside a generated Gate's `then` reads that Gate's Router block.
    nodes = tuple(scoped_nodes(candidate, _executable_nodes))
    dependencies = call_dependencies(nodes, _REFERENCE, _panel_dependencies(candidate))
    for node, readable in nodes:
        if (
            not isinstance(node, Source)
            or node.name is None
            or (_BINDING.fullmatch(node.name) is None and not _is_source(node.name))
            or not isinstance(node.value, RelExpr)
            or not isinstance(node.value.intent, Text)
        ):
            continue
        context = node.value.context or ""
        # PD38: a source call reads a binding only through its query (its context is the id of
        # the provider, PD50), so its dependencies come from its intent.
        read = node.value.intent.value if _is_source(node.name) else context
        calls[node.name] = _Call(
            binding=node.name,
            model=node.value.path.removeprefix("/"),
            dependencies=dependencies(read, readable),
            context=context,
            prompt=_python_text(node.value.intent.value),
            params=_params(node.value.params),
            raw_intent=node.value.intent.value,
        )
    if not calls:
        raise ValueError("URL4 contains no compiled ScreamingFace model calls")
    return calls


def _is_source(name: str) -> bool:
    """Whether a binding names a source call (PD38)."""

    return SOURCE_BINDING.fullmatch(name) is not None


def _panel_dependencies(candidate: Expression) -> dict[str, tuple[str, ...]]:
    panels: dict[str, tuple[str, ...]] = {}
    for node in _executable_nodes(candidate):
        if (
            not isinstance(node, Source)
            or node.name is None
            or re.fullmatch(r"panel_\d+", node.name) is None
            or not isinstance(node.value, Expression)
        ):
            continue
        references = []
        for slot in node.value.sources:
            if isinstance(slot, Source | Binding) and isinstance(slot.value, Expression):
                if isinstance(slot.value.intent, Text):
                    read = _references(slot.value.intent.value)
                    references.extend(slot_dependencies(slot.value, read))
        panels[node.name] = tuple(references)
    return panels


def _references(text: str) -> list[str]:
    """The operation, panel and Gate block names ``text`` references, in text order."""

    # WHY: `_REFERENCE` matches url4's `$$` escape with an empty name, which is no reference.
    return [name for name in _REFERENCE.findall(text) if name]


def _combine_operator_pairs(calls: Mapping[str, _Call]) -> tuple[tuple[Stage, str], ...]:
    """The distinct (stage, operator) pairs the combine calls' specs use, in call and step order."""

    return tuple(
        dict.fromkeys(
            pair
            for call in calls.values()
            if call.model == COMBINE_MODEL
            for pair in spec_operator_pairs(decode_combine_spec(call.raw_intent))
        )
    )


def _executable_nodes(value: Node):
    """Walk static nodes plus URL4 bodies carried as executable loop data."""

    yield value
    for child in children(value):
        yield from _executable_nodes(child)
    if isinstance(value, Iteration):
        try:
            if value.intent is None:
                raise ValueError("URL4 Candidate iteration body has no result intent")
            body = build(f"({value.body})!{value.intent}")
        except Url4Error as exc:
            raise ValueError("URL4 Candidate contains an invalid iteration body") from exc
        yield from _executable_nodes(body)
    if (
        isinstance(value, RelExpr)
        and value.path in _NESTED_RECIPE_ROUTES
        and isinstance(value.intent, Text)
    ):
        try:
            nested = build(value.intent.value)
        except Url4Error as exc:
            raise ValueError("URL4 Candidate contains an invalid nested Recipe") from exc
        yield from _executable_nodes(nested)


def _final_binding(
    candidate: Expression,
    calls: dict[str, _Call],
    topology: _RecipeTopology,
) -> str:
    if not isinstance(candidate.intent, Text):
        raise ValueError("URL4 Candidate has an unsupported result binding")
    match = FINAL_BINDING.fullmatch(candidate.intent.value)
    if match is None:
        raise ValueError("URL4 Candidate has an unsupported result binding")
    selected = match.group(1)
    if GATE_BLOCK.fullmatch(selected):
        # E4c: a Gate block is one named inner expression, not a call.
        if not _has_binding(candidate, selected):
            raise ValueError("URL4 Candidate has an unsupported result binding")
    elif topology.kind in {"corrective_loop", "self_corrective"}:
        if selected != topology.binding or not _has_binding(candidate, selected):
            raise ValueError("URL4 Candidate has an unsupported result binding")
    elif selected not in calls:
        raise ValueError("URL4 Candidate has an unsupported result binding")
    return selected


def _has_binding(value: Expression, name: str) -> bool:
    return any(isinstance(node, Source) and node.name == name for node in value.sources)


def _validate_topology(
    candidate: Expression,
    value: _RecipeTopology,
    calls: dict[str, _Call],
    final: str,
    *,
    router_definitions: Sequence[Mapping[str, object]] = (),
) -> _RecipeTopology:
    """Check the Candidate against its Recipe topology; return the topology the readers walk.

    C15 (C1): a Router's is the node with the synthesizer kind its checked ``D`` names.
    ``router_definitions``: a stored result's trusted rows (``_decode_candidate``).
    """

    if value.binding != final:
        raise ValueError("URL4 Candidate Recipe topology does not match its result binding")
    # C15 rule 4 and the supported-mode check come before rule 5 (the general check below).
    routed, value = _router_rules(candidate, value, calls, router_definitions)
    if value.kind in {"corrective_loop", "self_corrective"}:
        _validate_compiled_corrective(candidate, value, calls)
        return value
    bindings = _topology_bindings(value)
    if set(bindings) != set(calls):
        raise ValueError("URL4 Candidate Recipe topology does not match its model calls")
    gated = _gated_bindings(value)
    budgeted = _candidate_budget(candidate) is not None
    # C15 rule 5d: each synthesizer call names its own Router.
    joins = {
        node.router.synthesizer: block_join(node.binding)
        for node in routers_with_position(value)
        if node.router is not None and node.router.synthesizer is not None
    }
    for name, binding in bindings.items():
        if calls[name].dependencies != binding.context_dependencies:
            raise ValueError("URL4 Candidate Recipe topology does not match its model calls")
        gated_call = budgeted or name in gated
        _require_node_call(binding.node, calls[name], gated=gated_call, router_join=joins.get(name))
    if routed:
        # C15 rule 6: a Router, at any position, always proves its bytes, whatever policy the url4
        # shows, a budget included. Each Router with a stored row proves them in its original
        # (reference) carrier: rule 4 refused any other row.
        stored = frozenset(str(row["binding"]) for row in router_definitions)
        recipe = _routed_recipe(candidate, value, calls, routed)
        _require_recompiles(candidate, recipe, calls, stored=stored)
        return value
    # INVARIANT: default-valued metadata cannot conceal executable policy.
    # WHY the signals clause (E4b part 7 unit 5): a declared source adds calls, so it must prove
    # its bytes. Hand edit: add a consistency entry to the spec of a plain Median url4; without
    # this clause it rebuilds as a sf.Consistency recipe and replays with no sample calls.
    # WHY not every combine call (review P7 #5): a replay with an unpinned or wrong-stage operator
    # must fail with its operator error, which the recompile would hide behind a metadata error.
    # WHY the narrow clause (E4b narrow): a narrow item changes which members the reduce reads, so
    # a spec with ``narrow`` proves its bytes too. The cost: an unpinned or wrong-stage operator
    # in a narrow spec shows as this recompile's metadata error, not as its operator error.
    # WHY the source clause (PD38): the reader checks each source call against its node, but a
    # source can be shared by more than one position (PD52), so a url4 with a source proves its
    # bytes, as a Gate does.
    if (
        budgeted
        or _has_gate(value)
        or _has_source(value)
        or _has_fusion_policy(value)
        or _has_executable_fusion_policy(candidate)
        or any(
            not _PROVED_SPEC_KEYS.isdisjoint(decode_combine_spec(call.raw_intent))
            for call in calls.values()
            if call.model == COMBINE_MODEL
        )
    ):
        # WHY the pinned catalog (OME-1289 unit 13): a quorum Fusion may end in a reducer.
        _require_recompiles(
            candidate, _with_budget(candidate, _recipe_from_topology(value, calls)), calls
        )
    return value


def _routed_recipe(
    candidate: Expression,
    value: _RecipeTopology,
    calls: dict[str, _Call],
    routers: Mapping[str, Recipe],
) -> Recipe:
    """The whole Recipe, its budget included, with each Router rebuilt from its checked ``D``, never
    from its node.

    WHY every refusal becomes the metadata one: a node the public constructors refuse beside a
    Router (a corrective loop), or a cap they refuse, is a Recipe that never compiled to this url4.
    """

    try:
        return _with_budget(candidate, _recipe_from_topology(value, calls, routers=routers))
    except (TypeError, ValueError):
        raise ValueError(_METADATA) from None


def _router_rules(
    candidate: Expression,
    value: _RecipeTopology,
    calls: Mapping[str, _Call],
    router_definitions: Sequence[Mapping[str, object]],
) -> tuple[Mapping[str, Recipe], _RecipeTopology]:
    """C15 rule 4 and the select check for every Router: each rebuilt Router by its block binding,
    and the topology with the synthesizer kinds.

    No Router and ``value`` for any other Candidate. INVARIANT (C15 rules 4, 4b, 4g): a stored row
    proves a prepared Router ADMIT, so any other row, and every row of a Candidate with no Router,
    is refused. WHY before the corrective check: that check returns early, and never sees the rows.
    """

    routes = {name: call.model for name, call in calls.items()}
    if value.kind == "router":
        rows = router_definitions
        router, value = checked_router(candidate, value, routes, router_definitions=rows)
        return {value.binding: router}, value
    if not rows_name_routers(candidate, value, router_definitions):
        raise ValueError(_ROUTER_DEFINITION)
    members = checked_member_routers(candidate, value, routes, router_definitions)
    decisions, value = checked_decisions(candidate, value, routes, router_definitions)
    return {**members, **decisions}, value


def _require_recompiles(
    candidate: Expression,
    recipe: Recipe,
    calls: Mapping[str, _Call],
    *,
    check_surface: _CheckSurface | None = None,
    stored: frozenset[str] = frozenset(),
) -> None:
    """Refuse a url4 unless the Recipe it describes recompiles to it byte for byte.

    The compiler is the protocol's one authoritative implementation. The operators come from the
    ids the url4 itself pins, so the check needs no I/O. WHY the warnings are silenced: this
    recompile only proves the url4 is canonical; the researcher already heard about a duplicate
    member or a writer that uses the judge's model when they compiled the Candidate, and recovery
    runs far from their code. ``stored``: the bindings of the prepared Routers proved by a stored
    row, each compared in its reference carrier (``_recompiles``).
    """

    if not _recompiles(candidate, recipe, calls, check_surface=check_surface, stored=stored):
        raise ValueError(_METADATA)


def _recompiles(
    candidate: Expression,
    recipe: Recipe,
    calls: Mapping[str, _Call],
    *,
    check_surface: _CheckSurface | None = None,
    stored: frozenset[str] = frozenset(),
) -> bool:
    """Whether ``recipe`` compiles to ``candidate`` byte for byte (see ``_require_recompiles``).

    A compile error is not a mismatch: it raises, so a programming error never reads as one.
    """

    from screamingface._evaluation.candidate import compile_candidate

    operators = _OperatorCatalog.from_pinned(_combine_operator_pairs(calls))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DuplicateMembersWarning)
        warnings.simplefilter("ignore", JudgeWriterWarning)
        expected = compile_candidate(recipe, check_surface=check_surface, operators=operators).url4
    if stored:
        # C15 rule 6: the original carrier, its digest re-derived from the compiled D.
        expected = with_reference_carriers(expected, stored)
    return render(candidate) == expected


def _has_executable_fusion_policy(candidate: Expression) -> bool:
    return any(
        (isinstance(node, Expression) and any(key == "quorum" for key, _ in node.params))
        or (
            isinstance(node, Source)
            and any(key in {"optional", "required"} for key, _ in node.annotations)
        )
        for node in _executable_nodes(candidate)
    )


def _has_fusion_policy(value: _RecipeTopology) -> bool:
    # WHY samples (E4b part 7): a sample slot is optional and a panel quorum is policy, so a node
    # with samples is policy even when its markers are hand-removed (the recompile must run).
    # The signals clause of _validate_topology does not cover it: a hand edit can drop the spec's
    # signals and the markers but keep the samples rider (review P7 #5).
    if value.quorum != "all" or value.optional or value.samples:
        return True
    children = (*value.members, *value.stages)
    if value.synthesizer is not None:
        children += (value.synthesizer,)
    return any(_has_fusion_policy(child) for child in children)


def _binding_first(call: _Call) -> bool:
    return call.params[:1] == ((OPERATION_BINDING_PARAM, call.binding),)


def _budget_source(candidate: Expression) -> Source | None:
    """The candidate's own ``_sf_budget`` source (E4c BU-1), its caps unread, or None."""

    sources = (node for node in candidate.sources if isinstance(node, Source))
    return next((source for source in sources if source.name == "_sf_budget"), None)


def _candidate_budget(candidate: Expression) -> tuple[float | None, int | None] | None:
    """The (usd, tokens) caps of the candidate's ``_sf_budget`` source (E4c BU-1), or None."""

    source = _budget_source(candidate)
    if source is None:
        return None
    caps = dict(source.budgets)
    if not set(caps) <= {"usd", "tokens"} or not caps:
        raise ValueError("URL4 Candidate has an invalid budget")
    usd, tokens = caps.get("usd"), caps.get("tokens")
    return (
        None if usd is None else float(str(usd)),
        None if tokens is None else _tokens_cap(str(tokens)),
    )


def _tokens_cap(text: str) -> int:
    """A tokens cap as the whole number the author wrote, with no float between."""

    try:
        # WHY: a float does not hold every whole number above 2**53, and the recompile compares the
        # bytes, so a rounded cap made the Candidate's own url4 unreadable.
        return int(text)
    except ValueError:
        # A spelling the compiler never writes ("1e3", "10.0"): the recompile refuses its bytes.
        return int(float(text))


def _with_budget(candidate: Expression, recipe: Recipe) -> Recipe:
    """``recipe`` wrapped in the candidate's ``sf.WithBudget``, when the url4 declares one."""

    from screamingface._surface.budget import WithBudget

    caps = _candidate_budget(candidate)
    if caps is None:
        return recipe
    return WithBudget(recipe, budget_usd=caps[0], max_tokens=caps[1])


def _gated_bindings(value: _RecipeTopology) -> frozenset[str]:
    """The bindings that run only inside a Gate's branch bodies: their model calls carry the
    binding param. A step body lists the panel members again; they run outside, so they are not
    gated."""

    inside: set[str] = set()
    outside: set[str] = set()

    def visit(node: _RecipeTopology, gated: bool) -> None:
        if node.kind in {"model", "reducer"}:
            (inside if gated else outside).add(node.binding)
        if node.router is not None:
            # C15: a candidate or default call runs only when DECIDE opens it.
            inside.update(node.router.opened)
            if node.router.synthesizer is not None:
                inside.add(node.router.synthesizer)
        for child in _leaf_holders(node):
            visit(child, gated)
        for branch in (node.then_branch, node.otherwise_branch):
            if isinstance(branch, _RecipeTopology):
                visit(branch, True)

    visit(value, False)
    return frozenset(inside - outside)


def _leaf_holders(node: _RecipeTopology) -> tuple[_RecipeTopology, ...]:
    """Every child node of ``node`` outside a Gate's branches: recipes, signals, samples, a Gate's
    decision, the sources of ``context=`` and the query model of a source.

    WHY the query model: inside a Gate's body its call carries the binding param, as any model call
    there; the source call itself never does (``_require_node_call``).
    """

    signals = tuple(
        child
        for signal in node.signals
        for child in (signal.source, signal.projection)
        if child is not None
    )
    samples = tuple(source for sample in node.samples for source in sample.sources)
    others = tuple(
        child
        for child in (node.synthesizer, node.judge, node.panel, node.decision, node.query)
        if isinstance(child, _RecipeTopology)
    )
    children = (*node.members, *node.stages, *node.context, *others)
    return (*children, *node.selectors, *signals, *samples)


def _require_call_kind(
    node: _RecipeTopology, call: _Call, *, gated: bool = False, router_join: str | None = None
) -> None:
    """A reducer node is exactly a combine call (and its intent a valid spec), and only that.

    E4c: a Gate's JOIN is exactly one join call with the one param ``binding=gate_N``; an
    LLMClassifier selector call and every model call inside a Gate's branch carry the binding param
    first. C15: ``router_join`` is the root Router's ADMIT binding, which its Vote call names.
    """

    if node.role in ("gate", "router"):
        # C15: a Router's JOIN is the same shape on its own route.
        join = _JOIN_MODEL if node.role == "gate" else _ROUTER_JOIN_MODEL
        if call.model != join or call.params != ((OPERATION_BINDING_PARAM, call.binding),):
            raise ValueError(_MODEL_CALLS)
        return
    if (node.kind == "reducer") != (call.model == COMBINE_MODEL):
        raise ValueError(_MODEL_CALLS)
    if node.kind == "reducer":
        _require_reducer_call(node, call, router_join=router_join)
    elif node.role in _SIGNAL_ROLES or node.role in ("sample", "selector") or gated:
        # INVARIANT: the binding param also keeps a signal or a sample call apart from a
        # same-route member (a sample repeats its member's route and prompt; E4b part 7 SC-I1).
        if not _binding_first(call):
            raise ValueError(_MODEL_CALLS)
    elif any(name == OPERATION_BINDING_PARAM for name, _ in call.params):
        # A member or synthesis call never carries it (a user param cannot name it either).
        raise ValueError(_MODEL_CALLS)


def _require_node_call(
    node: _RecipeTopology, call: _Call, *, gated: bool, router_join: str | None = None
) -> None:
    """The call of one topology node: a source call (PD38), or a model, reducer or JOIN call.

    WHY a source never reads ``gated``: its call never has the binding param, even in a budget
    or a Gate branch, because the route refuses an unknown param.
    """

    if node.kind == "source":
        _require_source_call(node, call)
    else:
        _require_call_kind(node, call, gated=gated, router_join=router_join)


def _require_source_call(node: _RecipeTopology, call: _Call) -> None:
    """A source call is exactly the call of its node (PD38, PD50): the route of the provider of
    the full id (``/syfthub``), the id of the provider as its context (``owner/slug``), the one
    param ``limit`` of the node, and the query of the node as its intent. Any other call is a
    hand edit."""

    from screamingface.source import call_parts

    assert node.source is not None
    route, provider_id = call_parts(node.source)
    if (
        call.model != route.removeprefix("/")
        or call.context != provider_id
        or call.params != (("limit", str(node.limit)),)
        or not _is_source_query(node, call.raw_intent)
    ):
        raise ValueError(_MODEL_CALLS)


def _is_source_query(node: _RecipeTopology, intent: str) -> bool:
    """Whether a source call's raw intent is the query of its node.

    A text query is the text with the escape of a prompt (``_url4_text``, each ``$`` doubled).
    The request mark sf.REQUEST is exactly ``'$input'`` in each position (PD51). A query model
    is exactly the reference to the binding of its node (PD56).
    """

    from screamingface._evaluation.candidate import REQUEST_REFERENCE, _url4_text

    query = node.query
    if isinstance(query, _RecipeTopology):
        expected = f"${query.binding}"
    elif query is None:
        expected = REQUEST_REFERENCE
    else:
        try:
            expected = _url4_text(query)
        except ValueError:
            return False
    return intent == expected


def _require_reducer_call(
    node: _RecipeTopology, call: _Call, *, router_join: str | None = None
) -> None:
    if node.role == "synthesis":
        # C15 (A1): the one reducer leaf with a role is a root Router's Vote synthesis. It reads
        # FLOOR's panel, so its own check replaces this Fusion guard (one binding param, the node
        # named after the spec's reducer), which a Router's floor param would fail.
        _require_router_vote_call(call, router_join)
        return
    spec = decode_combine_spec(call.raw_intent)
    # INVARIANT: the binding param is what keeps two reducers' evidence apart, the node's name is
    # the spec's reducer, and the context's signal keys are the node's: any of them drifting means
    # the url4 was edited by hand.
    if (
        call.params
        not in (
            ((OPERATION_BINDING_PARAM, call.binding),),
            # E4c lazy fallback: call #1 of a gated vote with a judge or writer fallback.
            ((OPERATION_BINDING_PARAM, call.binding), ("phase", "decide")),
        )
        or node.name != spec["reducer"]
        or _context_signal_keys(call.context) != tuple(signal.key for signal in node.signals)
    ):
        raise ValueError(_MODEL_CALLS)


def _require_router_vote_call(call: _Call, router_join: str | None) -> None:
    """C15 rule 5 for a root Router's Vote synthesis call; ``router_join`` is its ADMIT binding."""

    signal_keys = _context_signal_keys(call.context)
    if router_join is None or not router_vote_call(
        call.binding, call.params, call.raw_intent, signal_keys, router_join
    ):
        raise ValueError(_MODEL_CALLS)


def _context_signal_keys(context: str) -> tuple[str, ...]:
    """The keys of the ``signals`` struct of a combine call's context (none if absent)."""

    match = _CONTEXT_SIGNALS.search(context)
    return () if match is None else tuple(_SIGNAL_KEY.findall(match.group(1)))


def _reducer_from_call(call: _Call) -> Reducer:
    """The reducer a combine call holds when it reads no signal call (a pure rule)."""

    return _rebuilt_reducer(decode_combine_spec(call.raw_intent), ())


def _reducer_from_topology(node: _RecipeTopology, calls: dict[str, _Call]) -> Reducer:
    """Rebuild the reducer a node names from its combine call and the signal calls it reads."""

    call = calls.get(node.binding)
    if call is None:
        raise ValueError(_MODEL_CALLS)
    spec = decode_combine_spec(call.raw_intent)
    return _rebuilt_reducer(spec, tuple(_model_signal(signal, calls) for signal in node.signals))


def _rebuilt_reducer(  # noqa: PLR0911
    spec: dict[str, object], signals: tuple[_ModelSignal, ...]
) -> Reducer:
    """The named reducer when its own _rebuild accepts the spec exactly (BK-D2), else sf.Reduce.

    WHY suppress: a named class refusing a spec (step args, weights it cannot hold) means only
    "not this named form"; sf.Reduce then rebuilds it. When both refuse, the named class's error
    is the one raised, because it says what the spec was meant to be.

    A spec with ``gate`` rebuilds through sf.Vote when the vote holds it (P17, E4b's fallbacks);
    E4c: an ``abstain`` gate on any other reducer (or on a vote that reads an extractor) is a
    panel gate's decision reducer: the reducer without the gate, wrapped with its gate (P3).
    """

    if "narrow" in spec:
        return _rebuilt_narrowed(spec, signals)
    # WHY through the module: the registry may be replaced as a whole (tests do).
    named = reducer_module._REDUCER_CLASSES.get(str(spec["reducer"]))
    if "gate" in spec:
        return _rebuilt_gated(spec, signals, named)
    if named is None:
        return ReduceNode._rebuild(spec, signals)
    try:
        return named._rebuild(spec, signals)
    except (TypeError, ValueError):
        with contextlib.suppress(TypeError, ValueError):
            return ReduceNode._rebuild(spec, signals)
        raise


def _rebuilt_gated(
    spec: dict[str, object], signals: tuple[_ModelSignal, ...], named: type[Reducer] | None
) -> Reducer:
    from screamingface.branch import DecisionReducer
    from screamingface.gate import GateNode

    gate = spec["gate"]
    reducer = str(spec["reducer"])
    abstain = isinstance(gate, dict) and gate.get("otherwise") == "abstain"
    if named is not None and reducer == "vote":
        try:
            return named._rebuild(spec, signals)
        except (TypeError, ValueError):
            if not abstain:
                raise
    keys = {"cmp", "observe", "otherwise", "threshold"}
    if (
        not abstain
        or not isinstance(gate, dict)
        or not keys <= set(gate) <= keys | {"abstain_band"}
    ):
        raise reducer_module._cannot_rebuild(reducer)
    band = gate.get("abstain_band")
    try:
        decision = GateNode(
            cast("str", gate["observe"]),
            cast("GateCmp", gate["cmp"]),
            cast("float", gate["threshold"]),
            abstain_band=None if band is None else cast("tuple[float, float]", band),
        )
    except (TypeError, ValueError) as exc:
        raise reducer_module._cannot_rebuild(reducer) from exc
    if "abstain_band" in gate and band is None:
        raise reducer_module._cannot_rebuild(reducer)
    inner = _rebuilt_reducer({key: value for key, value in spec.items() if key != "gate"}, signals)
    return DecisionReducer(inner, decision)


def _rebuilt_narrowed(spec: dict[str, object], signals: tuple[_ModelSignal, ...]) -> Reducer:
    """The main reducer of a spec with ``narrow``, carrying its narrow steps (narrow.md §2).

    Each narrow item rebuilds as the sf.Filter or sf.Rank spec it is, and the main step as the spec
    with no ``narrow`` key. The judge call goes to each step that reads ``score:judge``; every other
    call (a gate fallback) is the main step's. The url4 recompile then proves the bytes.
    """

    judge = tuple(signal for signal in signals if signal.key == _JUDGE_KEY)
    others = tuple(signal for signal in signals if signal.key != _JUDGE_KEY)
    main = {key: value for key, value in spec.items() if key != "narrow"}
    steps = tuple(
        _rebuilt_narrow_step(cast("dict[str, object]", item), main, judge)
        for item in cast("list[object]", spec["narrow"])
    )
    reducer = _rebuilt_reducer(main, (*(judge if _reads_judge(main) else ()), *others))
    try:
        return _narrowed(reducer, steps)
    except ValueError as exc:
        raise reducer_module._cannot_rebuild(str(spec["reducer"])) from exc


def _rebuilt_narrow_step(
    item: dict[str, object], main: dict[str, object], judge: tuple[_ModelSignal, ...]
) -> Reducer:
    """One narrow item as the spec of its own reducer: the main spec's schema and members, the
    item's four stages, and no weights."""

    select = cast("dict[str, object]", item["select"])
    name = _NARROW_SELECTS.get(str(_op_name(str(select["op"]))))
    if name is None:
        raise reducer_module._cannot_rebuild(str(main["reducer"]))
    step = {
        "schema": main["schema"],
        "reducer": name,
        "members": main["members"],
        **item,
        "weights": None,
    }
    named = reducer_module._REDUCER_CLASSES[name]
    return named._rebuild(step, judge if _reads_judge(step) else ())


def _reads_judge(spec: Mapping[str, object]) -> bool:
    """Whether a decoded step reads the judge reply: a judge pick, a judge score, a
    ``score:judge`` filter, or ``score:judge`` weights."""

    reduce = cast("Mapping[str, object]", spec["reduce"])
    args = cast("Mapping[str, object]", reduce["args"])
    return (
        spec["reducer"] == "judge"
        or (_op_name(str(reduce["op"])) == "scores" and args.get("source") == "judge")
        or args.get("key") == JUDGE_SIGNAL
        or spec["weights"] == {"signal": JUDGE_SIGNAL}
    )


def _model_signal(signal: _SignalTopology, calls: dict[str, _Call]) -> _ModelSignal:
    call = calls.get(signal.source.binding)
    if call is None or not _binding_first(call):
        raise ValueError(_MODEL_CALLS)
    params = _candidate_policy.params(
        {name: _scalar(value) for name, value in call.params[1:]},
        f"{signal.source.role} params",
    )
    field = _projected_field(signal, calls, call)
    prompt = call.prompt
    if signal.key in _JUDGE_CALL_KEYS:
        # Lazy: screamingface.judge imports the reducer registry that this module also feeds.
        from screamingface.judge import outputs_form_prompt

        prompt = outputs_form_prompt(
            prompt, reads_panel=_PANEL_CONTEXT.search(call.context) is not None
        )
    return _ModelSignal(signal.key, call.model, prompt, params, field)


def _projected_field(signal: _SignalTopology, calls: dict[str, _Call], writer: _Call) -> str | None:
    """The field a writer writes: the one its projection call projects, else None (a judge)."""

    if signal.projection is None:
        return None
    projection = calls.get(signal.projection.binding)
    if projection is None or writer.context != f"${signal.projection.binding}":
        raise ValueError(_MODEL_CALLS)
    # The whole spec must be what a projection writes (refuses a stray extract, arg or step).
    field = _ProjectionReducer._from_spec(decode_combine_spec(projection.raw_intent)).field
    # INVARIANT: the signal key names the field the projection projects; any drift is a hand edit.
    if signal.key != _writer_key(field):
        raise ValueError(_MODEL_CALLS)
    return field


def _validate_compiled_corrective(
    candidate: Expression,
    topology: _RecipeTopology,
    calls: dict[str, _Call],
) -> None:
    """Fail closed unless the executable loop exactly recompiles from its rider.

    Corrective Recipes statically unroll repeated member and judge calls. Their
    public topology intentionally describes each reusable Recipe once, so a
    subset check cannot prove that later rounds execute the same Recipes. The
    compiler is the protocol's one authoritative implementation: reconstruct
    the public Recipe from the rider and its declared calls, recompile it, and
    require byte-identical canonical URL4 before showing editable Python.
    """

    recipe = _recipe_from_topology(topology, calls)
    check_surface = _replay_check_surface(topology)
    assert check_surface is not None
    _require_recompiles(candidate, recipe, calls, check_surface=check_surface)


def _replay_check_surface(topology: _RecipeTopology) -> _CheckSurface | None:
    """The check surface a corrective Candidate recompiles with; None for any other Candidate."""

    from screamingface._evaluation.benchmark import _CheckSurface

    if topology.check_route is None:
        return None
    return _CheckSurface(
        check_route=topology.check_route,
        feedback_intent="replay-validation",
        expected_check_cost="free",
    )


def _recipe_from_topology(
    value: _RecipeTopology,
    calls: dict[str, _Call],
    *,
    drop_params: frozenset[str] = frozenset(),
    editable: bool = False,
    routers: Mapping[str, Recipe] = MappingProxyType({}),
) -> Recipe:
    """Reconstruct one inert public Recipe without evaluating generated Python.

    ``drop_params`` names the member params that the parent Fusion's declaration injected (P16).
    ``editable=True`` (the new-surface rebuild, ``S/_surface/rebuild.py``) gives a model call whose
    prompt is the default of its topology role no prompt, as ``to_python`` writes it; the url4
    recompile check reads the default form (False), which compiles to the same bytes.
    ``routers`` holds the checked Router of each Router position, by its block binding (C15); a
    part that is given none can hold no Router.
    """

    from screamingface.corrective import CorrectiveLoop, SelfCorrective
    from screamingface.pipeline import Pipeline

    if value.kind in ("model", "source"):
        selected = _leaf_from_topology(value, calls, drop_params=drop_params, editable=editable)
    elif value.kind == "router":
        selected = _checked_router(value, routers)
    elif value.kind == "pipeline":
        selected = Pipeline(
            [
                _recipe_from_topology(stage, calls, editable=editable, routers=routers)
                for stage in value.stages
            ],
            name=value.name if value.named else None,
            optional=value.optional,
        )
    elif value.kind == "fusion":
        selected = _fusion_from_topology(value, calls, editable=editable, routers=routers)
    elif value.kind == "gate":
        selected = _branch_from_topology(value, calls, editable=editable, routers=routers)
    elif value.kind == "self_corrective":
        assert value.max_rounds is not None
        member = _recipe_from_topology(value.members[0], calls, editable=editable)
        selected = SelfCorrective(
            member,
            name=value.name if value.name != member.name else None,
            max_rounds=value.max_rounds,
        )
    else:
        assert value.max_rounds is not None
        assert value.judge is not None
        inferred_name = "+".join(member.name for member in value.members)
        selected = CorrectiveLoop(
            [_recipe_from_topology(member, calls, editable=editable) for member in value.members],
            name=value.name if value.name != inferred_name else None,
            judge=_recipe_from_topology(value.judge, calls, editable=editable),
            max_rounds=value.max_rounds,
        )
    return selected


def _checked_router(value: _RecipeTopology, routers: Mapping[str, Recipe]) -> Recipe:
    """The Router of one node; a node alone, with no checked ``D``, rebuilds nothing."""

    router = routers.get(value.binding)
    if router is None:
        raise ValueError(_ROUTER_DEFINITION)
    return router


def _leaf_from_topology(
    value: _RecipeTopology,
    calls: dict[str, _Call],
    *,
    drop_params: frozenset[str],
    editable: bool,
) -> Recipe:
    """One call node: a source (PD38), or a model with its context sources (PD37)."""

    from screamingface.model import Model

    if value.kind == "source":
        return _source_from_topology(value, calls, editable=editable)
    call = calls.get(value.binding)
    if call is None:
        raise ValueError("URL4 Candidate Recipe topology does not match its model calls")
    default = editable and call.prompt == role_default_prompt(value.role)
    return Model(
        call.model,
        name=value.name if value.named else None,
        prompt=None if default else call.prompt,
        # E4c: a call inside a Gate branch carries the binding param; the compile adds it.
        params=_editable_params(call, drop_params | {OPERATION_BINDING_PARAM}),
        optional=value.optional,
        context=[
            _source_from_topology(source, calls, editable=editable) for source in value.context
        ]
        or None,
    )


def _source_from_topology(
    value: _RecipeTopology, calls: dict[str, _Call], *, editable: bool
) -> DataSource:
    """One source from its node (PD38); the reader has checked its call against it. A query
    model comes back as a model leaf (PD56); with ``editable`` the A27 prompt gives no prompt."""

    from screamingface.source import REQUEST, DataSource

    assert value.source is not None and value.limit is not None
    if isinstance(value.query, _RecipeTopology):
        query: str | Model | _Request = cast(
            "Model",
            _leaf_from_topology(value.query, calls, drop_params=frozenset(), editable=editable),
        )
    else:
        query = REQUEST if value.query is None else value.query
    return DataSource(
        value.source,
        query=query,
        limit=value.limit,
        name=value.name if value.named else None,
        optional=value.optional,
    )


def _branch_from_topology(
    value: _RecipeTopology,
    calls: dict[str, _Call],
    *,
    editable: bool = False,
    routers: Mapping[str, Recipe] = MappingProxyType({}),
) -> Recipe:
    """One Gate (E4c): its spec is the JOIN call's intent, its branches the topology's."""

    from screamingface.branch import BranchNode
    from screamingface.fusion import FusionNode

    spec = _gate_spec(value, calls)
    if value.decision is not None:
        # C15 rules 2d and 4e hold the whole form of this Gate; only its `then` is a Recipe.
        then = cast("_RecipeTopology", value.then_branch)
        return BranchNode(
            condition=_gate_condition(spec, calls),
            decision=cast("Any", _checked_router(value.decision, routers)),
            then=_recipe_from_topology(then, calls, editable=editable, routers=routers),
            otherwise="abstain",
            name=value.name,
        )
    panel = None
    if value.panel is not None:
        lazy = _lazy_decision(value, calls)
        panel = _fusion_from_topology(
            value.panel, calls, editable=editable, synthesizer=lazy, routers=routers
        )
    decision = None if not isinstance(panel, FusionNode) else panel.synthesizer

    def body(branch: object, kind: str) -> object:  # noqa: PLR0911
        if isinstance(branch, _RecipeTopology):
            # A step body with its own combine call (a lazy fallback's call #2) is its reducer.
            if kind == "step" and branch.kind == "fusion" and branch.synthesizer is not None:
                return _reducer_from_topology(branch.synthesizer, calls)
            return _recipe_from_topology(branch, calls, editable=editable, routers=routers)
        if branch == "step":
            return decision
        return None if branch == "skip" else branch

    return BranchNode(
        condition=_gate_condition(spec, calls),
        then=cast("Any", body(value.then_branch, spec["then"])),
        otherwise=cast("Any", body(value.otherwise_branch, spec["otherwise"])),
        panel=cast("Any", panel),
        name=value.name,
        estimates=(spec["estimate"]["then"], spec["estimate"]["otherwise"]),
    )


def _gate_spec(value: _RecipeTopology, calls: dict[str, _Call]) -> dict[str, Any]:
    join = calls.get(value.join_binding)
    if join is None:
        raise ValueError(_MODEL_CALLS)
    try:
        spec = json.loads(join.raw_intent)
        when = spec["when"]
        _ = (when["observe"], when["cmp"], when["value"], spec["then"], spec["otherwise"])
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError("URL4 Candidate has an invalid gate spec") from exc
    return cast("dict[str, Any]", spec)


def _gate_condition(spec: Mapping[str, Any], calls: dict[str, _Call]) -> Any:
    from screamingface.branch import BranchCondition

    when = spec["when"]
    form, _, selector_id = str(when["observe"]).partition(":")
    if form in ("label", "labels"):
        selector = _rebuilt_selector(spec["selectors"][selector_id], calls)
        return BranchCondition(form, when["cmp"], when["value"], selector)
    return BranchCondition(when["observe"], when["cmp"], when["value"])


def _lazy_decision(value: _RecipeTopology, calls: dict[str, _Call]) -> Any:
    """Call #1 of a lazy E4b fallback (``phase=decide``) as the LazyDecision of its call #2."""

    from screamingface.branch import LazyDecision

    panel, otherwise = value.panel, value.otherwise_branch
    if panel is None or panel.synthesizer is None or not isinstance(otherwise, _RecipeTopology):
        return None
    call = calls.get(panel.synthesizer.binding)
    if call is None or ("phase", "decide") not in call.params or otherwise.synthesizer is None:
        return None
    return LazyDecision(_reducer_from_topology(otherwise.synthesizer, calls))


def _rebuilt_selector(entry: Mapping[str, Any], calls: dict[str, _Call]) -> Any:
    """A sf.RegexClassifier from its rules in the gate spec, or a sf.LLMClassifier from its call
    (E4c)."""

    from screamingface._surface.selectors import (
        _MAX_TOKENS,
        LLMClassifier,
        RegexClassifier,
        label_intent,
    )

    if entry["kind"] == "keywords":
        return RegexClassifier(
            [
                (rule["label"], rule["pattern"], {"ignore_case": True})
                if rule.get("ignore_case")
                else (rule["label"], rule["pattern"])
                for rule in entry["rules"]
            ],
            multi=entry["multi"],
        )
    call = calls.get(entry["binding"])
    if call is None:
        raise ValueError(_MODEL_CALLS)
    labels, multi = list(entry["labels"]), bool(entry["multi"])
    # WHY the template prefix, not the last "Task:" line (review #1733): the author's prompt may
    # hold that line too. Everything before the task is fixed by the labels and multi.
    header = label_intent(labels, "", multi=multi)
    if not call.prompt.startswith(header):
        raise ValueError(_MODEL_CALLS)
    task = call.prompt.removeprefix(header)
    prompt = None if label_intent(labels, None, multi=multi) == call.prompt else task
    params = {
        name: value
        for name, value in _editable_params(call).items()
        if name != OPERATION_BINDING_PARAM
        and not (name == "max_tokens" and value == _MAX_TOKENS[multi])
    }
    return LLMClassifier(
        call.model, labels=labels, prompt=prompt, params=params or None, multi=multi
    )


def _fusion_from_topology(
    value: _RecipeTopology,
    calls: dict[str, _Call],
    *,
    editable: bool = False,
    synthesizer: Reducer | None = None,
    routers: Mapping[str, Recipe] = MappingProxyType({}),
) -> Recipe:
    """One Fusion; its members show only the params the author wrote (P16, DS-D10). ``routers``
    holds the checked Router of each Router member and writer, by its block binding (C15)."""

    from screamingface.fusion import FusionNode

    assert value.synthesizer is not None
    inferred_name = "+".join(member.name for member in value.members)
    declared = _fusion_signals(value, calls)
    drop = _injected_names(declared)
    return FusionNode(
        [
            _recipe_from_topology(
                member, calls, drop_params=drop, editable=editable, routers=routers
            )
            for member in value.members
        ],
        name=value.name if value.name != inferred_name else None,
        signals=declared,
        # E4c: a lazy fallback's call #1 is rebuilt from its call #2 (the caller passes it).
        synthesizer=synthesizer
        if synthesizer is not None
        else _synthesizer_from_topology(
            value.synthesizer, calls, editable=editable, routers=routers
        ),
        quorum=value.quorum,
        optional=value.optional,
    )


def _fusion_signals(
    value: _RecipeTopology, calls: dict[str, _Call]
) -> dict[str, SignalSource] | None:
    """The declaration in a reducer Fusion's combine spec (E4b part 3), or None."""
    synthesizer = value.synthesizer
    if synthesizer is None or synthesizer.kind != "reducer":
        return None
    call = calls.get(synthesizer.binding)
    if call is None:
        raise ValueError(_MODEL_CALLS)
    return declared_from_spec(decode_combine_spec(call.raw_intent).get("signals"))


def _injected_names(declared: Mapping[str, SignalSource] | None) -> frozenset[str]:
    """The member params a declaration injects at compile time; the rebuild drops them (P16)."""
    return frozenset(injected_member_params(declared))


def _synthesizer_from_topology(
    value: _RecipeTopology,
    calls: dict[str, _Call],
    *,
    editable: bool = False,
    routers: Mapping[str, Recipe] = MappingProxyType({}),
) -> Recipe | Reducer:
    if value.kind != "reducer":
        return _recipe_from_topology(value, calls, editable=editable, routers=routers)
    return _reducer_from_topology(value, calls)


def _editable_params(
    call: _Call, drop: frozenset[str] = frozenset()
) -> dict[str, str | int | float | bool]:
    selected: dict[str, str | int | float | bool] = {}
    for name, value in call.params:
        if name not in drop:
            selected[name] = _scalar(value)
    return selected


def _params(values: tuple[tuple[str, str | None], ...]) -> tuple[tuple[str, str], ...]:
    if any(value is None for _, value in values):
        raise ValueError("URL4 Candidate model parameters must have scalar values")
    return tuple((name, value) for name, value in values if value is not None)


def _scalar(value: str) -> str | int | float | bool:
    selected: str | int | float | bool = value
    if value == "true":
        selected = True
    elif value == "false":
        selected = False
    elif _INTEGER.fullmatch(value):
        selected = int(value)
    elif _FLOAT.fullmatch(value):
        number = float(value)
        if math.isfinite(number):
            selected = number
    return selected


def _python_text(value: str) -> str:
    return value.replace("\u2028", "\n").replace("$$", "$")


def _benchmark_id(root: Node) -> str | None:
    for node in walk(root):
        path = (
            node.path
            if isinstance(node, RelExpr)
            else node.value
            if isinstance(node, RelUrl)
            else None
        )
        if path is None or (match := _BENCHMARK_ROUTE.fullmatch(path)) is None:
            continue
        components = match.group(1).split("/")
        if len(components) >= 2:
            return _flat_benchmark_id("/".join(components[:-1]))
    return None


def _limit(root: Node) -> int | None:
    for node in walk(root):
        if isinstance(node, Iteration) and node.directives.slice is not None:
            start, stop = node.directives.slice
            if start == 0:
                return stop
    return None


def _evaluation_call(benchmark: str, limit: int | None) -> list[str]:
    lines = ["report = sf.evaluate(", "    candidate,", f"    benchmark={benchmark!r},"]
    if limit is not None:
        lines.append(f"    limit={limit},")
    lines.append(")")
    return lines


__all__ = ["Url4"]
