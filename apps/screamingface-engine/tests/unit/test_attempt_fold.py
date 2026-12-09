"""OME-1458 — a Case asked N times: a Check is met if any Attempt met it.

FEATURE: a Benchmark that declares N Attempts asks each Case N times; each Attempt is graded by
the Benchmark's own Grading, then the shared marking room folds the N grades per Check.

STORY: "What is 6 times 7?" — Attempt 1 answers 41, Attempt 2 answers 42. The Case shows 42,
scores 1.0, and keeps both Attempts. For ARC-AGI-2's two-grid tasks, Attempt 1 getting grid A
and Attempt 2 getting grid B scores 1.0, the number the ARC Prize's own scorer computes.

INVARIANT: a Check graded neither 0 nor 1 never gets a guessed fold: the Case fails by name.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from typing import Any

import pytest
from test_combine_evidence_wire import _evidence
from test_shared_grading_aggregation import MESSAGES, _decode, _selected

from screamingface_engine.benchmarks.aggregation import CandidateScore
from screamingface_engine.benchmarks.contract import (
    CaseGrade,
    CaseResult,
    Check,
    Failure,
    OperationOutput,
    encode_candidate_invocation,
)
from screamingface_engine.benchmarks.graded_answer import (
    CASE_ATTEMPTS_SCHEMA,
    graded_answer_payload,
)
from screamingface_engine.benchmarks.shared_grading.attempt_fold import (
    ANY_ATTEMPT_FOLD,
    ATTEMPT_GRADE_NOT_PASS_FAIL,
    MET_BY_ATTEMPTS_KEY,
    PASS_AT_1_ATTEMPT_FOLD,
    fold_case_attempts,
    run_attempts_left_out,
)
from screamingface_engine.benchmarks.shared_grading.benchmark_aggregation import (
    BenchmarkAggregation,
    CaseGradeOutcome,
    CaseGradeReader,
    GradeRequest,
)

# --- building one Attempt's Case Result -------------------------------------------------


def _check(check_id: str, met: bool | None, *, score: float | None = None) -> Check:
    """One Check: met / missed, or (``met=None``) a partial ``score``."""

    return Check(
        type="exact_match",
        id=check_id,
        label=f"grid {check_id}",
        outcome=None if met is None else ("MET" if met else "UNMET"),
        score=score if met is None else (1.0 if met else 0.0),
        evidence=[],
        metadata={},
    )


def _attempt(output: str, checks: Sequence[Check], **overrides: Any) -> CaseResult:
    """One scored Attempt of Case 1: its answer and its own per-Check grade."""

    met: int = sum(1 for check in checks if check.outcome == "MET")
    values: dict[str, Any] = {
        "status": "scored",
        "case_id": 1,
        "input": "What is 6 times 7?",
        "output": output,
        "finish_reason": "stop",
        "refusal": None,
        "grade": CaseGrade(
            method="inspect_scorer",
            score=met / len(checks) if checks else 0.0,
            metrics={},
            checks=list(checks),
        ),
        "failures": [],
        "metadata": {},
    }
    values.update(overrides)
    return CaseResult(**values)


def _failed_attempt() -> CaseResult:
    """An Attempt whose Candidate gave no usable answer: no grade, one failure."""

    return CaseResult(
        status="failed",
        case_id=1,
        input="What is 6 times 7?",
        output=None,
        finish_reason=None,
        refusal=None,
        grade=None,
        failures=[
            Failure(
                stage="candidate",
                code="model_empty_content",
                message="the model returned no text",
                retryable=None,
                case_id=1,
                metadata={},
            )
        ],
        metadata={},
    )


# --- the fold, as a pure function -------------------------------------------------------


def test_one_check_any_attempt_met_scores_one() -> None:
    folded = fold_case_attempts(
        [_attempt("41", [_check("1", False)]), _attempt("42", [_check("1", True)])]
    )

    assert folded.status == "scored"
    assert folded.grade is not None and folded.grade.score == 1.0
    assert folded.output == "42"
    assert [attempt.output for attempt in folded.attempts or []] == ["41", "42"]


def test_two_checks_met_by_different_attempts_score_one() -> None:
    # WHY the ARC rule: the ARC Prize scorer credits each test grid on its own, so grid A from
    # Attempt 1 and grid B from Attempt 2 is a full task. "Best Attempt" would say 0.5.
    folded = fold_case_attempts(
        [
            _attempt("grid A right", [_check("A", True), _check("B", False)]),
            _attempt("grid B right", [_check("A", False), _check("B", True)]),
        ]
    )

    assert folded.grade is not None
    assert folded.grade.score == 1.0
    assert [check.outcome for check in folded.grade.checks] == ["MET", "MET"]


def test_the_shown_answer_is_the_first_best_attempt() -> None:
    folded = fold_case_attempts(
        [
            _attempt("half", [_check("A", True), _check("B", False)]),
            _attempt("half again", [_check("A", True), _check("B", False)]),
            _attempt("none", [_check("A", False), _check("B", False)]),
        ]
    )

    assert folded.output == "half"
    assert folded.grade is not None and folded.grade.score == 0.5


def test_a_folded_check_records_which_attempts_met_it() -> None:
    folded = fold_case_attempts(
        [
            _attempt("41", [_check("1", False)]),
            _attempt("42", [_check("1", True)]),
            _attempt("42", [_check("1", True)]),
        ]
    )

    assert folded.grade is not None
    assert folded.grade.checks[0].metadata[MET_BY_ATTEMPTS_KEY] == [2, 3]


def test_a_partial_check_fails_the_case_as_attempt_grade_not_pass_fail() -> None:
    # WHY: a Check graded 0.6 is neither met nor missed, and no Attempts paper reports a
    # "larger partial" fold, so the Case fails by name instead of guessing.
    folded = fold_case_attempts(
        [_attempt("41", [_check("1", False)]), _attempt("42", [_check("1", None, score=0.6)])]
    )

    assert folded.status == "failed"
    assert [failure.code for failure in folded.failures] == [ATTEMPT_GRADE_NOT_PASS_FAIL]
    assert folded.failures[0].metadata == {"attempt": 2, "check_id": "1"}
    assert folded.attempts is not None and len(folded.attempts) == 2


def test_a_failed_attempt_is_kept_and_the_case_is_graded_from_the_rest() -> None:
    folded = fold_case_attempts([_failed_attempt(), _attempt("42", [_check("1", True)])])

    assert folded.status == "scored"
    assert folded.grade is not None and folded.grade.score == 1.0
    assert folded.attempts is not None
    assert [attempt.status for attempt in folded.attempts] == ["failed", "scored"]


def test_every_attempt_failed_is_attempt_ones_failure_with_the_attempts_list() -> None:
    folded = fold_case_attempts([_failed_attempt(), _failed_attempt()])

    assert folded.status == "failed"
    assert [failure.code for failure in folded.failures] == ["model_empty_content"]
    assert folded.attempts is not None and len(folded.attempts) == 2


def test_check_ids_that_differ_across_attempts_are_a_contract_error() -> None:
    with pytest.raises(ValueError, match="different Checks"):
        fold_case_attempts(
            [_attempt("41", [_check("1", False)]), _attempt("42", [_check("2", True)])]
        )


def test_named_scores_with_attempts_are_refused() -> None:
    named = _attempt("42", [_check("1", True)])
    assert named.grade is not None
    named = named.model_copy(
        update={"grade": named.grade.model_copy(update={"scores": {"f1": 1.0, "exact": 1.0}})}
    )

    with pytest.raises(ValueError, match="Named Scores"):
        fold_case_attempts([_attempt("41", [_check("1", False)]), named])


def test_case_operations_move_onto_each_attempt() -> None:
    # WHY: each Attempt carries its own cost records and the Case none, so a call is billed
    # once, on the Attempt that made it (the SDK sums Attempts, never the Case-level copy).
    operation = OperationOutput(
        operation_id="op", output="41", finish_reason="stop", accounting=None
    )
    first = _attempt("41", [_check("1", False)], operations=[operation])
    second = _attempt(
        "42", [_check("1", True)], operations=[operation.model_copy(update={"output": "42"})]
    )

    folded = fold_case_attempts([first, second])

    assert folded.operations is None
    assert folded.attempts is not None
    assert [attempt.operations for attempt in folded.attempts] == [
        first.operations,
        second.operations,
    ]


def test_a_fusion_attempt_keeps_its_combine_evidence_through_the_fold() -> None:
    # WHY: a Judge or Vote Fusion records what its combine step decided on the operation, and
    # that evidence only reads its wire name ``schema``. The fold re-checks the Case, so it
    # must hand the evidence back under that name; otherwise every judged Case with two
    # Attempts fails as benchmark_unavailable (ARC-AGI-2 judge twins, 2026-10-15).
    operation = OperationOutput(
        operation_id="op_synthesis_1",
        output="42",
        finish_reason="stop",
        accounting=None,
        combine=_evidence(),
    )
    first = _attempt("41", [_check("1", False)], operations=[operation])
    second = _attempt("42", [_check("1", True)], operations=[operation])

    folded = fold_case_attempts([first, second])

    assert folded.attempts is not None
    assert [attempt.operations for attempt in folded.attempts] == [[operation], [operation]]


def test_one_attempt_is_not_a_fold() -> None:
    with pytest.raises(ValueError, match="at least two"):
        fold_case_attempts([_attempt("42", [_check("1", True)])])


# --- through the shared marking room ----------------------------------------------------


class _ExactMatch:
    """A stand-in Benchmark Grading: one Check per expected token, met if the answer has it.

    It simulates an exact-match scorer graded per output grid; it does not prove anything about
    a judge, which never runs here.
    """

    async def __call__(self, request: GradeRequest) -> CaseGradeOutcome:
        answer: str = getattr(request.answer, "text", "") or ""
        expected: list[str] = list(request.material)  # type: ignore[call-overload]
        checks: list[dict[str, Any]] = [
            _check(token, token in answer).model_dump() for token in expected
        ]
        met: int = sum(1 for check in checks if check["outcome"] == "MET")
        return CaseGradeOutcome(score=met / len(checks), metrics={}, checks=checks)


def _row(case_id: int, output: str) -> dict[str, object]:
    """One Attempt's case-execution envelope, its Candidate having answered ``output``."""

    return graded_answer_payload(
        case_id,
        encode_candidate_invocation(output, "stop", None),
        [
            {
                "case": {
                    "case_id": case_id,
                    "status": "completed",
                    "output": output,
                    "finish_reason": "stop",
                    "refusal": None,
                    "execution": None,
                    "metadata": {},
                }
            }
        ],
    )


def _aggregate(rows: list[object], expected: list[str]) -> dict[str, Any]:
    """Run the shared marking room over one Case's Attempts row, scoring the mean."""

    aggregation = BenchmarkAggregation(
        failure_policy="withhold",
        reader=CaseGradeReader(
            benchmark_label="Test", error_type=ValueError, decode_case_grade=_decode
        ),
        grade_case=_ExactMatch(),
        failure_messages=MESSAGES,
        method="inspect_scorer",
        grading_failure_code="invalid_case_evaluation",
        grading_failure_message="test",
    )

    def scorer(cases: Sequence[CaseResult]) -> CandidateScore:
        scores: list[float] = [case.grade.score or 0.0 for case in cases if case.grade]
        return CandidateScore(score=sum(scores) / len(scores), metrics={})

    raw: str = json.dumps([{"schema": CASE_ATTEMPTS_SCHEMA, "case_id": 1, "attempts": rows}])
    return asyncio.run(
        aggregation.aggregate_async(
            raw,
            benchmark_id="attempts-probe",
            benchmark_revision="rev",
            selected_cases=_selected(1),
            grading_material=lambda _case_id: expected,
            scorer=scorer,
        )
    )


def test_the_marking_room_grades_each_attempt_and_folds_them() -> None:
    result = _aggregate([_row(1, "41"), _row(1, "42")], ["42"])

    case = result["cases"][0]
    assert result["score"] == 1.0
    assert case["output"] == "42"
    assert case["grade"]["score"] == 1.0
    assert [attempt["output"] for attempt in case["attempts"]] == ["41", "42"]
    assert [attempt["grade"]["score"] for attempt in case["attempts"]] == [0.0, 1.0]


def test_the_marking_room_folds_two_grids_per_check() -> None:
    result = _aggregate([_row(1, "grid A"), _row(1, "grid B")], ["A", "B"])

    assert result["cases"][0]["grade"]["score"] == 1.0


def test_a_collected_attempt_error_is_kept_and_the_case_graded_from_the_rest() -> None:
    # Stand-in: a bare error row in an Attempt's slot. The per-Case expression does not emit
    # this shape today: Attempts are sibling sources, not `iterate` rows, so a failed
    # Candidate Invocation fails the whole Case and a failed Grading arrives inside its
    # Attempt's envelope. This pins the marking room's reader for the day an Attempt is
    # collected on its own (spec §4, the Candidate-failure limitation); it does not prove
    # the expression produces it.
    error_row: dict[str, object] = {
        "case_id": 1,
        "error": {"kind": "ResolutionError", "message": "boom", "code": "upstream_error"},
    }

    result = _aggregate([error_row, _row(1, "42")], ["42"])

    case = result["cases"][0]
    assert case["status"] == "scored"
    assert [attempt["status"] for attempt in case["attempts"]] == ["failed", "scored"]


# --- the mean over Attempts (inspect's pass@1), the second fold rule -----------------------
#
# FEATURE (OME-1458 amendment, docs/spec/2026-11-09-attempts-mean-fold.md): a row whose Task
# declares inspect's pass_at(1) scores a Case as the share of its tries at full marks, which
# is what pass_at(1) computes: 1 - C(n-c, 1)/C(n, 1) = c/n. A try is a graded Attempt or an
# empty answer (a textless refusal, which inspect scores 0); an errored call is no try.


def _marks(*marks: float) -> list[CaseResult]:
    """One-Check Attempts with these own marks: 1 met, 0 missed, anything else partial."""

    attempts: list[CaseResult] = []
    for mark in marks:
        if mark in (0.0, 1.0):
            attempts.append(_attempt(str(mark), [_check("1", mark == 1.0)]))
            continue
        partial: Check = _check("1", None, score=mark)
        attempts.append(
            _attempt(
                str(mark),
                [partial],
                grade=CaseGrade(method="inspect_scorer", score=mark, metrics={}, checks=[partial]),
            )
        )
    return attempts


@pytest.mark.parametrize(
    ("marks", "score"), [((0, 0, 0, 0, 0), 0.0), ((1, 0, 1, 0, 0), 0.4), ((1, 1, 1, 1, 1), 1.0)]
)
def test_the_mean_fold_scores_the_share_of_attempts_fully_right(
    marks: tuple[int, ...], score: float
) -> None:
    # INVARIANT: c right of 5 scores c/5, inspect's pass_at(1) over 5 epochs; any-of-5 would
    # score 1.0 for the middle row.
    folded = fold_case_attempts(_marks(*marks), fold=PASS_AT_1_ATTEMPT_FOLD)

    assert folded.grade is not None
    assert folded.grade.score == score
    assert folded.grade.checks[0].score == score
    assert folded.grade.checks[0].metadata[MET_BY_ATTEMPTS_KEY] == [
        number for number, mark in enumerate(marks, start=1) if mark == 1
    ]


def test_the_mean_fold_counts_a_partial_attempt_as_not_right() -> None:
    # WHY (D15): inspect's pass_at(1, value=1.0) counts an epoch right only at full marks, so
    # [0.5, 1.0] is 1/2, not the 0.75 a plain average would give; the any rule fails this
    # Case by name instead.
    folded = fold_case_attempts(_marks(0.5, 1.0), fold=PASS_AT_1_ATTEMPT_FOLD)

    assert folded.status == "scored"
    assert folded.grade is not None
    assert folded.grade.score == 0.5
    assert folded.grade.checks[0].outcome is None


def _empty_answer_attempt(code: str) -> CaseResult:
    """An Attempt the Candidate answered with nothing a scorer can read, failed by ``code``."""

    return _failed_attempt().model_copy(
        update={
            "failures": [
                Failure(
                    stage="candidate",
                    code=code,
                    message="the Candidate answered with no text",
                    retryable=False,
                    case_id=1,
                    metadata={},
                )
            ]
        }
    )


def _errored_attempt(code: str = "aigateway_transport_error") -> CaseResult:
    """An Attempt that never got an answer: the gateway or a timeout failed it by ``code``."""

    return _failed_attempt().model_copy(
        update={
            "failures": [
                Failure(
                    stage="candidate",
                    code=code,
                    message="the gateway did not answer",
                    retryable=True,
                    case_id=1,
                    metadata={},
                )
            ]
        }
    )


@pytest.mark.parametrize(
    ("codes", "score"),
    [
        (("provider_refusal",) * 4, 0.2),
        (("provider_refusal",) * 3, 0.25),
        (("model_empty_content", "model_token_cap", "provider_refusal"), 0.25),
    ],
)
def test_the_mean_fold_counts_an_empty_answer_as_a_wrong_try(
    codes: tuple[str, ...], score: float
) -> None:
    # WHY (D15): inspect grades a textless refusal, a reasoning-only reply or a spent token
    # budget as an empty completion scoring 0, so 1 right + 4 silent refusals is 1/5 = 0.2,
    # never 1/1; the authors' harness and inspect_evals count it the same way.
    results: list[CaseResult] = _marks(1.0) + [_empty_answer_attempt(code) for code in codes]

    folded = fold_case_attempts(results, fold=PASS_AT_1_ATTEMPT_FOLD)

    assert folded.status == "scored"
    assert folded.grade is not None
    assert folded.grade.score == score
    assert folded.grade.checks[0].score == score
    assert folded.grade.checks[0].metadata[MET_BY_ATTEMPTS_KEY] == [1]
    assert [attempt.status for attempt in folded.attempts or []] == ["scored"] + ["failed"] * len(
        codes
    )


def test_two_right_and_three_silent_refusals_score_two_fifths() -> None:
    results: list[CaseResult] = _marks(1.0, 1.0) + [_empty_answer_attempt("provider_refusal")] * 3

    folded = fold_case_attempts(results, fold=PASS_AT_1_ATTEMPT_FOLD)

    assert folded.grade is not None
    assert folded.grade.score == 0.4


def test_the_any_fold_still_credits_a_case_with_one_right_try_among_silent_refusals() -> None:
    # INVARIANT (OME-1458): any-of-N is unchanged by the empty-answer rule, which is also what
    # inspect's pass_at(5) says: one right epoch of five is 1.0.
    results: list[CaseResult] = _marks(1.0) + [_empty_answer_attempt("provider_refusal")] * 4

    folded = fold_case_attempts(results, fold=ANY_ATTEMPT_FOLD)

    assert folded.grade is not None
    assert folded.grade.score == 1.0


def test_every_try_a_silent_refusal_fails_the_case_under_the_mean_as_well() -> None:
    results: list[CaseResult] = [_empty_answer_attempt("provider_refusal")] * 5

    folded = fold_case_attempts(results, fold=PASS_AT_1_ATTEMPT_FOLD)

    assert folded.status == "failed"
    assert folded.grade is None
    assert folded.failures[0].code == "provider_refusal"


@pytest.mark.parametrize("code", ["aigateway_transport_error", "provider_execution_timeout"])
def test_the_mean_fold_leaves_an_errored_attempt_out_of_the_average(code: str) -> None:
    # WHY: a gateway failure or a timeout is an Attempt inspect would have errored and left
    # out of pass_at(1), so the fold divides by the tries that reached the Candidate
    # (1 of 3 here, not 1 of 4).
    results: list[CaseResult] = _marks(1.0, 0.0, 0.0)
    results.insert(1, _errored_attempt(code))

    folded = fold_case_attempts(results, fold=PASS_AT_1_ATTEMPT_FOLD)

    assert folded.grade is not None
    assert folded.grade.score == round(1 / 3, 4)
    assert [attempt.status for attempt in folded.attempts or []] == [
        "scored",
        "failed",
        "scored",
        "scored",
    ]


def test_the_mean_fold_shows_the_first_attempt_that_earned_the_most() -> None:
    folded = fold_case_attempts(_marks(0.0, 1.0, 1.0), fold=PASS_AT_1_ATTEMPT_FOLD)

    assert folded.output == "1.0"
    assert [attempt.output for attempt in folded.attempts or []] == ["0.0", "1.0", "1.0"]


def test_the_mean_fold_marks_a_check_met_only_when_every_attempt_met_it() -> None:
    all_met = fold_case_attempts(_marks(1.0, 1.0), fold=PASS_AT_1_ATTEMPT_FOLD)
    none_met = fold_case_attempts(_marks(0.0, 0.0), fold=PASS_AT_1_ATTEMPT_FOLD)
    some_met = fold_case_attempts(_marks(1.0, 0.0), fold=PASS_AT_1_ATTEMPT_FOLD)

    assert all_met.grade is not None and all_met.grade.checks[0].outcome == "MET"
    assert none_met.grade is not None and none_met.grade.checks[0].outcome == "UNMET"
    assert some_met.grade is not None and some_met.grade.checks[0].outcome is None


def test_the_any_fold_is_the_default_so_every_prior_caller_is_unchanged() -> None:
    # INVARIANT: no caller that never named a rule changes its number.
    marks: list[CaseResult] = _marks(1, 0, 1, 0, 0)

    assert fold_case_attempts(marks) == fold_case_attempts(marks, fold="any")


def _aggregate_mean(rows: list[object], expected: list[str]) -> dict[str, Any]:
    """Run the shared marking room over one Case's Attempts row under the mean rule."""

    aggregation = BenchmarkAggregation(
        failure_policy="withhold",
        reader=CaseGradeReader(
            benchmark_label="Test", error_type=ValueError, decode_case_grade=_decode
        ),
        grade_case=_ExactMatch(),
        failure_messages=MESSAGES,
        method="inspect_scorer",
        grading_failure_code="invalid_case_evaluation",
        grading_failure_message="test",
        attempt_fold=PASS_AT_1_ATTEMPT_FOLD,
    )

    def scorer(cases: Sequence[CaseResult]) -> CandidateScore:
        scores: list[float] = [case.grade.score or 0.0 for case in cases if case.grade]
        return CandidateScore(score=sum(scores) / len(scores), metrics={})

    raw: str = json.dumps([{"schema": CASE_ATTEMPTS_SCHEMA, "case_id": 1, "attempts": rows}])
    return asyncio.run(
        aggregation.aggregate_async(
            raw,
            benchmark_id="attempts-mean-probe",
            benchmark_revision="rev",
            selected_cases=_selected(1),
            grading_material=lambda _case_id: expected,
            scorer=scorer,
        )
    )


def test_the_marking_room_folds_by_the_mean_when_the_benchmark_says_so() -> None:
    # STORY: five Attempts at "What is 6 times 7?", two answer 42: the Case scores 0.4 and
    # shows 42; the any rule on the same rows scores 1.0 (the test above this section).
    result = _aggregate_mean(
        [_row(1, "41"), _row(1, "42"), _row(1, "40"), _row(1, "42"), _row(1, "43")], ["42"]
    )

    case = result["cases"][0]
    assert result["score"] == 0.4
    assert case["output"] == "42"
    assert case["grade"]["score"] == 0.4
    assert [attempt["grade"]["score"] for attempt in case["attempts"]] == [0.0, 1.0, 0.0, 1.0, 0.0]


# --- an errored call is one Attempt's failed row (2026-11-10 amendment) ----------------------


def _error_row(code: str) -> dict[str, object]:
    """One Attempt's row when its Candidate call errored: url4's collected error payload."""

    return {
        "error": {
            "kind": "ResolutionError",
            "message": f"stand-in {code}",
            "code": code,
            "retryable": False,
        }
    }


@pytest.mark.parametrize(
    ("code", "mean_score"), [("model_token_cap", 0.8), ("gateway_internal_error", 1.0)]
)
def test_four_right_tries_and_one_errored_call_score_as_inspect_counts_them(
    code: str, mean_score: float
) -> None:
    # STORY (spec acceptance): 4 right + 1 token cap is 0.8 under the mean (inspect scores the
    # empty completion 0) and 1.0 under any-of-N; a gateway error is no try, 4 of 4 = 1.0 both.
    rows: list[object] = [
        _row(1, "42"),
        _row(1, "42"),
        _row(1, "42"),
        _row(1, "42"),
        _error_row(code),
    ]

    any_case: dict[str, Any] = _aggregate(rows, ["42"])["cases"][0]
    mean_case: dict[str, Any] = _aggregate_mean(rows, ["42"])["cases"][0]

    assert any_case["grade"]["score"] == 1.0
    assert mean_case["grade"]["score"] == mean_score
    for case in (any_case, mean_case):
        assert [attempt["status"] for attempt in case["attempts"]][-1] == "failed"
        assert case["attempts"][-1]["failures"][0]["code"] == code


# ── the Attempts the mean leaves out are counted, per failure code (OME-1875) ──────────────


def test_the_mean_fold_counts_the_attempts_it_left_out_per_failure_code() -> None:
    # WHY: 1 right of 1 try scores 1.0, the same number as five right answers. The count is
    # the only place the Case says four of its Attempts were never graded.
    results: list[CaseResult] = [
        *_marks(1.0),
        _errored_attempt("judge_reply_invalid"),
        _errored_attempt("judge_reply_invalid"),
        _errored_attempt("aigateway_transport_error"),
        _errored_attempt("judge_reply_invalid"),
    ]

    folded = fold_case_attempts(results, fold=PASS_AT_1_ATTEMPT_FOLD)

    assert folded.grade is not None
    assert folded.grade.score == 1.0
    assert folded.grade.metrics == {
        "attempts_left_out_aigateway_transport_error": 1,
        "attempts_left_out_judge_reply_invalid": 3,
    }


def test_an_empty_answer_is_a_wrong_try_and_never_counted_as_left_out() -> None:
    # WHY: the mean already counts a silent refusal as a try graded 0 (1 right of 2 tries);
    # counting it as left out too would report one Attempt twice.
    results: list[CaseResult] = [
        *_marks(1.0),
        _empty_answer_attempt("provider_refusal"),
        _errored_attempt("judge_reply_invalid"),
    ]

    folded = fold_case_attempts(results, fold=PASS_AT_1_ATTEMPT_FOLD)

    assert folded.grade is not None
    assert folded.grade.score == 0.5
    assert folded.grade.metrics == {"attempts_left_out_judge_reply_invalid": 1}


def test_a_case_with_every_attempt_graded_carries_no_left_out_key() -> None:
    # INVARIANT: a Case that left nothing out keeps the grade metrics it had, so every
    # existing mean-fold result is byte-identical.
    folded = fold_case_attempts(_marks(1.0, 0.0, 1.0), fold=PASS_AT_1_ATTEMPT_FOLD)

    assert folded.grade is not None
    assert folded.grade.metrics == {}


def test_the_any_fold_counts_nothing_as_left_out() -> None:
    # WHY: "left out" is the mean's denominator; under any-match a failed Attempt changes no
    # average, and ARC-AGI-2's results must not move.
    results: list[CaseResult] = [*_marks(1.0), _errored_attempt("judge_reply_invalid")]

    folded = fold_case_attempts(results)

    assert folded.grade is not None
    assert folded.grade.metrics == {}


def test_the_run_adds_up_each_graded_cases_left_out_counts() -> None:
    assert run_attempts_left_out(
        [
            {"attempts_left_out_judge_reply_invalid": 1, "verdicts_expected": 8},
            {},
            {
                "attempts_left_out_judge_reply_invalid": 4,
                "attempts_left_out_aigateway_transport_error": 2,
            },
        ]
    ) == {
        "attempts_left_out_aigateway_transport_error": 2,
        "attempts_left_out_judge_reply_invalid": 5,
    }
    assert run_attempts_left_out([{}, {"verdicts_expected": 8}]) == {}
