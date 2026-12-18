"""The lowering: a chain of the new surface → the internal node values that the compiler reads.

FEATURE (E4b surface, lowering §1–§2): ``lower()`` turns a chain into the internal ``FusionNode``
and reducer nodes that the compiler reads, inside a ``Pipeline`` that holds only recipes (D7-2).
It runs at block close (``block_node``) and once at the first compile entry
(``S/_evaluation/candidate.py``).
INVARIANT (LO-1): pure and deterministic; it makes no call. Idempotent: a lowered value lowers to
itself.
INVARIANT (LO-0): ``lower()`` is the identity on every value that holds no closed block.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from types import MappingProxyType
from typing import Any, Literal, cast

from screamingface._surface.budget import BudgetCondition, WithBudget
from screamingface._surface.chain import Pipeline, Step, _Block, is_step, refuse_step
from screamingface._surface.fanout import Fanout
from screamingface._surface.gate import Branch, Fallback, Gate, is_skip_member
from screamingface._surface.judge import Judge, JudgePick
from screamingface._surface.refs import (
    GateCondition,
    engine_op,
    field_extract,
    is_rule_name,
    with_normalizer,
)
from screamingface._surface.selectors import LabelCondition
from screamingface._surface.steps import (
    ArgMax,
    ArgMin,
    Concat,
    Filter,
    First,
    Mean,
    Median,
    Merge,
    Rank,
    SimilarityVote,
    Vote,
    _ArgBest,
    filter_extract,
)
from screamingface._surface.synthesize import Synthesize
from screamingface.blocks import Extract, ReduceNode
from screamingface.branch import (
    Body,
    BranchCondition,
    BranchNode,
    DecisionReducer,
    LazyDecision,
)
from screamingface.corrective import CorrectiveLoop, SelfCorrective
from screamingface.fields import MergeNode, PickNode
from screamingface.fusion import FusionNode
from screamingface.gate import GateNode
from screamingface.judge import JudgeNode
from screamingface.model import Model
from screamingface.recipe import Recipe, _inferred_name, _inferred_self_name, _kept_name
from screamingface.reducer import (
    _DEFAULT_NORMALIZE,
    BENCHMARK_EXTRACT,
    MeanNode,
    MedianNode,
    Reducer,
    SimilarityVoteNode,
    VoteNode,
    _narrowed,
    _Step,
)
from screamingface.selection import ConcatNode, FilterNode, RankNode

_FA2 = "sf.Fanout signals= needs a reducer: sf.Synthesize reads no signal"
_ABSTAIN: Fallback = "abstain"
# The judge a step is checked with when it is built: the block's own sf.Judge comes at block close.
# INVARIANT: the probe has the shape of every real Judge node (returns="scores", order="max"), so a
# step that passes the check with it also passes at block close.
_PROBE_JUDGE = JudgeNode("probe/judge", returns="scores", rubric="probe")

type _Active = tuple[int, ...]


def lower(value: Recipe) -> Recipe:
    """The internal value of ``value``: a chain lowers stage by stage (LO-4); every other value
    is returned as it is, unless it holds a chain (LO-0).

    A step, a ``Fanout`` or a chain that ends inside a block is refused (CH-8, CH-11).
    """

    return _lower(value, ())


def block_node(block: _Block) -> Recipe:  # noqa: PLR0911
    """The lowered value of one closed block (lowering §2.2), built at block close (CH-9)."""

    fanout = block.fanout
    judge = None if block.judge is None else cast("Judge", block.judge)._node
    if isinstance(block.terminal, Gate) and not block.terminal._one_call():
        if block.narrow:
            raise ValueError(
                "a sf.Gate with a recipe or word branch takes no narrow step before it in this "
                "version"
            )
        return _panel_gate(fanout, block.terminal, judge)
    if not block.narrow and isinstance(block.terminal, Synthesize) and _has_skip_members(fanout):
        # SM-4, SM-23 (E4c): a writer joins only the selected members, so the block gets an
        # implicit labelled sf.Concat: the combine call leaves the skipped members out.
        concat = step_node(Concat(), None)
        return Pipeline([_fusion_of(fanout, concat), _writer(block.terminal)])
    if not block.narrow:
        return _fusion_of(fanout, _terminal(fanout, block.terminal, judge))
    narrow = tuple(step_node(step, judge) for step in block.narrow)
    if isinstance(block.terminal, Synthesize):
        # A selection goes to the writer: the last narrow step is the main step of the combine
        # call, and the steps before it are its spec ``narrow`` list.
        *before, main = narrow
        selection = _narrowed(main, tuple(before))
        return Pipeline([_fusion_of(fanout, selection), _writer(block.terminal)])
    return _fusion_of(fanout, _narrowed(step_node(block.terminal, judge), narrow))


def _has_skip_members(fanout: Fanout) -> bool:
    return any(is_skip_member(member) for member in fanout.members)


def step_node(step: Step, judge: JudgeNode | None) -> Reducer:
    """The reducer node of a reduce or narrow step. ``judge`` is the block's scores judge node;
    only a step that reads ``score:judge`` gets it."""

    return _NODES[type(step)](step, judge if step._reads_judge() else None)


def check_step(step: Step) -> None:
    """Build the reducer node once, so a bad option raises when the step is built.

    WHY the probe judge: a step that reads ``score:judge`` needs the block's ``sf.Judge``, which
    comes at block close (CH-10); with the probe, the node constructor checks every other option
    now.
    """

    step_node(step, _PROBE_JUDGE)


def with_prompt(model: Model, prompt: str) -> Model:
    """``model`` with ``prompt``, every other option kept (O6, SY-1: it has no prompt yet)."""

    return Model(
        model.model,
        name=model._sample_id,
        prompt=prompt,
        params=model.params,
        optional=model.optional,
    )


def _fusion_of(fanout: Fanout, synthesizer: Recipe | Reducer) -> FusionNode:
    return FusionNode(
        _members(fanout),
        name=fanout.name,
        signals=fanout.signals,
        synthesizer=synthesizer,
        quorum=fanout.quorum,
    )


def _members(fanout: Fanout) -> tuple[Recipe, ...]:
    prompt = fanout.prompt
    if prompt is None:
        return tuple(
            _input_gate(member, (), skip_member=True) if is_skip_member(member) else lower(member)
            for member in fanout.members
        )
    # Fanout proved each member is a Model with no prompt (FA-1).
    return tuple(with_prompt(cast("Model", member), prompt) for member in fanout.members)


def _terminal(fanout: Fanout, terminal: Step, judge: JudgeNode | None) -> Recipe | Reducer:
    if isinstance(terminal, Synthesize):
        # FA-2 (erratum E4): with no narrow step, nothing reads the signals.
        if fanout.signals is not None:
            raise ValueError(_FA2)
        return _writer(terminal)
    return step_node(terminal, judge)


def _writer(step: Synthesize) -> Recipe:
    if step.prompt is None:
        return lower(step.model)
    # Synthesize proved the model is a Model with no prompt (SY-1).
    return with_prompt(cast("Model", step.model), step.prompt)


def _vote_node(step: Vote, judge: JudgeNode | None, gate: GateNode | None = None) -> Reducer:
    """A rule name lowers to the named VoteNode, a field or an extract to the ReduceNode block.

    WHY the block form for ``"field:<path>"`` and ``sf.Extract``: the named reducers store an
    operator name only (``S/reducer.py``), so the ReduceNode block is the one node that compiles
    an extractor with arguments (O1).
    """

    if is_rule_name(step.over):
        over = cast("str", step.over)
        # WHY the default marker for "benchmark": VoteNode takes the benchmark's normalizer only
        # when no normalize= was passed (GP-E2); the step holds None for it.
        normalize = _DEFAULT_NORMALIZE if over == BENCHMARK_EXTRACT else step.normalize
        return VoteNode(
            extract=engine_op(over),
            normalize=normalize,
            weights=step.weights,
            judge=judge,
            gate=gate,
        )
    # INVARIANT (GA-6): a gated vote reads a rule name, so it never reaches the block form.
    assert gate is None
    extract = _vote_extract(step)
    if step.weights is None:
        return ReduceNode("plurality", extract=extract)
    options: dict[str, Any] = {} if judge is None else {"judge": judge}
    return ReduceNode("weighted", extract=extract, weights=step.weights, **options)


def _vote_extract(step: Vote) -> Extract:
    """The extract of a field or ``sf.Extract`` vote, with the vote's normalizer in it."""

    if isinstance(step.over, str):
        return field_extract(step.over, step.normalize)
    return with_normalizer(step.over, step.normalize)


def _similarity_vote_node(
    step: SimilarityVote, _judge: JudgeNode | None, gate: GateNode | None = None
) -> Reducer:
    """The SimilarityVoteNode of the step (OME-2183). Unlike a vote, any ``over=`` lowers to the
    one node, because the node holds an operator step with its arguments; it reads no judge."""

    over = step.over
    if is_rule_name(over):
        extract = _Step(engine_op(cast("str", over)))
        normalize = None if step.normalize is None else _Step(step.normalize)
    else:
        selected = (
            field_extract(over, step.normalize)
            if isinstance(over, str)
            else with_normalizer(over, step.normalize)
        )
        extract, normalize = selected._steps()
    return SimilarityVoteNode(
        embedding_model=step.embedding_model,
        threshold=step.threshold,
        extract=extract,
        normalize=normalize,
        gate=gate,
    )


def _statistic_node(step: Median | Mean, _judge: JudgeNode | None) -> Reducer:
    if is_rule_name(step.over):
        named = MedianNode if isinstance(step, Median) else MeanNode
        over = cast("str", step.over)
        return named(extract=engine_op(over), select=step.select, weights=step.weights)
    # The numeric normalizer is the block's own: Reduce sets it on the extract.
    extract = field_extract(step.over, None) if isinstance(step.over, str) else step.over
    options: dict[str, Any] = {} if step.weights is None else {"weights": step.weights}
    op = "median" if isinstance(step, Median) else "mean"
    return ReduceNode(op, select=step.select, extract=extract, **options)


def _gate_node(step: Gate, judge: JudgeNode | None) -> Reducer:
    """A panel gate's decision reducer.

    E4b's one-call form keeps its bytes: a vote on a rule name with ``"abstain"`` or a judge or
    writer fallback is ``VoteNode(..., gate=GateNode(observe, cmp, threshold, otherwise=,
    abstain_band=))``. Every other decision (any reducer step, or the implicit decision-only
    ``Vote()`` of a gate with no step, GT-6) is a ``DecisionReducer``: the step and a gate whose
    ``otherwise`` is ``"abstain"``; the Gate's branches act on the fallback branch (P3).
    """

    when, band = step.when, step.abstain_if
    decision = _decision_step(step)
    if not isinstance(when, GateCondition):
        # sf.answered(): the decision call needs no gate; DECIDE reads its result (CA-10).
        return step_node(decision, judge)
    otherwise = step._otherwise()
    fallback = otherwise if isinstance(otherwise, JudgePick | Synthesize) else _ABSTAIN
    gate = GateNode(
        when.ref.observe,
        when.cmp,
        when.threshold,
        otherwise=_fallback_node(fallback),
        abstain_band=None if band is None else (band.lo, band.hi),
    )
    gated = _gated_node(decision, judge, gate)
    if gated is not None:
        return gated
    node = step_node(decision, judge)
    return DecisionReducer(node, gate)


def _gated_node(decision: Step, judge: JudgeNode | None, gate: GateNode) -> Reducer | None:
    """The node that holds the gate itself (E4b's one-call form): a vote on a rule name, or a
    similarity vote on any extract; None for every other decision."""

    if isinstance(decision, SimilarityVote):
        return _similarity_vote_node(decision, judge, gate)
    if isinstance(decision, Vote) and is_rule_name(decision.over):
        return _vote_node(decision, judge, gate)
    return None


def _decision_step(gate: Gate) -> Step:
    """GT-6: ``then`` when it is a reducer step, else ``otherwise``, else an implicit vote."""

    for value in (gate.then, gate.otherwise):
        if is_step(value) and not isinstance(value, Synthesize):
            return value
    return Vote()


def _panel_gate(fanout: Fanout, gate: Gate, judge: JudgeNode | None) -> BranchNode:
    """A panel gate with a recipe or word branch: the block decides, the branches act (E4c)."""

    decision: Reducer = _gate_node(gate, judge)
    lazy = None
    if isinstance(gate.otherwise, JudgePick | Synthesize):
        # E4c lazy fallback: call #1 decides with no fallback call; the otherwise body is the full
        # E4b gated vote (call #2), with its judge or writer call.
        lazy, decision = decision, LazyDecision(decision)
    chosen = _decision_step(gate)
    when = gate.when

    def body(value: Branch) -> Body:  # noqa: PLR0911
        if value is chosen:
            return decision
        if lazy is not None and value is gate.otherwise:
            return lazy
        if is_step(value):
            return step_node(value, judge)
        return _branch_body(value, ())

    condition = (
        BranchCondition(when.ref.observe, when.cmp, when.threshold)
        if isinstance(when, GateCondition)
        else BranchCondition("answered", "eq", True)
    )
    return BranchNode(
        condition=condition,
        estimates=_estimates(gate),
        then=body(gate.then),
        otherwise=body(gate._otherwise()),
        panel=_fusion_of(fanout, decision),
    )


def _input_gate(gate: Gate, active: _Active, *, skip_member: bool = False) -> BranchNode:
    """An input gate: its internal BranchNode, each recipe branch lowered (E4c). A
    ``skip_member`` of a Fanout (ans:Q16) has no otherwise (None = skip)."""

    when = gate.when
    if isinstance(when, BudgetCondition):
        # BU-6: the unit is resolved against the candidate's sf.WithBudget at compile
        # (BU-12, BU-13).
        condition = BranchCondition(f"budget.remaining:{when.unit or ''}", when.cmp, when.value)
    else:
        assert isinstance(when, LabelCondition)
        condition = BranchCondition(when.observe, when.cmp, when.value, when.selector)
    return BranchNode(
        condition=condition,
        then=_branch_body(gate.then, active),
        otherwise=None if skip_member else _branch_body(gate._otherwise(), active),
        estimates=_estimates(gate),
    )


def _estimates(
    gate: Gate,
) -> tuple[dict[str, float | int] | None, dict[str, float | int] | None]:
    then, otherwise = gate.estimates
    return (
        None if then is None else then._spec(),
        None if otherwise is None else otherwise._spec(),
    )


def _budget(value: WithBudget, active: _Active) -> Recipe:
    inner = _lower(value.recipe, active)
    return (
        value
        if inner is value.recipe
        else WithBudget(inner, budget_usd=value.budget_usd, max_tokens=value.max_tokens)
    )


def _branch_body(value: Branch, active: _Active) -> Body:
    if isinstance(value, str):
        return cast("Body", value)
    assert isinstance(value, Recipe)
    return _lower(value, active)


def _fallback_node(otherwise: Fallback) -> Literal["abstain"] | JudgeNode | Model:
    """The part 5 fallback: the label JudgeNode, or the writer Model (GA-4: one model call)."""

    if isinstance(otherwise, JudgePick):
        return otherwise._node
    if isinstance(otherwise, Synthesize):
        return cast("Model", _writer(otherwise))
    return otherwise


def _rank_node(step: Rank, judge: JudgeNode | None) -> Reducer:
    if judge is not None:
        # WHY the judge keeps order="max": Rank's own order= sets the direction of top_k (D2).
        return RankNode(step.k, by=judge, order=step.order)
    return RankNode(step.k, by_signal=step.by, order=step.order)


def _filter_node(step: Filter, judge: JudgeNode | None) -> Reducer:
    extract = None if step.over is None else filter_extract(step.over)
    return FilterNode(where=step.where, extract=extract, judge=judge)


def _concat_node(step: Concat, _judge: JudgeNode | None) -> Reducer:
    return ConcatNode(step.separator, label=step.label)


def _pick_node(step: _ArgBest, judge: JudgeNode | None) -> Reducer:
    """ArgMax/ArgMin by a signal is the PickNode by signal; by ``score:judge`` it is the scores
    judge as the synthesizer, with ArgMin's ``order="min"`` (select ``best_holder{order:min}``)."""

    if judge is None:
        return PickNode(by_signal=step.by, order=step._order, output=step.output)
    if step._order == "max":
        return judge
    return JudgeNode(
        judge.model, returns="scores", rubric=judge.rubric, params=judge.params, order="min"
    )


def _first_node(step: First, _judge: JudgeNode | None) -> Reducer:
    where = step.where
    return PickNode(
        where.path,
        equals=cast("str | int | float | bool", where.value),
        normalize=where.normalize,
        output=step.output,
    )


def _merge_node(step: Merge, _judge: JudgeNode | None) -> Reducer:
    return MergeNode(step.fields)


def _judge_pick_node(step: JudgePick, _judge: JudgeNode | None) -> Reducer:
    return step._node


# Each reduce and narrow step, and the reducer node it lowers to (lowering §2.2).
_NODES: Mapping[type, Callable[[Any, JudgeNode | None], Reducer]] = MappingProxyType(
    {
        Vote: _vote_node,
        SimilarityVote: _similarity_vote_node,
        Median: _statistic_node,
        Mean: _statistic_node,
        Rank: _rank_node,
        Filter: _filter_node,
        Concat: _concat_node,
        ArgMax: _pick_node,
        ArgMin: _pick_node,
        First: _first_node,
        Merge: _merge_node,
        JudgePick: _judge_pick_node,
        Gate: _gate_node,
    }
)


# The one walk over the recipe containers, with the name rule (_kept_name).
def _lower(value: Recipe, active: _Active) -> Recipe:
    # WHY the active ids: a cyclic value (only built by hand) must reach the compiler, which names
    # the cycle; the lowering leaves a value it is already inside as it is.
    refuse_step(value)
    if id(value) in active:
        return value
    for kind, lowering in _LOWERINGS:
        if isinstance(value, kind):
            return lowering(value, (*active, id(value)))
    return value


def _chain(chain: Pipeline, active: _Active) -> Recipe:
    blocks = any(isinstance(stage, _Block) for stage in chain._stages)
    stages = tuple(
        stage.node if isinstance(stage, _Block) else _lower(stage, active)
        for stage in chain._stages
    )
    if not chain._is_named and len(stages) == 1 and blocks:
        # LO-5: an unnamed chain of one closed block is that block's node; its flag moves there.
        return _optional_node(stages[0]) if chain.optional else stages[0]
    if not blocks and all(new is old for new, old in zip(stages, chain._stages, strict=True)):
        return chain  # LO-0: a chain of recipes that lower to themselves is already lowered
    # LO-6: a named chain keeps its grouping; an unnamed one inside is flattened (LO-4).
    return Pipeline(stages, name=chain.name if chain._is_named else None, optional=chain.optional)


def _optional_node(node: Recipe) -> Recipe:
    if isinstance(node, Pipeline):
        # a block's Pipeline([FusionNode, writer]) is unnamed (lowering §2.2)
        return Pipeline(node._stage_values(), optional=True)
    assert isinstance(node, FusionNode)
    return _rebuilt_fusion(node, node.members, node.synthesizer, optional=True)


def _fusion(fusion: FusionNode, active: _Active) -> Recipe:
    members = _lowered(fusion.members, active)
    synthesizer = fusion.synthesizer
    if not isinstance(synthesizer, Reducer):
        synthesizer = _lower(synthesizer, active)
    if members is fusion.members and synthesizer is fusion.synthesizer:
        return fusion
    return _rebuilt_fusion(fusion, members, synthesizer, optional=fusion.optional)


def _rebuilt_fusion(
    fusion: FusionNode,
    members: Sequence[Recipe],
    synthesizer: Recipe | Reducer,
    *,
    optional: bool,
) -> FusionNode:
    return FusionNode(
        members,
        name=_kept_name(fusion.name, _inferred_name(fusion.members)),
        signals=fusion.signals,
        synthesizer=synthesizer,
        quorum=fusion.quorum,
        optional=optional,
    )


def _loop(loop: CorrectiveLoop, active: _Active) -> Recipe:
    members = _lowered(loop.members, active)
    judge = _lower(loop.judge, active)
    if members is loop.members and judge is loop.judge:
        return loop
    name = _kept_name(loop.name, _inferred_name(loop.members))
    return CorrectiveLoop(members, judge=judge, max_rounds=loop.max_rounds, name=name)


def _solo(solo: SelfCorrective, active: _Active) -> Recipe:
    member = _lower(solo.member, active)
    if member is solo.member:
        return solo
    name = _kept_name(solo.name, _inferred_self_name(solo.member))
    return SelfCorrective(member, max_rounds=solo.max_rounds, name=name)


def _lowered(values: tuple[Recipe, ...], active: _Active) -> tuple[Recipe, ...]:
    """``values`` lowered; the same tuple when no value changed, so LO-0 keeps the object."""

    lowered = tuple(_lower(value, active) for value in values)
    unchanged = all(new is old for new, old in zip(lowered, values, strict=True))
    return values if unchanged else lowered


# The recipe kinds that can hold a chain, and how each one lowers. A Model holds none.
_LOWERINGS: tuple[tuple[type, Callable[[Any, _Active], Recipe]], ...] = (
    (WithBudget, _budget),
    (Gate, _input_gate),
    (Pipeline, _chain),
    (FusionNode, _fusion),
    (CorrectiveLoop, _loop),
    (SelfCorrective, _solo),
)


__all__ = ["block_node", "check_step", "lower"]
