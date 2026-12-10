"""The run's carrier of Router-failed operations: who notes, who attaches, and what (C11).

FEATURE: Router Recipe extension, C11 (phase and spend in stored results) on the Benchmark path.
INVARIANT: a note is taken only for the very error a Router's JOIN raised (never an equal code);
it attaches only to a failed candidate-stage Case or Attempt holding no operations; each run has
its own.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from router_block_support import QUESTION, SCOPE, world
from router_subset_support import fixture, run_direct
from router_vote_support import gb_gateway

from screamingface_engine.benchmarks import invocation
from screamingface_engine.benchmarks.case_context import case_scope
from screamingface_engine.benchmarks.contract import (
    CaseAttempt,
    CaseGrade,
    CaseResult,
    Failure,
    FailureStage,
    OperationOutput,
)
from screamingface_engine.benchmarks.definition import candidate, link_candidate
from screamingface_engine.benchmarks.failed_router_operations import (
    FailedRouterOperations,
    binding_failed_router_operations,
    note_failed_router_operations,
    with_failed_router_operations,
)
from screamingface_engine.benchmarks.picture_admission import run_expression_scope
from screamingface_engine.request_scope import request_scope
from screamingface_engine.runner.operation_capture import OperationCapturingExecutor
from screamingface_engine.world.candidate_adapter import install_candidate_invocation
from screamingface_engine.world.gateway_endpoints import raised_by_router_join
from url4.core.errors import ResolutionError, Url4Error
from url4.dag import run as url4_run
from url4.dag.attachments import bind_run_files
from url4.streaming.interfaces import ExecStep, Executor, TraceContext
from url4.streaming.protocol import LogData

GB = "router_subset_gb_numeric_two"
GRADE = CaseGrade(method="deterministic", score=1.0, metrics={}, checks=[])
NOTED = [
    OperationOutput(operation_id="op_router_9", output=None, finish_reason=None, accounting=None)
]


def _failure(stage: FailureStage = "candidate", case_id: int | str = 7) -> Failure:
    return Failure(
        stage=stage,
        code="quorum_not_met",
        message="m",
        retryable=False,
        case_id=case_id,
        metadata={},
    )


def _case(**update: Any) -> CaseResult:
    fields: dict[str, Any] = {
        "status": "failed",
        "case_id": update.get("case_id", 7),
        "input": "q",
        "output": None,
        "finish_reason": None,
        "refusal": None,
        "grade": None,
        "failures": [_failure(case_id=update.get("case_id", 7))],
        "metadata": {},
    }
    return CaseResult(**{**fields, **update})


def _attempt(number: int) -> CaseAttempt:
    return CaseAttempt(
        attempt=number,
        status="failed",
        output=None,
        finish_reason=None,
        refusal=None,
        grade=None,
        failures=[_failure()],
    )


def _noted(case_id: int | str = 7, attempt: int = 1) -> FailedRouterOperations:
    return {(str(case_id), attempt): NOTED}


def test_a_failed_candidate_stage_case_takes_its_note() -> None:
    with binding_failed_router_operations(_noted()):
        assert with_failed_router_operations(_case()).operations == NOTED


@pytest.mark.parametrize(
    "case",
    [
        _case(status="scored", failures=[], output="4", grade=GRADE),
        _case(failures=[_failure("grading")]),
        _case(operations=[]),
        _case(case_id=8),
    ],
    ids=["scored", "grading-stage", "own-operations", "other-case"],
)
def test_any_other_case_is_returned_as_it_came(case: CaseResult) -> None:
    with binding_failed_router_operations(_noted()):
        assert with_failed_router_operations(case) is case


def test_each_attempt_takes_its_own_note_and_the_case_none() -> None:
    case = _case(attempts=[_attempt(1), _attempt(2)])
    with binding_failed_router_operations(_noted(attempt=2)):
        attached = with_failed_router_operations(case)

    assert attached.operations is None
    assert attached.attempts is not None
    assert [item.operations for item in attached.attempts] == [None, NOTED]


@pytest.mark.parametrize(
    ("noted_as", "stored_as"), [(7, "7"), ("7", 7)], ids=["int-noted", "str-noted"]
)
def test_an_int_and_a_str_case_id_share_one_note(noted_as: int | str, stored_as: int | str) -> None:
    carrier: FailedRouterOperations = {}
    with binding_failed_router_operations(carrier), case_scope(noted_as):
        note_failed_router_operations(NOTED)
    with binding_failed_router_operations(carrier):
        assert with_failed_router_operations(_case(case_id=stored_as)).operations == NOTED


def test_forgetting_drops_the_earlier_note() -> None:
    carrier: FailedRouterOperations = {}
    with binding_failed_router_operations(carrier), case_scope(7):
        note_failed_router_operations(NOTED)
        note_failed_router_operations(None)
        case = _case()
        assert with_failed_router_operations(case) is case


def test_with_no_carrier_bound_nothing_is_noted_or_attached() -> None:
    case = _case()
    with case_scope(7):
        note_failed_router_operations(NOTED)
    assert with_failed_router_operations(case) is case


class _TwoSteps(Executor):
    """Notes Case 7's operations in its first step and reads them back in its second."""

    def __init__(self, *, note: bool) -> None:
        self.note = note
        self.read: list[list[OperationOutput] | None] = []

    async def execute(
        self, url4: str, *, trace: TraceContext | None = None
    ) -> AsyncIterator[ExecStep]:
        del url4, trace
        if self.note:
            with case_scope(7):
                note_failed_router_operations(NOTED)
        yield LogData.at("INFO", "first")
        self.read.append(with_failed_router_operations(_case()).operations)
        yield LogData.at("INFO", "second")


def test_each_run_binds_its_own_carrier() -> None:
    noting, reading = _TwoSteps(note=True), _TwoSteps(note=False)

    async def runs() -> None:
        for inner in (noting, reading):
            _ = [step async for step in OperationCapturingExecutor(inner).execute("'x'")]

    asyncio.run(runs())

    assert (noting.read, reading.read) == ([NOTED], [None])
    assert with_failed_router_operations(_case()).operations is None


def test_only_the_error_its_join_raised_is_noted() -> None:
    error, calls = asyncio.run(run_direct(gb_gateway("GB-floor"), GB))
    assert isinstance(error, ResolutionError) and error.code == "quorum_not_met"
    # WHY an equal twin: the same code, message and permanence, but not the error JOIN raised.
    twin = ResolutionError(str(error), code=error.code, permanent=error.permanent)
    seen: list[list[OperationOutput] | None] = []
    expression = fixture(GB)

    for raised in (twin, error):
        invocation._note_failed_router(
            raised, raised_by_router_join, seen.append, expression, calls, False
        )

    [operations] = seen
    assert operations is not None
    by_id = {operation.operation_id: operation for operation in operations}
    record = by_id["op_router_1"].router
    assert record is not None and record.failure is not None
    assert (record.status, record.failure.code) == ("failed", "quorum_not_met")


def test_without_the_provenance_port_nothing_is_noted() -> None:
    # WHY: chat and the corrective loop pass no port; even the JOIN's own error notes nothing.
    error, calls = asyncio.run(run_direct(gb_gateway("GB-floor"), GB))
    assert isinstance(error, ResolutionError) and raised_by_router_join(error)
    seen: list[list[OperationOutput] | None] = []

    invocation._note_failed_router(error, None, seen.append, fixture(GB), calls, False)

    assert seen == []


async def _evaluate_twice(carrier: FailedRouterOperations, second: str | None) -> None:
    """Case 7 runs the failing GB Router, then (a re-run of its Attempt) ``second``."""
    async with world(gb_gateway("GB-floor")) as node:
        install_candidate_invocation(node)
        gb = fixture(GB)
        for expression in (gb, second) if second is not None else (gb,):
            linked = link_candidate(expression, candidate(QUESTION, case_id="7", web_search=False))
            with request_scope(SCOPE), run_expression_scope(linked), bind_run_files(()):
                with binding_failed_router_operations(carrier), pytest.raises(Url4Error):
                    await url4_run(linked, io=node)


@pytest.mark.parametrize(("second", "kept"), [(None, True), ("/no/such/route('x')", False)])
def test_a_rerun_attempt_keeps_no_earlier_router_note(second: str | None, kept: bool) -> None:
    carrier: FailedRouterOperations = {}
    asyncio.run(_evaluate_twice(carrier, second))

    with binding_failed_router_operations(carrier):
        attached = with_failed_router_operations(_case())
    assert (attached.operations is not None) is kept
