"""The unattributed run cost of a two-Router Fusion, on every path that gives a CandidateResult.

FEATURE: exact cost attribution in the completed Report. STORY: as a researcher who routes two
parts of one Fusion, I see the same known or unknown cost remainder whether I read the result live
or reopen the saved run.
INVARIANT: the remainder is shown only when the root cost and every attributed cost are known. A
call with no accounting stays in the remainder; a call whose cost is unknown hides it. A known
zero is a cost, and a remainder below zero disables the view without failing the Report.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path

import _lane_cost_fixtures as run
import pytest
from _lane_cost_fixtures import Costs

import screamingface._results.accounting as saved_accounting
from screamingface.report import CandidateResult

LANES = ("direct", "linked", "inline", "cold")
STAGES = ("generation", "synthesis", "grading")

# Attributed cost: 0.012060 generation + 0.150903 synthesis + 0.700000 grading = 0.862963.
EXACT = Costs(root="0.862963")
SPARE = Costs(root="1.000000")
CACHE_HIT = Costs(
    root="1.000000",
    changed={(2, "op_selector_2"): "0"},
    cached=frozenset({(2, "op_selector_2")}),
)
UNRECORDED = Costs(root="1.000000", unrecorded=frozenset({(2, "op_model_3")}))
UNKNOWN_ROOT = Costs(root=None)
# WHY the synthesizer: an unknown classifier cost makes the enclosing totals unknown too (C5), so a
# known root beside one is not a valid run.
UNKNOWN_CALL = Costs(root="1.000000", changed={(2, "op_synthesis_1"): None})
SCORING = Costs(root="1.000000", scoring=True)
UNKNOWN_SCORING = Costs(
    root=None,
    changed={(1, "op_selector_2"): None, (2, "op_selector_2"): None},
    scoring=True,
)
OVERSPENT = Costs(root="0.862962")

# The run, its unattributed cost, and its generation, synthesis and grading cost.
KNOWN = {
    "exact": (EXACT, "0", ("0.012060", "0.150903", "0.700000")),
    "spare": (SPARE, "0.137037", ("0.012060", "0.150903", "0.700000")),
    "cache-hit": (CACHE_HIT, "0.137637", ("0.012060", "0.150303", "0.700000")),
    "unrecorded": (UNRECORDED, "0.137077", (None, "0.150903", "0.700000")),
    "scoring": (SCORING, "0.137937", ("0.012060", "0.150003", "0.700000")),
}
UNKNOWN = {
    "unknown-root": (UNKNOWN_ROOT, None, ("0.012060", "0.150903", "0.700000")),
    "unknown-call": (UNKNOWN_CALL, None, ("0.012060", None, "0.700000")),
    "unknown-scoring": (UNKNOWN_SCORING, None, ("0.012060", "0.150003", "0.700000")),
}
RUNS = KNOWN | UNKNOWN

# The calls that ran. Router 1 opened its first candidate, then its default; Router 2 its default,
# then its second candidate.
CASE_1 = ("op_selector_1", "op_model_1", "op_selector_2", "op_model_6", "op_synthesis_1", "judge")
CASE_2 = ("op_selector_1", "op_model_3", "op_selector_2", "op_model_5", "op_synthesis_1", "judge")


def _open(lane: str, costs: Costs, directory: Path) -> CandidateResult:
    if lane == "inline":
        return run.inline(costs)
    if lane == "cold":
        body = run.save(costs, directory)
        # INVARIANT: a cold read finds only the saved body and its manifest, never an index.
        assert sorted(path.name for path in body.parent.iterdir()) == ["result.json", "run.json"]
        return run.reopened(directory)
    return run.built(costs, linked=lane == "linked")


def _money(value: str | None) -> Decimal | None:
    return None if value is None else Decimal(value)


def _stage_costs(result: CandidateResult) -> Mapping[str, Decimal | None]:
    stages = result.accounting.by_stage
    return {name: summary.usage.cost_usd for name, summary in stages.items()}


@pytest.mark.parametrize("name", RUNS)
@pytest.mark.parametrize("lane", LANES)
def test_each_lane_shows_the_remainder_its_known_costs_prove(
    lane: str, name: str, tmp_path: Path
) -> None:
    costs, remainder, _ = RUNS[name]

    accounting = _open(lane, costs, tmp_path).accounting

    assert accounting.unattributed_cost_usd == _money(remainder)
    assert accounting.consistent is True


@pytest.mark.parametrize("name", RUNS)
@pytest.mark.parametrize("lane", LANES)
def test_each_lane_attributes_only_the_calls_that_ran(lane: str, name: str, tmp_path: Path) -> None:
    # WHY beside the remainder: a call kept as an empty row leaves the remainder as it was, so
    # only the rows show that an unopened candidate or default was counted.
    costs, _, stages = RUNS[name]

    result = _open(lane, costs, tmp_path)

    calls = {(row.case_id, row.operation_id) for row in result.accounting.rows}
    expected = {(1, call) for call in CASE_1} | {(2, call) for call in CASE_2}
    if costs.scoring:  # a scoring classifier has no operation of its own
        expected -= {(1, "op_selector_2"), (2, "op_selector_2")}
    assert calls == expected
    assert len(result.accounting.rows) == len(expected)
    assert _stage_costs(result) == dict(zip(STAGES, map(_money, stages), strict=True))


@pytest.mark.parametrize("lane", LANES)
def test_costs_above_the_root_disable_the_view_and_keep_the_result(
    lane: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    result = _open(lane, OVERSPENT, tmp_path)

    with caplog.at_level(logging.WARNING, logger="screamingface"):
        accounting = result.accounting

    assert accounting.unattributed_cost_usd is None
    assert accounting.consistent is False
    assert accounting.rows == ()
    assert (result.score, result.usage.cost_usd) == (1.0, Decimal("0.862962"))
    (diagnostic,) = [record.getMessage() for record in caplog.records]
    for payload in ("0.86", "lab/", "op_", "question", "answer", run.RUN_ID):
        assert payload not in diagnostic


@pytest.mark.parametrize("name", [*RUNS, "overspent"])
def test_the_saved_run_keeps_its_remainder_in_the_compact_context(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    costs, remainder, _ = {**RUNS, "overspent": (OVERSPENT, None, ())}[name]
    body = run.save(costs, tmp_path)
    context = body.with_name("result.accounting.json")

    first = saved_accounting.saved_accounting_context(run.reopened(tmp_path))
    assert context.exists()

    # WHY: the second read must come from the saved context, not from a new projection.
    def rebuild(_: CandidateResult) -> None:
        raise AssertionError("the saved context was not reused")

    monkeypatch.setattr(saved_accounting, "_accounting_context", rebuild)
    second = saved_accounting.saved_accounting_context(run.reopened(tmp_path))

    for read in (first, second):
        assert read.unattributed_cost_usd == _money(remainder)
        assert read.consistent is (name != "overspent")


@pytest.mark.parametrize("scoring", [False, True], ids=["llm", "scoring"])
def test_the_linked_url4_embeds_the_bare_one(scoring: bool) -> None:
    """Control: the direct and linked lanes really read two different url4 texts."""

    costs = Costs(root=None, scoring=scoring)
    bare, linked = (str(run.built(costs, linked=form).url4) for form in (False, True))

    assert bare != linked
    assert run.embedded_url4(linked) == bare
    assert str(run.inline(costs).url4) == linked
