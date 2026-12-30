"""Versioned, inert Recipe topology carried by newly compositional Candidate URL4."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Literal, cast, get_args

from url4 import Expression, Node, Source, Text, src

from screamingface._operation_bindings import (
    GATE_BLOCK,
    SOURCE_BINDING,
    SYNTHESIS_BINDING,
    TOPOLOGY_BINDING,
    block_join,
    gate_join,
)
from screamingface.fusion import _quorum
from screamingface.reducer import _FALLBACK_JUDGE_KEY, _FALLBACK_WRITER_KEY
from screamingface.source import MAX_LIMIT, is_source_id

_REDUCER_INVALID = "URL4 Candidate has invalid Reducer topology metadata"
_SCHEMA = "screamingface.recipe.v1"
_SOURCE_NAME = "_sf_recipe"
# A corrective loop nests its whole gated chain as one inner expression bound
# under loop_candidate (OME-796); everything else is an operation binding
# (model_N, synthesis_N, judge_N, writer_N).
_BINDING = TOPOLOGY_BINDING
type _TopologyKind = Literal[
    "model",
    "fusion",
    "pipeline",
    "corrective_loop",
    "self_corrective",
    "reducer",
    "gate",
    "router",
    "source",
]
# `sample`: one consistency sample call of a member (E4b part 7). It is never a Recipe node;
# it is only in a reducer node's `samples`.
# `gate`: a Gate's JOIN (E4c), the operation that carries the gate-decision record; `selector`: a
# LLMClassifier call (E4c); `router`: a Router's JOIN (C15). None is ever a Recipe node of its own.
# `query`: the query model of a source (PD56). It is only the `query` of a source node, never a
# Recipe node of its own.
type _OperationRole = Literal[
    "model", "synthesis", "judge", "writer", "sample", "gate", "selector", "router", "query"
]
# A Gate branch that is not a recipe (E4c, gate-spec.v1): the panel's own reducer, or a word.
type _BranchWord = Literal["step", "abstain", "fail_closed", "skip"]
_BRANCH_WORDS: tuple[str, ...] = get_args(_BranchWord.__value__)
# The roles of the model calls a reducer reads (its signals); each is also an _OperationRole.
type _SignalRole = Literal["judge", "writer"]
_SIGNAL_ROLES: tuple[str, ...] = get_args(_SignalRole.__value__)
# INVARIANT: the Engine's `_SIGNAL` (combine/spec.py): `judge`, `fallback_judge`, `fallback_writer`,
# or `writer_` and a field name. The field name is capped at 64 characters, like a Merge field.
# tests/unit/test_signal_key_conformance and ST/test_gate_api (GA#16) bind the two.
_WRITER_KEY = re.compile(r"writer_([A-Za-z_][A-Za-z0-9_]{0,63})")
# The gate fallback keys (E4b part 5) and the role of the model call each one names.
_FALLBACK_ROLES: Mapping[str, _SignalRole] = MappingProxyType(
    {_FALLBACK_JUDGE_KEY: "judge", _FALLBACK_WRITER_KEY: "writer"}
)


@dataclass(frozen=True, slots=True)
class _SignalTopology:
    """One model call a reducer reads (its reply is ``context.signals[key]``)."""

    key: str
    source: _RecipeTopology
    # A writer's input: the combine call that projects one field's values (not the Fusion context).
    projection: _RecipeTopology | None = None


@dataclass(frozen=True, slots=True)
class _SampleTopology:
    """The consistency sample calls of one member (E4b part 7): ``member`` is ``member_k``,
    and ``sources`` holds its n model nodes (role ``sample``) in sample order."""

    member: str
    sources: tuple[_RecipeTopology, ...]


@dataclass(frozen=True, slots=True)
class _RouterCalls:
    """A root Router's call bindings (C15): the node's ``calls``, as its ADMIT envelope lists."""

    candidates: tuple[str, ...]
    classifier: str | None
    default: str | None
    synthesizer: str | None
    # WHY not on the wire: the closed C15 node names the synthesis call only. Its kind comes from
    # the ``D`` that rule 4 checked (or the authored Router), so the walk can map a Vote's call
    # to a combine leaf. INVARIANT: ``payload`` never writes it.
    synthesizer_kind: Literal["model", "vote"] = "model"

    @property
    def opened(self) -> tuple[str, ...]:
        """The calls that run only when DECIDE opens them: each candidate, then the default."""

        return (*self.candidates, *(() if self.default is None else (self.default,)))

    def payload(self) -> dict[str, object]:
        """The calls as the node and the ADMIT envelope write them (rule 4 compares the two)."""

        return {
            "candidates": list(self.candidates),
            "classifier": self.classifier,
            "default": self.default,
            "synthesizer": self.synthesizer,
        }


@dataclass(frozen=True, slots=True)
class _RecipeTopology:
    """One public Recipe node mapped to its executable result binding."""

    kind: _TopologyKind
    name: str
    binding: str
    named: bool = False
    role: _OperationRole | None = None
    members: tuple[_RecipeTopology, ...] = ()
    synthesizer: _RecipeTopology | None = None
    stages: tuple[_RecipeTopology, ...] = ()
    quorum: int | Literal["all"] = "all"
    optional: bool = False
    # Corrective-loop identity (OME-796): the judge role, the cost cap, the
    # check route compiled against (carries the benchmark revision), and the
    # loop protocol revision — run records self-describe with no new mechanism.
    judge: _RecipeTopology | None = None
    max_rounds: int | None = None
    check_route: str | None = None
    protocol: str | None = None
    # The model calls a reducer node reads besides its members (OME-1289).
    signals: tuple[_SignalTopology, ...] = ()
    # The consistency sample calls a reducer node reads, one entry per member (E4b part 7).
    samples: tuple[_SampleTopology, ...] = ()
    # E4c Gate (kind "gate"): the decision block of a panel gate, each branch (a recipe node or a
    # word), and the LLMClassifier calls of the Gate tree (listed on the tree's outermost Gate).
    panel: _RecipeTopology | None = None
    then_branch: _RecipeTopology | _BranchWord | None = None
    otherwise_branch: _RecipeTopology | _BranchWord | None = None
    selectors: tuple[_RecipeTopology, ...] = ()
    # C15 Router (kind "router"; the positions are in ``router_places``): its call bindings.
    router: _RouterCalls | None = None
    # PD38 source (kind "source"): its full id (PD50), its query and its limit. The query is a
    # text, the request mark sf.REQUEST (None: the call reads '$input', PD51), or the model node of
    # a query model (role "query", PD56: the call reads '$model_N').
    source: str | None = None
    query: str | _RecipeTopology | None = None
    limit: int | None = None
    # PD37: the source nodes a model node lists in context= (empty for every other node).
    context: tuple[_RecipeTopology, ...] = ()
    # C18: the Router node a generated Gate decides on; it excludes ``panel``.
    decision: _RecipeTopology | None = None

    @property
    def join_binding(self) -> str:
        """A Gate's JOIN binding ``gate_N`` (the block binding is ``gate_N_block``)."""

        if self.kind != "gate" or GATE_BLOCK.fullmatch(self.binding) is None:
            raise ValueError("only a gate node has a JOIN binding")
        return gate_join(self.binding)


def _writer_key(field: str) -> str:
    """The ONE writer signal key rule: the key of the writer call that writes ``field``."""

    return f"writer_{field}"


def _writer_field(key: str) -> str | None:
    """The field a ``writer_<field>`` signal key names, None if the key is not a writer key."""

    match = _WRITER_KEY.fullmatch(key)
    return None if match is None else match.group(1)


def _signal_field(signal: str | None) -> str:
    field = None if signal is None else _writer_field(signal)
    if field is None:
        raise ValueError("a projection or writer call needs a writer signal key")
    return field


def _operation_shape(  # noqa: PLR0912
    node: _RecipeTopology, signal: str | None = None
) -> tuple[str, str]:
    """(operation kind, label suffix): the ONE rule the compiler and the url4 replay share.

    ``signal`` is the signal key a node serves (a projection or a writer call), else None.
    """

    if node.kind == "source":
        # PD34: a source call is its own operation kind, never a model call.
        shape = ("source", "source")
    elif node.kind == "reducer":
        shape = ("combine", "combine" if signal is None else f"project {_signal_field(signal)}")
    elif node.role == "writer":
        suffix = "fallback write" if signal == _FALLBACK_WRITER_KEY else None
        shape = ("writer", suffix or f"write {_signal_field(signal)}")
    elif node.role == "judge":
        shape = ("judge", "fallback judge" if signal == _FALLBACK_JUDGE_KEY else "judge")
    elif node.role == "synthesis":
        shape = ("synthesis", "synthesis")
    elif node.role in ("sample", "gate", "selector", "router"):
        # E4b part 7 sample calls; E4c Gate JOINs and LLMClassifier selectors; C15 Router JOINs.
        shape = (node.role, node.role)
    elif node.role == "query":
        # PD55, PD56: the query model of a source is a model call that writes the query.
        shape = ("model", "query")
    else:
        shape = ("model", "answer")
    return shape


@dataclass(frozen=True, slots=True)
class _TopologyBinding:
    """One executable model call: its leaf node plus both dependency notions."""

    node: _RecipeTopology
    context_dependencies: tuple[str, ...]
    operation_dependencies: tuple[str, ...]
    # The signal key this call serves (a signal source or its projection), None for any other call.
    signal: str | None = None


def _topology_bindings(value: _RecipeTopology) -> dict[str, _TopologyBinding]:
    """One walk of a Recipe topology, shared by every consumer.

    Think of it as the topology's dependency rulebook evaluated once: each model
    leaf gets its binding plus TWO dependency tuples, because the same tree carries
    two distinct notions —

    - ``context_dependencies``: which earlier bindings this call's rendered context
      references (a Fusion synthesizer reads the upstream input AND every member's
      answer, deduplicated in that order). Replay validation compares these against
      the ``$``-references parsed out of the executable calls.
    - ``operation_dependencies``: the operation DAG's edges as the compiler records
      them (a Fusion synthesizer depends only on its members — the upstream edge is
      already carried by each member).

    Worked example — ``pipeline(model_1, fusion(members=[model_2], synth))`` where
    the synthesizer executes as ``synthesis_1``: ``model_2`` has context AND
    operation deps ``("model_1",)`` (fusion members inherit the pipeline stage
    input), while ``synthesis_1`` has context deps ``("model_1", "model_2")`` but
    operation deps ``("model_2",)`` only.

    INVARIANT: a new Recipe kind extends THIS walker (one branch), never a fork —
    replay decoding and validation must agree by construction.
    """

    return _TopologyWalker().walk(value)


class _TopologyWalker:
    """Resolve model leaves and their two dependency projections."""

    def __init__(self) -> None:
        self._selected: dict[str, _TopologyBinding] = {}

    def walk(self, value: _RecipeTopology) -> dict[str, _TopologyBinding]:
        self._visit(value, (), ())
        return self._selected

    def _visit(
        self,
        node: _RecipeTopology,
        context: tuple[str, ...],
        operations: tuple[str, ...],
    ) -> None:
        if node.kind in {"model", "reducer", "source"}:
            self._leaf(node, context, operations)
        elif node.kind == "pipeline":
            self._pipeline(node, context, operations)
        elif node.kind == "self_corrective":
            self._visit(node.members[0], context, operations)
        elif node.kind == "corrective_loop":
            self._corrective(node, context, operations)
        elif node.kind == "gate":
            self._gate(node, context, operations)
        elif node.kind == "router":
            self._router(node, operations)
        else:
            self._fusion(node, context, operations)

    def _model(
        self,
        node: _RecipeTopology,
        context: tuple[str, ...],
        operations: tuple[str, ...],
        signal: str | None = None,
    ) -> None:
        entry = _TopologyBinding(node, context, operations, signal)
        previous = self._selected.setdefault(node.binding, entry)
        if previous != entry:
            raise ValueError("Evaluation URL4 has conflicting Recipe topology metadata")

    def _leaf(
        self,
        node: _RecipeTopology,
        context: tuple[str, ...],
        operations: tuple[str, ...],
    ) -> None:
        """One call node: a source (PD38), a model with context= (PD37), or a model or reducer."""

        if node.kind == "source":
            self._source(node, context, operations)
        elif node.context:
            self._context_model(node, context, operations)
        else:
            self._model(node, context, operations)

    def _source(
        self,
        node: _RecipeTopology,
        context: tuple[str, ...],
        operations: tuple[str, ...],
    ) -> None:
        """A source call (PD38), and the call of its query model first when it has one.

        WHY: a source call with a text query or sf.REQUEST (``'$input'``) reads no binding and
        depends on no operation, in each position (PD51, PD52). A query model reads the input of
        the step (``context`` and ``operations``), and the source call then reads only its
        answer (PD55). One equal value is one call that can be listed more than one time;
        ``_model`` accepts a repeated binding only when the entries are equal.
        """

        if isinstance(node.query, _RecipeTopology):
            query = node.query.binding
            self._model(node.query, context, operations)
            self._model(node, (query,), (query,))
        else:
            self._model(node, (), ())

    def _context_model(
        self,
        node: _RecipeTopology,
        context: tuple[str, ...],
        operations: tuple[str, ...],
    ) -> None:
        """A model with context= (PD37): its sources first, then the model reads its input and each
        source, in that order. A source with a text query or sf.REQUEST reads no binding (PD52); a
        query model of a source reads the input of this model (PD55)."""

        for source in node.context:
            self._source(source, context, operations)
        sources = tuple(source.binding for source in node.context)
        self._model(
            node,
            tuple(dict.fromkeys((*context, *sources))),
            tuple(dict.fromkeys((*operations, *sources))),
        )

    def _pipeline(
        self,
        node: _RecipeTopology,
        context: tuple[str, ...],
        operations: tuple[str, ...],
    ) -> None:
        stage_context, stage_operations = context, operations
        for stage in node.stages:
            self._visit(stage, stage_context, stage_operations)
            # E4c: a Gate stage's result is its JOIN (the block is not a call).
            stage_context = (_result_binding(stage),)
            stage_operations = (_result_binding(stage),)

    def _gate(
        self,
        node: _RecipeTopology,
        context: tuple[str, ...],
        operations: tuple[str, ...],
    ) -> None:
        """A Gate (E4c): its selector calls read only the Case input; the panel and both bodies
        read the Gate's input; the JOIN reads no binding (its context names only Gate helpers)
        and depends on the decision call and each recipe body's result.

        C18: a Router decision reads the Gate's input; the body reads the Router's answer in place
        of that input, so the JOIN depends on the Router's JOIN and then on the body's result."""

        for selector in node.selectors:
            self._model(selector, (), ())
        if node.decision is not None:
            self._visit(node.decision, context, operations)
            context = operations = (_result_binding(node.decision),)
        results: list[str] = []
        if node.panel is not None:
            self._visit(node.panel, context, operations)
            results.append(node.panel.binding)
        for branch in (node.then_branch, node.otherwise_branch):
            if isinstance(branch, _RecipeTopology):
                self._visit(branch, context, operations)
                results.append(_result_binding(branch))
        join = _RecipeTopology(kind="model", name=node.name, binding=node.join_binding, role="gate")
        self._model(join, (), (*operations, *dict.fromkeys(results)))

    def _router(self, node: _RecipeTopology, operations: tuple[str, ...]) -> None:
        """A Router (C15): no leaf references another model call in its URL4 context.

        The synthesis operation depends on the panel members through FLOOR; JOIN follows every leaf.
        ``operations`` are the upstream operations of a placed Router, empty at the root. WHY first
        on the JOIN and on it alone: ADMIT reads them and is no operation.
        """

        assert node.router is not None
        leaves = [] if node.router.classifier is None else [node.router.classifier]
        if leaves:
            self._model(_router_leaf(node, leaves[0], "selector"), (), ())
        for binding in node.router.opened:
            self._model(_router_leaf(node, binding, "model"), (), ())
            leaves.append(binding)
        if node.router.synthesizer is not None:
            binding = node.router.synthesizer
            # A Vote synthesizer is one combine call over FLOOR's panel (a reducer leaf).
            kind = "reducer" if node.router.synthesizer_kind == "vote" else "model"
            leaf = _router_leaf(node, binding, "synthesis", kind)
            self._model(leaf, (), node.router.candidates)
            leaves.append(binding)
        join = _router_leaf(node, block_join(node.binding), "router")
        self._model(join, (), (*operations, *leaves))

    def _corrective(
        self,
        node: _RecipeTopology,
        context: tuple[str, ...],
        operations: tuple[str, ...],
    ) -> None:
        for member in node.members:
            self._visit(member, context, operations)
        assert node.judge is not None
        self._visit_reducer(node.judge, node.members, context, operations)

    def _fusion(
        self,
        node: _RecipeTopology,
        context: tuple[str, ...],
        operations: tuple[str, ...],
    ) -> None:
        # E4c (SM-3): a skip-member Fanout runs its Gate members' selectors once, before any member
        # (``compile_skip_fusion``: a Gate member with no otherwise makes the Fanout one).
        if any(_is_skip_gate(member) for member in node.members):
            for selector in (selector for member in node.members for selector in member.selectors):
                self._model(selector, (), ())
        for member in node.members:
            self._visit(member, context, operations)
        assert node.synthesizer is not None
        self._visit_reducer(node.synthesizer, node.members, context, operations)

    def _visit_reducer(
        self,
        reducer: _RecipeTopology,
        members: tuple[_RecipeTopology, ...],
        context: tuple[str, ...],
        operations: tuple[str, ...],
    ) -> None:
        member_bindings = tuple(_result_binding(member) for member in members)
        fusion_context = tuple(dict.fromkeys((*context, *member_bindings)))
        # A sample call repeats its member's call, so it reads what a member reads (the Fusion's
        # context and operations). WHY before the signals: the compile adds the sample calls before
        # the signal calls, so the replayed operation order is the compile order (P8).
        for entry in reducer.samples:
            for source in entry.sources:
                self._model(source, context, operations)
        sample_bindings = tuple(
            source.binding for entry in reducer.samples for source in entry.sources
        )
        # A reducer's signal calls read the members; the reducer's own call then reads them too.
        for signal in reducer.signals:
            self._signal(signal, fusion_context, member_bindings)
        signal_bindings = tuple(signal.source.binding for signal in reducer.signals)
        # WHY two orders (erd §7): the context follows the context keys (samples before signals,
        # P9); the operations keep the members first (S/_case_views.py reads
        # depends_on[:len(members)] as the member producers), then the signals, then the samples.
        self._visit(
            reducer,
            tuple(dict.fromkeys((*fusion_context, *sample_bindings, *signal_bindings))),
            (*member_bindings, *signal_bindings, *sample_bindings),
        )

    def _signal(
        self,
        signal: _SignalTopology,
        context: tuple[str, ...],
        members: tuple[str, ...],
    ) -> None:
        if signal.projection is None:
            self._model(signal.source, context, members, signal.key)
            return
        # A writer reads only its projection, which reads the members (PM-6).
        projection = signal.projection.binding
        self._model(signal.projection, context, members, signal.key)
        self._model(signal.source, (projection,), (projection,), signal.key)


def _router_leaf(
    node: _RecipeTopology,
    binding: str,
    role: _OperationRole,
    kind: Literal["model", "reducer"] = "model",
) -> _RecipeTopology:
    return _RecipeTopology(kind=kind, name=node.name, binding=binding, role=role)


def _is_skip_gate(node: _RecipeTopology) -> bool:
    """A skip-Gate Fanout member (E4c): the topology of ``branch._is_skip_member``."""

    return node.kind == "gate" and node.otherwise_branch == "skip"


def _result_binding(node: _RecipeTopology) -> str:
    """The operation binding a node's result names: a Gate or Router block names its JOIN.

    WHY ``block_join`` and not ``node.kind == "gate"``: a Pipeline that ends in a Gate carries the
    block binding too (``sf.Model >> sf.Gate`` as a Gate body or a Fusion member).
    """

    return block_join(node.binding)


def _topology_source(value: _RecipeTopology) -> Node:
    return src(Text(_encode_topology(value)), name=_SOURCE_NAME, weight=0.0)


def _topology_from_expression(value: Expression) -> _RecipeTopology:
    matches = [
        node for node in value.sources if isinstance(node, Source) and node.name == _SOURCE_NAME
    ]
    if not matches:
        raise ValueError("URL4 Candidate is missing required Recipe metadata")
    if len(matches) != 1 or not isinstance(matches[0].value, Text):
        raise ValueError("URL4 Candidate has invalid Recipe topology metadata")
    raw = matches[0].value.value
    try:
        payload = json.loads(raw)
    except (TypeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("URL4 Candidate has invalid Recipe topology metadata") from exc
    if not isinstance(payload, dict) or set(payload) != {"schema", "recipe"}:
        raise ValueError("URL4 Candidate has invalid Recipe topology metadata")
    if payload["schema"] != _SCHEMA:
        raise ValueError("URL4 Candidate has unsupported Recipe topology metadata")
    recipe = payload["recipe"]
    if isinstance(recipe, dict) and recipe.get("kind") == "router":
        # C15 rule 2: a root Router node has its own closed reader; below the root only a direct
        # member of the root Fusion (rule 2a) or its writer (rule 2f), the decision of a generated
        # Gate (rule 2d), the end of a Pipeline or of such a Gate's `then` (rule 2f) and a branch of
        # a chained Gate do, and _decode_node refuses every other one.
        from screamingface._evaluation.router_topology import read_router_node

        return read_router_node(recipe)
    try:
        return _decode_node(payload["recipe"], root=True)
    except RecursionError as exc:
        raise ValueError("URL4 Candidate has invalid Recipe topology metadata") from exc


def _encode_topology(value: _RecipeTopology) -> str:
    payload = {"schema": _SCHEMA, "recipe": _encode_node(value)}
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _encode_node(value: _RecipeTopology) -> dict[str, object]:
    payload = _ENCODERS[value.kind](value)
    if value.optional:
        payload["optional"] = True
    return payload


def _encode_model(value: _RecipeTopology) -> dict[str, object]:
    if value.kind == "model":
        assert value.role is not None
        encoded: dict[str, object] = {
            "binding": value.binding,
            "kind": value.kind,
            "name": value.name,
            "named": value.named,
            "role": value.role,
        }
        if value.context:  # written only when present, so a model with no context keeps its bytes
            encoded["context"] = [_encode_node(source) for source in value.context]
        return encoded
    raise AssertionError("model encoder received a non-model node")


def _encode_source(value: _RecipeTopology) -> dict[str, object]:
    # INVARIANT: the request mark (sf.REQUEST, which reads '$input') is JSON null. A query text is
    # a non-blank string, so the mark can never be read as a text, and a text can never be read
    # as the mark. A query model is an object (the model node with the role "query", PD56).
    query = value.query
    return {
        "binding": value.binding,
        "kind": value.kind,
        "limit": value.limit,
        "name": value.name,
        "named": value.named,
        "query": _encode_model(query) if isinstance(query, _RecipeTopology) else query,
        "source": value.source,
    }


def _encode_pipeline(value: _RecipeTopology) -> dict[str, object]:
    return {
        "binding": value.binding,
        "kind": value.kind,
        "name": value.name,
        "named": value.named,
        "stages": [_encode_node(stage) for stage in value.stages],
    }


def _encode_corrective_loop(value: _RecipeTopology) -> dict[str, object]:
    assert value.judge is not None
    return {
        "binding": value.binding,
        "check_route": value.check_route,
        "judge": _encode_node(value.judge),
        "kind": value.kind,
        "max_rounds": value.max_rounds,
        "members": [_encode_node(member) for member in value.members],
        "name": value.name,
        "protocol": value.protocol,
    }


def _encode_self_corrective(value: _RecipeTopology) -> dict[str, object]:
    return {
        "binding": value.binding,
        "check_route": value.check_route,
        "kind": value.kind,
        "max_rounds": value.max_rounds,
        "member": _encode_node(value.members[0]),
        "name": value.name,
        "protocol": value.protocol,
    }


def _encode_fusion(value: _RecipeTopology) -> dict[str, object]:
    assert value.synthesizer is not None
    policy = {}
    if value.quorum != "all":
        policy = {"quorum": value.quorum}
    return {
        **policy,
        "binding": value.binding,
        "kind": value.kind,
        "members": [_encode_node(member) for member in value.members],
        "name": value.name,
        "synthesizer": _encode_node(value.synthesizer),
    }


def _encode_reducer(value: _RecipeTopology) -> dict[str, object]:
    # INVARIANT: the spec is the combine call's intent, so the node carries no spec and no role.
    encoded: dict[str, object] = {"binding": value.binding, "kind": value.kind, "name": value.name}
    if value.signals:  # written only when present, so a reducer without signals keeps its bytes
        encoded["signals"] = [_encode_signal(signal) for signal in value.signals]
    if value.samples:  # written only when present, so every other reducer keeps its bytes
        encoded["samples"] = [
            {"member": sample.member, "sources": [_encode_model(node) for node in sample.sources]}
            for sample in value.samples
        ]
    return encoded


def _encode_signal(signal: _SignalTopology) -> dict[str, object]:
    encoded: dict[str, object] = {"key": signal.key, "source": _encode_model(signal.source)}
    if signal.projection is not None:
        projection = signal.projection
        encoded["projection"] = {
            "binding": projection.binding,
            "kind": projection.kind,
            "name": projection.name,
        }
    return encoded


def _encode_gate(value: _RecipeTopology) -> dict[str, object]:
    encoded: dict[str, object] = {
        "binding": value.binding,
        "kind": value.kind,
        "name": value.name,
        "otherwise": _encode_branch(value.otherwise_branch),
        "then": _encode_branch(value.then_branch),
    }
    if value.panel is not None:
        encoded["panel"] = _encode_node(value.panel)
    if value.decision is not None:
        encoded["decision"] = _encode_node(value.decision)
    if value.selectors:
        encoded["selectors"] = [
            {"binding": node.binding, "kind": node.kind, "name": node.name, "role": node.role}
            for node in value.selectors
        ]
    return encoded


def _encode_branch(value: _RecipeTopology | str | None) -> object:
    if isinstance(value, _RecipeTopology):
        return _encode_node(value)
    if value is None:
        raise AssertionError("a gate node has both branches")
    return value


_ENCODERS: dict[str, Callable[[_RecipeTopology], dict[str, object]]] = {
    "model": _encode_model,
    "reducer": _encode_reducer,
    "pipeline": _encode_pipeline,
    "fusion": _encode_fusion,
    "corrective_loop": _encode_corrective_loop,
    "self_corrective": _encode_self_corrective,
    "gate": _encode_gate,
    "source": _encode_source,
    "router": lambda value: {
        "binding": value.binding,
        "calls": _router_calls(value),
        "kind": value.kind,
        "name": value.name,
    },
}


def _router_calls(value: _RecipeTopology) -> dict[str, object]:
    assert value.router is not None
    return value.router.payload()


def _decode_node(
    value: object, *, root: bool = False, then: bool = False, chained: bool = False
) -> _RecipeTopology:
    """One node; ``root`` says it is the whole Recipe, so a Fusion can have a Router as a direct
    member or as its writer and a Pipeline can end in a generated Gate or a Router; ``then`` says it
    is the ``then`` of such a Gate, where an unnamed Pipeline can end in one of them too (C15 rules
    2a, 2d and 2f).
    ``chained`` says it is the ``otherwise`` of a chained Gate; a Gate there or at the root is one.

    WHY passed, not inferred in the decoders: a Gate panel and a Fusion under a Pipeline are
    Fusion nodes too, and neither takes a Router."""

    if not isinstance(value, dict):
        raise ValueError("URL4 Candidate has invalid Recipe topology metadata")
    # WHY lazy: the generated Gate's reader imports this module.
    from screamingface._evaluation.router_gate_metadata import (
        decode_chained_gate,
        decode_routed_pipeline,
        ends_in_router,
        is_chained_gate,
        is_generated_gate,
        misplaced_gate,
    )
    from screamingface._evaluation.router_topology import written_by_router

    if is_generated_gate(value):
        raise misplaced_gate(value)
    if (root or chained) and is_chained_gate(value):
        return decode_chained_gate(value)
    optional = value.get("optional", False)
    if not isinstance(optional, bool):
        raise ValueError("URL4 Candidate has invalid optional policy metadata")
    value = {key: field for key, field in value.items() if key != "optional"}
    kind = value.get("kind")
    name = _text(value.get("name"))
    routed = not optional and (root or (then and value.get("named") is False))
    # C15 rule 2f: only a Pipeline that ends in an accepted Router, and the root Fusion that one
    # writes, has the binding of that Router's block, which the shared pattern does not name.
    binding = value.get("binding")
    written = root and not optional and written_by_router(value)
    if not (written or (routed and ends_in_router(value))):
        binding = _binding(binding, value)
    decoder = {
        "model": _decode_model,
        "pipeline": decode_routed_pipeline if routed else _decode_pipeline,
        "fusion": _decode_root_fusion if root else _decode_fusion,
        "corrective_loop": _decode_corrective_loop,
        "self_corrective": _decode_self_corrective,
        "gate": _decode_gate,
        "source": _decode_source,
    }.get(kind if isinstance(kind, str) else "")
    if decoder is None:
        raise ValueError("URL4 Candidate has invalid Recipe topology metadata")
    return replace(decoder(value, name, binding), optional=optional)


def _decode_model(
    value: dict[object, object],
    name: str,
    binding: str,
) -> _RecipeTopology:
    expected = {"binding", "kind", "name", "named", "role"}
    if set(value) not in (expected, expected | {"context"}):
        raise ValueError("URL4 Candidate has invalid Model topology metadata")
    named = value["named"]
    role = value["role"]
    # WHY the type first: a JSON array or object has no hash, so the lookup would raise TypeError.
    known = isinstance(role, str) and role in {"model", "synthesis"}
    if not isinstance(named, bool) or not known:
        raise ValueError("URL4 Candidate has invalid Model topology metadata")
    return _RecipeTopology(
        kind="model",
        name=name,
        binding=binding,
        named=named,
        role=cast(_OperationRole, role),
        context=_decode_context(value["context"]) if "context" in value else (),
    )


_SOURCE_INVALID = "URL4 Candidate has invalid source topology metadata"


def _decode_context(value: object) -> tuple[_RecipeTopology, ...]:
    """The context= of a model node (PD37): one or more source nodes, none of them optional."""

    if not isinstance(value, list) or not value:
        raise ValueError(_SOURCE_INVALID)
    sources = tuple(_decode_node(item) for item in value)
    if any(source.kind != "source" or source.optional for source in sources):
        raise ValueError(_SOURCE_INVALID)
    return sources


def _decode_source(
    value: dict[object, object],
    name: str,
    binding: str,
) -> _RecipeTopology:
    """A source node (PD38): exactly its seven keys, a ``source_N`` binding, a well-formed id, a
    query text, the request mark sf.REQUEST (null) or a query model node (PD56), and a limit from
    1 to 20."""

    if set(value) != {"binding", "kind", "limit", "name", "named", "query", "source"}:
        raise ValueError(_SOURCE_INVALID)
    named, query, limit, source = value["named"], value["query"], value["limit"], value["source"]
    if isinstance(query, dict):
        query = _decode_model_leaf(query, role="query", invalid=_SOURCE_INVALID)
    if (
        SOURCE_BINDING.fullmatch(binding) is None
        or not isinstance(named, bool)
        or not (
            query is None
            or isinstance(query, _RecipeTopology)
            or (isinstance(query, str) and query.strip())
        )
        or isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= MAX_LIMIT
        or not is_source_id(source)
    ):
        raise ValueError(_SOURCE_INVALID)
    return _RecipeTopology(
        kind="source",
        name=name,
        binding=binding,
        named=named,
        source=cast(str, source),
        query=cast("str | _RecipeTopology | None", query),
        limit=limit,
    )


def _decode_pipeline(
    value: dict[object, object],
    name: str,
    binding: str,
    *,
    last: Callable[[object], _RecipeTopology] | None = None,
) -> _RecipeTopology:
    """A Pipeline node; ``last`` reads its last stage, where that can be a generated Gate."""

    if set(value) != {"binding", "kind", "name", "named", "stages"}:
        raise ValueError("URL4 Candidate has invalid Pipeline topology metadata")
    named = value["named"]
    stages_value = value["stages"]
    if not isinstance(named, bool) or not isinstance(stages_value, list):
        raise ValueError("URL4 Candidate has invalid Pipeline topology metadata")
    readers = [_decode_node] * (len(stages_value) - 1) + [last or _decode_node]
    # WHY not strict: an empty list still has its one last reader; the next check refuses it.
    stages = tuple(read(stage) for read, stage in zip(readers, stages_value, strict=False))
    if not stages or binding != stages[-1].binding:
        raise ValueError("URL4 Candidate has invalid Pipeline topology metadata")
    return _RecipeTopology(
        kind="pipeline",
        name=name,
        binding=binding,
        named=named,
        stages=stages,
    )


def _decode_root_fusion(
    value: dict[object, object],
    name: str,
    binding: str,
) -> _RecipeTopology:
    """The root Fusion: a direct member may be the closed Router node (C15 rules 2a to 2c), or its
    writer may (rule 2f).

    WHY recognition only: a check of the Router against its siblings, its shape or its calls here
    would refuse a node the chat check must still see as a Router below the root (C12).
    """

    # WHY lazy: the Router node reader imports this module.
    from screamingface._evaluation.router_topology import (
        complete_router,
        read_router_node,
        written_by_router,
    )

    with _RouterSeen() as router:
        # WHY before the first member: the binding check, which this node skips, saw the Router
        # there too, so a refusal of any other part still says where the Router is.
        router.seen = written = written_by_router(cast("dict[str, object]", value))

        def member(item: object) -> _RecipeTopology:
            # INVARIANT (2a): the raw node, with any `optional` key still in it, is what is closed.
            if isinstance(item, dict) and item.get("kind") == "router" and complete_router(item):
                router.seen = True
                return read_router_node(item)
            return _decode_node(item)

        def writer(item: object) -> _RecipeTopology:
            if written and isinstance(item, dict):
                return read_router_node(item)
            return _decode_synthesizer(item)

        return _decode_fusion(value, name, binding, member=member, writer=writer)


def _decode_fusion(
    value: dict[object, object],
    name: str,
    binding: str,
    *,
    member: Callable[[object], _RecipeTopology] = _decode_node,
    writer: Callable[[object], _RecipeTopology] | None = None,
) -> _RecipeTopology:
    expected = {"binding", "kind", "members", "name", "synthesizer"}
    if set(value) not in (expected, expected | {"quorum"}):
        raise ValueError("URL4 Candidate has invalid fusion topology metadata")
    members_value = value["members"]
    if not isinstance(members_value, list):
        raise ValueError("URL4 Candidate has invalid fusion topology metadata")
    members = tuple(member(item) for item in members_value)
    synthesizer = (writer or _decode_synthesizer)(value["synthesizer"])
    if not members or binding != synthesizer.binding:
        raise ValueError("URL4 Candidate has invalid fusion topology metadata")
    return _RecipeTopology(
        quorum=_decode_quorum(value.get("quorum", "all"), len(members)),
        kind="fusion",
        name=name,
        binding=binding,
        members=members,
        synthesizer=synthesizer,
    )


def _decode_quorum(value: object, member_count: int) -> int | Literal["all"]:
    """The quorum of a stored Fusion node, by the authoring rule and with its message.

    WHY the new type: a wrong type is a caller's mistake in ``sf.Fanout(quorum=...)`` and invalid
    data here, and every caller of the readers expects a ValueError for invalid data.
    """

    try:
        return _quorum(value, member_count)
    except TypeError as exc:
        raise ValueError(str(exc)) from exc


def _decode_synthesizer(value: object) -> _RecipeTopology:
    """A Fusion synthesizer is an ordinary node, or a reducer leaf (the only reducer position).

    A reducer node has ``binding``, ``kind`` and ``name``, and may have ``signals`` (OME-1289) and
    ``samples`` (E4b part 7, erd §7).
    """

    if not isinstance(value, dict) or value.get("kind") != "reducer":
        return _decode_node(value)
    if (
        not {"binding", "kind", "name"}
        <= set(value)
        <= {
            "binding",
            "kind",
            "name",
            "signals",
            "samples",
        }
    ):
        raise ValueError(_REDUCER_INVALID)
    binding = _text(value["binding"])
    if SYNTHESIS_BINDING.fullmatch(binding) is None:
        raise ValueError(_REDUCER_INVALID)
    signals = _decode_signals(value["signals"]) if "signals" in value else ()
    samples = _decode_samples(value["samples"]) if "samples" in value else ()
    return _RecipeTopology(
        kind="reducer",
        name=_text(value["name"]),
        binding=binding,
        signals=signals,
        samples=samples,
    )


def _decode_signals(value: object) -> tuple[_SignalTopology, ...]:
    if not isinstance(value, list) or not value:
        raise ValueError(_REDUCER_INVALID)
    signals = tuple(_decode_signal(item) for item in value)
    if len({signal.key for signal in signals}) != len(signals):
        raise ValueError(_REDUCER_INVALID)
    return signals


def _signal_role(key: object) -> _SignalRole | None:  # noqa: PLR0911
    """The ONE key -> role rule: the role of the model call a signal key names, else None."""

    if key == "judge":
        return "judge"
    if not isinstance(key, str):
        return None
    fallback = _FALLBACK_ROLES.get(key)
    if fallback is not None:
        return fallback
    return "writer" if _writer_field(key) is not None else None


def _decode_signal(value: object) -> _SignalTopology:
    if not isinstance(value, dict):
        raise ValueError(_REDUCER_INVALID)
    key = value.get("key")
    role = _signal_role(key)
    if role is None or not isinstance(key, str):
        raise ValueError(_REDUCER_INVALID)
    # FC-I3: a writer_<field> call reads a projection of its field; a judge and a gate fallback
    # call read the Fusion context directly.
    projected = _writer_field(key) is not None
    if set(value) != ({"key", "projection", "source"} if projected else {"key", "source"}):
        raise ValueError(_REDUCER_INVALID)
    projection = _decode_projection(value["projection"]) if projected else None
    return _SignalTopology(key, _decode_signal_source(value["source"], role), projection)


def _decode_projection(value: object) -> _RecipeTopology:
    if not isinstance(value, dict) or set(value) != {"binding", "kind", "name"}:
        raise ValueError(_REDUCER_INVALID)
    binding = value["binding"]
    if (
        value["kind"] != "reducer"
        or value["name"] != "project"
        or not isinstance(binding, str)
        or SYNTHESIS_BINDING.fullmatch(binding) is None
    ):
        raise ValueError(_REDUCER_INVALID)
    return _RecipeTopology(kind="reducer", name="project", binding=binding)


def _decode_signal_source(source: object, role: _SignalRole) -> _RecipeTopology:
    if not isinstance(source, dict) or set(source) != {"binding", "kind", "name", "named", "role"}:
        raise ValueError(_REDUCER_INVALID)
    binding = source["binding"]
    if (
        source["kind"] != "model"
        or source["role"] != role
        or not isinstance(source["named"], bool)
        or not isinstance(binding, str)
        or re.fullmatch(rf"{role}_\d+", binding) is None
    ):
        raise ValueError(_REDUCER_INVALID)
    return _RecipeTopology(
        kind="model", name=_text(source["name"]), binding=binding, named=source["named"], role=role
    )


def _decode_samples(value: object) -> tuple[_SampleTopology, ...]:
    """The sample calls of a reducer (E4b part 7, erd §7): one entry per member, in member order.

    Each entry is exactly ``{"member", "sources"}``; ``member`` is ``member_1``, ``member_2``, ...
    in order; ``sources`` is a non-empty list of sample nodes; every list has one length; no
    binding twice. Any break is the reducer error, so a hand edit never rebuilds as something
    else. WHY no check against the spec ``n`` or the member count here: the url4 recompile
    (``_require_recompiles``) proves both, byte for byte.
    """

    if not isinstance(value, list) or not value:
        raise ValueError(_REDUCER_INVALID)
    samples: list[_SampleTopology] = []
    for index, item in enumerate(value, start=1):
        if not isinstance(item, dict) or set(item) != {"member", "sources"}:
            raise ValueError(_REDUCER_INVALID)
        sources = item["sources"]
        if item["member"] != f"member_{index}" or not isinstance(sources, list) or not sources:
            raise ValueError(_REDUCER_INVALID)
        samples.append(
            _SampleTopology(
                member=f"member_{index}",
                sources=tuple(
                    _decode_model_leaf(source, role="sample", invalid=_REDUCER_INVALID)
                    for source in sources
                ),
            )
        )
    bindings = [source.binding for entry in samples for source in entry.sources]
    if len({len(entry.sources) for entry in samples}) != 1 or len(set(bindings)) != len(bindings):
        raise ValueError(_REDUCER_INVALID)
    return tuple(samples)


def _decode_model_leaf(
    value: object, *, role: Literal["sample", "query"], invalid: str
) -> _RecipeTopology:
    """A model leaf that its owner node holds: the five model keys, kind ``model``, the given
    role and a ``model_N`` binding. ``invalid`` is the error text of the owner.

    WHY its own reader: the role ``sample`` is valid only in a Reducer, and the role ``query``
    only in a source (PD56). ``_decode_model`` refuses the two, so such a model is never a Recipe
    node of its own. The node is never optional and never has context=.
    """

    if not isinstance(value, dict) or set(value) != {
        "binding",
        "kind",
        "name",
        "named",
        "role",
    }:
        raise ValueError(invalid)
    binding, name, named = value["binding"], value["name"], value["named"]
    if (
        value["kind"] != "model"
        or value["role"] != role
        or not isinstance(named, bool)
        or not isinstance(name, str)
        or not name.strip()
        or not isinstance(binding, str)
        or re.fullmatch(r"model_\d+", binding) is None
    ):
        raise ValueError(invalid)
    return _RecipeTopology(kind="model", name=name, binding=binding, named=named, role=role)


def _decode_corrective_loop(
    value: dict[object, object],
    name: str,
    binding: str,
) -> _RecipeTopology:
    expected = {
        "binding",
        "check_route",
        "judge",
        "kind",
        "max_rounds",
        "members",
        "name",
        "protocol",
    }
    if set(value) != expected:
        raise ValueError("URL4 Candidate has invalid CorrectiveLoop topology metadata")
    members_value = value["members"]
    if not isinstance(members_value, list):
        raise ValueError("URL4 Candidate has invalid CorrectiveLoop topology metadata")
    members = tuple(_decode_node(member) for member in members_value)
    if len(members) < 2:
        raise ValueError("URL4 Candidate has invalid CorrectiveLoop topology metadata")
    return _RecipeTopology(
        kind="corrective_loop",
        name=name,
        binding=binding,
        members=members,
        judge=_decode_node(value["judge"]),
        max_rounds=_max_rounds(value["max_rounds"]),
        check_route=_check_route(value["check_route"]),
        protocol=_text(value["protocol"]),
    )


def _decode_self_corrective(
    value: dict[object, object],
    name: str,
    binding: str,
) -> _RecipeTopology:
    expected = {"binding", "check_route", "kind", "max_rounds", "member", "name", "protocol"}
    if set(value) != expected:
        raise ValueError("URL4 Candidate has invalid SelfCorrective topology metadata")
    return _RecipeTopology(
        kind="self_corrective",
        name=name,
        binding=binding,
        members=(_decode_node(value["member"]),),
        max_rounds=_max_rounds(value["max_rounds"]),
        check_route=_check_route(value["check_route"]),
        protocol=_text(value["protocol"]),
    )


_GATE_INVALID = "URL4 Candidate has invalid Gate topology metadata"


def _decode_gate(
    value: dict[object, object],
    name: str,
    binding: str,
    *,
    read_panel: Callable[[object], _RecipeTopology] | None = None,
    read_then: Callable[[object], _RecipeTopology | _BranchWord] | None = None,
    read_otherwise: Callable[[object], _RecipeTopology | _BranchWord] | None = None,
) -> _RecipeTopology:
    """A Gate node (E4c): both branches, an optional panel block, optional selector calls. The
    readers are the ones of a chained Gate, where a branch or the panel's member can be a Router."""

    required = {"binding", "kind", "name", "otherwise", "then"}
    if not required <= set(value) <= required | {"panel", "selectors"}:
        raise ValueError(_GATE_INVALID)
    if GATE_BLOCK.fullmatch(binding) is None:
        raise ValueError(_GATE_INVALID)
    panel = None
    if "panel" in value:
        panel = (read_panel or _decode_node)(value["panel"])
        if panel.kind != "fusion":
            raise ValueError(_GATE_INVALID)
    then = (read_then or _decode_branch)(value["then"])
    otherwise = (read_otherwise or _decode_branch)(value["otherwise"])
    if then == "skip" or (panel is None and "step" in (then, otherwise)):
        raise ValueError(_GATE_INVALID)
    return _RecipeTopology(
        kind="gate",
        name=name,
        binding=binding,
        panel=panel,
        then_branch=then,
        otherwise_branch=otherwise,
        selectors=_decode_selectors(value.get("selectors", [])),
    )


def _decode_branch(value: object) -> _RecipeTopology | _BranchWord:
    if isinstance(value, str):
        if value not in _BRANCH_WORDS:
            raise ValueError(_GATE_INVALID)
        return cast(_BranchWord, value)
    return _decode_node(value)


def _decode_selectors(value: object) -> tuple[_RecipeTopology, ...]:
    if not isinstance(value, list):
        raise ValueError(_GATE_INVALID)
    nodes: list[_RecipeTopology] = []
    for item in value:
        if not isinstance(item, dict) or set(item) != {"binding", "kind", "name", "role"}:
            raise ValueError(_GATE_INVALID)
        binding = item["binding"]
        if (
            item["kind"] != "model"
            or item["role"] != "selector"
            or not isinstance(binding, str)
            or re.fullmatch(r"selector_\d+", binding) is None
        ):
            raise ValueError(_GATE_INVALID)
        nodes.append(
            _RecipeTopology(
                kind="model", name=_text(item["name"]), binding=binding, role="selector"
            )
        )
    return tuple(nodes)


def _has_source(value: _RecipeTopology) -> bool:
    """Whether the topology holds a source node (PD38), as a member, a stage or context."""

    return value.kind == "source" or any(_has_source(child) for child in _topology_children(value))


def _has_router(value: _RecipeTopology) -> bool:
    """Whether the topology is, or holds at any depth, a Router node."""

    return value.kind == "router" or any(_has_router(child) for child in _topology_children(value))


def _has_gate(value: _RecipeTopology) -> bool:
    """Whether the topology holds an E4c Gate: its url4 must then recompile byte for byte."""

    return value.kind == "gate" or any(_has_gate(child) for child in _topology_children(value))


def _topology_children(value: _RecipeTopology) -> tuple[_RecipeTopology, ...]:
    children = (*value.members, *value.stages, *value.context)
    for child in (value.synthesizer, value.judge, value.panel, value.decision):
        if child is not None:
            children += (child,)
    for branch in (value.then_branch, value.otherwise_branch):
        if isinstance(branch, _RecipeTopology):
            children += (branch,)
    return children


def _max_rounds(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("URL4 Candidate has invalid corrective topology metadata")
    return value


def _check_route(value: object) -> str:
    selected = _text(value)
    if not selected.startswith("/"):
        raise ValueError("URL4 Candidate has invalid corrective topology metadata")
    return selected


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("URL4 Candidate has invalid Recipe topology metadata")
    return value


class _RouterBelowRootError(ValueError):
    """Refused metadata that holds a complete Router node below the root (C12 placement).

    INVARIANT: raised by ``_binding`` for a node in a place that takes none, by ``_RouterSeen`` for
    a refusal after an accepted one, and for a generated Gate in a wrong place, each with its usual
    message, so the evaluation and replay readers refuse the metadata with the same text; the chat
    check reads the subtype to refuse the Recipe locally, as chat runs a Router only at the root.
    """


class _RouterSeen:
    """A part of the metadata reader that can accept a Router node (C15 rules 2c and 2e).

    Once ``seen`` is set, a refusal raised inside the ``with`` block keeps its message and becomes
    ``_RouterBelowRootError``. WHY: no binding check says that there is an accepted Router, so a
    malformed node after it would hide it from the chat check (C12).
    """

    __slots__ = ("seen",)

    def __init__(self) -> None:
        self.seen = False

    def __enter__(self) -> _RouterSeen:
        return self

    def __exit__(self, _kind: object, error: BaseException | None, _traceback: object) -> None:
        if not self.seen or isinstance(error, _RouterBelowRootError):
            return
        if isinstance(error, RecursionError):
            # WHY: the same text as the root reader gives a RecursionError.
            invalid = "URL4 Candidate has invalid Recipe topology metadata"
            raise _RouterBelowRootError(invalid) from error
        if isinstance(error, ValueError):
            raise _RouterBelowRootError(str(error)) from error


def _binding(value: object, node: Mapping[str, object] | None = None) -> str:
    selected = _text(value)
    if _BINDING.fullmatch(selected) is None:
        error = _RouterBelowRootError if node is not None and _router_node(node) else ValueError
        raise error("URL4 Candidate has invalid Recipe topology metadata")
    return selected


def _router_node(node: Mapping[str, object]) -> bool:
    # WHY lazy: the Router node reader imports this module.
    from screamingface._evaluation.router_topology import router_below_root

    return router_below_root(node)


__all__: list[str] = []
