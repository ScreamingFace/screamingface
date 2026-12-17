"""Attribute captured terminal calls to stable Candidate operation ids (OME-843).

Think of it as matching two ledgers after the fact. During one Candidate
invocation the connector records every terminal model call with its route
identity (:mod:`screamingface_engine.operation_calls`); this module reads the SAME
identities out of the candidate expression's named sources and joins the two —
so a Fusion case artifact can say which member produced which answer.

Stages, in execution order:

1. Parse the candidate expression the adapter already holds and select its
   named ``model_N`` / ``synthesis_N`` / ``judge_N`` / ``writer_N`` sources — the
   identical naming rule the Client's operation projection uses
   (``operation_id = "op_" + binding``), so both sides agree with no protocol change.
2. Fingerprint each source as (path, sorted params). Two members on the same
   model route with different params (e.g. temperature) stay distinct.
3. Join recorded calls to bindings by fingerprint. A fingerprint claimed by ONE
   binding takes its last (terminal) call. A fingerprint claimed by SEVERAL
   bindings shares identical recorded outputs only when every claimant is required.
   If any claimant belongs to an optional subtree, the observations cannot prove
   which operation answered; output and finish reason stay null for every claimant.
   Never make a positional guess.
   Combine evidence (OME-1289) follows the stricter rule: it is attributed only
   when ONE binding claims the fingerprint, never when several do, even if their
   recorded outputs are identical.
   The abstain mark (OME-1289) reads the final operation's evidence.
4. E4c (OME-1291): a Gate nests its sources in one named inner expression ``gate_N_block`` and
   its branch bodies in gated iterates whose body is a template string. The walk enters those
   blocks and parses each gated body as the text url4's MapNode builds (``(body)!intent``), so
   the operations inside a branch that ran are attributed; a binding of a branch that did not
   run has no recorded call. Every other nested expression (the corrective ``loop_candidate``)
   stays opaque. The Gate's JOIN ``gate_N`` carries the ``gate-decision.v1`` record.
5. C15: a Router nests its steps in ``router_N_block`` and its classifier, candidate, default and
   panel bodies in the gated iterates ``router_N_sel``, ``router_N_cK``, ``router_N_d`` and
   ``router_N_panel``; the walk enters them as it enters a Gate's. The Router's JOIN ``router_N``
   carries its completed ``router-decision.v1`` record, and a candidate that was not selected has
   no recorded call, so it is no operation. A subset panel nests each candidate in a member
   iterate ``member_K``; the walk enters those only inside a parsed ``router_N_panel`` body.

Worked example — members ``/alpha?temperature=0.0``, ``/beta`` and synthesis
``/alpha?temperature=0.5`` with calls [(alpha@0.0 → "A"), (beta → "B"),
(alpha@0.5 → "F")]: three distinct fingerprints, so op_model_1="A",
op_model_2="B", op_synthesis_1="F". Had both members been ``/alpha?temperature=0.0``
returning "A1" and "A2", both would be null — the Engine cannot know which was which.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from screamingface_engine.benchmarks.contract import OperationOutput
from screamingface_engine.budget import CallCharge, call_charge
from screamingface_engine.combine.decision import GateResult
from screamingface_engine.combine.evidence import ResultRecord
from screamingface_engine.operation_accounting import SignalAccounting, combine_operation_accounting
from screamingface_engine.operation_calls import OperationCall
from url4.core.errors import ParseError
from url4.core.nodes import Expression, Iteration, RelExpr, Source, Text, walk
from url4.core.parser import build

# INVARIANT: kept in lock-step with the Client's operation projection, where
# `operation_id = "op_" + binding` and bindings are model_N / synthesis_N / judge_N / writer_N
# (OME-1289 E4a). `tests/unit/data/combine_contract/binding_names.json` pins this pattern in
# both packages. E4c adds a Gate's JOIN `gate_N` and a LabelModel call `selector_N`. C15 adds a
# Router's JOIN `router_N`; its ADMIT, DECIDE and block names stay non-operations.
# INVARIANT (C15): `router_N` is the Router vocabulary's one-based ASCII binding, so `router_0`,
# `router_01` or a non-ASCII digit is no operation; the older alternatives keep their grammar.
_BINDING = re.compile(
    r"^(?:(?:model|synthesis|judge|writer|gate|selector)_\d+|router_[1-9][0-9]*)$"
)
# E4c: the one named inner expression of a Gate (branch-core D3); C15: or of a Router. Attribution
# enters it, and a root reference follows it to its JOIN.
_FINAL_BLOCK = re.compile(r"(?:gate_\d+|router_[1-9][0-9]*)_block")
# E4c: a Gate's two gated iterates. C15: a Router's classifier, candidate, default and panel
# iterates, whose bindings are operations only when they ran (an unselected candidate never does).
_GATED_ITERATE = re.compile(
    r"(?:gate_\d+_(?:then|else)|router_[1-9][0-9]*_(?:sel|c[0-9]+|d|panel))"
)
# C15: a subset Router's panel holds each candidate in the member iterate `member_K` (C4). Only a
# Router panel body's member iterates are gated; elsewhere a `member_K` keeps its old meaning.
_PANEL_MEMBER = re.compile(r"member_[1-9][0-9]*")

# The root intent that names exactly one source (`$synthesis_1`), nothing else around it.
_FINAL_REFERENCE = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")

type _Fingerprint = tuple[str, tuple[tuple[str, str], ...]]


@dataclass(frozen=True, slots=True)
class _OperationBinding:
    binding: str
    fingerprint: _Fingerprint | None
    optional: bool = False
    # E4c: the binding sits in a Gate's gated body; with no recorded call it did not run, and it
    # emits no operation at all (branch-core D3, BC-16).
    gated: bool = False


def attribute_operation_outputs(
    expression: str,
    calls: Sequence[OperationCall],
    *,
    charged: bool = False,
) -> list[OperationOutput] | None:
    """Join recorded calls to the expression's named model operations.

    ``charged`` (E4c, ans:Q32): the candidate has a Budget, so each operation also carries the
    charge of each of its provider calls.
    """

    bindings = _operation_bindings(expression)
    if not bindings:
        return None
    by_fingerprint: dict[_Fingerprint, list[OperationCall]] = {}
    for call in calls:
        by_fingerprint.setdefault((call.path, call.params), []).append(call)
    claims: dict[_Fingerprint, int] = {}
    for binding in bindings:
        if binding.fingerprint is not None:
            claims[binding.fingerprint] = claims.get(binding.fingerprint, 0) + 1
    optional = {
        binding.fingerprint
        for binding in bindings
        if binding.optional and binding.fingerprint is not None
    }
    operations = [
        _attributed(binding, by_fingerprint, claims, optional, charged=charged)
        for binding in bindings
        if not (binding.gated and by_fingerprint.get(binding.fingerprint or ("", ())) is None)
    ]
    if len(bindings) == 1 and bindings[0].fingerprint is None:
        return None
    return operations


def final_operation(
    expression: str, operations: Sequence[OperationOutput] | None
) -> OperationOutput | None:
    """The attributed operation the expression's result IS, or None.

    The same rule as `final_operation_abstained`: the root intent is exactly `$name` (a Gate
    block is followed to its JOIN) and exactly one operation is `op_<name>`.
    """

    if operations is None or (name := _final_reference(expression)) is None:
        return None
    matches = [op for op in operations if op.operation_id == f"op_{name}"]
    return matches[0] if len(matches) == 1 else None


def final_operation_fingerprint(expression: str) -> tuple[str, tuple[tuple[str, str], ...]] | None:
    """The request identity (path, sorted params) of the final operation, or None.

    FEATURE (OME-2160): a chat turn keeps the Final Step's reasoning by this identity. Only a
    binding that is the ONE claimant of its fingerprint owns its calls, as in `_attributed`.
    WHY stricter than `_attributed`: attribution still gives an optional sole claimant its output,
    but an optional step can fail after its call was recorded, so this lookup returns None for it
    and the reply says null rather than reasoning for an answer that may not be the reply's.
    """

    name = _final_reference(expression)
    if name is None:
        return None
    bindings = _operation_bindings(expression)
    finals = [binding for binding in bindings if binding.binding == name]
    if len(finals) != 1 or finals[0].fingerprint is None or finals[0].optional:
        return None
    fingerprint = finals[0].fingerprint
    claimants = sum(1 for binding in bindings if binding.fingerprint == fingerprint)
    return fingerprint if claimants == 1 else None


def final_operation_abstain_reason(
    expression: str, operations: Sequence[OperationOutput] | None
) -> str | None:
    """The abstain reason of the final operation's combine result, Gate decision result or Router
    record; None when the final operation did not abstain (the chat result's `abstain_reason`)."""
    final = final_operation(expression, operations)
    result = _abstained_result(final)
    return _router_abstain_reason(final) if result is None else result.reason


def final_operation_abstained(
    expression: str, operations: Sequence[OperationOutput] | None
) -> bool:
    """True when the expression's result IS one attributed operation that abstained.

    The final node is the source the root intent names when that intent is exactly `$name`;
    its evidence is the attributed `op_<name>` operation's `combine` (last call, one claimant).
    Prose intents, other roots and unattributed names are never marked (OME-1289, erd section 9).
    E4c: a root `$gate_N_block` is followed through the block's intent `$gate_N` to the Gate's
    JOIN, whose decision result copies the result of the branch that ran (branch-core D12).
    C15: a root `$router_N_block` is followed the same way to the Router's JOIN, whose completed
    record abstains with no selection or with an abstained synthesis.
    """

    final = final_operation(expression, operations)
    return _abstained_result(final) is not None or _router_abstain_reason(final) is not None


def _abstained_result(final: OperationOutput | None) -> ResultRecord | GateResult | None:
    """The first abstain result of the final operation: its combine result, then its decision's."""

    if final is None:
        return None
    candidates = (
        None if final.combine is None else final.combine.result,
        None if final.decision is None else final.decision.result,
    )
    for result in candidates:
        if result is not None and result.status == "abstain":
            return result
    return None


def _router_abstain_reason(final: OperationOutput | None) -> str | None:
    """The abstain reason of a Router JOIN whose completed record abstained, or None."""

    router = None if final is None else final.router
    if router is None or router.status != "abstained":
        return None
    # INVARIANT (C5): a Router abstains by selecting none, or by its synthesis abstaining with
    # an answer.v1 reason of its own.
    if router.outcome == "no_selection":
        return "no_selection"
    return None if router.synthesis is None else router.synthesis.reason


def final_reference(expression: str) -> str | None:
    """The name of the step a Candidate's result comes from, or None (see ``_final_reference``).

    FEATURE (OME-1980): MedXpertQA's commit turn reads it to find the one model that wrote the
    turn-1 answer, with the same rule as the per-step records.
    """

    return _final_reference(expression)


# WHY cached: attribution and the final-abstain mark parse the same expression text per Case.
@functools.lru_cache(maxsize=32)
def _final_reference(expression: str) -> str | None:
    """The `name` of a root intent that is exactly `$name`; None for any other root.

    E4c: a name that is a Gate block is followed to the block's own `$name` (the Gate's JOIN).
    C15: so is a Router block, to the Router's JOIN.
    """

    try:
        node: object = build(expression)
    except ParseError:
        return None
    name = None
    while isinstance(node, Expression) and isinstance(node.intent, Text):
        matched = _FINAL_REFERENCE.fullmatch(node.intent.value)
        name = None if matched is None else matched.group(1)
        node = None if name is None else _gate_block(node, name)
    return name


def _gate_block(node: Expression, name: str) -> Expression | None:
    """The inner expression of the Gate or Router block `name` among `node`'s sources, if any."""

    if _FINAL_BLOCK.fullmatch(name) is None:
        return None
    return next(
        (
            source.value
            for source in node.sources
            if isinstance(source, Source)
            and source.name == name
            and isinstance(source.value, Expression)
        ),
        None,
    )


def _attributed(
    binding: _OperationBinding,
    by_fingerprint: dict[_Fingerprint, list[OperationCall]],
    claims: dict[_Fingerprint, int],
    optional: set[_Fingerprint],
    *,
    charged: bool,
) -> OperationOutput:
    output: str | None = None
    finish_reason: str | None = None
    accounting = None
    combine = None
    decision = None
    charges = None
    router = None
    matched = [] if binding.fingerprint is None else by_fingerprint.get(binding.fingerprint, [])
    if matched and claims.get(binding.fingerprint or ("", ()), 0) == 1:
        # One claimant: every matched call IS this operation; the last one is terminal
        # (a corrective re-invocation repeats the operation, and only its final answer
        # is the one the Candidate used).
        output, finish_reason = matched[-1].output, matched[-1].finish_reason
        # A combine call's evidence follows the same last-call rule, and only a ONE-claimant
        # fingerprint may carry it (the ambiguous branch below never invents evidence).
        combine = matched[-1].combine
        decision = matched[-1].decision
        # C15: a Router's JOIN publishes its completed record; only a ONE-claimant JOIN keeps it.
        router = matched[-1].router
        if all(call.accounting is not None for call in matched):
            accounting = combine_operation_accounting(
                [call.accounting for call in matched if call.accounting is not None]
            )
        if charged:
            charges = _charges(matched)
    # WHY: an optional claimant may have failed without recording a terminal
    # call. Identical answers, even from repeated calls, do not prove it answered.
    elif matched and binding.fingerprint not in optional:
        distinct = {(call.output, call.finish_reason) for call in matched}
        if len(distinct) == 1:
            output, finish_reason = next(iter(distinct))
    return OperationOutput(
        operation_id=f"op_{binding.binding}",
        output=output,
        finish_reason=finish_reason,
        accounting=accounting,
        combine=combine,
        decision=decision,
        charges=charges,
        # WHY only when set: an explicit `router=None` is a Router key, which a v1 result refuses.
        **({} if router is None else {"router": router}),
    )


def _charges(calls: Sequence[OperationCall]) -> list[CallCharge] | None:
    """One charge per provider call, the budget fold's calls (BC-29); None when there is none."""

    charges = [
        call_charge(call.signal_accounting or SignalAccounting())
        for call in calls
        if call.is_provider
    ]
    return charges or None


# WHY cached: every Case of one candidate reads the same expression text.
@functools.lru_cache(maxsize=32)
def _operation_bindings(expression: str) -> tuple[_OperationBinding, ...]:
    try:
        node = build(expression)
    except ParseError:
        return ()
    if not isinstance(node, Expression):
        return ()
    scopes = _gated_scopes(node)
    optional = {name for scope in scopes for name in _optional_bindings(scope)}
    selected: list[_OperationBinding] = []
    # Quorum panels nest complete member Recipes. Their model bindings still
    # own outputs and accounting, even though they are no longer root sources.
    for index, scope in enumerate(scopes):
        for source in (nested for root in scope.sources for nested in _scope_sources(root)):
            if not isinstance(source, Source) or source.name is None:
                continue
            if not _BINDING.match(source.name):
                continue
            selected.append(
                _OperationBinding(
                    source.name,
                    _fingerprint(source.value),
                    source.name in optional,
                    gated=index > 0,
                )
            )
    return tuple(selected)


def _optional_bindings(expression: Expression) -> set[str]:
    # INVARIANT: a complete optional Recipe can fail after any of its internal
    # operations; all descendant bindings participate in the same uncertainty.
    return {
        child.name
        for node in walk(expression)
        if isinstance(node, Source) and any(key == "optional" for key, _ in node.annotations)
        for child in walk(node)
        if isinstance(child, Source) and child.name is not None
    }


def _gated_scopes(root: Expression) -> list[Expression]:
    """The root and every parsed body of a gated iterate below it, in walk order (P25).

    WHY parse: an iterate body is a template string, so ``walk`` never enters it. Each body is
    parsed as the text url4's MapNode spawns (``(body)!intent``); a body that does not parse
    stays opaque. Only Gate and Router iterates are parsed, so a corrective loop stays opaque.
    """

    scopes = [root]
    panels: set[int] = set()  # C15: the positions in `scopes` of parsed `router_N_panel` bodies
    for index, scope in enumerate(scopes):  # grows while it is read: a body may hold more Gates
        for node in walk(scope):
            if not (
                isinstance(node, Source)
                and node.name is not None
                and isinstance(node.value, Iteration)
            ):
                continue
            member = index in panels and _PANEL_MEMBER.fullmatch(node.name)
            if member or _GATED_ITERATE.fullmatch(node.name):
                body = parsed_iterate_body(node.value)
                if body is not None:
                    if node.name.endswith("_panel"):  # only `router_N_panel` ends so
                        panels.add(len(scopes))
                    scopes.append(body)
    return scopes


def parsed_iterate_body(iteration: Iteration) -> Expression | None:
    """An iterate body as its own expression (a Gate branch body), None when it does not parse."""

    text = f"({iteration.body})!{iteration.intent}" if iteration.intent else f"({iteration.body})"
    try:
        body = build(text)
    except ParseError:
        return None
    return body if isinstance(body, Expression) else None


def _scope_sources(value: object) -> Iterator[Source]:
    if not isinstance(value, Source):
        return
    if (
        value.name is not None
        and re.fullmatch(r"panel_\d+", value.name)
        and isinstance(value.value, Expression)
    ):
        yield from (node for node in walk(value.value) if isinstance(node, Source))
        return
    if (
        value.name is not None
        and _FINAL_BLOCK.fullmatch(value.name)
        and isinstance(value.value, Expression)
    ):
        # E4c: a Gate block is part of its scope; its sources are attributed like root sources.
        # C15: so is a Router block.
        for source in value.value.sources:
            yield from _scope_sources(source)
        return
    # Other nested bindings keep their legacy opaque attribution semantics.
    yield value


def _fingerprint(value: object) -> _Fingerprint | None:
    # A binding whose value is not a direct model call (a nested Recipe, inert text)
    # has no request identity to match; its entry stays null rather than guessed.
    if not isinstance(value, RelExpr):
        return None
    params = tuple(sorted((name, item) for name, item in value.params if isinstance(item, str)))
    return (value.path, params)


__all__ = [
    "attribute_operation_outputs",
    "final_operation",
    "final_operation_abstain_reason",
    "final_operation_abstained",
    "final_operation_fingerprint",
    "final_reference",
    "parsed_iterate_body",
]
