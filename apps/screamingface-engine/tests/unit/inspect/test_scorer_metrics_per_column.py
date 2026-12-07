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
