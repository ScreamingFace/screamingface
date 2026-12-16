"""A failed member counts against the winner in a vote's agreement (OME-2182).

FEATURE: ``sf.agreement()`` is the winner's share of the panel, so a timeout or an unreadable
answer lowers it.
STORY: as an author of a cascade, ``sf.escalate_if(sf.agreement() < 0.8)`` escalates when two
of three members time out and the third answers alone.
INVARIANT defended: the denominator is every member that was asked (a member a skip-Gate did not
select was not asked); a failed member's share is 1 for mode@1 and its usable weight for
weighted_mode@1.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, cast

from combine_golden_support import builtin_vote_spec, find, member_readings
from combine_narrow_support import context as narrow_context
from combine_narrow_support import json_text, keep_matching, keep_where, outcome, wire
from combine_narrow_support import vote_spec as narrow_vote_spec
from combine_support import context_text, run, spec_text

from screamingface_engine.combine.builtins import BUILTIN_OPERATORS
from screamingface_engine.combine.ports import (
    Answer,
    CombineInput,
    OpArgs,
    ReduceOp,
    Reduction,
    Selection,
    SelectOp,
)

_NO_ARGS: OpArgs = {}


def _vote(
    answers: tuple[Answer, ...], *, skipped: frozenset[str] = frozenset(), weighted: bool = False
) -> tuple[Reduction, Selection]:
    combine_input = CombineInput(
        answers=answers,
        outputs={a.member_id: "" for a in answers if a.member_id not in skipped},
        signals={},
        skipped=skipped,
    )
    reduce_op, select_op = (
        ("weighted_mode@1", "max_weight_holder@1") if weighted else ("mode@1", "first_holder@1")
    )
    reduction = cast("ReduceOp", find(reduce_op).run)(combine_input, _NO_ARGS)
    return reduction, cast("SelectOp", find(select_op).run)(reduction, combine_input, _NO_ARGS)


def test_one_readable_vote_of_three_is_one_third() -> None:
    reduction, selection = _vote(member_readings(["A", None, None]))

    assert reduction.failed_score == Decimal(2)
    assert selection.chosen == ("member_1",)
    assert selection.agreement == 1 / 3
    assert selection.tie is False


def test_two_readable_votes_of_three_is_two_thirds() -> None:
    _, selection = _vote(member_readings(["A", "A", None]))

    assert selection.agreement == float(Decimal(2) / Decimal(3))


def test_a_panel_where_every_member_answered_keeps_its_agreement() -> None:
    reduction, selection = _vote(member_readings(["A", "A", "B", "A"]))

    assert reduction.failed_score == Decimal(0)
    assert selection.agreement == 0.75


def test_a_failed_member_counts_its_weight_against_the_winner() -> None:
    reduction, selection = _vote(member_readings(["A", None, "B"], ["3", "2", "1"]), weighted=True)

    assert reduction.failed_score == Decimal(2)
    assert selection.chosen == ("member_1",)
    assert selection.agreement == 0.5  # 3 of 3 + 2 + 1


def test_a_failed_member_with_no_usable_weight_counts_the_mean_voter_weight() -> None:
    # Owner decision 2026-12-10: a timeout has no signal to weigh by, so it counts with the mean
    # weight of the voters, (3 + 1) / 2 = 2.
    reduction, selection = _vote(member_readings(["A", None, "B"], ["3", None, "1"]), weighted=True)

    assert reduction.failed_score == Decimal(2)
    assert selection.agreement == 0.5  # 3 of 3 + 1 + 2


def test_a_member_a_skip_gate_did_not_select_was_not_asked() -> None:
    answers = (
        *member_readings(["A", "A"]),
        Answer("member_3", None, None, "fail", "missing"),
    )
    reduction, selection = _vote(answers, skipped=frozenset({"member_3"}))

    assert reduction.failed_score == Decimal(0)
    assert selection.agreement == 1.0


def test_a_quorum_member_that_did_not_answer_counts_against_the_winner() -> None:
    answers = (
        *member_readings(["A", "A"]),
        Answer("member_3", None, None, "fail", "missing"),
    )
    _, selection = _vote(answers)

    assert selection.agreement == float(Decimal(2) / Decimal(3))


def test_an_agreement_gate_does_not_pass_on_one_readable_vote() -> None:
    gate = {
        "observe": "agreement",
        "cmp": ">=",
        "threshold": 0.8,
        "otherwise": "abstain",
    }
    spec = {**builtin_vote_spec(3), "gate": gate}
    outcome = run(spec_text(spec), context_text(["42", "", ""]), registry=BUILTIN_OPERATORS)

    assert outcome.evidence is not None
    evidence = outcome.evidence.model_dump(mode="json", by_alias=True)
    assert evidence["agreement"] == 1 / 3
    assert evidence["gate"]["passed"] is False
    assert evidence["result"]["reason"] == "gate_not_met"


_GATE_08 = {"observe": "agreement", "cmp": ">=", "threshold": 0.8, "otherwise": "abstain"}


def _gated_wire(spec: dict[str, Any], context_text_value: str) -> dict[str, Any]:
    return wire(outcome(spec, context_text_value))


def test_a_narrow_step_keeps_the_failed_members_against_the_winner() -> None:
    # The review repro: a filter that keeps every answered member must not lift 1/3 to 1.
    texts = [json_text(answer="A", confidence=0.9), "", ""]
    plain = _gated_wire(narrow_vote_spec(3, None, gate=_GATE_08), narrow_context(texts))
    kept = _gated_wire(
        narrow_vote_spec(3, [keep_matching("answer")], gate=_GATE_08), narrow_context(texts)
    )
    confident = _gated_wire(
        narrow_vote_spec(3, [keep_where("field:confidence", "gt", 0.5)], gate=_GATE_08),
        narrow_context(texts),
    )

    for evidence in (plain, kept, confident):
        assert evidence["agreement"] == 1 / 3
        assert evidence["gate"]["passed"] is False


def test_a_member_a_narrow_step_left_out_does_not_count_against_the_winner() -> None:
    # Only a failed member counts: a member the filter did not keep is not a vote against.
    texts = [
        json_text(answer="A", confidence=0.9),
        json_text(answer="A", confidence=0.8),
        json_text(answer="B", confidence=0.1),
    ]
    evidence = _gated_wire(
        narrow_vote_spec(3, [keep_where("field:confidence", "gt", 0.5)], gate=_GATE_08),
        narrow_context(texts),
    )

    assert evidence["agreement"] == 1.0


def test_a_signal_weighted_vote_counts_a_timeout_with_the_mean_voter_weight() -> None:
    spec = narrow_vote_spec(
        3,
        None,
        gate=_GATE_08,
        weights={"signal": "field:confidence"},
        reduce={"op": "weighted_mode@1", "args": {}},
        select={"op": "max_weight_holder@1", "args": {}},
    )
    one_answer = narrow_context([], panel={1: json_text(answer="A", confidence=0.9)})
    unreadable = narrow_context([json_text(answer="A", confidence=0.9), "timeout?", "garbage"])

    for context_value in (one_answer, unreadable):
        evidence = _gated_wire(spec, context_value)
        assert evidence["agreement"] == 1 / 3  # 0.9 of 0.9 + 0.9 + 0.9
        assert evidence["gate"]["passed"] is False
