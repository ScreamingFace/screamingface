# pyright: reportMissingImports=false
# WHY file-level: this suite imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""A per-column metrics declaration is read column by column (OME-1875).

FEATURE: GDP.pdf's scorer returns a dict Score and declares its metrics per column,
``{"all_pass": [mean()], "mean_criteria": [mean()]}``. The importer read that whole dict as
one unnamed block, so it refused the Task as "headline <none> is not a plain mean", and
neither escape flag could name the metric: GDP.pdf could not be imported at all.

INVARIANT: the first column's first metric is the headline, as inspect lists it. A plain
``mean()`` there is a plain-mean headline; anything else still stops the import; a non-mean
metric on a later column is still written as a Named Deviation.

No model is called and no Task is replayed: the scorers here are read straight off their
declarations.
"""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("inspect_ai")

from inspect_ai.scorer import (  # noqa: E402
    Metric,
    SampleScore,
    Score,
    Target,
    mean,
    metric,
    scorer,
)
from inspect_ai.solver import TaskState  # noqa: E402

from screamingface_engine_inspect.scorer_metrics import (  # noqa: E402
    declared_score_columns,
    extra_metric_names,
    headline_metric_kind,
    headline_metric_name,
)


@metric
def harmonic_headline() -> Metric:
    """A stand-in for a formula over the column means (SimpleQA's shape), not a mean."""

    def compute(scores: list[SampleScore]) -> float:
        return 0.0

    return compute


def _dict_scorer() -> Any:
    """The score function of a stand-in scorer whose Score is GDP.pdf's two-column dict."""

    async def score(state: TaskState, target: Target) -> Score:
        return Score(value={"all_pass": 1.0, "mean_criteria": 1.0})

    return score


@scorer(metrics={"all_pass": [mean()], "mean_criteria": [mean()]})
def two_mean_columns() -> Any:
    return _dict_scorer()


@scorer(metrics={"all_pass": [harmonic_headline()], "mean_criteria": [mean()]})
def formula_first_column() -> Any:
    return _dict_scorer()


@scorer(metrics={"all_pass": [mean()], "mean_criteria": [harmonic_headline()]})
def formula_second_column() -> Any:
    return _dict_scorer()


# WHY declared against alphabetical order: a reader that sorts the columns by key would put
# all_pass (a mean) first and miss the formula that inspect lists first.
@scorer(metrics={"mean_criteria": [harmonic_headline()], "all_pass": [mean()]})
def formula_first_against_alphabetical_order() -> Any:
    return _dict_scorer()


# WHY two metrics in one column: a reader that keeps only each column's first metric would
# never see the formula behind the mean.
@scorer(metrics={"all_pass": [mean(), harmonic_headline()], "mean_criteria": [mean()]})
def two_metrics_in_the_headline_column() -> Any:
    return _dict_scorer()


# WHY two plain means declared against alphabetical order: the row's Named Scores must keep
# the scorer's own column order (headline first), which a sorted read would swap.
@scorer(metrics={"mean_criteria": [mean()], "all_pass": [mean()]})
def two_mean_columns_against_alphabetical_order() -> Any:
    return _dict_scorer()


def test_a_per_column_mean_is_a_plain_mean_headline_with_no_extras() -> None:
    assert headline_metric_kind(two_mean_columns()) == "mean"
    assert headline_metric_name(two_mean_columns()) == "mean"
    assert extra_metric_names(two_mean_columns()) == ()


def test_a_formula_on_the_first_column_still_stops_the_import() -> None:
    # WHY: the first column is the headline; a formula there is SimpleQA's case again.
    assert headline_metric_kind(formula_first_column()) == "other"
    assert headline_metric_name(formula_first_column()) == "harmonic_headline"


def test_a_formula_on_a_later_column_is_named_as_not_reproduced() -> None:
    assert headline_metric_kind(formula_second_column()) == "mean"
    assert extra_metric_names(formula_second_column()) == ("harmonic_headline",)


def test_the_first_declared_column_is_the_headline_not_the_first_by_name() -> None:
    assert headline_metric_kind(formula_first_against_alphabetical_order()) == "other"
    assert headline_metric_name(formula_first_against_alphabetical_order()) == "harmonic_headline"


def test_every_metric_of_a_column_is_read_not_only_its_first() -> None:
    assert headline_metric_kind(two_metrics_in_the_headline_column()) == "mean"
    assert extra_metric_names(two_metrics_in_the_headline_column()) == ("harmonic_headline",)


def test_named_scores_keep_the_scorers_declared_column_order() -> None:
    # INVARIANT: the first Named Score is the headline column; sorting by name would make
    # all_pass the headline of a scorer that declares mean_criteria first.
    assert declared_score_columns(two_mean_columns_against_alphabetical_order()) == (
        "mean_criteria",
        "all_pass",
    )
    assert declared_score_columns(two_mean_columns()) == ("all_pass", "mean_criteria")


def test_gdp_pdfs_scorer_imports_with_a_plain_mean_headline() -> None:
    # The real declaration, read the way the importer reads it: no refusal, nothing dropped.
    from inspect_ai import Task
    from inspect_ai.dataset import MemoryDataset, Sample

    from screamingface_engine_inspect.importer import _scorer_facts
    from screamingface_engine_inspect.local_tasks.gdp_pdf import gdp_pdf as task_module

    task: Task = Task(
        dataset=MemoryDataset([Sample(input="q", target=["States 7.2%"])]),
        scorer=task_module.gdp_pdf_rubric("screamingface/judge"),
    )
    facts = _scorer_facts(task, task_module)

    assert facts.scorer_name == "gdp_pdf_rubric"
    assert facts.dropped_metrics == ()
    assert facts.whole_run_metric is None
    assert facts.mean_instead_of is None
    # INVARIANT: a dict Score's columns become the row's Named Scores, headline first, in the
    # order the scorer declares them; with none, the row would grade the dict as no number and
    # fail every Case after its Candidate call is paid (review finding 2297-N1).
    assert facts.named_scores == ("all_pass", "mean_criteria")
