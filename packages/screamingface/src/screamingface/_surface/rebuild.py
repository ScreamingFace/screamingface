"""The url4 rebuild as a chain of the new surface (E4b surface unit 6, rebuild-display §1).

FEATURE: ``rebuild(url4)`` gives the chain value a url4 describes and the code that builds it,
with every step named through the module alias ``sf`` (``candidate = sf.Fanout(...) >> ...``).
WHY one decode path: the url4 decode and the node rebuild (``S/url4.py``) give the internal node
values, and ``surface_value`` converts them with the inverse of the lowering table (lowering §2.2).
So the url4 checks run once, and only the conversion is new.
INVARIANT (RB-1): the rebuilt value compiles to the url4 it came from, byte for byte, or the
rebuild is refused with the "cannot rebuild" message.
``Url4.to_python()`` is ``import screamingface as sf`` and this code, so the alias ``sf`` is the
real ``screamingface``.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, cast

from screamingface._signals import signal
from screamingface._surface.budget import Estimate, remaining
from screamingface._surface.chain import Pipeline, Step
from screamingface._surface.fanout import Fanout
from screamingface._surface.gate import Fallback, Gate
from screamingface._surface.judge import Judge, JudgePick
from screamingface._surface.outcomes import fail
from screamingface._surface.refs import (
    FieldEquals,
    GateBand,
    GateCondition,
    GateRef,
    _condition,
    agreement,
    answered,
    field,
    with_normalizer,
)
from screamingface._surface.render import code, dispatch, model_options
from screamingface._surface.selectors import label as label_ref
from screamingface._surface.selectors import labels as labels_ref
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
)
from screamingface._surface.synthesize import Synthesize
from screamingface.blocks import _REVERSE_RULES, Extract, ReduceNode
from screamingface.branch import BranchNode, DecisionReducer, LazyDecision
from screamingface.corrective import CorrectiveLoop, SelfCorrective
from screamingface.fields import MergeNode, PickNode
from screamingface.fusion import FusionNode
from screamingface.gate import GateNode
from screamingface.judge import JudgeNode
from screamingface.model import Model
from screamingface.recipe import Recipe, _inferred_name, _inferred_self_name, _kept_name
from screamingface.reducer import (
    BENCHMARK_EXTRACT,
    MeanNode,
    MedianNode,
    Reducer,
    SimilarityVoteNode,
    VoteNode,
    _cannot_rebuild,
    _narrow_steps,
)
from screamingface.selection import ConcatNode, FilterNode, RankNode
from screamingface.source import DataSource

if TYPE_CHECKING:
    from screamingface.url4 import _DecodedCandidate

_CANNOT_REBUILD = "URL4 Candidate has a recipe this SDK version cannot rebuild"
_FIELD_PREFIX = "field:"


class _Unexpressible(Exception):
    """A node value that has no new-surface form; ``_converted`` names it "cannot rebuild".

    WHY a dedicated exception: only these refusals become "cannot rebuild", so a programming error
    in a converter surfaces as itself.
    """


@dataclass(frozen=True, slots=True)
class Rebuilt:
    """A rebuilt url4: the chain value and the one line of code that builds it through the alias
    ``sf`` (``Url4.to_python()`` lays a long chain out over lines, ``render.code``)."""

    value: Recipe
    python: str


def rebuild(url4: str) -> Rebuilt:
    """The chain a url4 describes, and its code; ValueError when the new surface cannot say it."""

    # WHY lazy: S/url4.py imports the compiler, which imports this package's lowering
    from screamingface.url4 import _decode_candidate

    return rebuild_decoded(_decode_candidate(url4))


def rebuild_decoded(decoded: _DecodedCandidate) -> Rebuilt:
    """``rebuild`` of a url4 that ``S/url4.py`` decoded and checked (``Url4.to_python()``)."""

    from screamingface.url4 import (
        _recipe_from_topology,
        _recompiles,
        _replay_check_surface,
        _with_budget,
    )

    if decoded.topology.kind == "router":
        # WHY: the sf.Router code rendering is not in the root select="one" slice (C15 render
        # consumer), so a decoded Router is refused here, never left to the topology walker.
        raise ValueError(_CANNOT_REBUILD)
    # editable: a model call whose prompt is its role's default comes back with no prompt
    node = _recipe_from_topology(decoded.topology, decoded.calls, editable=True)
    value = _with_budget(decoded.candidate, surface_value(node))
    check_surface = _replay_check_surface(decoded.topology)
    if not _recompiles(decoded.candidate, value, decoded.calls, check_surface=check_surface):
        raise ValueError(_CANNOT_REBUILD)
    # WHY no width: Rebuilt.python is one line; Url4.to_python lays a long chain out (render.code)
    return Rebuilt(value, code(value, "candidate", width=sys.maxsize))


def surface_value(value: Recipe) -> Recipe:
    """An internal node ``value`` in the new surface: a FusionNode becomes a block, a Pipeline a
    chain."""

    convert = dispatch(_RECIPES, value)
    if convert is None:  # pragma: no cover - the url4 topology has no other kind
        raise ValueError(_CANNOT_REBUILD)
    return convert(value)


def _model(model: Model) -> Model:
    return model


def _source(source: DataSource) -> DataSource:
    """A source is the same value in the new surface (PD38)."""

    return source


def _fusion(fusion: FusionNode) -> Pipeline:
    return Pipeline(_block(fusion), optional=fusion.optional)


def _loop(loop: CorrectiveLoop) -> CorrectiveLoop:
    return CorrectiveLoop(
        [surface_value(member) for member in loop.members],
        judge=surface_value(loop.judge),
        max_rounds=loop.max_rounds,
        name=_kept_name(loop.name, _inferred_name(loop.members)),
    )


def _solo(solo: SelfCorrective) -> SelfCorrective:
    return SelfCorrective(
        surface_value(solo.member),
        max_rounds=solo.max_rounds,
        name=_kept_name(solo.name, _inferred_self_name(solo.member)),
    )


def _chain(pipeline: Pipeline) -> Pipeline:
    """The node stages as one chain: a selection FusionNode and the stage after it are one block,
    ``Fanout >> <narrow> >> Synthesize(next stage)`` (rebuild-display §1)."""

    items: list[Recipe | Step] = []
    stages = list(pipeline._stage_values())
    while stages:
        stage = stages.pop(0)
        if not isinstance(stage, FusionNode):
            items.append(surface_value(stage))
        elif _is_selection(stage) and stages:
            items.extend(_block(stage, writer=_writer_of(stages)))
        else:
            items.extend(_block(stage))
    name = pipeline.name if pipeline._is_named else None
    return Pipeline(items, name=name, optional=pipeline.optional)


def _writer_of(stages: list[Recipe]) -> Recipe:
    """The stage after a selection, taken from ``stages``. A selection FusionNode there takes its
    own writer with it: ``Synthesize(Fanout >> Concat >> Synthesize(w))`` lowers to the flat stages
    ``[FusionNode(concat), w]`` (an unnamed Pipeline is flattened), so the rebuild groups them.
    """

    stage = stages.pop(0)
    if isinstance(stage, FusionNode) and _is_selection(stage) and stages:
        return Pipeline([stage, _writer_of(stages)])
    return stage


def _gate(node: BranchNode) -> Recipe:
    """A Gate node as its sf.Gate (E4c): an input gate alone; a panel gate closes its block."""

    judges: list[JudgeNode] = []
    then, otherwise = _branch_value(node.then, judges), _branch_value(node.otherwise, judges)
    then, otherwise = _estimated(then, node.estimates[0]), _estimated(otherwise, node.estimates[1])
    condition = node.condition
    if node.panel is None:
        when: Any
        if condition.observe.startswith("budget.remaining:"):
            unit = condition.observe.partition(":")[2]
            when = _input_condition(remaining(cast("Any", unit)), condition.cmp, condition.value)
        else:
            selector = cast("Any", condition.selector)
            reader = label_ref(selector) if condition.observe == "label" else labels_ref(selector)
            when = _input_condition(reader, condition.cmp, condition.value)
        return _built(Gate, when=when, then=then, otherwise=otherwise)
    return _panel_gate(node, node.panel, then, otherwise, judges)


def _panel_gate(
    node: BranchNode, panel: FusionNode, then: Any, otherwise: Any, judges: list[JudgeNode]
) -> Recipe:
    fanout = _fanout(panel)
    if node.condition.observe == "answered":
        answered_gate = _built(Gate, when=answered(), then=then, otherwise=otherwise)
        return Pipeline([fanout, *_judge_step(judges), answered_gate])
    decision = panel.synthesizer
    gate = (
        decision.gate
        if isinstance(decision, DecisionReducer | VoteNode | SimilarityVoteNode | LazyDecision)
        else None
    )
    if isinstance(decision, LazyDecision):
        # E4c lazy fallback: the otherwise body is the full vote; the surface writes its fallback.
        otherwise = _estimated(_fallback(decision.gate.otherwise), node.estimates[1])
    if gate is None:
        raise _cannot_rebuild(node.name)
    when, abstain_if = _gate_when(gate)
    surface_gate = _built(
        Gate,
        when=when,
        abstain_if=abstain_if,
        then=then if then is not None else "abstain",
        otherwise=otherwise,
    )
    return Pipeline([fanout, *_judge_step(judges), surface_gate])


def _branch_value(value: object, judges: list[JudgeNode]) -> Any:  # noqa: PLR0911
    """One Gate branch in the new surface: a word, a step or a recipe."""

    if value is None or value == "abstain":
        return None  # the omitted otherwise= (GT-9); a skip member never reaches here
    if value == "fail_closed":
        return fail()
    if isinstance(value, str):
        return value
    if isinstance(value, DecisionReducer):
        return _converted(value.step, judges)
    if isinstance(value, LazyDecision):
        return _decision_vote(value.full, judges)
    if isinstance(value, VoteNode | SimilarityVoteNode):
        return _decision_vote(value, judges)  # the decision vote; its gate is the Gate's when=
    if isinstance(value, Reducer):
        return _converted(value, judges)
    return surface_value(cast("Recipe", value))


def _estimated(value: Any, estimate: Mapping[str, float | int] | None) -> Any:
    """A branch with its sf.Estimate back on it (BU-3), when the gate spec holds one."""

    if estimate is None:
        return value
    tokens = estimate.get("tokens")
    return Estimate(value, usd=estimate.get("usd"), tokens=None if tokens is None else int(tokens))


def _input_condition(reader: Any, cmp: str, value: object) -> Any:
    """The condition ``reader <cmp> value`` built through the reader's own operators."""

    build = {
        ">=": lambda: reader >= value,
        ">": lambda: reader > value,
        "<=": lambda: reader <= value,
        "<": lambda: reader < value,
        "eq": lambda: reader == value,
        "ne": lambda: reader != value,
        "has": lambda: reader.has(value),
        "empty": lambda: reader.empty(),
    }
    return build[cmp]()


# The recipe kinds of the node values and their new-surface form.
_RECIPES: tuple[tuple[type, Callable[[Any], Recipe]], ...] = (
    (BranchNode, _gate),
    (Model, _model),
    (DataSource, _source),
    (FusionNode, _fusion),
    (Pipeline, _chain),
    (CorrectiveLoop, _loop),
    (SelfCorrective, _solo),
)


def _is_selection(fusion: FusionNode) -> bool:
    synthesizer = fusion.synthesizer
    return isinstance(synthesizer, Reducer) and synthesizer._combine_plan().kind == "selection"


def _block(fusion: FusionNode, writer: Recipe | None = None) -> list[Recipe | Step]:
    """One FusionNode as the steps of one block: the Fanout, then the steps of its synthesizer; a
    ``writer`` (the Pipeline stage after a selection) closes it with ``Synthesize``."""

    fanout = _fanout(fusion)
    synthesizer = fusion.synthesizer
    if not isinstance(synthesizer, Reducer):
        return [fanout, _synthesize(synthesizer)]
    steps: list[Recipe | Step] = [fanout, *_reducer_steps(synthesizer)]
    if writer is not None:
        steps.append(_synthesize(writer))
    return steps


def _fanout(fusion: FusionNode) -> Fanout:
    """The Fanout of a FusionNode: its members in the new surface, its signals, quorum and name."""

    return Fanout(
        [surface_value(member) for member in fusion.members],
        signals=fusion.signals,
        quorum=fusion.quorum,
        name=_kept_name(fusion.name, _inferred_name(fusion.members)),
    )


def _synthesize(writer: Recipe) -> Synthesize:
    """The writer step: a Model whose one option is its prompt shows the prompt on the step."""

    rebuilt = surface_value(writer)
    if isinstance(rebuilt, Model) and model_options(rebuilt) == {"prompt"}:
        return Synthesize(rebuilt.model, prompt=rebuilt.prompt)
    return Synthesize(rebuilt)


# ---------------------------------------------------------------- a reducer as steps


def _reducer_steps(reducer: Reducer) -> list[Step]:
    """The judge (when a step reads one), the narrow steps in order, then the main step."""

    judges: list[JudgeNode] = []
    narrow = [_converted(step, judges) for step in _narrow_steps(reducer)]
    main = _converted(reducer, judges)
    try:
        judge = _judge_step(judges)
    except _Unexpressible as exc:
        raise _cannot_rebuild(reducer.name) from exc
    return [*judge, *narrow, main]


def _judge_step(judges: list[JudgeNode]) -> list[Step]:
    """One ``Judge`` for every step that reads ``score:judge``; two different judges: refuse."""

    steps: list[Step] = [
        _built(Judge, judge.model, rubric=judge.rubric, params=dict(judge.params) or None)
        for judge in judges
    ]
    if any(step != steps[0] for step in steps[1:]):
        raise _Unexpressible("two different judges in one block")
    return steps[:1]


def _converted(reducer: Reducer, judges: list[JudgeNode]) -> Step:
    """One reducer node as its step; a value with no new-surface form is "cannot rebuild"."""

    convert = dispatch(_CONVERSIONS, reducer)
    if convert is None:
        raise _cannot_rebuild(reducer.name)
    try:
        return convert(reducer, judges)
    except _Unexpressible as exc:
        raise _cannot_rebuild(reducer.name) from exc


def _built[T](build: Callable[..., T], *args: object, **kwargs: object) -> T:
    """A new-surface value built from url4 data: its own refusal means no new-surface form."""

    try:
        return build(*args, **kwargs)
    except (TypeError, ValueError) as exc:
        raise _Unexpressible(str(exc)) from exc


def _rule(op: str) -> str:
    """An Engine extract op as its rule name, with its pin (erratum E2: ``json_object@1`` is
    ``json@1``); ``benchmark`` has no op; an op of no rule (a hand edit) has no form."""

    if op == BENCHMARK_EXTRACT:
        return op
    name, at, version = op.partition("@")
    rule = _REVERSE_RULES.get(name)
    if rule is None:
        raise _Unexpressible(f"no extract rule for {op!r}")
    return f"{rule}{at}{version}"


def _over(extract: Extract) -> str | Extract:
    """A field extract with only its path as ``"field:<path>"`` (the S4 spelling), else itself
    with no normalizer (the step holds the normalizer)."""

    if extract.rule == "field" and set(extract.args) == {"path"}:
        return f"{_FIELD_PREFIX}{extract.args['path']}"
    return with_normalizer(extract, None)


def _filter_over(extract: Extract) -> str | Extract:
    """The ``over=`` a Filter's extract was written with: a rule name with no argument, a field,
    or the ``sf.Extract`` itself when it holds a normalizer or other arguments."""

    if extract.normalize is not None:
        return extract
    if not extract.args:
        return str(extract.rule)
    return _over(extract)


def _unpinned(select: str) -> str:
    """A statistic's select op with no pin: ``select=`` takes ``"nearest"`` or ``"value"``."""

    return select.partition("@")[0]


def _vote(vote: VoteNode, judges: list[JudgeNode]) -> Vote:
    if vote.judge is not None:
        judges.append(vote.judge)
    if vote.extract == BENCHMARK_EXTRACT:
        return _built(Vote, over=BENCHMARK_EXTRACT, weights=vote.weights)
    return _built(Vote, over=_rule(vote.extract), normalize=vote.normalize, weights=vote.weights)


def _gated(vote: VoteNode, judges: list[JudgeNode]) -> Vote | Gate:
    gate = vote.gate
    if gate is None:
        return _vote(vote, judges)
    when, abstain_if = _gate_when(gate)
    return _built(
        Gate,
        when=when,
        abstain_if=abstain_if,
        then=_vote(vote, judges),
        # E4c (GT-9): an abstain fallback rebuilds as the omitted otherwise= (its default).
        otherwise=None if gate.otherwise == "abstain" else _fallback(gate.otherwise),
    )


def _decision_vote(value: Reducer, judges: list[JudgeNode]) -> Vote | SimilarityVote:
    """A panel gate's decision vote with no gate: its gate is the Gate's ``when=``."""

    if isinstance(value, SimilarityVoteNode):
        return _similarity_vote(value, judges)
    return _vote(cast("VoteNode", value), judges)


def _similarity_vote(node: SimilarityVoteNode, _judges: list[JudgeNode]) -> SimilarityVote:
    """A similarity vote (OME-2183) with no gate: a step with no args is a rule name with its pin,
    as ``_vote`` writes it; one with args is the block form (``"field:<path>"`` or
    ``sf.Extract(...)``) with an unpinned normalizer, as ``_block_form`` writes it."""

    extract, normalize = node.extract, node.normalize
    if normalize is not None and normalize.args:
        raise _Unexpressible(f"a normalizer with args: {normalize.op!r}")
    over: str | Extract
    if not extract.args:
        over = _rule(extract.op)
        normalizer = None if normalize is None else normalize.op
    else:
        rule = _REVERSE_RULES.get(_unpinned(extract.op))
        if rule is None:
            raise _Unexpressible(f"no extract rule for {extract.op!r}")
        over = _over(_built(Extract, rule, None, **dict(extract.args)))
        normalizer = None if normalize is None else _unpinned(normalize.op)
    return _built(
        SimilarityVote,
        embedding_model=node.embedding_model,
        threshold=node.threshold,
        over=over,
        normalize=normalizer,
    )


def _gated_similarity(node: SimilarityVoteNode, judges: list[JudgeNode]) -> SimilarityVote | Gate:
    """A similarity vote, inside the sf.Gate of its gate when it holds one (as ``_gated``)."""

    gate = node.gate
    if gate is None:
        return _similarity_vote(node, judges)
    when, abstain_if = _gate_when(gate)
    return _built(
        Gate,
        when=when,
        abstain_if=abstain_if,
        then=_similarity_vote(node, judges),
        otherwise=None if gate.otherwise == "abstain" else _fallback(gate.otherwise),
    )


def _gate_when(gate: GateNode) -> tuple[GateCondition, GateBand | None]:
    """The ``when=`` and ``abstain_if=`` of a gate node: one number read by both."""

    ref = _built(_gate_ref, gate.observe)
    band = gate.abstain_band
    when = _built(_condition, ref, gate.cmp, gate.threshold)
    return when, None if band is None else _built(ref.between, *band)


def _gate_ref(observe: str) -> GateRef:
    if observe == "agreement":
        return agreement()
    method, _, name = observe.partition(":")
    return signal(name).chosen() if method == "chosen" else signal(name).mean()


def _fallback(otherwise: Literal["abstain"] | JudgeNode | Model) -> Fallback:
    if isinstance(otherwise, JudgeNode):
        params = dict(otherwise.params) or None
        return _built(JudgePick, otherwise.model, rubric=otherwise.rubric, params=params)
    if isinstance(otherwise, Model):
        return _synthesize(otherwise)
    return otherwise


def _statistic(node: MedianNode | MeanNode, _judges: list[JudgeNode]) -> Median | Mean:
    step = Median if isinstance(node, MedianNode) else Mean
    select = _unpinned(node.select)
    return _built(step, over=_rule(node.extract), select=select, weights=node.weights)


def _block_form(block: ReduceNode, judges: list[JudgeNode]) -> Step:
    """A ``ReduceNode`` (an extract with arguments) as its step with ``over=`` that extract."""

    options = block.options
    extract = cast("Extract", options["extract"])
    weights = cast("Any", options.get("weights"))
    if block.op in ("plurality", "weighted"):
        judge = options.get("judge")
        if isinstance(judge, JudgeNode):
            judges.append(judge)
        return _built(Vote, over=_over(extract), normalize=extract.normalize, weights=weights)
    step = Median if block.op == "median" else Mean
    select = "nearest" if block.mode == "select" else "value"
    return _built(step, over=_over(extract), select=select, weights=weights)


def _pick(pick: PickNode, _judges: list[JudgeNode]) -> Step:
    if pick.by_signal is not None:
        best = ArgMax if pick.order == "max" else ArgMin
        return _built(best, pick.by_signal, output=pick.output)
    assert pick.field is not None and pick.equals is not None  # the one field pick: equals
    where = _built(_field_test, pick.field, pick.normalize, pick.equals)
    return _built(First, where=where, output=pick.output)


def _field_test(path: str, normalize: Any, value: str) -> FieldEquals:
    return field(path, normalize=normalize) == value


def _judge_pick(judge: JudgeNode, judges: list[JudgeNode]) -> Step:
    if judge.returns == "label":
        params = dict(judge.params) or None
        return _built(JudgePick, judge.model, rubric=judge.rubric, params=params)
    judges.append(judge)
    return ArgMax("score:judge") if judge.order == "max" else ArgMin("score:judge")


def _rank(rank: RankNode, judges: list[JudgeNode]) -> Rank:
    if rank.by is not None:
        judges.append(rank.by)
        return _built(Rank, rank.k, by="score:judge", order=rank.order)
    return _built(Rank, rank.k, by=rank.by_signal, order=rank.order)


def _filter(node: FilterNode, judges: list[JudgeNode]) -> Filter:
    if node.judge is not None:
        judges.append(node.judge)
    over = None if node.extract is None else _filter_over(node.extract)
    return _built(Filter, where=node.where, over=over)


def _concat(node: ConcatNode, _judges: list[JudgeNode]) -> Concat:
    return _built(Concat, node.separator, label=node.label)


def _merge(node: MergeNode, _judges: list[JudgeNode]) -> Merge:
    return _built(Merge, node.fields)


# Each internal reducer node and its step (the inverse of the lowering table, lowering §2.2).
def _decision(reducer: DecisionReducer, judges: list[JudgeNode]) -> Gate:
    """A one-call gate on any reducer (E4c P3): ``then`` is the step, ``otherwise`` abstains."""

    when, abstain_if = _gate_when(reducer.gate)
    return _built(Gate, when=when, abstain_if=abstain_if, then=_converted(reducer.step, judges))


_CONVERSIONS: tuple[tuple[type, Callable[[Any, list[JudgeNode]], Step]], ...] = (
    (DecisionReducer, _decision),
    (VoteNode, _gated),
    (SimilarityVoteNode, _gated_similarity),
    (MedianNode, _statistic),
    (MeanNode, _statistic),
    (ReduceNode, _block_form),
    (PickNode, _pick),
    (JudgeNode, _judge_pick),
    (RankNode, _rank),
    (FilterNode, _filter),
    (ConcatNode, _concat),
    (MergeNode, _merge),
)


__all__ = ["Rebuilt", "rebuild", "rebuild_decoded"]
