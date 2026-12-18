"""A saved inline Router result accounts alike on the inline and the cold disk readers.

FEATURE: Router accounting from the retained Router definition (contracts C15). An inline Router
keeps its definition in the url4 ADMIT intent, so its v2 result carries Router records and no
``router_definitions`` row. Both accounting readers derive the Router plan from that url4 alone.
STORY: as a reader of a saved run, I see the same accounting as the live report: the measured
selected member, the selected member without retained accounting as unknown, and no row for a
member the Router never opened.
INVARIANT: reading a stored result never opens a connection, fetches a source, reads a frozen copy
or reruns classification.
"""

from __future__ import annotations

import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import _router_envelopes as env
import pytest
from recovery_fixtures import large_report
from test_candidate_result_v2 import V2, _json
from test_router_accounting_selection import GENERAL, _measured, _partial, _result, _subset
from test_router_saved_result_reader import _saved
from test_router_subset_vote_metadata import PINS

import screamingface as sf
from screamingface._core.ports import _RunOutcome
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.model import Candidate, _compiled_candidate
from screamingface._evaluation.results import report_from_url4_outcome
from screamingface._evaluation.router_accounting import router_accounting_plan
from screamingface._results.accounting import saved_accounting_context
from screamingface._ui.accounting_view import case_accounting
from screamingface.case_result import CaseOperation
from screamingface.report import CandidateResult

_RUN = "run_retained"
_SELECTOR = CaseOperation("op_selector_1", "code", "stop", _measured(env.CLASSIFIER))
_ANSWERED = CaseOperation("op_model_1", "answer", "stop", _measured(env.CODE))


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[tuple[object, ...]]]:
    """Refuse and record every connection or name lookup, so the test proves no I/O."""

    attempts: list[tuple[object, ...]] = []

    def refused(*args: object, **kwargs: object) -> None:
        attempts.append(args)
        raise ConnectionRefusedError("a stored Router result is read offline")

    monkeypatch.setattr(socket.socket, "connect", refused)
    monkeypatch.setattr(socket.socket, "connect_ex", refused)
    monkeypatch.setattr(socket, "create_connection", refused)
    monkeypatch.setattr(socket, "getaddrinfo", refused)
    yield attempts


def _variant(name: str) -> tuple[dict[str, Any], list[CaseOperation]]:
    """The Router record and retained operations; ``math`` is selected without accounting."""

    # WHY _partial("vote"): the select-all record selects code (op_model_1) and math (op_model_2)
    # and leaves general (op_model_3) unselected, so the Router never opens op_model_3.
    record = _partial("vote")
    if name == "unmeasured":
        unmeasured = CaseOperation("op_model_2", "answer", "stop", None)
        return record, [_SELECTOR, _ANSWERED, unmeasured]
    record["branches"] = [
        record["branches"][0],
        env.branch("candidate", env.MATH, 1, "math", status="failed", code="aigateway_http_403"),
    ]
    record["quorum"].update(answered=1)
    return record, [_SELECTOR, _ANSWERED]


def _candidate() -> Candidate:
    """The compiled inline select-all Router, built the way the manifest codec rebuilds it."""

    compiled = compile_candidate(_subset("vote"), operators=PINS)
    return _compiled_candidate(
        name="triage",
        kind=compiled.kind,
        models=compiled.models,
        url4=compiled.url4,
        operations=compiled.operations,
        members=compiled.members,
        parameter_assignments=compiled.parameter_assignments,
    )


def _body(source: CandidateResult) -> dict[str, Any]:
    """A v2 body with Router records only: C15 keeps no row for an inline Router."""

    base = large_report(1)
    operations = source.cases[0].operations
    assert operations is not None
    case = base.candidates[0].cases[0].to_dict()
    case["operations"] = [operation.to_dict() for operation in operations]
    return {
        "schema": V2,
        "benchmark_id": base.benchmark.id,
        "benchmark_revision": base.benchmark.revision,
        "case_count": 1,
        "score": 1.0,
        "coverage": 1.0,
        "metrics": {},
        "failures": [],
        "cases": [case],
    }


def _inline(candidate: Candidate, body: dict[str, Any]) -> CandidateResult:
    # INVARIANT: the same outcome values `_saved` records, so only the reader lane differs.
    base = large_report(1).candidates[0]
    outcome = _RunOutcome(
        run_id=_RUN,
        started_at=base.started_at,
        completed_at=base.completed_at,
        result_body=_json(body),
        media_type="application/json",
        root_usage=base.usage,
    )
    return report_from_url4_outcome(candidate, outcome).candidates[0]


def _cold(directory: Path, candidate: Candidate, body: dict[str, Any]) -> CandidateResult:
    saved = _saved(directory, run_id=_RUN, body=body, candidate=candidate)
    return sf.reports.get(saved.key, directory=directory).candidates[0]


@pytest.mark.parametrize("variant", ["unmeasured", "failed"])
def test_inline_and_cold_readers_account_a_retained_inline_router_alike(
    variant: str, tmp_path: Path, offline: list[tuple[object, ...]]
) -> None:
    record, retained = _variant(variant)
    candidate = _candidate()
    source = _result(_subset("vote"), record, retained)
    # WHY: the stamped record names the Router binding and revision of exactly this url4.
    assert source.url4 == candidate.url4
    body = _body(source)
    assert "router_definitions" not in body

    inline = _inline(candidate, body)
    cold = _cold(tmp_path, candidate, body)

    assert inline.cases._disk_path is None and cold.cases._disk_path is not None
    for result in (inline, cold):
        assert result.router_definitions == ()
        # INVARIANT: the plan comes from the url4 ADMIT intent; the cold url4 is the manifest's.
        assert router_accounting_plan(result.kind, result.url4, result.operations) is not None
        view = result.accounting
        assert [row.operation_id for row in view.rows if row.stage == "generation"] == [
            "op_model_1",
            "op_model_2",
        ]
        measured = view.by_operation[("generation", "op_model_1")]
        unknown = view.by_operation[("generation", "op_model_2")]
        assert (measured.calls, measured.usage.input_tokens) == (1, 10)
        assert (unknown.calls, unknown.usage.cost_usd) == (None, None)
        assert view.by_stage["generation"].calls is None
        assert "op_model_3" not in {row.operation_id for row in view.rows}
        assert GENERAL not in view.by_model
        html = case_accounting(result)[result.cases[0].case_id]
        assert env.CODE in html and GENERAL not in html

    assert cold.accounting.rows == inline.accounting.rows
    assert saved_accounting_context(cold) == saved_accounting_context(inline)
    assert case_accounting(cold) == case_accounting(inline)
    assert offline == []
