# pyright: reportMissingImports=false
# WHY file-level: this suite imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""A row naming inspect's ``mean`` folds its Attempts by the average, Named Scores included.

FEATURE (OME-1875): GDP.pdf's row asks each Case 5 times and names ``epoch_reducer="mean"``,
the reducer ``inspect eval --epochs 5`` uses on Surge's task, which declares none. The row check
admits it as it admits ``pass_at_1``, the row's fold becomes ``mean_score``, and the number is
what inspect's own ``mean_score`` computes over the same Scores, key by key.

INVARIANT: the Engine's fold and inspect's reducer give the same Case score and the same Named
Scores. ``mean`` beside a whole-run metric stays refused (test_whole_run_metric pins it).

Runs only with the ``inspect`` extra installed. No model is called.
"""

from __future__ import annotations

import pytest

pytest.importorskip("inspect_ai")

from inspect_ai.scorer import Score, mean_score  # noqa: E402
from inspect_ai.scorer._reducer.registry import reducer_log_names  # noqa: E402
from test_whole_run_metric import _assembled, _spec  # noqa: E402

from screamingface_engine.benchmarks.contract import CaseGrade, CaseResult, Check  # noqa: E402
from screamingface_engine.benchmarks.shared_grading.attempt_fold import (  # noqa: E402
    MEAN_SCORE_ATTEMPT_FOLD,
    fold_case_attempts,
)
from screamingface_engine_inspect.scorer_metrics import (  # noqa: E402
    attempts_reducers,
    row_reducers,
)
from screamingface_engine_inspect.single_shot import ImportedBenchmark  # noqa: E402


def _reply(all_pass: float, mean_criteria: float) -> CaseResult:
    """One graded GDP.pdf-shaped Attempt (stand-in): headline ``all_pass``, then
    ``mean_criteria``, and the scorer adapter's one dict-Score Check, met when all pass."""

    met: bool = all_pass == 1.0
    return CaseResult(
        status="scored",
        case_id=1,
        input="According to the attached file, which EDS subtype is linked to TNXB?",
        output="the reply",
        finish_reason="stop",
        refusal=None,
        grade=CaseGrade(
            method="inspect_scorer",
            score=all_pass,
            metrics={},
            checks=[
                Check(
                    type="inspect_scorer",
                    id="1",
                    label="inspect scorer verdict",
                    outcome="MET" if met else "UNMET",
                    score=None,
                    evidence=[],
                    metadata={},
                )
            ],
            scores={"all_pass": all_pass, "mean_criteria": mean_criteria},
        ),
        failures=[],
        metadata={},
    )


def test_a_mean_row_assembles_with_inspects_mean_and_the_average_fold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assembled: ImportedBenchmark = _assembled(
        _spec("aime24", attempts=5, epoch_reducer="mean"), monkeypatch
    )

    assert assembled.attempt_fold == MEAN_SCORE_ATTEMPT_FOLD
    assert assembled.epoch_reducer_factory is not None
    assert reducer_log_names([assembled.epoch_reducer_factory()]) == ["mean"]


def test_the_mean_on_a_one_attempt_row_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="aime24: epoch_reducer mean folds Attempts"):
        _assembled(_spec("aime24", epoch_reducer="mean"), monkeypatch)


def test_the_average_and_the_pass_at_one_mean_are_different_benchmarks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY identity: 0.5 and 1.0 averaged is 0.75, counted at full marks is 0.5, so two rows
    # differing only here must never share a revision.
    average: str = _assembled(
        _spec("aime24", attempts=5, epoch_reducer="mean"), monkeypatch
    ).fingerprint
    full_marks: str = _assembled(
        _spec("aime24", attempts=5, epoch_reducer="pass_at_1"), monkeypatch
    ).fingerprint

    assert average != full_marks


def test_the_importers_reducer_table_is_unchanged_and_a_row_may_also_name_mean() -> None:
    # WHY two tables: the importer keeps refusing a Task that declares `mean` itself; only a
    # hand-written row may name it.
    assert "mean" not in attempts_reducers(5)
    assert reducer_log_names([row_reducers(5)["mean"]]) == ["mean"]


def test_the_fold_equals_inspects_own_mean_over_the_same_scores() -> None:
    # The outside check: inspect's mean_score reduces the five dict Scores key by key, and the
    # fold publishes the same numbers for the same five replies.
    marks: list[tuple[float, float]] = [(0, 0.9), (1, 1.0), (0, 0.8), (1, 1.0), (0, 0.9)]
    reduced: Score = mean_score()(
        [Score(value={"all_pass": ap, "mean_criteria": mc}) for ap, mc in marks]
    )
    folded: CaseResult = fold_case_attempts(
        [_reply(ap, mc) for ap, mc in marks], fold=MEAN_SCORE_ATTEMPT_FOLD
    )

    assert isinstance(reduced.value, dict)
    assert folded.grade is not None
    assert folded.grade.scores == {
        name: round(float(value), 4) for name, value in reduced.value.items()
    }
    assert folded.grade.score == round(float(reduced.value["all_pass"]), 4)
