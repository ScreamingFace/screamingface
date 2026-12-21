"""The similarity operation in the trace and the cost view of a Case (OME-2183 unit 7, RD-10).

FEATURE: a sf.SimilarityVote step writes one operation of kind "similarity" (the embedding call)
before its combine step. The trace of the Case has one model_call entry for it with its tokens and
its cost; the reduce entry of the step selects a member (mode "select"); the Cost & usage view and
the Case and Candidate totals count its cost as reducer work (stage synthesis).
STORY: as a researcher, I see what the similarity call cost, and the totals stay complete
(ans:Q24, RD-S9).
INVARIANT defended: the similarity operation is not a member, so an outer combine never gives it a
member label (it is never part of a member's closure); a cost of zero shows as zero, not as a dash.
The evidence is the Engine case 'similarity_vote' of
ET/data/combine_contract/similarity_evidence_cases.json, read under requires_engine_app.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from _combine_contract import requires_engine_app
from _similarity_fixtures import similarity_evidence, similarity_wire

import screamingface as sf
from screamingface._ui.accounting_view import case_accounting
from screamingface.case_result import CaseOperation
from screamingface.combine_evidence import CombineEvidence
from screamingface.operation import OperationInfo
from screamingface.operation_accounting import OperationAccounting, OperationCache

pytestmark = requires_engine_app

_MEMBERS = ("op_model_1", "op_model_2", "op_model_3")
_EMBEDDING_MODEL = "text-embedding-3-small"
_MEMBER_COST = Decimal("0.001")


# --- builders ------------------------------------------------------------------------------------


def _accounting(model: str, tokens_in: int, tokens_out: int, cost: Decimal) -> OperationAccounting:
    """One exact, cache-missed provider call."""

    return OperationAccounting(
        provider="openrouter",
        request_model=model,
        response_model=model,
        usage=sf.Usage(
            input_tokens=tokens_in,
            output_tokens=tokens_out,
            cache_read_tokens=0,
            cache_creation_tokens=0,
            reasoning_tokens=0,
            cost_usd=cost,
        ),
        provider_latency_ms=120,
        provider_attempts=1,
        cache=OperationCache(hits=0, misses=1, bypasses=0, unknown=0),
    )


def _graph() -> tuple[OperationInfo, ...]:
    """The compiled shape (unit 6): the members, op_similarity_1 on the members, then the combine
    step on the members and, last, op_similarity_1."""

    return (
        *(OperationInfo(id=op, kind="model", label=op) for op in _MEMBERS),
        OperationInfo(
            id="op_similarity_1", kind="similarity", label="similarity", depends_on=_MEMBERS
        ),
        OperationInfo(
            id="op_synthesis_1",
            kind="combine",
            label="synthesis",
            depends_on=(*_MEMBERS, "op_similarity_1"),
        ),
    )


def _operations(similarity_cost: Decimal) -> list[CaseOperation]:
    """Each member call, the similarity call (42 input tokens), then the combine step."""

    return [
        *(
            CaseOperation(
                op, f"text of {op}", "stop", _accounting("provider/m", 10, 5, _MEMBER_COST)
            )
            for op in _MEMBERS
        ),
        CaseOperation(
            "op_similarity_1",
            '{"matrix": "recorded"}',
            "stop",
            _accounting(_EMBEDDING_MODEL, 42, 0, similarity_cost),
        ),
        CaseOperation(
            "op_synthesis_1",
            "Paris",
            "stop",
            None,
            combine=similarity_evidence(similarity_wire("similarity_vote")),
        ),
    ]


def _candidate(
    operations: Sequence[OperationInfo], case_operations: list[CaseOperation], cost: Decimal
) -> sf.CandidateResult:
    """A scored Candidate of one Case; it binds its graph to the Case. `cost` is its run total."""

    at = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    case = sf.CaseResult(
        case_id=1,
        input="Question 1",
        output="Paris",
        finish_reason="stop",
        grade=sf.CaseGrade(method="fixture", score=1.0, metrics={}, checks=()),
        failures=(),
        metadata={},
        operations=case_operations,
    )
    return sf.CandidateResult(
        benchmark=sf.BenchmarkInfo(id="draco", revision="fixture-revision", case_count=1),
        attempt_id="run_similarity",
        started_at=at,
        completed_at=at,
        name="similarity",
        kind="model",
        url4="(@)!'similarity'",
        models=("provider/m",),
        operations=operations,
        score=1.0,
        coverage=1.0,
        metrics={},
        cases=(case,),
        members=(),
        failures=(),
        usage=sf.Usage(cost_usd=cost),
    )


def _entries(candidate: sf.CandidateResult, kind: str) -> list[Mapping[str, Any]]:
    return [entry.data for entry in candidate.cases[0].trace() if entry.kind == kind]


def _entry(candidate: sf.CandidateResult, operation_id: str) -> Mapping[str, Any]:
    """The one model_call entry of this operation."""

    (found,) = (
        data for data in _entries(candidate, "model_call") if data["operation_id"] == operation_id
    )
    return found


# --- the reduce entry -----------------------------------------------------------------------------


def test_the_trace_of_a_similarity_vote_has_the_select_mode() -> None:
    # the step answers with a member of the winning group (select first_holder@1), never a new value
    owner = _candidate(_graph(), _operations(Decimal("0.0005")), Decimal("0.0035"))

    (reduce,) = _entries(owner, "reduce")

    assert reduce["op"] == "similarity_vote"
    assert reduce["mode"] == "select"
    assert tuple(reduce["rule"]) == ("similarity_mode@1", "first_holder@1")
    assert tuple(reduce["chosen"]) == ("member_1",)


# --- RD-10: the similarity operation and its cost -------------------------------------------------


def test_rd10_the_similarity_operation_shows_tokens_and_cost_and_zero_is_zero() -> None:
    # RD-S9: no price is set, so the cost of the call is zero; zero is a number, not unknown.
    owner = _candidate(_graph(), _operations(Decimal(0)), Decimal("0.003"))

    entry = _entry(owner, "op_similarity_1")

    assert entry["model"] == _EMBEDDING_MODEL
    assert entry["tokens_in"] == 42
    assert entry["tokens_out"] == 0
    assert entry["cost_usd"] == "0"
    assert entry["status"] == "completed"

    # the Cost & usage view of the Case: one block for the call, "Combine answers" (synthesis)
    cost = case_accounting(owner)[1]

    assert (
        '<header><h4>similarity</h4><span class="sf-cost-price"><small>Cost</small>$0.0000</span>'
        f'</header><div class="sf-cost-model">Combine answers · {_EMBEDDING_MODEL}</div>'
    ) in cost
    assert "<dt>Input tokens</dt><dd>42</dd><dt>Output tokens</dt><dd>0</dd>" in cost


def test_rd10_the_totals_include_the_similarity_cost() -> None:
    # 3 x 0.001 for the members + 0.0005 for the similarity call = 0.0035, the run total.
    owner = _candidate(_graph(), _operations(Decimal("0.0005")), Decimal("0.0035"))

    accounting = owner.accounting

    assert accounting.consistent
    assert accounting.by_case[1].usage.cost_usd == Decimal("0.0035")
    assert accounting.by_stage["synthesis"].usage.cost_usd == Decimal("0.0005")
    assert accounting.by_operation[("synthesis", "op_similarity_1")].usage.input_tokens == 42
    assert accounting.unattributed_cost_usd == 0


# --- the similarity operation is not a member -----------------------------------------------------


def _outer_vote() -> CombineEvidence:
    """A plain two-member vote: the inner similarity vote (member_1) and op_model_4 (member_2)."""

    wire = similarity_wire("similarity_vote")
    wire["reducer"] = "vote"
    wire["operators"] = ["whole@1", "identity@1", "mode@1", "first_holder@1"]
    del wire["similarity"]
    wire["members"] = wire["members"][:2]
    wire["members"][1]["value"] = wire["members"][1]["raw"] = "Paris"
    wire["tally"] = [{"value": "Paris", "score": 2, "holders": ["member_1", "member_2"]}]
    wire["agreement"] = 1.0
    return similarity_evidence(wire)


def test_the_similarity_operation_is_not_a_member() -> None:
    # An outer vote reads the inner similarity vote and op_model_4. The closure of the inner step
    # must not enter op_similarity_1, so the outer vote never labels it member_1.
    graph = (
        *_graph(),
        OperationInfo(id="op_model_4", kind="model", label="op_model_4"),
        OperationInfo(
            id="op_synthesis_2",
            kind="combine",
            label="outer",
            depends_on=("op_synthesis_1", "op_model_4"),
        ),
    )
    operations = [
        *_operations(Decimal("0.0005")),
        CaseOperation(
            "op_model_4", "Paris", "stop", _accounting("provider/m", 10, 5, _MEMBER_COST)
        ),
        CaseOperation("op_synthesis_2", "Paris", "stop", None, combine=_outer_vote()),
    ]
    owner = _candidate(graph, operations, Decimal("0.0045"))

    assert _entry(owner, "op_similarity_1")["member_id"] is None
    assert _entry(owner, "op_model_1")["member_id"] == "member_1"  # the inner step wins
    assert _entry(owner, "op_model_4")["member_id"] == "member_2"
