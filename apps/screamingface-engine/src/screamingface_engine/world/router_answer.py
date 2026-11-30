"""The inline Router entry: one C4 block in, one `router-answer.v1` document out (C13, Unit 6).

FEATURE: Router Recipe extension, inline result. `/ensemble/router/v1/answer({input: Q})!'<block>'`
evaluates the compiled block in the same world and returns the Router's typed outcome with the
C5 record JOIN published, for answered, abstained and Router-failed outcomes alike.

WHY no url4 import: this module is not on the url4 allowlist
(`tests/unit/test_url4_executor.py`); `gateway_endpoints` injects the evaluate port, which is
the only part that speaks url4.
INVARIANT: an error message names a field or a rule, never a value from the context.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from screamingface_engine.benchmarks.case_context import current_case_attempt, current_case_key
from screamingface_engine.benchmarks.failure_classes import benchmark_contract_error
from screamingface_engine.operation_calls import OperationCall, capture_operation_calls
from screamingface_engine.router_decision import RouterDecision
from screamingface_engine.world.router_steps import (
    ROUTER_JOIN_ROUTE,
    StepCall,
    compact_json,
    step_object,
)

CONTRACT = "router-answer.v1"


@dataclass(frozen=True, slots=True)
class Evaluated:
    """The block returned: its result text."""

    text: str


@dataclass(frozen=True, slots=True)
class Failed:
    """The block's Router JOIN raised its non-control-plane failure: its code and the error."""

    code: str
    error: Exception


Evaluate = Callable[[str, Mapping[str, str]], Awaitable[Evaluated | Failed]]
"""Evaluate an expression in the same world with ``env``; control-plane endings propagate."""


async def answer(call: StepCall, evaluate: Evaluate) -> str:
    """The `router-answer.v1` document of the block ``call.intent`` over ``call.context``.

    Raises:
        ResolutionError: `benchmark_contract_error` for a malformed call, an ambient Case or a
            result that disagrees with its record; otherwise the block's own error unchanged.
    """
    question = read_question(call)
    # INVARIANT (C13): an inline invocation has no Benchmark Case. `case_scope(None)` masks
    # neither an Attempt nor a grading Case, so refuse rather than mask, before any I/O.
    if current_case_key() != "" or current_case_attempt() is not None:
        raise benchmark_contract_error("router answer runs outside a Benchmark Case")
    # WHY isolated and no `suspend_request_accounting`: the record is this block's alone, while
    # its calls still count toward the run's cost.
    with capture_operation_calls(isolated=True) as calls:
        outcome = await evaluate(call.intent, {"input": compact_json({"input": question})})
    return _document(*_joined(outcome, calls))


def read_question(call: StepCall) -> str:
    """The question of the C4 strict input document the call carries (C13)."""
    if call.params:
        raise benchmark_contract_error("router answer takes no params")
    if not call.intent.strip():
        raise benchmark_contract_error("router answer intent is its Router block")
    document = step_object(call.context, "answer")
    if set(document) != {"input"} or not isinstance(document["input"], str):
        raise benchmark_contract_error("router answer context is the input document")
    return document["input"]


def _joined(outcome: Evaluated | Failed, calls: list[OperationCall]) -> tuple[RouterDecision, str]:
    """The one record JOIN published and its output, when the outcome agrees with it."""
    records = [(call, call.router) for call in calls if call.router is not None]
    if isinstance(outcome, Failed) and not records:
        # INVARIANT (C13): a failure outside the occurrence keeps its own code and permanence.
        raise outcome.error
    if len(records) != 1:
        raise benchmark_contract_error("router answer reads the one record JOIN published")
    ((call, record),) = records
    # INVARIANT (C4): JOIN publishes under its route with its occurrence's binding alone.
    if (call.path, call.params) != (ROUTER_JOIN_ROUTE, (("binding", record.router),)):
        raise benchmark_contract_error("router answer record is not its JOIN's")
    if not _agrees(outcome, call.output, record):
        raise benchmark_contract_error("router answer outcome disagrees with its record")
    return record, call.output


def _agrees(outcome: Evaluated | Failed, output: str, record: RouterDecision) -> bool:
    if isinstance(outcome, Failed):
        return record.failure is not None and record.failure.code == outcome.code
    return record.failure is None and outcome.text == output


def _document(record: RouterDecision, output: str) -> str:
    decision = record.document()
    failure = None
    if record.failure is not None:
        failure = {**record.failure.model_dump(), "may_have_billed": _may_have_billed(decision)}
    return compact_json(
        {
            "contract": CONTRACT,
            "status": record.status,
            "answer": output if record.status == "answered" else None,
            "abstain_reason": _abstain_reason(decision),
            "failure": failure,
            "decision": decision,
        }
    )


def _abstain_reason(decision: dict[str, Any]) -> object:
    """C13: ``no_selection``, or the abstained synthesis's reason; a valid C5 record has one."""
    if decision["status"] != "abstained":
        return None
    if decision["outcome"] == "no_selection":
        return "no_selection"
    return decision["synthesis"]["reason"]


def _may_have_billed(decision: dict[str, Any]) -> bool:
    """C13: false only when no `Attempts` part of the record may have been billed.

    WHY ``get``: a vote synthesis runs no model and carries no `Attempts`.
    """
    parts = [decision["classifier_call"], *decision["branches"], decision["synthesis"]]
    return any(part is not None and part.get("possibly_billed", False) for part in parts)


__all__ = ["CONTRACT", "Evaluate", "Evaluated", "Failed", "answer", "read_question"]
