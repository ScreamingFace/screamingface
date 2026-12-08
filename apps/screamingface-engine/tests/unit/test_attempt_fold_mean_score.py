"""The ``mean`` fold (inspect's ``mean`` reducer): a Case asked N times scores the average of
its tries, column by column.

FEATURE (OME-1875): GDP.pdf asks each Case 5 times, and each reply carries two Named Scores,
``all_pass`` (0 or 1, the headline) and ``mean_criteria`` (the share of criteria passed). Surge's
task declares no epochs, so inspect's default ``mean`` reducer is what ``--epochs 5`` computes,
key by key. The row names ``epoch_reducer="mean"`` and the marking room folds by this rule.

INVARIANT: the Case score is the sum of the tries' own scores over the tries, and each Named
Score is its column's average over the same tries; the headline column equals the Case score.
The other two rules keep refusing Named Scores, so no existing row changes.

No model is called: every Attempt is a stand-in Case Result written here.
"""

from __future__ import annotations

from collections.abc import Sequence

import pytest
from test_attempt_fold import _attempt, _check, _failed_attempt

from screamingface_engine.benchmarks.contract import CaseResult, Failure
from screamingface_engine.benchmarks.shared_grading.attempt_fold import (
    ANY_ATTEMPT_FOLD,
    MEAN_REDUCER_ATTEMPT_FOLD,
    PASS_AT_1_ATTEMPT_FOLD,
    fold_case_attempts,
)


def _reply(all_pass: float, mean_criteria: float | None, output: str = "the reply") -> CaseResult:
    """One graded GDP.pdf-shaped Attempt: its headline ``all_pass`` and its ``mean_criteria``.

    The one Check is the scorer adapter's dict-Score Check: met when the headline is 1."""

    attempt: CaseResult = _attempt(output, [_check("1", all_pass == 1.0)])
    assert attempt.grade is not None
    grade = attempt.grade.model_copy(
        update={
            "score": all_pass,
            "scores": {"all_pass": all_pass, "mean_criteria": mean_criteria},
        }
    )
    return attempt.model_copy(update={"grade": grade})


def _judge_never_parsed() -> CaseResult:
    """An Attempt whose judge never gave a parseable verdict (PR 4's opt-in failure code)."""

    failed: CaseResult = _failed_attempt()
    failure = Failure(
        stage="grading",
        code="judge_reply_invalid",
        message="a criterion's judge reply never parsed after 5 tries",
        retryable=False,
        case_id=1,
        metadata={},
    )
    return failed.model_copy(update={"failures": [failure]})


def _folded(results: Sequence[CaseResult]) -> CaseResult:
    """The Case Result the ``mean`` fold makes of ``results``."""

    return fold_case_attempts(results, fold=MEAN_REDUCER_ATTEMPT_FOLD)


def test_gdp_pdfs_five_replies_average_each_named_score() -> None:
    # The ledger's worked example: inspect's mean over the five dict Scores, key by key.
    folded: CaseResult = _folded(
        [
            _reply(0, 0.9, "reply 1"),
            _reply(1, 1.0, "reply 2"),
            _reply(0, 0.8, "reply 3"),
            _reply(1, 1.0, "reply 4"),
            _reply(0, 0.9, "reply 5"),
        ]
    )

    assert folded.grade is not None
    assert folded.grade.score == 0.4
    assert folded.grade.scores == {"all_pass": 0.4, "mean_criteria": 0.92}
    assert list(folded.grade.scores) == ["all_pass", "mean_criteria"]
    # WHY the Check too: under the average it carries the share of tries that met it (2 of 5),
    # never any-of-5's 1.0, and names the Attempts that met it.
    assert folded.grade.checks[0].score == 0.4
    assert folded.grade.checks[0].metadata["met_by_attempts"] == [2, 4]
    # The shown answer is the first Attempt with the best own score, not Attempt 1.
    assert folded.output == "reply 2"


def test_the_pass_at_one_mean_would_copy_the_headline_so_it_still_refuses_named_scores() -> None:
    # WHY refused, not folded: pass_at(1) key by key turns mean_criteria into the share of
    # replies with every criterion passed, which is all_pass again; the owner chose `mean`.
    with pytest.raises(ValueError, match="Named Scores"):
        fold_case_attempts([_reply(0, 0.9), _reply(1, 1.0)], fold=PASS_AT_1_ATTEMPT_FOLD)
    with pytest.raises(ValueError, match="Named Scores"):
        fold_case_attempts([_reply(0, 0.9), _reply(1, 1.0)], fold=ANY_ATTEMPT_FOLD)


def test_an_empty_answer_is_a_zero_in_every_column() -> None:
    # WHY: our rule (owner, 8 Dec): an empty reply, for any reason, scores 0 on every criterion
    # with no judge call, so it is a try at 0 in each column, as under the pass_at(1) mean
    # (D15). Surge's judge might still pass a criterion on it, so mean_criteria here can be
    # lower than Surge's, never higher; all_pass is unaffected (a declared deviation, D18).
    folded: CaseResult = _folded(
        [_reply(1, 1.0), _reply(1, 1.0), _reply(0, 0.5), _reply(1, 1.0), _failed_attempt()]
    )

    assert folded.grade is not None
    assert folded.grade.score == 0.6
    assert folded.grade.scores == {"all_pass": 0.6, "mean_criteria": 0.7}


def test_a_never_parsed_judge_reply_leaves_the_average_and_is_counted() -> None:
    # Owner decision 13 (2 Dec): the reply is left out of its Case's average, not scored 0.
    folded: CaseResult = _folded(
        [_reply(1, 1.0), _reply(0, 0.5), _reply(1, 1.0), _reply(0, 0.5), _judge_never_parsed()]
    )

    assert folded.grade is not None
    assert folded.grade.score == 0.5
    assert folded.grade.scores == {"all_pass": 0.5, "mean_criteria": 0.75}
    assert folded.grade.metrics["attempts_left_out_judge_reply_invalid"] == 1


def test_a_partial_headline_is_averaged_not_counted_at_full_marks() -> None:
    # WHY the rules differ: pass_at(1) counts a try right only at 1.0, so 0.5 and 1.0 give
    # 1 / 2; inspect's mean gives (0.5 + 1.0) / 2. Same Attempts, two published numbers.
    half: CaseResult = _attempt("half", [_check("1", None, score=0.5)])
    assert half.grade is not None
    half = half.model_copy(update={"grade": half.grade.model_copy(update={"score": 0.5})})
    whole: CaseResult = _attempt("whole", [_check("1", True)])

    averaged: CaseResult = _folded([half, whole])
    counted: CaseResult = fold_case_attempts([half, whole], fold=PASS_AT_1_ATTEMPT_FOLD)

    assert averaged.grade is not None and counted.grade is not None
    assert (averaged.grade.score, counted.grade.score) == (0.75, 0.5)


def test_a_column_a_scorer_left_null_is_averaged_over_the_tries_that_have_it() -> None:
    # inspect's reducer skips a NaN key by key; a column null everywhere stays null.
    folded: CaseResult = _folded([_reply(1, 1.0), _reply(0, None), _reply(0, 0.5)])
    nowhere: CaseResult = _folded([_reply(1, None), _reply(0, None)])

    assert folded.grade is not None and nowhere.grade is not None
    assert folded.grade.scores == {"all_pass": 0.3333, "mean_criteria": 0.75}
    assert nowhere.grade.scores == {"all_pass": 0.5, "mean_criteria": None}


def test_attempts_carrying_different_named_scores_are_a_contract_error() -> None:
    odd: CaseResult = _reply(1, 1.0)
    assert odd.grade is not None
    odd = odd.model_copy(
        update={"grade": odd.grade.model_copy(update={"scores": {"all_pass": 1.0}})}
    )

    with pytest.raises(ValueError, match="different Named Scores"):
        _folded([_reply(0, 0.5), odd])


def test_attempts_listing_the_same_named_scores_in_another_order_are_a_contract_error() -> None:
    # WHY: the first key is the headline the Case score is written into, so order is contract.
    swapped: CaseResult = _reply(1, 1.0)
    assert swapped.grade is not None
    swapped = swapped.model_copy(
        update={
            "grade": swapped.grade.model_copy(
                update={"scores": {"mean_criteria": 1.0, "all_pass": 1.0}}
            )
        }
    )

    with pytest.raises(ValueError, match="different Named Scores"):
        _folded([_reply(0, 0.5), swapped])


def test_a_benchmark_without_named_scores_publishes_none() -> None:
    # INVARIANT: an empty `scores` is left off the wire, so such a grade's bytes do not grow.
    folded: CaseResult = _folded(
        [_attempt("41", [_check("1", False)]), _attempt("42", [_check("1", True)])]
    )

    assert folded.grade is not None
    assert folded.grade.score == 0.5
    assert "scores" not in folded.grade.model_dump()
