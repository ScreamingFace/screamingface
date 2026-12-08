"""Fold a Case's N graded Attempts into its one Case Result, by one of three rules.

Think of it as an exam that accepts several answer sheets per question. Each sheet was already
marked on its own by the Benchmark's own Grading; this module only decides what the question
earns overall, and which sheet a reader is shown. The Benchmark names the rule:

    ``any``   a Check is met if any Attempt met it (OME-1458; ARC-AGI-2's rule)
    ``pass_at_1``  the Case scores the share of its tries at full marks, which is what inspect's
              ``pass_at(1)`` computes over N epochs: 1 - C(n-c, 1)/C(n, 1) = c/n
              (``docs/spec/2026-11-09-attempts-mean-fold.md``; ZeroBench's pass@1). A try is
              a graded Attempt or an empty answer (below); an Attempt the gateway or a timeout
              failed never reached the Candidate and is left out, as inspect leaves out an
              errored epoch
    ``mean``  the Case scores the average of its tries' own scores, and each Named Score
              the average of its column, which is what inspect's ``mean`` reducer computes
              key by key over N epochs (OME-1875; GDP.pdf's ``all_pass`` and
              ``mean_criteria``). Tries and left-out Attempts are counted as under ``pass_at_1``

Each rule is named as the row names inspect's reducer (``epoch_reducer``), so the fold a row
gets is the reducer it wrote: ``pass_at_1`` is not an average of scores, ``mean`` is.

FEATURE (OME-1458): ARC-AGI-2 gives two Attempts per test grid, and its own scorer credits each
grid separately. A task with grids A and B where Attempt 1 got A and Attempt 2 got B scores 1.0
there, so the fold is per Check, not "pick the best sheet" (which would score 0.5).

The stages, in execution order:

    Stage 1  keep every Attempt as a `CaseAttempt`, its cost records with it; count the empty
             answers: a failed Attempt whose leading failure is one of `EMPTY_ANSWER_CODES`
             (a textless refusal, a reasoning-only reply, a token budget spent before any
             text). inspect's scorer grades that empty completion 0, so under either mean rule
             it is a wrong try; under ``any`` it adds nothing either way
    Stage 2  no Attempt was graded → the Case is Attempt 1's failure, with every Attempt kept
             (five silent refusals score the Case 0 under both rules, as inspect does)
    Stage 3  (``any`` only) every graded Check must be met or missed (0 or 1) → else the Case
             fails as `attempt_grade_not_pass_fail`, never a guessed fold. Under ``pass_at_1`` a
             partial mark is a defined number: not full marks, so not right (inspect's rule);
             under ``mean`` it is averaged as it is. Named Scores fold only under
             ``mean``: the other two rules have no per-column meaning for them
    Stage 4  ``any``: per Check, met if ANY graded Attempt met it; Case score = met Checks /
             Checks. ``pass_at_1``: per Check, the share of tries that met it; Case
             score = Attempts whose own score is 1.0 / tries (graded + empty answers).
             ``mean``: Checks as under ``pass_at_1``; Case score = sum of the graded
             Attempts' own scores / tries, each Named Score the same over its column
    Stage 5  shown answer = the first graded Attempt with the highest own Case score; the Case
             Result is that Attempt's, with the folded grade and the Attempts list. Under
             ``pass_at_1`` and ``mean`` the folded grade's metrics also count the Attempts
             left out of the average, per failure code (`attempts_left_out_<code>`), so the
             run can add them up

Worked example, ``any`` — two Checks (grid A, grid B), two Attempts:

    Attempt 1: A MET, B UNMET → own score 0.5
    Attempt 2: A UNMET, B MET → own score 0.5
    fold: A MET (by 1), B MET (by 2) → Case score 2 / 2 = 1.0; shown answer: Attempt 1

Worked example, ``pass_at_1`` — one Check, five Attempts marked 1, 0, 1, 0, 0:

    fold: 2 of 5 Attempts at full marks → Case score 2 / 5 = 0.4 (any-of-5 would say 1.0);
    the Check's score is 0.4 too, met by Attempts [1, 3]; shown answer: Attempt 1

Worked example, ``pass_at_1`` — one right Attempt and four textless provider refusals:

    fold: 1 right of 5 tries → 1 / 5 = 0.2, as inspect scores the four empty completions 0
    (any-of-5 says 1.0). With a gateway failure in place of one refusal: 1 / 4 = 0.25, the
    failed call never reached the Candidate, so it is no try at all

Worked example, ``mean`` — GDP.pdf, five replies with Named Scores ``all_pass`` (the
headline) and ``mean_criteria``:

    all_pass       0,   1,   0,   1,   0    → 2 / 5 = 0.4, the Case score
    mean_criteria  0.9, 1.0, 0.8, 1.0, 0.9  → 4.6 / 5 = 0.92
    (``pass_at_1`` would give mean_criteria 2 / 5 = 0.4: a copy of all_pass)

Worked example, ``pass_at_1`` — one right Attempt and four whose judge never gave a parseable
verdict:

    fold: 1 right of 1 try → 1.0, and the Case's grade metrics carry
    ``attempts_left_out_judge_reply_invalid: 4``. WHY the count: the score alone reads as five
    right answers; had the four been wrong the Case would be 0.2. The run adds the counts of
    its graded Cases into its own metrics (:func:`run_attempts_left_out`)

INVARIANT: the fold reads only Case Results the shared marking room already built, so every
Benchmark's Grading, failure ladder and wording stay exactly its own.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Literal

from screamingface_engine.benchmarks.contract import (
    CaseAttempt,
    CaseGrade,
    CaseResult,
    Check,
    Failure,
)

ATTEMPT_GRADE_NOT_PASS_FAIL = "attempt_grade_not_pass_fail"
# WHY (D15, second pass): these are the Candidate's own empty answers — the request reached
# the model and it gave nothing a scorer can read. inspect never errors on them: the scorer
# sees an empty completion and grades it 0, so under ``pass_at_1`` each one is a wrong try. Every
# other declared code (the gateway family, timeouts, the grading itself) is a call inspect
# would have errored and left out of ``pass_at(1)``, so it leaves the mean over the rest.
# INVARIANT: a Case score of 1.0 means every try was right, never "the one try that got
# through"; 1 right + 4 silent refusals is 0.2, as inspect_evals and the authors count it.
# A textless refusal arrives as a failed Attempt from the gateway's own `refused` status; a
# token cap or a reasoning-only reply arrives as a failed Attempt because each Attempt's
# Candidate call runs inside its own collecting iterate (`protocol._attempted_case`,
# docs/spec/2026-11-10-attempt-call-collect.md) and the marking room files the collected error
# by its code.
EMPTY_ANSWER_CODES: frozenset[str] = frozenset(
    {"provider_refusal", "model_empty_content", "model_token_cap"}
)
MET_BY_ATTEMPTS_KEY = "met_by_attempts"
#: The grade-metric key for Attempts the mean left out, one key per failure code: the prefix,
#: then the Attempt's leading failure code (``attempts_left_out_judge_reply_invalid``). A Case
#: or a run with none left out carries no such key, so its bytes are what they were.
ATTEMPTS_LEFT_OUT_PREFIX = "attempts_left_out_"
_SCORE_DIGITS = 4

#: The fold rules a Benchmark may declare (module docstring). Each is spelled as the row's
#: ``epoch_reducer`` names inspect's reducer, so a row's fold is the reducer it wrote; this core
#: module still imports nothing of inspect.
AttemptFold = Literal["any", "pass_at_1", "mean"]
ANY_ATTEMPT_FOLD: AttemptFold = "any"
#: inspect's ``pass_at(1)``: the share of tries at full marks.
PASS_AT_1_ATTEMPT_FOLD: AttemptFold = "pass_at_1"
#: inspect's ``mean`` reducer (``mean_score`` in its code): the average of the tries' own scores.
MEAN_REDUCER_ATTEMPT_FOLD: AttemptFold = "mean"


def fold_case_attempts(
    results: Sequence[CaseResult], fold: AttemptFold = ANY_ATTEMPT_FOLD
) -> CaseResult:
    """The one Case Result for a Case asked ``len(results)`` times.

    Args:
        results: one Case Result per Attempt, in Attempt order (Attempt 1 first), each built by
            the marking room exactly as a one-Attempt Case would be.
        fold: the Benchmark's rule, ``any`` (the default, so every caller that never named one
            is unchanged), ``pass_at_1`` or ``mean`` (module docstring).

    Returns:
        The Case's Case Result: the shown Attempt's answer, the per-Check folded grade, and an
        ``attempts`` list with every Attempt's own answer, grade, failures and cost records.

    Raises:
        ValueError: fewer than two Attempts, Attempts graded on different Checks or different
            Named Scores, or a Benchmark with Named Scores under ``any`` or ``pass_at_1`` (they have
            no per-Check meaning to fold).
    """

    if len(results) < 2:
        raise ValueError("a Case with Attempts has at least two")
    # Stage 1 — every Attempt as the reader will see it, its cost records with it.
    attempts: list[CaseAttempt] = [
        _case_attempt(number, result) for number, result in enumerate(results, start=1)
    ]
    graded: list[tuple[int, CaseResult]] = [
        (number, result)
        for number, result in enumerate(results, start=1)
        if result.status == "scored"
    ]
    empty_answers: int = sum(1 for result in results if _is_empty_answer(result))
    # Stage 2 — nothing was graded: the Case fails as Attempt 1 did.
    if not graded:
        return _validated(results[0], {"operations": None, "attempts": attempts})
    # Stage 3 — any-match only means something for a Check that was met or missed; the mean
    # reads a partial mark as "not full marks", as inspect's pass_at(1, value=1.0) does, and
    # the average reads it as the number it is.
    if fold != MEAN_REDUCER_ATTEMPT_FOLD:
        unfoldable: tuple[int, str] | None = _first_partial_check(graded)
        if fold == ANY_ATTEMPT_FOLD and unfoldable is not None:
            return _not_pass_fail(results[0], attempts, *unfoldable)
    # Stage 4 — per Check and per Case, by the rule.
    checks, score, named = _folded_grade(graded, len(graded) + empty_answers, fold)
    # Stage 5 — show the first Attempt that earned the most on its own; under either mean, count
    # the Attempts the average left out beside it.
    shown: CaseResult = _shown(graded)
    assert shown.grade is not None
    left_out: dict[str, int] = _left_out_counts(results) if fold != ANY_ATTEMPT_FOLD else {}
    grade = CaseGrade(
        method=shown.grade.method,
        score=round(score, _SCORE_DIGITS),
        metrics={**shown.grade.metrics, **left_out},
        checks=checks,
        scores=named,
    )
    return _validated(shown, {"grade": grade, "operations": None, "attempts": attempts})


def _folded_grade(
    graded: Sequence[tuple[int, CaseResult]], tries: int, fold: AttemptFold
) -> tuple[list[Check], float, dict[str, float | None]]:
    """Stage 4: the folded Checks, the Case score and the Named Scores, by the rule.

    ``tries`` is the graded Attempts plus the empty answers (Stage 1); the Named Scores are
    ``{}`` except under ``mean``, the one rule that folds them.
    """

    if fold == ANY_ATTEMPT_FOLD:
        checks: list[Check] = _folded_checks(graded)
        met: int = sum(1 for check in checks if check.outcome == "MET")
        return checks, met / len(checks), {}
    checks = _averaged_checks(graded, tries)
    if fold == MEAN_REDUCER_ATTEMPT_FOLD:
        # INVARIANT: inspect's mean_score over the Scores its scorer would file: each try's own
        # score summed and divided by the tries, an empty answer a 0 (Stage 1).
        score: float = sum(_own_score(result) for _, result in graded) / tries
        return checks, score, _averaged_named_scores(graded, tries, score)
    # INVARIANT: the same count inspect's pass_at(1) makes over the Scores its scorer would
    # file: Attempts at full marks over the tries — graded Attempts plus empty answers, which
    # inspect grades 0 (Stage 1). The tally replays that reducer and checks it agrees.
    full_marks: int = sum(1 for _, result in graded if _own_score(result) == 1.0)
    return checks, full_marks / tries, {}


def _validated(base: CaseResult, update: dict[str, object]) -> CaseResult:
    """``base`` with ``update`` applied, re-checked against every Case Result rule.

    WHY re-validate: ``model_copy`` skips validators, and the folded Case must obey the same
    scored-or-failed rules, plus the Attempts rules, as any Case on the wire.
    WHY by_alias: a Fusion's combine evidence only accepts its wire key ``schema``, never
    the field name ``schema_id``, so the round trip must use wire names.
    """

    return CaseResult.model_validate(base.model_copy(update=update).model_dump(by_alias=True))


def _case_attempt(number: int, result: CaseResult) -> CaseAttempt:
    """One Attempt's own answer, grade, failures and cost records, numbered from 1."""

    return CaseAttempt(
        attempt=number,
        status=result.status,
        output=result.output,
        finish_reason=result.finish_reason,
        refusal=result.refusal,
        grade=result.grade,
        failures=list(result.failures),
        operations=result.operations,
    )


def _is_empty_answer(result: CaseResult) -> bool:
    """True for a failed Attempt the Candidate answered with nothing a scorer can read."""

    return (
        result.status == "failed"
        and bool(result.failures)
        and result.failures[0].code in EMPTY_ANSWER_CODES
    )


def _left_out_counts(results: Sequence[CaseResult]) -> dict[str, int]:
    """How many Attempts the mean left out, per leading failure code; ``{}`` when none.

    Left out means failed and not an empty answer: an empty answer is a wrong try the mean
    already counts (Stage 1), so it is never in here. Worked example, Attempts graded 1,
    ``judge_reply_invalid``, 1, ``provider_refusal``, ``judge_reply_invalid`` →
    ``{"attempts_left_out_judge_reply_invalid": 2}``: the refusal is a try, scored 0.
    """

    codes: Counter[str] = Counter(
        result.failures[0].code
        for result in results
        if result.status == "failed" and result.failures and not _is_empty_answer(result)
    )
    return {f"{ATTEMPTS_LEFT_OUT_PREFIX}{code}": count for code, count in sorted(codes.items())}


def run_attempts_left_out(case_metrics: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """The run's left-out Attempt counts: each graded Case's counts, added up per failure code.

    Only graded Cases carry counts (:func:`fold_case_attempts` writes them on the folded
    grade); a Case whose every Attempt failed has no grade and is already on the result as a
    failed Case, in ``failures`` and in coverage. Worked example: Case 1 left out 1 Attempt as
    ``judge_reply_invalid`` and Case 2 left out 4 → ``{"attempts_left_out_judge_reply_invalid":
    5}``. ``{}`` when no Case left any out, so such a run publishes no new key.
    """

    totals: Counter[str] = Counter()
    for metrics in case_metrics:
        for key, count in metrics.items():
            if key.startswith(ATTEMPTS_LEFT_OUT_PREFIX):
                totals[key] += int(count)
    return dict(sorted(totals.items()))


def _check_met(check: Check) -> bool | None:
    """True when met, False when missed, None when the Check is neither (a partial grade)."""

    if check.score is not None:
        return {1.0: True, 0.0: False}.get(check.score)
    if check.outcome is not None:
        return check.outcome == "MET"
    return None


def _first_partial_check(graded: Sequence[tuple[int, CaseResult]]) -> tuple[int, str] | None:
    """The first (Attempt, Check id) graded neither 0 nor 1, or a Case graded on no Check."""

    for number, result in graded:
        assert result.grade is not None
        if result.grade.scores:
            raise ValueError("a Benchmark with Named Scores cannot fold Attempts per Check")
        if not result.grade.checks:
            return number, "(none)"
        for check in result.grade.checks:
            if _check_met(check) is None:
                return number, check.id
    return None


def _aligned_checks(
    graded: Sequence[tuple[int, CaseResult]],
) -> list[tuple[str, list[tuple[int, Check]], list[int], Check]]:
    """Each Check across the graded Attempts: its id, every Attempt's copy, the Attempts that
    met it, and the template to fold from.

    WHY the first Attempt that met it as the template: that is the answer that earned the
    point, and copying every Attempt's evidence would bill one judge call twice.
    """

    ids: list[list[str]] = [
        [check.id for check in result.grade.checks] for _, result in graded if result.grade
    ]
    if any(item != ids[0] for item in ids):
        raise ValueError(f"Attempts of one Case were graded on different Checks: {ids}")
    aligned: list[tuple[str, list[tuple[int, Check]], list[int], Check]] = []
    for position, check_id in enumerate(ids[0]):
        by_attempt: list[tuple[int, Check]] = [
            (number, result.grade.checks[position]) for number, result in graded if result.grade
        ]
        met_by: list[int] = [number for number, check in by_attempt if _check_met(check)]
        template: Check = next(
            (check for number, check in by_attempt if number in met_by), by_attempt[0][1]
        )
        aligned.append((check_id, by_attempt, met_by, template))
    return aligned


def _folded_checks(graded: Sequence[tuple[int, CaseResult]]) -> list[Check]:
    """Each Check met if any graded Attempt met it, recording which Attempts did."""

    return [
        template.model_copy(
            update={
                "outcome": "MET" if met_by else "UNMET",
                "score": None if template.score is None else (1.0 if met_by else 0.0),
                "metadata": {**template.metadata, MET_BY_ATTEMPTS_KEY: met_by},
                "id": check_id,
            }
        )
        for check_id, _, met_by, template in _aligned_checks(graded)
    ]


def _averaged_checks(graded: Sequence[tuple[int, CaseResult]], tries: int) -> list[Check]:
    """Each Check carrying the share of the ``tries`` that met it (both mean rules): MET when
    all did, UNMET when none did, no outcome otherwise, and which Attempts met it. An empty
    answer is a try no Check was graded on, so it counts against every Check."""

    averaged: list[Check] = []
    for check_id, _by_attempt, met_by, template in _aligned_checks(graded):
        share: float = round(len(met_by) / tries, _SCORE_DIGITS)
        averaged.append(
            template.model_copy(
                update={
                    "outcome": {1.0: "MET", 0.0: "UNMET"}.get(share),
                    "score": share,
                    "metadata": {**template.metadata, MET_BY_ATTEMPTS_KEY: met_by},
                    "id": check_id,
                }
            )
        )
    return averaged


def _averaged_named_scores(
    graded: Sequence[tuple[int, CaseResult]], tries: int, score: float
) -> dict[str, float | None]:
    """Each Named Score averaged over the tries (``mean`` rule), headline first; ``{}``
    for a Benchmark without Named Scores.

    The headline column IS the Case score, so it is set from ``score``, never recomputed: the
    wire must never show the two disagreeing. Every other column averages the graded Attempts'
    values plus a 0 for each empty answer, over the tries. A column an Attempt left null is
    averaged over the tries that have a value, as inspect's reducer skips a NaN; a column null
    on every Attempt stays null.

    Worked example: tries 5, ``mean_criteria`` 0.9, 1.0, 0.8, 1.0 graded and one empty answer
    → (3.7 + 0) / 5 = 0.74.

    Raises:
        ValueError: Attempts of one Case carry different Named Scores.
    """

    names: list[list[str]] = [
        list(result.grade.scores) for _, result in graded if result.grade is not None
    ]
    if any(item != names[0] for item in names):
        raise ValueError(f"Attempts of one Case carry different Named Scores: {names}")
    if not names[0]:
        return {}
    empty_answers: int = tries - len(graded)
    averaged: dict[str, float | None] = {names[0][0]: round(score, _SCORE_DIGITS)}
    for name in names[0][1:]:
        values: list[float] = [
            value
            for _, result in graded
            if result.grade is not None and (value := result.grade.scores[name]) is not None
        ]
        averaged[name] = (
            round(sum(values) / (len(values) + empty_answers), _SCORE_DIGITS) if values else None
        )
    return averaged


def _own_score(result: CaseResult) -> float:
    """A graded Attempt's own Case score, 0.0 when its grade carries none."""

    assert result.grade is not None
    return result.grade.score or 0.0


def _shown(graded: Sequence[tuple[int, CaseResult]]) -> CaseResult:
    """The first graded Attempt with the highest own Case score — the answer a reader sees."""

    best: float = max(result.grade.score or 0.0 for _, result in graded if result.grade)
    return next(
        result
        for _, result in graded
        if result.grade is not None and (result.grade.score or 0.0) == best
    )


def _not_pass_fail(
    first: CaseResult, attempts: list[CaseAttempt], attempt: int, check_id: str
) -> CaseResult:
    """The Case failed by name: an Attempt's Check was graded neither met nor missed."""

    failure = Failure(
        stage="grading",
        code=ATTEMPT_GRADE_NOT_PASS_FAIL,
        message=(
            f"Attempt {attempt} graded Check {check_id!r} neither 0 nor 1, so whether any "
            "Attempt met it has no meaning"
        ),
        retryable=False,
        case_id=first.case_id,
        metadata={"attempt": attempt, "check_id": check_id},
    )
    return _validated(
        first,
        {
            "status": "failed",
            "grade": None,
            "refusal": None,
            "failures": [failure],
            "operations": None,
            "attempts": attempts,
        },
    )


__all__ = [
    "ANY_ATTEMPT_FOLD",
    "ATTEMPTS_LEFT_OUT_PREFIX",
    "ATTEMPT_GRADE_NOT_PASS_FAIL",
    "EMPTY_ANSWER_CODES",
    "PASS_AT_1_ATTEMPT_FOLD",
    "MEAN_REDUCER_ATTEMPT_FOLD",
    "MET_BY_ATTEMPTS_KEY",
    "AttemptFold",
    "fold_case_attempts",
    "run_attempts_left_out",
]
