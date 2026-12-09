# pyright: reportMissingImports=false
# WHY file-level: this suite imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""A NaN headline on GDP.pdf is a judge that never answered in form, left out of the average.

FEATURE (OME-1875 decision 6, made precise by the owner on 2 Dec): Surge's GDP.pdf scorer asks
its judge up to 5 times per criterion and, when a reply never parses, returns ``all_pass`` as
NaN. On a row that opts in (``nan_headline_is_unparsed_judge``) that Attempt fails as
``judge_reply_invalid``, the judge's fault; the mean over Attempts already leaves a failed
Attempt out (only an empty answer counts as a wrong try), so a Case asked 5 times with one NaN
reply scores the other 4. A Case whose every Attempt is NaN fails, and a ``coverage_declare``
row leaves a failed Case out of the headline (coverage shows it).

INVARIANT: every other Benchmark keeps failing a NaN headline as ``invalid_score_value``,
exactly as before.

Stand-ins: ``judged_reply`` stands in for Surge's scorer (NaN for the reply "unparsed", full
marks for one holding the target, else 0); no judge or model is called. The Attempts harness is
the mean-fold suite's (``test_attempts_mean_fold``).
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("inspect_ai")

from inspect_ai.scorer import Score, Scorer, Target, accuracy, scorer  # noqa: E402
from inspect_ai.solver import TaskState  # noqa: E402
from test_whole_run_metric import _row  # noqa: E402

from screamingface_engine.benchmarks.graded_answer import CASE_ATTEMPTS_SCHEMA  # noqa: E402
from screamingface_engine.benchmarks.shared_grading.attempt_fold import (  # noqa: E402
    PASS_AT_1_ATTEMPT_FOLD,
)
from screamingface_engine.benchmarks.shared_grading.benchmark_aggregation import (  # noqa: E402
    CaseGradeOutcome,
    GradeRequest,
)
from screamingface_engine.benchmarks.shared_grading.payloads import TextPayload  # noqa: E402
from screamingface_engine_inspect import benchmarks  # noqa: E402
from screamingface_engine_inspect.prepare import _write_cases  # noqa: E402
from screamingface_engine_inspect.scorer_adapter import inspect_grade_case  # noqa: E402
from screamingface_engine_inspect.single_shot import (  # noqa: E402
    ImportedBenchmark,
    benchmark_aggregate_async,
    single_shot_benchmark,
)

_UNPARSED: str = "unparsed"
_NAN: float = float("nan")


@scorer(metrics=[accuracy()])
def judged_reply() -> Scorer:
    """Stand-in for Surge's scorer: NaN when its judge never parsed (the reply "unparsed"),
    full marks when the reply holds the target, else 0."""

    async def score(state: TaskState, target: Target) -> Score:
        completion: str = state.output.completion
        if completion == _UNPARSED:
            return Score(value=_NAN)
        return Score(value=1.0 if target.text in completion else 0.0)

    return score


def _request() -> GradeRequest:
    """One Case's grade request: the question, the Candidate's reply, the target."""

    return GradeRequest(
        case_id=3,
        input=TextPayload(text="What is 6 times 7?"),
        answer=TextPayload(text="42"),
        row={"case": {"status": "answered"}},
        material={"target": "42"},
    )


def _surge_shaped(value: dict[str, float]) -> Scorer:
    """A scorer returning Surge's dict Score, ``all_pass`` first (the headline)."""

    async def score(state: TaskState, target: Target) -> Score:
        return Score(value=value)

    return score


# ── 1. the scorer adapter: the opt-in names the NaN for the judge ──────────────────────────


@pytest.mark.parametrize(
    ("opted_in", "code"),
    [(True, "judge_reply_invalid"), (False, "invalid_score_value")],
    ids=["gdp-pdf row", "every other row"],
)
@pytest.mark.asyncio
async def test_a_nan_headline_fails_by_the_rows_rule(opted_in: bool, code: str) -> None:
    grade = inspect_grade_case(
        _surge_shaped({"all_pass": _NAN, "mean_criteria": 1.0}),
        named_scores=("all_pass", "mean_criteria"),
        nan_headline_is_unparsed_judge=opted_in,
    )

    outcome: CaseGradeOutcome = await grade(_request())

    assert outcome.failure_code == code
    assert outcome.score is None


@pytest.mark.asyncio
async def test_a_scored_headline_is_untouched_by_the_opt_in() -> None:
    # WHY: only a NaN headline means "never parsed"; a headline with a number is graded.
    grade = inspect_grade_case(
        _surge_shaped({"all_pass": 0.0, "mean_criteria": 0.5}),
        named_scores=("all_pass", "mean_criteria"),
        nan_headline_is_unparsed_judge=True,
    )

    outcome: CaseGradeOutcome = await grade(_request())

    assert outcome.failure_code is None
    assert outcome.scores == {"all_pass": 0.0, "mean_criteria": 0.5}


@pytest.mark.asyncio
async def test_a_nan_in_another_column_is_not_the_headlines() -> None:
    # WHY: the opt-in reads the headline (the first named key) and nothing else. A NaN in
    # ``mean_criteria`` beside a scored ``all_pass`` is not Surge's "judge never parsed" mark,
    # so it keeps the code every Benchmark gets for a non-finite value.
    grade = inspect_grade_case(
        _surge_shaped({"all_pass": 0.0, "mean_criteria": _NAN}),
        named_scores=("all_pass", "mean_criteria"),
        nan_headline_is_unparsed_judge=True,
    )

    outcome: CaseGradeOutcome = await grade(_request())

    assert outcome.failure_code == "invalid_score_value"


@pytest.mark.asyncio
async def test_the_failure_says_which_criterion_never_parsed() -> None:
    # WHY: "the judge never parsed" over 12 criteria leaves the reader guessing which one;
    # Surge's scorer already names it in its Score metadata, so the failure keeps that.
    grades: list[dict[str, str | None]] = [
        {"rubric_id": "r1", "result": "pass", "score": "1", "rationale": "States 7.2%."},
        {"rubric_id": "r2", "result": "unscored", "score": None, "rationale": None},
    ]

    async def score(state: TaskState, target: Target) -> Score:
        return Score(
            value={"all_pass": _NAN, "mean_criteria": 1.0}, metadata={"rubric_grades": grades}
        )

    grade = inspect_grade_case(
        score, named_scores=("all_pass", "mean_criteria"), nan_headline_is_unparsed_judge=True
    )

    outcome: CaseGradeOutcome = await grade(_request())

    assert outcome.failure_code == "judge_reply_invalid"
    evidence: dict[str, Any] = outcome.checks[0]["evidence"][0]
    assert evidence["metadata"]["rubric_grades"] == grades


def test_the_opt_in_is_benchmark_identity_only_when_set() -> None:
    row: benchmarks.BenchmarkSpec = benchmarks.BENCHMARKS[0]
    assert benchmarks._nan_headline_pins(row) == ()
    assert benchmarks._nan_headline_pins(replace(row, nan_headline_is_unparsed_judge=True)) == (
        "nan_headline_is_unparsed_judge=True",
    )


# ── 2. the run: five Attempts folded by the mean ───────────────────────────────────────────


def _benchmark(key: str, opted_in: bool) -> ImportedBenchmark:
    """A 5-Attempt mean-fold Benchmark graded by ``judged_reply``, on coverage_declare."""

    return single_shot_benchmark(
        benchmark_key=key,
        title="NaN headline",
        description="A GDP.pdf-shaped stand-in.",
        focus="Reasoning",
        dataset_url="https://example.test/nan",
        case_count=2,
        revision_pins=("stand-in",),
        scorer_factory=judged_reply,
        prepare=lambda out: {},
        install=lambda node, assets: None,
        with_check_surface=False,
        difficulty="hard",
        failure_policy="coverage_declare",
        attempts=5,
        attempt_fold=PASS_AT_1_ATTEMPT_FOLD,
        nan_headline_is_unparsed_judge=opted_in,
    )


async def _aggregate(
    benchmark: ImportedBenchmark, root: Path, replies: list[list[str]]
) -> dict[str, Any]:
    """Grade each Case's Attempts (one list of replies per Case, target "42") through the
    plugin's own aggregate, one Attempts row per Case, as the run hands them over."""

    _write_cases(
        [
            {
                "case": {"id": index, "case_id": str(index), "input": "What is 6 times 7?"},
                "grading_material": {"target": "42", "metadata": {}},
            }
            for index in range(1, len(replies) + 1)
        ],
        root,
    )
    rows: str = json.dumps(
        [
            {
                "schema": CASE_ATTEMPTS_SCHEMA,
                "case_id": index,
                "attempts": [_row(index, reply) for reply in case_replies],
            }
            for index, case_replies in enumerate(replies, start=1)
        ]
    )
    return await benchmark_aggregate_async(
        benchmark, rows, root, case_ids=tuple(range(1, len(replies) + 1))
    )


@pytest.mark.asyncio
async def test_a_nan_attempt_leaves_the_mean_and_an_all_nan_case_leaves_the_headline(
    tmp_path: Path,
) -> None:
    """Case 1: replies 42, unparsed, 42, 41, 42 → 3 right of the 4 graded = 0.75 (not 3 of 5).
    Case 2: five unparsed replies → the Case fails as judge_reply_invalid, and the run's score
    is Case 1's alone. The run's metrics count Case 1's one left-out Attempt; Case 2 has no
    grade to carry a count, and the run already shows it as a failed Case in coverage."""

    replies: list[list[str]] = [
        ["42", _UNPARSED, "42", "41", "42"],
        [_UNPARSED] * 5,
    ]

    result: dict[str, Any] = await _aggregate(
        _benchmark("nan-headline-on", opted_in=True), tmp_path, replies
    )

    first, second = result["cases"]
    assert first["grade"]["score"] == 0.75
    assert [attempt["status"] for attempt in first["attempts"]] == [
        "scored",
        "failed",
        "scored",
        "scored",
        "scored",
    ]
    assert first["attempts"][1]["failures"][0]["code"] == "judge_reply_invalid"
    assert second["status"] == "failed"
    assert second["failures"][0]["code"] == "judge_reply_invalid"
    assert result["score"] == 0.75
    assert first["grade"]["metrics"]["attempts_left_out_judge_reply_invalid"] == 1
    assert result["metrics"]["attempts_left_out_judge_reply_invalid"] == 1
    assert result["coverage"] == 0.5


@pytest.mark.asyncio
async def test_a_run_with_full_coverage_still_counts_the_attempts_it_left_out(
    tmp_path: Path,
) -> None:
    """The review's case: Case 1 is graded from 1 of its 5 Attempts and scores 1.0, Case 2 from
    all 5. The run reads as fully covered with two scored Cases, so the count of 4 is the only
    run-level sign that most of Case 1 was never graded."""

    replies: list[list[str]] = [
        ["42", _UNPARSED, _UNPARSED, _UNPARSED, _UNPARSED],
        ["42"] * 5,
    ]

    result: dict[str, Any] = await _aggregate(
        _benchmark("nan-headline-on", opted_in=True), tmp_path, replies
    )

    assert result["cases"][0]["grade"]["score"] == 1.0
    assert result["coverage"] == 1.0
    assert result["metrics"]["scored_cases"] == 2
    assert result["metrics"]["attempts_left_out_judge_reply_invalid"] == 4
    # INVARIANT: a Case that left nothing out adds no key of its own.
    assert "attempts_left_out_judge_reply_invalid" not in result["cases"][1]["grade"]["metrics"]


@pytest.mark.asyncio
async def test_a_run_that_left_no_attempt_out_publishes_no_count(tmp_path: Path) -> None:
    # INVARIANT: every existing mean-fold run keeps exactly the metrics it had.
    result: dict[str, Any] = await _aggregate(
        _benchmark("nan-headline-on", opted_in=True), tmp_path, [["42", "41", "42", "42", "42"]]
    )

    assert not [key for key in result["metrics"] if key.startswith("attempts_left_out_")]


@pytest.mark.asyncio
async def test_another_benchmarks_nan_attempt_still_fails_as_invalid_score_value(
    tmp_path: Path,
) -> None:
    result: dict[str, Any] = await _aggregate(
        _benchmark("nan-headline-off", opted_in=False),
        tmp_path,
        [["42", _UNPARSED, "42", "41", "42"]],
    )

    (case,) = result["cases"]
    assert case["attempts"][1]["failures"][0]["code"] == "invalid_score_value"
