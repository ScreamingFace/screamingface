"""OME-2168: the Full cost column in the live table."""

from __future__ import annotations

from decimal import Decimal
from inspect import signature
from typing import Any

from test_live_candidate_progress import candidate, report_for, span

import screamingface as sf
from screamingface._evaluation.model import Candidate
from screamingface._ui.evaluation_state import _EvaluationProgress
from screamingface._ui.evaluation_view import _candidate_row_html, _evaluation_fragments


def _replace(value: Any, **changes: object) -> Any:
    fields = {name: getattr(value, name) for name in signature(type(value)).parameters}
    return type(value)(**(fields | changes))


def _result(
    selected: Candidate,
    *,
    cost_usd: Decimal | None = Decimal("6.57158154347"),
    saving: Decimal | None = None,
) -> sf.CandidateResult:
    result = report_for(selected, case_count=1, cost_usd=cost_usd).candidates[0]
    return _replace(result, cache_saved_cost_usd=saving)


def _saving_span(sequence: int, *, run_id: str, saving: str | None) -> sf.events.Span:
    return _replace(
        span(sequence, run_id=run_id, request_model="provider/model", cache_status="hit"),
        cache_saved_cost_usd=None if saving is None else Decimal(saving),
    )


def _html(progress: _EvaluationProgress) -> str:
    return "".join(_evaluation_fragments(progress, "draco-3pass", None))


def _cells(row_html: str) -> list[str]:
    return [cell.split(">", 1)[1] for cell in row_html.split("<td")[1:]]


# --- live saving -------------------------------------------------------------------------------


def test_span_savings_add_up_while_the_candidate_runs() -> None:
    pareto = candidate("pareto")
    progress = _EvaluationProgress(candidates=(pareto,), case_count=3)
    progress.observe(pareto, _saving_span(1, run_id="run_pareto", saving="0.5"))
    progress.observe(pareto, _saving_span(2, run_id="run_pareto", saving=None))
    progress.observe(pareto, _saving_span(3, run_id="run_pareto", saving="0.41803469618"))

    assert progress.rows[0].cache_saved_cost_usd == Decimal("0.91803469618")


def test_a_saving_stays_in_its_own_candidates_row() -> None:
    pareto, gpt = candidate("pareto"), candidate("gpt")
    progress = _EvaluationProgress(candidates=(pareto, gpt), case_count=3)
    progress.observe(pareto, _saving_span(1, run_id="run_pareto", saving="0.9"))

    assert progress.rows[0].cache_saved_cost_usd == Decimal("0.9")
    assert progress.rows[1].cache_saved_cost_usd is None


def test_the_results_saving_replaces_the_live_sum() -> None:
    # INVARIANT: the decoded result is the authority, as it already is for spend.
    pareto = candidate("pareto")
    progress = _EvaluationProgress(candidates=(pareto,), case_count=1)
    progress.observe(pareto, _saving_span(1, run_id="run_pareto", saving="0.2"))

    progress.candidate_result(_result(pareto, saving=Decimal("0.91803469618")))

    assert progress.rows[0].cache_saved_cost_usd == Decimal("0.91803469618")


# --- Full cost column -------------------------------------------------------------------------


def test_full_cost_cell_shows_spend_plus_saving_and_cost_stays_actual_spend() -> None:
    pareto = candidate("pareto")
    progress = _EvaluationProgress(candidates=(pareto,), case_count=1)
    progress.candidate_result(
        _result(pareto, cost_usd=Decimal("6.57158154347"), saving=Decimal("0.918"))
    )

    cells = _cells(_candidate_row_html(progress.rows[0], None))

    assert cells[4].startswith("$6.57<")
    assert cells[5].startswith("$7.49<")


def test_full_cost_equals_cost_without_a_saving_and_is_unknown_without_spend() -> None:
    deepseek, stopped = candidate("deepseek"), candidate("stopped")
    progress = _EvaluationProgress(candidates=(deepseek, stopped), case_count=1)
    progress.candidate_result(_result(deepseek, cost_usd=Decimal("4.75930276606")))

    deepseek_cells = _cells(_candidate_row_html(progress.rows[0], None))
    stopped_cells = _cells(_candidate_row_html(progress.rows[1], None))

    assert deepseek_cells[4].startswith("$4.76<")
    assert deepseek_cells[5].startswith("$4.76<")
    assert stopped_cells[5].startswith("Not reported<")


def test_header_receipt_keeps_actual_spend() -> None:
    pareto = candidate("pareto")
    progress = _EvaluationProgress(candidates=(pareto,), case_count=1)
    progress.candidate_result(
        _result(pareto, cost_usd=Decimal("6.57158154347"), saving=Decimal("0.918"))
    )

    assert "cost $6.57" in _html(progress)
