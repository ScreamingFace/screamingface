"""Compile benchmark-agnostic Recipe values into Candidate URL4."""

from __future__ import annotations

import itertools
import re
import warnings
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal

from url4 import Node, RelExpr, RenderError, Text, expr, render, src, struct

from screamingface._environment import SDK_PACKAGE_ROOT
from screamingface._evaluation.combine_sources import CallFingerprint, _SourceCall, member_sources
from screamingface._evaluation.combine_spec import (
    COMBINE_ROUTE,
    SIMILARITY_ROUTE,
    accounting_signal,
    combine_spec_text,
    similarity_spec_text,
)
from screamingface._evaluation.fusion_layers import FusionLayers
from screamingface._evaluation.model import (
    _compiled_operation,
    _member_projection,
    _MemberProjection,
    _model_parameter_assignment,
    _ModelParameterAssignment,
)
from screamingface._evaluation.policy import (
    DEFAULT_ANSWER_PROMPT,
    DEFAULT_SYNTHESIS_PROMPT,
    resolved_params,
    role_default_prompt,
)
from screamingface._evaluation.topology import (
    _operation_shape,
    _RecipeTopology,
    _SampleTopology,
    _SignalTopology,
    _topology_source,
)
from screamingface._operation_bindings import OPERATION_BINDING_PARAM, SOURCE_BINDING
from screamingface._surface.budget import WithBudget
from screamingface._surface.lowering import lower
from screamingface._surface.selectors import LLMClassifier
from screamingface._surface.source_positions import source_refused
from screamingface.branch import GATE_IN_LOOP, BranchNode, LazyDecision, _is_skip_member
from screamingface.corrective import CorrectiveLoop, SelfCorrective
from screamingface.errors import PlanningError
from screamingface.fusion import FusionNode, _consistency_member
from screamingface.model import Model
from screamingface.operation import OperationInfo
from screamingface.pipeline import Pipeline
from screamingface.recipe import OPTIONAL_MEMBERS_ONLY, Recipe
from screamingface.reducer import _JUDGE_CALL_KEYS, Reducer, SimilarityVoteNode
from screamingface.signal_sources import (
    Consistency,
    consistency_seed,
    consistency_source,
    injected_member_params,
)
from screamingface.source import DataSource, _Request, call_parts
from screamingface.warnings import DuplicateMembersWarning, JudgeWriterWarning

if TYPE_CHECKING:
    from screamingface._evaluation.answer_rule import _BenchmarkAnswerRule
    from screamingface._evaluation.benchmark import _CheckSurface
    from screamingface._evaluation.branch import _BranchState, _Reuse, _SkipSelection
    from screamingface._evaluation.operators import _OperatorCatalog

type _CandidateKind = Literal[
    "model", "fusion", "pipeline", "corrective_loop", "self_corrective", "gate", "router"
]
# PD33: a source is a node kind and a member kind, never a Candidate kind.
type _ResolvedKind = _CandidateKind | Literal["source"]
# PD33 (owner decisions A17, A22): the answer of a recipe comes from a model step or a block.
SOURCE_NOT_AN_ANSWER = (
    "a sf.DataSource is not an answer: a recipe must end with a model step or a block"
)
# PD51, spec F37: $input is the request of the run at each depth.
REQUEST_REFERENCE = "$input"


@dataclass(frozen=True, slots=True)
class _CompiledCandidate:
    kind: _CandidateKind
    url4: str
    models: tuple[str, ...]
    operations: tuple[OperationInfo, ...]
    members: tuple[_MemberProjection, ...]
    parameter_assignments: tuple[_ModelParameterAssignment, ...]
    # OME-2183 (ST-S9): the embedding models of the similarity calls, ordered and unique; never in
    # ``models``, so the model preflight sends no chat request to them.
    embedding_models: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _ResolvedRecipe:
    reference: str
    operation_id: str
    name: str
    kind: _ResolvedKind
    models: tuple[str, ...]
    topology: _RecipeTopology
    members: tuple[_ResolvedRecipe, ...] = ()
    calls: tuple[_SourceCall, ...] = ()
    # The reducer's label ("Rank", "Concat", "Reduce('top_k')") when this Recipe's output is a
    # selection for the next Pipeline stage, else None; also the flag the compile checks read.
    selection: str | None = None
    # The member panel (`$panel_N`) a Fanout's synthesizer reads, when the Fanout has one (a
    # numeric quorum, an optional member or a skip-Gate member), else None. A panel Gate's
    # second reducer step reads the same panel.
    panel: str | None = None


# The member params that a consistency sample call sets itself (ans:Q3): it keeps every other
# author param of the member, in author order.
_SAMPLE_PARAMS: frozenset[str] = frozenset({"seed", "temperature"})


@dataclass(frozen=True, slots=True)
class _CompiledSamples:
    """The consistency sample calls of one Fusion (E4b part 7); empty when it declares none."""

    references: Mapping[str, str]  # member_k -> "$panel_M", in member order
    operation_ids: tuple[str, ...]  # op_model_N of every sample call, in compile order
    topology: tuple[_SampleTopology, ...]


_NO_SAMPLES = _CompiledSamples(MappingProxyType({}), (), ())


def entry_recipe(recipe: Recipe, *, warn_judge_writers: bool = True) -> Recipe:
    """The compile entry of a Recipe: lower it, and warn about a judge writer.

    WHY the warning reads the user's own value (review P2 #3, E4b surface lowering §2.4): the
    lowering changes the stages, so only the user's value carries the stage numbers the user
    wrote. WHY lower first: it refuses an open chain (CH-8) before the warning reads the stages.
    ``lower()`` is idempotent, so a lowered value passes through unchanged; the warning runs once,
    at the first entry (``warn_judge_writers=False`` at every later one).
    """

    lowered = lower(recipe)
    if warn_judge_writers:
        _warn_judge_writers(recipe)
    return lowered


def compile_candidate(
    recipe: Recipe,
    *,
    check_surface: _CheckSurface | None = None,
    operators: _OperatorCatalog | None = None,
    benchmark_rule: _BenchmarkAnswerRule | None = None,
    warn_judge_writers: bool = True,
) -> _CompiledCandidate:
    """Compile one complete, benchmark-independent Recipe into Candidate URL4.

    ``check_surface`` is the ONE benchmark-supplied compilation input: a
    corrective loop renders the manifest's advertised check route into its
    check steps (never a hardcoded path). Non-loop Recipes ignore it.

    ``operators`` is the Engine's combine-operator catalog (OME-1289): a reducer
    pins its operator names against it, and a Recipe without a reducer ignores it.

    ``benchmark_rule`` is the benchmark's answer rule, read only by ``extract='benchmark'``.

    ``warn_judge_writers=False`` says an earlier entry already warned on the user's own Recipe
    (the Evaluation entry does); the compile always lowers (LO-3).
    """

    recipe = entry_recipe(recipe, warn_judge_writers=warn_judge_writers)
    try:
        first = _CandidateCompiler(
            check_surface=check_surface, operators=operators, benchmark_rule=benchmark_rule
        )
        compiled = first.compile(recipe)
        if not first.reads_accounting:
            return compiled
        # WHY a second pass: I-C2 counts claimants over the whole expression, which is known only
        # after a full compile (a later stage or a sibling Fusion may reuse a member's call). The
        # compile is deterministic, so both passes see the same calls.
        return _CandidateCompiler(
            check_surface=check_surface,
            operators=operators,
            benchmark_rule=benchmark_rule,
            claims=first.claims,
            warned_fusions=first.warned_fusions,
        ).compile(recipe)
    except RenderError as exc:
        raise PlanningError(
            "The SDK could not encode Candidate generation parameters for the SF Engine",
            code="invalid_candidate_parameter",
            permanent=True,
            details={"reason": str(exc)},
        ) from exc


def recipes_need_operators(recipes: Sequence[Recipe]) -> bool:
    """Whether any Recipe holds a reducer, i.e. compiling needs the Engine's operator catalog."""

    return any(_needs_operators(recipe) for recipe in recipes)


def _needs_operators(value: Recipe | Reducer) -> bool:
    if isinstance(value, Reducer):
        return True
    # WHY lazy: the Router compiler imports this module's helpers at load (C15 slice).
    from screamingface._evaluation.router_compile import supports_router
    from screamingface._surface.router import Router
    from screamingface._surface.steps import Vote

    if isinstance(value, Router):
        # WHY a direct branch, not _children: a Vote is a surface step, which the other
        # _children callers do not handle, and a Router is root-only, so nothing recurses.
        # INVARIANT (G2): only a shape the compiler admits asks for the catalog, so a held
        # shape keeps its requests and its refusal exactly.
        return isinstance(value.synthesizer, Vote) and supports_router(value)
    return any(_needs_operators(child) for child in _children(value))


def _children(value: Recipe) -> tuple[Recipe | Reducer, ...]:
    if isinstance(value, FusionNode):
        children: tuple[Recipe | Reducer, ...] = (*value.members, value.synthesizer)
    elif isinstance(value, Pipeline):
        children = value._stage_values()
    elif isinstance(value, CorrectiveLoop):
        children = (*value.members, value.judge)
    elif isinstance(value, SelfCorrective):
        children = (value.member,)
    elif isinstance(value, WithBudget):
        children = (value.recipe,)
    elif isinstance(value, BranchNode):
        children = tuple(
            child
            for child in (value.panel, value.then, value.otherwise)
            if isinstance(child, Recipe | Reducer)
        )
    else:
        children = ()
    return children


def _refuse_gates_in_loop(loop: CorrectiveLoop | SelfCorrective) -> None:
    """GT-27 (ans:Q26): a loop runs its members in an isolated recorder, so a Gate's budget and
    attribution would break inside one; refuse a Gate in a member or the judge."""

    pending: list[Recipe | Reducer] = list(_children(loop))
    while pending:
        value = pending.pop()
        if isinstance(value, BranchNode):
            raise ValueError(GATE_IN_LOOP)
        if isinstance(value, Recipe):
            pending.extend(_children(value))


class _CandidateCompiler:
    """Compile one immutable Recipe while preserving every declared invocation position."""

    def __init__(
        self,
        *,
        check_surface: _CheckSurface | None = None,
        operators: _OperatorCatalog | None = None,
        benchmark_rule: _BenchmarkAnswerRule | None = None,
        claims: Mapping[CallFingerprint, int] | None = None,
        warned_fusions: set[int] | None = None,
    ) -> None:
        self._sources: list[Node] = []
        self._operations: list[OperationInfo] = []
        self._parameter_assignments: list[_ModelParameterAssignment] = []
        self._active: set[int] = set()
        self._warned_fusions: set[int] = set() if warned_fusions is None else warned_fusions
        self._model_count = 0
        self._synthesis_count = 0
        self._panel_count = 0
        self._judge_count = 0
        self._writer_count = 0
        self._check_surface = check_surface
        self._operators = operators
        self._benchmark_rule = benchmark_rule
        self._claims = claims
        self._fingerprints: Counter[CallFingerprint] = Counter()
        self._reads_accounting = False
        # E4c: the Gate renderer's counters and active tree, and the depth of gated bodies being
        # compiled (a model call inside one carries its binding param, branch-core D3).
        self._branch: _BranchState | None = None
        self._gated_depth = 0
        # E4c lazy fallback: the signal calls a decision call made, which call #2 reads again. Set
        # only while _reducer_synthesizer compiles the signals of a `reuse=` combine call.
        self._reused_signals: Mapping[str, _SignalTopology] = MappingProxyType({})
        # E4c LF-22: the consistency samples of each combine call (by binding), which a Gate's
        # second reducer step reads again (`_Reuse.samples`).
        self._samples: dict[str, _CompiledSamples] = {}
        # E4c skip members: the sources a member Gate puts before the panel (its AFTER and DECIDE),
        # and the member Gate being compiled now.
        self._hoist: list[Node] | None = None
        self._skip_member: int | None = None
        # E4c budget: the candidate's sf.WithBudget (every call then carries its binding param).
        self._budget: WithBudget | None = None
        # OME-1741: the Fusion contexts that reach a nested Fusion, bound as `context_N` sources.
        self._layers = FusionLayers()
        # PD34/PD52 sf.DataSource values: their own counter (`source_N`), and the memo that gives
        # one call to equal values in each position. One dict for each nested scope
        # (`_capture_recipe`): an entry is read in its own scope and in each scope inside it, never
        # outside.
        self._source_count = 0
        self._source_memo: list[dict[tuple[object, ...], _ResolvedRecipe]] = [{}]

    @cached_property
    def _similarities(self) -> dict[str, tuple[str, str]]:
        """OME-2183: each similarity binding of this compile, in order, with its spec text and its
        embedding model. A Gate's second reducer step reuses a binding with an equal spec.

        WHY a cached property and not a line of ``__init__``: only a recipe with a
        sf.SimilarityVote needs it, and the binding number is the size of this dict.
        """

        return {}

    @property
    def claims(self) -> Mapping[CallFingerprint, int]:
        """How many model calls of this compile send each (path, params) fingerprint."""

        return MappingProxyType(self._fingerprints)

    @property
    def reads_accounting(self) -> bool:
        """Whether a reducer of this compile read an accounting signal (it needs `sources`)."""

        return self._reads_accounting

    @property
    def warned_fusions(self) -> set[int]:
        """The Fusions that already warned about duplicate members (pass 2 must not warn again)."""

        return self._warned_fusions

    def compile(self, recipe: Recipe) -> _CompiledCandidate:
        if getattr(recipe, "optional", False):
            raise ValueError(OPTIONAL_MEMBERS_ONLY)
        if isinstance(recipe, WithBudget):
            # BU-1 (ans:Q19): the one cap of the candidate; the inner recipe compiles as usual.
            self._budget, recipe = recipe, recipe.recipe
        # Corrective loops are ROOT-ONLY by construction (member/judge positions
        # reject them), so this dispatch is the single loop entry point.
        if isinstance(recipe, CorrectiveLoop | SelfCorrective):
            # WHY lazy: corrective imports _children from this module at load, so a top-level
            # import here would be a cycle.
            from screamingface._evaluation.corrective import _compile_corrective

            _refuse_gates_in_loop(recipe)
            root = _compile_corrective(self, recipe, self._check_surface)
        else:
            # WHY lazy: the Router compiler imports this module's helpers at load (C15 slice).
            from screamingface._evaluation.router_compile import compile_router
            from screamingface._surface.router import Router

            root = (
                compile_router(self, recipe) if isinstance(recipe, Router) else self._recipe(recipe)
            )
            if root.selection is not None:
                raise ValueError(
                    f"a sf.{root.selection} must be followed by sf.Synthesize: {recipe.name!r} "
                    "ends the candidate with a selection"
                )
        kind = root.kind
        # PD33: a source alone, and a recipe whose result is a source call (the last stage of a
        # Pipeline, a writer), are refused here, at compile time and before any request. WHY not
        # in `>>`: a chain is built step by step and can end with a source for a moment.
        if kind == "source" or SOURCE_BINDING.fullmatch(root.reference.removeprefix("$")):
            raise ValueError(SOURCE_NOT_AN_ANSWER)
        members = (
            tuple(
                _member_projection(
                    operation_id=resolved.operation_id,
                    name=member.name,
                    kind=resolved.kind,
                    # PD33: a source member has no model routes. The route of its query model is
                    # in the models of the Candidate, through the step that reads the source.
                    models=() if resolved.kind == "source" else resolved.models,
                )
                for member, resolved in zip(recipe.members, root.members, strict=True)
            )
            if isinstance(recipe, FusionNode | CorrectiveLoop)
            else ()
        )
        sources = [*self._sources, *self._budget_source(), _topology_source(root.topology)]
        return _CompiledCandidate(
            kind=kind,
            url4=render(expr(*sources, intent=Text(root.reference))),
            models=root.models,
            operations=tuple(self._operations),
            members=members,
            parameter_assignments=tuple(self._parameter_assignments),
            embedding_models=_ordered_unique(
                tuple(model for _, model in self._similarities.values())
            ),
        )

    def _branch_state(self) -> _BranchState:
        """The Gate renderer's state for this compile (E4c), created on the first Gate."""

        if self._branch is None:
            from screamingface._evaluation.branch import _BranchState

            self._branch = _BranchState()
        return self._branch

    def _attributed(
        self, binding: str, params: tuple[tuple[str, str], ...]
    ) -> tuple[tuple[str, str], ...]:
        """``params`` with the ``binding`` param first inside a gated body (branch-core D3).

        WHY: the Engine attributes a call by its (path, params) fingerprint; in a gated body the
        fingerprint must have one claimant, and a body call that did not run must not be confused
        with a sibling on the same route.
        """

        attributed = self._gated_depth or self._budget is not None
        return ((OPERATION_BINDING_PARAM, binding), *params) if attributed else params

    def _selector_call(self, selector: LLMClassifier, binding: str) -> None:
        """One LLMClassifier call (E4c selectors): ``;optional``, so a failure takes the default."""

        route = _canonical_model(selector.model.model)
        params = ((OPERATION_BINDING_PARAM, binding), *resolved_params(selector.model.params))
        call = self._count_call(binding, _model_route(route), params)
        self._sources.append(
            src(
                RelExpr(
                    path=call.path,
                    context=render(struct({"input": "$input"})),
                    intent=Text(_url4_text(selector._template())),
                    params=params,
                ),
                name=binding,
                weight=0.0,
                required=False,
            )
        )
        operation_id = f"op_{binding}"
        self._operations.append(
            _compiled_operation(
                id=operation_id, kind="selector", label="label model selector", depends_on=()
            )
        )
        self._record_parameter_assignment(operation_id, route, selector.model.params)

    def _budget_source(self) -> tuple[Node, ...]:
        """BU-1: the candidate's Budget as a typed budget annotation on one marker source, with the
        execution annotation ``budget_mode=advisory`` (the calls that always run may pass it)."""

        budget = self._budget
        if budget is None:
            return ()
        return (
            src(
                Text("budget"),
                name="_sf_budget",
                weight=0.0,
                budgets=budget._caps(),
                annotations=(("budget_mode", "advisory"),),
            ),
        )

    def _append_source(self, value: Node) -> None:
        """Attach one source owned by a composite compiler extension."""

        self._sources.append(value)

    def _capture_recipe(
        self,
        recipe: Recipe,
        *,
        input_context: str,
        input_dependencies: tuple[str, ...] = (),
        synthesis: bool,
        member_params: Mapping[str, bool | int] | None = None,
    ) -> tuple[_ResolvedRecipe, tuple[Node, ...]]:
        """Compile a nested Recipe and detach its sources for isolated placement."""

        start = len(self._sources)
        # PD35: the captured sources go in a nested expression, so a source call made here is not
        # visible outside it or in a sibling slot; a call of an outer scope is visible here.
        self._source_memo.append({})
        try:
            resolved = self._recipe(
                recipe,
                input_context=input_context,
                input_dependencies=input_dependencies,
                synthesis=synthesis,
                member_params=member_params,
            )
        finally:
            self._source_memo.pop()
        if resolved.selection is not None:
            raise ValueError(
                f"a sf.{resolved.selection} block cannot feed a corrective loop: its selection "
                "goes only to the sf.Synthesize that closes the block"
            )
        captured = tuple(self._sources[start:])
        del self._sources[start:]
        return resolved, captured

    def _recipe(  # noqa: PLR0911
        self,
        recipe: Recipe,
        *,
        input_context: str = "$input",
        input_dependencies: tuple[str, ...] = (),
        synthesis: bool = False,
        member_params: Mapping[str, bool | int] | None = None,
    ) -> _ResolvedRecipe:
        identity = id(recipe)
        if identity in self._active:
            raise ValueError(f"Candidate graph contains a cycle at {recipe.name!r}")
        self._active.add(identity)
        try:
            if isinstance(recipe, DataSource):
                return self._source(
                    recipe, input_context=input_context, input_dependencies=input_dependencies
                )
            if isinstance(recipe, Model):
                return self._model(
                    recipe,
                    input_context=input_context,
                    input_dependencies=input_dependencies,
                    synthesis=synthesis,
                    member_params=member_params,
                )
            if isinstance(recipe, FusionNode):
                return self._compile_fusion(recipe, input_context, input_dependencies)
            if isinstance(recipe, Pipeline):
                return self._pipeline(
                    recipe,
                    input_context=input_context,
                    input_dependencies=input_dependencies,
                    synthesis=synthesis,
                )
            if isinstance(recipe, BranchNode):
                from screamingface._evaluation.branch import compile_branch

                return compile_branch(
                    self,
                    recipe,
                    input_context=input_context,
                    input_dependencies=input_dependencies,
                )
            raise TypeError("candidate must be a sf.Model or a sf.Pipeline")
        finally:
            self._active.remove(identity)

    def _compile_fusion(  # noqa: PLR0911
        self, fusion: FusionNode, input_context: str, input_dependencies: tuple[str, ...]
    ) -> _ResolvedRecipe:
        # WHY first (OME-1741): a Fusion used as another Fusion's synthesizer reads the outer
        # context by reference, so its members and its own context see JSON text, never quoted
        # url4 text; the source goes before its members, which read it.
        input_context, bound = self._layers.bind(input_context)
        if bound is not None:
            self._sources.append(bound)
        # INVARIANT: refused here, past the engine's 8 layers, before any call of it compiles.
        self._layers.layers(input_context)
        member_params = injected_member_params(fusion.signals)
        if any(_is_skip_member(member) for member in fusion.members):
            from screamingface._evaluation.branch import compile_skip_fusion

            return compile_skip_fusion(self, fusion, input_context, input_dependencies)
        if fusion.quorum == "all" and not any(member.optional for member in fusion.members):
            members = tuple(
                self._recipe(
                    member,
                    input_context=input_context,
                    input_dependencies=input_dependencies,
                    member_params=member_params,
                )
                for member in fusion.members
            )
            _reject_selection_members(members)
            return self._fusion(
                fusion,
                members,
                input_context=input_context,
                input_dependencies=input_dependencies,
            )
        captured = tuple(
            self._capture_recipe(
                member,
                input_context=input_context,
                input_dependencies=input_dependencies,
                synthesis=False,
                member_params=member_params,
            )
            for member in fusion.members
        )
        members = tuple(member for member, _ in captured)
        _reject_selection_members(members)
        self._panel_count += 1
        panel = f"panel_{self._panel_count}"
        slots = tuple(
            src(
                expr(*sources, intent=Text(member.reference)),
                name=f"member_{index}",
                weight=1.0,
                required=not fusion.members[index - 1].optional,
            )
            for index, (member, sources) in enumerate(captured, 1)
        )
        # Only complete member results contribute. Metadata, intermediate stages,
        # the upstream input, and synthesis must never count toward this floor.
        quorum = len(members) if fusion.quorum == "all" else fusion.quorum
        # WHY broadcast for a reducer (OME-1289 unit 13): the text panel joins `member_i: answer`
        # lines that a combine call cannot split safely; the broadcast panel gives one JSON row
        # per member that answered, named and exact. A model reads the text panel, as before.
        reads_rows = isinstance(fusion.synthesizer, Reducer)
        self._sources.append(
            src(
                expr(*slots, intent=Text(""), broadcast=reads_rows, params={"quorum": quorum}),
                name=panel,
                weight=0.0,
            )
        )
        if reads_rows:
            resolved = self._fusion(
                fusion,
                members,
                input_context=input_context,
                input_dependencies=input_dependencies,
                panel=f"${panel}",
            )
        else:
            context = render(struct({"input": input_context, "outputs": f"${panel}"}))
            resolved = self._fusion(
                fusion,
                members,
                input_context=input_context,
                input_dependencies=input_dependencies,
                context=context,
            )
        return replace(resolved, panel=f"${panel}")

    def _model(
        self,
        model: Model,
        *,
        input_context: str,
        input_dependencies: tuple[str, ...],
        synthesis: bool,
        member_params: Mapping[str, bool | int] | None = None,
        query: bool = False,
    ) -> _ResolvedRecipe:
        """One model call. ``query=True`` is the query model of a source (PD55, PD56): the role
        and the label are ``query``, and a model with no prompt gets the prompt of A27."""

        role = "synthesis" if synthesis else ("query" if query else "model")
        # A27: a query model with no prompt gets the query prompt, never the answer prompt.
        prompt = model.prompt or role_default_prompt(role)
        # WHY after the author params (U4-D5, P12): a Fusion that declares sf.Logprob or
        # sf.Entropy adds `logprobs` (and `top_logprobs`) to each member call, and the preflight
        # reads them from the parameter assignment like any author param.
        selected: Mapping[str, str | int | float | bool] = (
            {**model.params, **member_params} if member_params else model.params
        )
        route = _canonical_model(model.model)
        # PD37: each context source is a call before the model call; it reads the model's input.
        sources = tuple(
            self._source(source, input_context=input_context, input_dependencies=input_dependencies)
            for source in model.context or ()
        )
        self._model_count += 1
        binding = f"model_{self._model_count}"
        params = self._attributed(binding, resolved_params(selected))
        operation_id = f"op_{binding}"
        call = self._count_call(binding, _model_route(route), params)
        self._sources.append(
            src(
                RelExpr(
                    path=call.path,
                    context=_model_context(input_context, sources),
                    intent=Text(_url4_text(prompt)),
                    params=params,
                ),
                name=binding,
                weight=0.0,
            )
        )
        self._operations.append(
            _compiled_operation(
                id=operation_id,
                kind="synthesis" if synthesis else "model",
                label=f"{model.name} {role if role != 'model' else 'answer'}",
                depends_on=_ordered_unique(
                    (*input_dependencies, *(source.operation_id for source in sources))
                ),
            )
        )
        self._record_parameter_assignment(operation_id, route, selected)
        return _ResolvedRecipe(
            reference=f"${binding}",
            operation_id=operation_id,
            name=model.name,
            kind="model",
            # A source with a query model gives the route of that model (PD55); a source with a
            # text query or sf.REQUEST gives none, so these models do not change.
            models=_ordered_unique((*(r for s in sources for r in s.models), route)),
            topology=_RecipeTopology(
                kind="model",
                optional=model.optional,
                name=model.name,
                binding=binding,
                named=model._sample_id is not None,
                role=role,
                context=tuple(source.topology for source in sources),
            ),
            calls=(call,),
        )

    def _source(
        self,
        source: DataSource,
        *,
        input_context: str,
        input_dependencies: tuple[str, ...],
    ) -> _ResolvedRecipe:
        """One source call (PD34), or the call of an equal value that has the same query (PD52).

        The call is not a model call: it is not counted as a claimant and has no parameter
        record. A text query and ``sf.REQUEST`` (``'$input'``, PD51) read no binding, so the
        operation depends on no operation and one value is one call in each position. A query
        model (PD55) reads the input of the step: the source call then reads ``'$model_N'``, its
        operation depends on the operation of the query model, and ``models`` has that route.
        """

        query = source.query
        writer: _ResolvedRecipe | None = None
        query_node: str | _RecipeTopology | None
        if isinstance(query, Model):
            writer = self._query_model(
                query, input_context=input_context, input_dependencies=input_dependencies
            )
            # WHY no _url4_text: the query is the raw reference '$model_N', which the call reads.
            query_text, query_node = writer.reference, writer.topology
        elif isinstance(query, _Request):
            query_text, query_node = REQUEST_REFERENCE, None
        else:
            query_text, query_node = _url4_text(query), query
        # INVARIANT (PD52): the key holds each field that the call or its node writes. For a text
        # query and sf.REQUEST it has no input part. For a query model the reference '$model_N'
        # stands for the model and its input (see _query_model); a text query cannot be equal to
        # it, because _url4_text writes each '$' of a text two times. Two values that share a
        # call thus always have equal nodes and equal edges.
        key: tuple[object, ...] = (
            "source",
            source.source,
            query_text,
            source.limit,
            source.name,
            source._explicit_name is not None,
            source.optional,
        )
        found = self._remembered(key)
        if found is not None:
            return found
        self._source_count += 1
        binding = f"source_{self._source_count}"
        self._sources.append(source_call(source, binding=binding, query_text=query_text))
        node = _RecipeTopology(
            kind="source",
            name=source.name,
            binding=binding,
            named=source._explicit_name is not None,
            optional=source.optional,
            source=source.source,
            query=query_node,
            limit=source.limit,
        )
        kind, suffix = _operation_shape(node)
        operation_id = f"op_{binding}"
        self._operations.append(
            _compiled_operation(
                id=operation_id,
                kind=kind,
                label=f"{source.name} {suffix}",
                # WHY no edge without a query model: the call reads only text or '$input'
                # (PD51), so one shared call has the same edges in each position (PD52).
                depends_on=() if writer is None else (writer.operation_id,),
            )
        )
        resolved = _ResolvedRecipe(
            reference=f"${binding}",
            operation_id=operation_id,
            name=source.name,
            kind="source",
            models=() if writer is None else writer.models,
            topology=node,
        )
        self._source_memo[-1][key] = resolved
        return resolved

    def _query_model(
        self,
        query: Model,
        *,
        input_context: str,
        input_dependencies: tuple[str, ...],
    ) -> _ResolvedRecipe:
        """The call of a query model (PD55), or the call of an equal model with the same input.

        The query model is a model leaf: it has its counter ``model_N``, its parameter record
        and its route in ``models``. With no prompt it gets the prompt of A27 (``_model``, by
        its role).

        WHY a memo of its own: two sources that have equal query models and get the same input
        ask the same question, so they share one call of the model (the request is paid one
        time for each Case). The scopes are the scopes of the source memo (PD35).
        """

        # INVARIANT: the key holds each field of the model that the call or its node writes, in
        # the form that the call writes it. WHY the canonical route, the prompt after A27 and
        # the params as the call encodes them: two spellings of one route, a model with no
        # prompt and one with the A27 text, and the params ``{"seed": 1}`` and ``{"seed": "1"}``
        # write the same call, and the reader builds one value from them. With two calls here,
        # the URL4 text does not compile again to the same bytes.
        key: tuple[object, ...] = (
            "query-model",
            _canonical_model(query.model),
            query.name,
            query._sample_id is not None,
            query.prompt or role_default_prompt("query"),
            tuple(sorted(resolved_params(query.params))),
            input_context,
            input_dependencies,
        )
        found = self._remembered(key)
        if found is not None:
            return found
        writer = self._model(
            query,
            input_context=input_context,
            input_dependencies=input_dependencies,
            synthesis=False,
            query=True,
        )
        self._source_memo[-1][key] = writer
        return writer

    def _remembered(self, key: tuple[object, ...]) -> _ResolvedRecipe | None:
        """The entry of ``key`` in this scope or in a scope around it (PD35)."""

        for scope in reversed(self._source_memo):
            found = scope.get(key)
            if found is not None:
                return found
        return None

    def _count_call(
        self, binding: str, path: str, params: tuple[tuple[str, str], ...]
    ) -> _SourceCall:
        """Record one model call of the expression (combine calls are never counted)."""

        call = _SourceCall(binding, path, params)
        self._fingerprints[call.fingerprint] += 1
        return call

    def _fusion(
        self,
        fusion: FusionNode,
        members: tuple[_ResolvedRecipe, ...],
        *,
        input_context: str,
        input_dependencies: tuple[str, ...],
        context: str | None = None,
        panel: str | None = None,
        skip: _SkipSelection | None = None,
        reuse: _Reuse | None = None,
    ) -> _ResolvedRecipe:
        binding = self._next_binding("synthesis")
        operation_id = f"op_{binding}"
        dependencies = tuple(member.operation_id for member in members)
        synthesizer = fusion.synthesizer
        if isinstance(synthesizer, Reducer):
            return self._reducer_synthesizer(
                fusion,
                synthesizer,
                members,
                binding=binding,
                operation_id=operation_id,
                input_context=input_context,
                input_dependencies=input_dependencies,
                dependencies=dependencies,
                panel=panel,
                skip=skip,
                reuse=reuse,
            )
        context = context if context is not None else _fusion_context(input_context, members)
        if not isinstance(synthesizer, Model):
            # A recipe synthesizer may open with a Fusion, which then binds this context.
            self._layers.record(context, input_context)
        if isinstance(synthesizer, Model):
            return self._model_synthesizer(
                fusion,
                synthesizer,
                members,
                binding=binding,
                operation_id=operation_id,
                context=context,
                dependencies=dependencies,
            )
        return self._recipe_synthesizer(
            fusion, synthesizer, members, context=context, dependencies=dependencies
        )

    def _model_synthesizer(
        self,
        fusion: FusionNode,
        model: Model,
        members: tuple[_ResolvedRecipe, ...],
        *,
        binding: str,
        operation_id: str,
        context: str,
        dependencies: tuple[str, ...],
    ) -> _ResolvedRecipe:
        # PD37: sf.Synthesize refuses a writer with context= when it is built; this guard keeps
        # the rule under python -O, so a writer's sources are never dropped.
        if model.context is not None:
            raise ValueError(source_refused("sf.Synthesize model"))
        synthesizer = _canonical_model(model.model)
        prompt = model.prompt or DEFAULT_SYNTHESIS_PROMPT
        call = self._count_call(
            binding,
            _model_route(synthesizer),
            self._attributed(binding, resolved_params(model.params)),
        )
        self._sources.append(
            src(
                RelExpr(
                    path=call.path,
                    context=context,
                    intent=Text(_url4_text(prompt)),
                    params=call.params,
                ),
                name=binding,
                weight=0.0,
            )
        )
        self._operations.append(
            _compiled_operation(
                id=operation_id,
                kind="synthesis",
                label=f"{fusion.name} synthesis",
                depends_on=dependencies,
            )
        )
        self._record_parameter_assignment(operation_id, synthesizer, model.params)
        return _ResolvedRecipe(
            reference=f"${binding}",
            operation_id=operation_id,
            name=fusion.name,
            kind="fusion",
            models=_ordered_unique((*_member_models(members), synthesizer)),
            topology=_RecipeTopology(
                kind="fusion",
                quorum=fusion.quorum,
                optional=fusion.optional,
                name=fusion.name,
                binding=binding,
                members=tuple(_required_topology(member) for member in members),
                synthesizer=_RecipeTopology(
                    kind="model",
                    name=model.name,
                    binding=binding,
                    named=model._sample_id is not None,
                    role="synthesis",
                ),
            ),
            members=members,
            calls=(*_member_calls(members), call),
        )

    def _recipe_synthesizer(
        self,
        fusion: FusionNode,
        synthesizer: Recipe,
        members: tuple[_ResolvedRecipe, ...],
        *,
        context: str,
        dependencies: tuple[str, ...],
    ) -> _ResolvedRecipe:
        # WHY: a complete Recipe used as the synthesizer receives the same explicit
        # question-and-panel value as a direct Model synthesizer. Its internal serial or
        # parallel topology remains ordinary Recipe compilation rather than a special path.
        resolved_synthesizer = self._recipe(
            synthesizer,
            input_context=context,
            input_dependencies=dependencies,
            synthesis=True,
        )
        return _ResolvedRecipe(
            reference=resolved_synthesizer.reference,
            operation_id=resolved_synthesizer.operation_id,
            name=fusion.name,
            kind="fusion",
            models=_ordered_unique((*_member_models(members), *resolved_synthesizer.models)),
            topology=_RecipeTopology(
                kind="fusion",
                quorum=fusion.quorum,
                optional=fusion.optional,
                name=fusion.name,
                binding=resolved_synthesizer.reference.removeprefix("$"),
                members=tuple(_required_topology(member) for member in members),
                synthesizer=_required_topology(resolved_synthesizer),
            ),
            members=members,
            calls=(*_member_calls(members), *resolved_synthesizer.calls),
            selection=resolved_synthesizer.selection,
        )

    def _reducer_synthesizer(
        self,
        fusion: FusionNode,
        reducer: Reducer,
        members: tuple[_ResolvedRecipe, ...],
        *,
        binding: str,
        operation_id: str,
        input_context: str,
        input_dependencies: tuple[str, ...],
        dependencies: tuple[str, ...],
        panel: str | None = None,
        skip: _SkipSelection | None = None,
        reuse: _Reuse | None = None,
    ) -> _ResolvedRecipe:
        """Compile a reducer to ONE combine call whose intent is the canonical spec.

        WHY the ``binding`` param: the Engine attributes an operation's output by the
        call's ``(path, params)`` fingerprint, and every combine call shares one path,
        so the binding name is what keeps two reducers' evidence apart. ``panel`` is the
        reference of a quorum Fusion's broadcast panel; the combine call and its signal calls
        then read it in place of every member's output. A Fusion that declares ``sf.Consistency``
        also gets one sample panel per member (``_sample_panels``); the combine call reads them
        from the context key ``samples``.
        """

        if self._operators is None:
            raise ValueError(
                "a reducer needs the SF Engine operator catalog to compile; "
                "evaluate it through a sf.Client"
            )
        # WHY once per Fusion object: a corrective loop recompiles its member Fusion every round.
        if id(fusion) not in self._warned_fusions:
            self._warned_fusions.add(id(fusion))
            _warn_duplicate_members(fusion)
        spec = combine_spec_text(
            reducer,
            member_count=len(members),
            operators=self._operators,
            benchmark_rule=self._benchmark_rule,
            signals=fusion.signals,
        )
        sources = self._claim_accounting_sources(fusion, reducer, members)
        # E4b part 7: the sample calls come after the members and before the signal calls, so the
        # operation order is members, samples, signals, combine.
        samples = (
            reuse.samples
            if reuse is not None and reuse.samples is not None
            else self._sample_panels(fusion, input_context, input_dependencies)
        )
        self._samples[binding] = samples
        # Lazy: reducer_signals imports this module's helpers at module top.
        from screamingface._evaluation.reducer_signals import _compile_signals

        plan = reducer._combine_plan()
        outer = self._reused_signals
        if reuse is not None:
            self._reused_signals = reuse.signals
        try:
            signals = _compile_signals(
                self,
                fusion,
                plan,
                members,
                input_context=input_context,
                dependencies=dependencies,
                panel=panel,
            )
        finally:
            self._reused_signals = outer
        # OME-2183 (ST-S13): the similarity call comes after the signals, before the combine call.
        similarity = self._similarity_source(
            fusion, reducer, members, input_context, dependencies, panel, skip, reuse
        )
        # The combine call reads the same question-and-panel value a Model synthesizer does,
        # plus the references of the model calls it reads (the signals).
        self._append_combine(
            binding=binding,
            operation_id=operation_id,
            context=_fusion_context(
                input_context,
                members,
                signals.references,
                sources=sources,
                panel=panel,
                samples=samples.references,
                skip=skip,
                similarity=None if similarity is None else f"${similarity.binding}",
            ),
            spec_text=spec,
            label=f"{fusion.name} combine",
            # WHY the samples last (P7): S/_case_views.py takes depends_on[:len(members)] as the
            # member producers, so the members stay first and the signal calls keep their place.
            # The similarity call goes after them (OME-2183), so no other recipe changes.
            depends_on=(
                *dependencies,
                *signals.operation_ids,
                *samples.operation_ids,
                *(() if similarity is None else (f"op_{similarity.binding}",)),
            ),
            # E4c lazy fallback: call #1 of a gated vote with a judge or writer fallback decides.
            phase="decide" if isinstance(reducer, LazyDecision) else None,
        )
        return _ResolvedRecipe(
            reference=f"${binding}",
            operation_id=operation_id,
            name=fusion.name,
            kind="fusion",
            models=_ordered_unique((*_member_models(members), *signals.models)),
            topology=_RecipeTopology(
                kind="fusion",
                quorum=fusion.quorum,
                optional=fusion.optional,
                name=fusion.name,
                binding=binding,
                members=tuple(_required_topology(member) for member in members),
                synthesizer=_RecipeTopology(
                    kind="reducer",
                    name=reducer.name,
                    binding=binding,
                    signals=signals.topology,
                    samples=samples.topology,
                    similarity=similarity,
                ),
            ),
            members=members,
            # AIDEV-NOTE: the combine call itself is never a claimant; judge and writer calls
            # stay out too, because their `binding` param already makes their fingerprint unique;
            # so do the consistency sample calls (E4b part 7).
            calls=_member_calls(members),
            selection=reducer._step_name() if plan.kind == "selection" else None,
        )

    def _similarity_source(
        self,
        fusion: FusionNode,
        reducer: Reducer,
        members: tuple[_ResolvedRecipe, ...],
        input_context: str,
        dependencies: tuple[str, ...],
        panel: str | None,
        skip: _SkipSelection | None,
        reuse: _Reuse | None,
    ) -> _RecipeTopology | None:
        """The similarity call of a sf.SimilarityVote (contracts C1), else None.

        The call reads the step's question and members (``outputs`` or ``panel``, and a skip
        selection), never ``samples``, ``signals`` or ``sources``: the Engine route refuses them.
        WHY the reuse (E4c lazy fallback): call #2 of a gated vote reads the matrix of call #1 when
        the two similarity specs are equal, so the members are embedded once.
        """

        node = _similarity_node(reducer)
        if node is None:
            return None
        if self._operators is None:
            raise RuntimeError("the operator catalog is checked before a similarity call compiles")
        spec = similarity_spec_text(node, member_count=len(members), operators=self._operators)
        reused = None if reuse is None else reuse.similarity
        if (
            reused is not None
            and reused in self._similarities
            and self._similarities[reused][0] == spec
        ):
            binding = reused
        else:
            binding = self._next_binding("similarity")
            self._similarities[binding] = (spec, node.embedding_model)
            self._sources.append(
                src(
                    RelExpr(
                        path=SIMILARITY_ROUTE,
                        context=_fusion_context(input_context, members, panel=panel, skip=skip),
                        intent=Text(spec),
                        params=((OPERATION_BINDING_PARAM, binding),),
                    ),
                    name=binding,
                    weight=0.0,
                )
            )
        topology = _RecipeTopology(
            kind="model", name=fusion.name, binding=binding, role="similarity"
        )
        if binding != reused:
            kind, suffix = _operation_shape(topology)
            self._operations.append(
                _compiled_operation(
                    id=f"op_{binding}",
                    kind=kind,
                    label=f"{fusion.name} {suffix}",
                    depends_on=dependencies,
                )
            )
        return topology

    def _claim_accounting_sources(
        self, fusion: FusionNode, reducer: Reducer, members: tuple[_ResolvedRecipe, ...]
    ) -> dict[str, dict[str, dict[str, str]]] | None:
        """The context `sources`: only when the reducer reads an accounting signal (SG#5, SG#6),
        or when the Fusion declares sf.Logprob or sf.Entropy (erd §4: the Engine finds each
        member's reply logprobs by the same call fingerprints)."""

        if accounting_signal(reducer) is None and not injected_member_params(fusion.signals):
            return None
        self._reads_accounting = True
        return member_sources([member.calls for member in members], self._claims or {})

    def _sample_panels(
        self, fusion: FusionNode, input_context: str, input_dependencies: tuple[str, ...]
    ) -> _CompiledSamples:
        """The consistency sample calls of each member, one broadcast panel per member (E4b part
        7, erd §2–§3).

        WHY ``quorum=0`` and optional slots: a failed sample drops its slot and never fails the
        Case (ans:Q4). The panel number is the next one after any member panel.
        """

        source = consistency_source(fusion.signals)
        if source is None:
            return _NO_SAMPLES
        references: dict[str, str] = {}
        topology: list[_SampleTopology] = []
        for position, value in enumerate(fusion.members, 1):
            # INVARIANT (CN-I2): a Fusion that declares sf.Consistency has only sf.Model members.
            member = _consistency_member(position, value)
            calls = [
                self._sample_call(
                    member,
                    position,
                    index,
                    source,
                    input_context=input_context,
                    input_dependencies=input_dependencies,
                )
                for index in range(1, source.n + 1)
            ]
            self._panel_count += 1
            panel = f"panel_{self._panel_count}"
            self._sources.append(
                src(
                    expr(
                        *(slot for slot, _ in calls),
                        intent=Text(""),
                        broadcast=True,
                        params={"quorum": 0},
                    ),
                    name=panel,
                    weight=0.0,
                )
            )
            references[f"member_{position}"] = f"${panel}"
            topology.append(_SampleTopology(f"member_{position}", tuple(node for _, node in calls)))
        return _CompiledSamples(
            references=MappingProxyType(references),
            operation_ids=tuple(
                f"op_{node.binding}" for entry in topology for node in entry.sources
            ),
            topology=tuple(topology),
        )

    def _sample_call(
        self,
        member: Model,
        position: int,
        index: int,
        source: Consistency,
        *,
        input_context: str,
        input_dependencies: tuple[str, ...],
    ) -> tuple[Node, _RecipeTopology]:
        """Sample ``index`` of member ``position``: its optional slot, its operation and its
        parameter assignment.

        WHY the binding param first: it keeps the sample's fingerprint apart from every member
        call (SC-I1). The call is never a claimant (I-C2), so it does not go to ``_count_call``.
        """

        route = _canonical_model(member.model)
        self._model_count += 1
        binding = f"model_{self._model_count}"
        selected: dict[str, str | int | float | bool] = {
            **{name: value for name, value in member.params.items() if name not in _SAMPLE_PARAMS},
            "temperature": source.temperature,
            "seed": consistency_seed(position, index),
        }
        call = src(
            RelExpr(
                path=_model_route(route),
                context=input_context,
                intent=Text(_url4_text(member.prompt or DEFAULT_ANSWER_PROMPT)),
                params=((OPERATION_BINDING_PARAM, binding), *resolved_params(selected)),
            ),
            name=binding,
            weight=0.0,
        )
        node = _RecipeTopology(kind="model", name=member.name, binding=binding, role="sample")
        kind, suffix = _operation_shape(node)
        self._operations.append(
            _compiled_operation(
                id=f"op_{binding}",
                kind=kind,
                label=f"{member.name} {suffix}",
                depends_on=input_dependencies,
            )
        )
        self._record_parameter_assignment(f"op_{binding}", route, selected)
        slot = src(
            expr(call, intent=Text(f"${binding}")),
            name=f"sample_{index}",
            weight=1.0,
            required=False,
        )
        return slot, node

    def _pipeline(
        self,
        pipeline: Pipeline,
        *,
        input_context: str,
        input_dependencies: tuple[str, ...],
        synthesis: bool,
    ) -> _ResolvedRecipe:
        context = input_context
        dependencies = input_dependencies
        models: tuple[str, ...] = ()
        calls: tuple[_SourceCall, ...] = ()
        resolved: _ResolvedRecipe | None = None
        stage_topologies: list[_RecipeTopology] = []
        for index, stage in enumerate(pipeline._stage_values()):
            resolved = self._recipe(
                stage,
                input_context=context,
                input_dependencies=dependencies,
                synthesis=synthesis and index == 0,
            )
            context = resolved.reference
            dependencies = (resolved.operation_id,)
            models = _ordered_unique((*models, *resolved.models))
            calls = (*calls, *resolved.calls)
            stage_topologies.append(_required_topology(resolved))
        assert resolved is not None
        return _ResolvedRecipe(
            reference=resolved.reference,
            operation_id=resolved.operation_id,
            name=pipeline.name,
            kind="pipeline",
            models=models,
            topology=_RecipeTopology(
                kind="pipeline",
                optional=pipeline.optional,
                name=pipeline.name,
                binding=resolved.reference.removeprefix("$"),
                named=pipeline._is_named,
                stages=tuple(stage_topologies),
            ),
            calls=calls,
            selection=resolved.selection,
        )

    def _append_combine(
        self,
        *,
        binding: str,
        operation_id: str,
        context: str,
        spec_text: str,
        label: str,
        depends_on: tuple[str, ...],
        phase: Literal["decide"] | None = None,
    ) -> None:
        """Attach one ``/ensemble/combine/v1`` source and its ``combine`` operation."""

        params: tuple[tuple[str, str], ...] = ((OPERATION_BINDING_PARAM, binding),)
        if phase is not None:
            params = (*params, ("phase", phase))
        self._sources.append(
            src(
                RelExpr(
                    path=COMBINE_ROUTE,
                    context=context,
                    intent=Text(spec_text),
                    params=params,
                ),
                name=binding,
                weight=0.0,
            )
        )
        self._operations.append(
            _compiled_operation(id=operation_id, kind="combine", label=label, depends_on=depends_on)
        )

    def _next_binding(self, prefix: Literal["synthesis", "judge", "writer", "similarity"]) -> str:
        """The next ``<prefix>_N`` binding; each prefix counts on its own."""

        if prefix == "synthesis":
            self._synthesis_count += 1
            number = self._synthesis_count
        elif prefix == "judge":
            self._judge_count += 1
            number = self._judge_count
        elif prefix == "similarity":
            # INVARIANT: the caller stores the new binding in ``_similarities`` at once.
            number = len(self._similarities) + 1
        else:
            self._writer_count += 1
            number = self._writer_count
        return f"{prefix}_{number}"

    def _append_operation(self, operation: OperationInfo) -> None:
        """Attach one operation owned by a composite compiler extension."""

        self._operations.append(operation)

    def _record_parameter_assignment(
        self,
        operation_id: str,
        model: str,
        params: Mapping[str, str | int | float | bool],
    ) -> None:
        if not params:
            return
        self._parameter_assignments.append(
            _model_parameter_assignment(
                operation_id=operation_id,
                model=model,
                params=params,
            )
        )


def source_call(source: DataSource, *, binding: str, query_text: str) -> Node:
    """The one call of a source (PD34): ``source_N:0.0:/syfthub(owner/slug)!'<query>';limit=L``.

    PD49, PD50: the provider table gives the route and the id of the provider (the full id
    ``syfthub/owner/slug`` gives ``/syfthub`` and ``owner/slug``), so the bytes of the call do
    not change. ``query_text`` is the compiled query: a text through ``_url4_text`` (the escape
    of a prompt), or ``'$input'`` for sf.REQUEST (PD51). ``limit`` is always written. WHY a
    module function: the compile and the call of a source alone (PD44) make the same call.
    """

    route, provider_id = call_parts(source.source)
    return src(
        RelExpr(
            path=route,
            context=provider_id,
            intent=Text(query_text),
            params=(("limit", str(source.limit)),),
        ),
        name=binding,
        weight=0.0,
    )


def _model_context(input_context: str, sources: tuple[_ResolvedRecipe, ...]) -> str:
    """The context of a model call: its input, or with context= the object of PD37,
    ``{input: <input>, outputs: {member_1: '$source_1', ...}}`` (the form a writer reads)."""

    if not sources:
        return input_context
    outputs = {f"member_{index}": source.reference for index, source in enumerate(sources, 1)}
    return render(struct({"input": input_context, "outputs": outputs}))


def _fusion_context(
    input_context: str,
    members: tuple[_ResolvedRecipe, ...],
    signals: Mapping[str, str] | None = None,
    *,
    sources: Mapping[str, object] | None = None,
    panel: str | None = None,
    samples: Mapping[str, str] | None = None,
    skip: _SkipSelection | None = None,
    similarity: str | None = None,
) -> str:
    """Build canonical JSON at runtime so arbitrary answers remain safely escaped.

    Key order is input, outputs (or panel), samples, similarity, signals, sources. ``similarity``
    (the reference of a sf.SimilarityVote's similarity call, OME-2183 P7) is written only when
    given, so every other combine call keeps its bytes. ``samples`` (the panel
    reference of each member's consistency samples, E4b part 7) and ``signals`` (the references of
    the model calls a reducer reads) are written only when not empty, and ``sources`` only when
    given, so a Fusion without them keeps its exact bytes (SG#6). WHY ``samples`` before
    ``signals``: the replay rule ``_CONTEXT_SIGNALS`` (S/url4.py) finds ``signals`` at the end.
    ``panel`` replaces ``outputs`` for a quorum Fusion: it lists only the members that answered
    (OME-1557).
    """

    value: dict[str, object] = {"input": input_context}
    if panel is None:
        value["outputs"] = {
            f"member_{index}": member.reference for index, member in enumerate(members, 1)
        }
    else:
        value["panel"] = panel
    # WHY before samples and signals: the replay rule _CONTEXT_SIGNALS finds signals at the end.
    value.update(_skip_context(skip))
    if samples:
        value["samples"] = dict(samples)
    if similarity is not None:
        value["similarity"] = similarity
    if signals:
        value["signals"] = dict(signals)
    if sources is not None:
        value["sources"] = sources
    return render(struct(value))


def _warn_duplicate_members(fusion: FusionNode) -> None:
    """Warn for each group of direct Model members that send one identical request.

    Any reducer synthesizer triggers it, a named reducer or a sf.Reduce block alike (BK-D7): the
    check runs in _reducer_synthesizer, which every Reducer reaches.

    WHY: the gateway keys its response cache on the request, so equal members may be served
    by one cached answer and a vote would count it N times. The key is what the compiler
    actually sends (canonical route, effective prompt, encoded params), so names never count
    and a spelling that renders the same request is the same member. Recipe members are
    skipped: their inner requests are compiled elsewhere.

    The key also has the context of the member (PD37): a model with context= sends its source
    documents, so it is not the same request as the model without them.
    """

    groups: dict[
        tuple[str, str, tuple[tuple[str, str], ...], tuple[str, ...] | None], list[int]
    ] = {}
    for position, member in enumerate(fusion.members, start=1):
        if isinstance(member, Model):
            key = (
                _canonical_model(member.model),
                member.prompt or DEFAULT_ANSWER_PROMPT,
                tuple(sorted(resolved_params(member.params))),
                # WHY repr: sf.DataSource is not hashable (__hash__ = None), and its repr shows each
                # field that its source call and binding depend on.
                None if member.context is None else tuple(repr(item) for item in member.context),
            )
            groups.setdefault(key, []).append(position)
    for (route, _prompt, _params, _context), positions in groups.items():
        if len(positions) >= 2:
            warnings.warn(
                f"sf.Fanout {fusion.name!r}: members {_positions(positions)} send the same request "
                f"to {route!r}; identical requests may be served by one cached answer. "
                "Use sf.samples() for independent samples.",
                DuplicateMembersWarning,
                skip_file_prefixes=(SDK_PACKAGE_ROOT,),
            )


def _positions(positions: list[int]) -> str:
    head = ", ".join(str(position) for position in positions[:-1])
    return f"{head} and {positions[-1]}"


def _warn_judge_writers(recipe: Recipe) -> None:
    """Run the judge-writer check (JW-1) once on each Pipeline of the user's own Recipe.

    WHY once per Pipeline object, walked before the compile: a corrective loop compiles its member
    every round, the accounting pass compiles the whole Recipe a second time (JW-D2), and one
    Pipeline object may sit in two places. The seen set also stops a cyclic value, which only the
    compiler names.
    """

    seen: set[int] = set()
    pending: list[Recipe | Reducer] = [recipe]
    while pending:
        value = pending.pop()
        if isinstance(value, Reducer) or id(value) in seen:
            continue
        seen.add(id(value))
        if isinstance(value, Pipeline):
            # gap b: an unnamed chain is never named by its inferred name, which lists the member
            # routes; the message names only its stages.
            named = value.name if value._is_named else None
            # WJ-1: the chain before the lowering: a closed block is one stage.
            _warn_judge_writer(named, value._stage_values())
            # E6: a block that lowers to Pipeline([FusionNode, writer]) holds a judge and a writer;
            # it is named by its stage in the user's chain.
            for position, inner in value._block_pipelines():
                _warn_block_judge_writer(named, position, inner._stage_values())
            pending.extend(reversed(value._held_recipes()))
        else:
            pending.extend(reversed(_children(value)))


def _warn_judge_writer(name: str | None, stages: tuple[Recipe, ...]) -> None:
    """Warn when a stage writes with the model that judged the stage just before it (JW-1).

    WHY a warning and not an error (ans:Q1): one strong model in two roles is a legal recipe,
    but the epic rule is "the writer is not the scorer", so the researcher must hear it before
    the run is paid. Only adjacent stages count, and only a direct Model writer (P10). Both
    sides go through _canonical_model, so "/a/b" and "a/b" are one model (review M2). The
    message names the Pipeline (only when the user named it: ``name`` is None for an unnamed
    chain), the two stage positions and the route, never a prompt, a rubric or a member.
    """

    for position, (stage, following) in enumerate(itertools.pairwise(stages), start=1):
        if not isinstance(following, Model):
            continue
        route = _canonical_model(following.model)
        if route not in _judge_routes(stage):
            continue
        pair = f"stages {position} and {position + 1}"
        subject = f"Pipeline {name!r}: {pair}" if name is not None else pair[:1].upper() + pair[1:]
        warnings.warn(
            f"{subject} use the same model {route!r}: stage {position} scores the members as the "
            f"judge, and stage {position + 1} writes the answer, so the writer is also the scorer. "
            "Give one of the two stages another model, or keep both and ignore this warning.",
            JudgeWriterWarning,
            skip_file_prefixes=(SDK_PACKAGE_ROOT,),
        )


def _warn_block_judge_writer(name: str | None, position: int, stages: tuple[Recipe, ...]) -> None:
    """Warn when a block's writer uses the model that judged the block's members (E6, JW-1).

    WHY only the first pair: the block lowers to ``[FusionNode, writer, ...]``; a writer recipe
    that is a chain flattens in after it, and the walk checks that recipe on its own.
    """

    judged, writer = stages[0], stages[1]
    if not isinstance(writer, Model):
        return
    route = _canonical_model(writer.model)
    if route not in _judge_routes(judged):
        return
    stage = f"stage {position} (a fanout block)"
    subject = f"Pipeline {name!r}: {stage}" if name is not None else stage[:1].upper() + stage[1:]
    warnings.warn(
        f"{subject} uses the same model {route!r} for its judge and its writer: the judge scores "
        "the members, and the writer writes the answer, so the writer is also the scorer. Give "
        "the judge or the writer another model, or keep both and ignore this warning.",
        JudgeWriterWarning,
        skip_file_prefixes=(SDK_PACKAGE_ROOT,),
    )


def _judge_routes(  # noqa: PLR0911
    stage: Recipe, active: frozenset[int] = frozenset()
) -> frozenset[str]:
    """The canonical routes of the judges that a stage's answer comes from, else empty (P9).

    WHY a set: a gated vote may read two judges (a scores judge and the gate's fallback label
    judge), and a writer on either model is also a scorer (review P5 #2). "judge" is E4a's key,
    paired with exactly the three ways the Engine reads a judge (the judge reducer, scores@1 by
    judge, score:judge).
    WHY the writer recipe (7d product gap a): a block whose ``sf.Synthesize`` writer is a recipe
    answers with that recipe's last stage, so a judge there judged the stage's answer. The
    ``active`` ids stop a cyclic value (only built by hand), which the compiler names.
    """

    if isinstance(stage, BranchNode) and id(stage) not in active:
        # E4c: a Gate's judges are its panel's and its branches' (a lazy E4b fallback judge sits
        # in the otherwise body, call #2).
        return frozenset(
            route
            for value in (stage.panel, stage.then, stage.otherwise)
            for route in _judge_routes_of(value, active | {id(stage)})
        )
    answer = _answer_value(stage)
    if id(stage) in active or answer is None:
        return frozenset()
    if isinstance(answer, Recipe):
        return _judge_routes(answer, active | {id(stage)})
    return frozenset(
        _canonical_model(call.model)
        for call in answer._combine_plan().signal_calls
        if call.key in _JUDGE_CALL_KEYS
    )


def _judge_routes_of(value: object, active: frozenset[int]) -> frozenset[str]:
    if isinstance(value, LazyDecision):
        value = value.full
    if isinstance(value, Recipe):
        return _judge_routes(value, active)
    if isinstance(value, Reducer):
        return frozenset(
            _canonical_model(call.model)
            for call in value._combine_plan().signal_calls
            if call.key in _JUDGE_CALL_KEYS
        )
    return frozenset()


def _answer_value(stage: Recipe) -> Recipe | Reducer | None:
    """What gives a stage its answer: a chain's last stage, a FusionNode's synthesizer (its
    reducer, or its writer recipe), else nothing a judge can read."""

    if isinstance(stage, Pipeline):
        stages = stage._stage_values()
        return stages[-1] if stages else None
    return stage.synthesizer if isinstance(stage, FusionNode) else None


def _skip_context(skip: _SkipSelection | None) -> dict[str, object]:
    """E4c skip members (C11): each skip-Gate member's DECIDE record, and a numeric quorum's floor,
    in that order; empty when there is none."""

    entries: dict[str, object] = {}
    if skip is not None and skip.selection:
        entries["selection"] = dict(skip.selection)
    if skip is not None and skip.floor is not None:
        entries["floor"] = skip.floor
    return entries


def _similarity_node(reducer: Reducer) -> SimilarityVoteNode | None:
    """The similarity vote a combine call compiles: the reducer, or a lazy call #1's full vote."""

    inner = reducer.full if isinstance(reducer, LazyDecision) else reducer
    return inner if isinstance(inner, SimilarityVoteNode) else None


def _member_calls(members: tuple[_ResolvedRecipe, ...]) -> tuple[_SourceCall, ...]:
    return tuple(call for member in members for call in member.calls)


def _member_models(members: tuple[_ResolvedRecipe, ...]) -> tuple[str, ...]:
    return tuple(route for member in members for route in member.models)


def _reject_selection_members(members: tuple[_ResolvedRecipe, ...]) -> None:
    """A selection goes only to the stage that closes its block, so it is never a member."""

    for member in members:
        if member.selection is not None:
            raise ValueError(
                f"a sf.{member.selection} block cannot be a sf.Fanout member: its selection "
                "goes only to the sf.Synthesize that closes the block"
            )


def _required_topology(value: _ResolvedRecipe) -> _RecipeTopology:
    return value.topology


def _canonical_model(model: str) -> str:
    return model.removeprefix("/")


def _model_route(model: str) -> str:
    if _MODEL_ROUTE_RE.fullmatch(model) is None:
        raise PlanningError(
            f"Model {model!r} cannot be addressed by this Engine because its id is not a "
            "valid URL4 expression path. Choose a model returned by `sf.models.list()`.",
            code="invalid_model_route",
            permanent=True,
            details={"model": model},
        )
    return "/" + model


_MODEL_ROUTE_RE = re.compile(r"[A-Za-z0-9\-_.~]+(?:/[A-Za-z0-9\-_.~]+)*", re.ASCII)


def _ordered_unique(values: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))


def _url4_text(value: str) -> str:
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    normalized = normalized.replace("\n", "\u2028").replace("\t", " ")
    unsupported = next(
        (character for character in normalized if character < " " or character == "\x7f"),
        None,
    )
    if unsupported is not None:
        raise ValueError(
            f"Candidate prompt contains unsupported control character U+{ord(unsupported):04X}"
        )
    return normalized.replace("$", "$$")


__all__: list[str] = []
