"""Installed URL4 evaluation capabilities shared by Engine-owned Benchmarks."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any

from screamingface_engine.activity_kinds import ActivityKind
from screamingface_engine.artifacts.spool import ResultSpool, ResultTooLarge, bound_result_spool
from screamingface_engine.benchmarks import result_body
from screamingface_engine.benchmarks.contract import (
    CandidateInvocationStatus,
    CandidateResult,
    CorrectiveLoopOutcome,
    OperationOutput,
    decode_candidate_invocation_record,
)
from screamingface_engine.benchmarks.failure_classes import (
    benchmark_contract_error,
    benchmark_definition_error,
)
from screamingface_engine.benchmarks.phases import observe_phase
from screamingface_engine.benchmarks.result_body import compact_json
from screamingface_engine.benchmarks.selection import CaseSelection
from screamingface_engine.candidate_scope import in_candidate_invocation
from screamingface_engine.process_memory import log_process_memory
from url4.core.errors import ResolutionError
from url4.peer.server import Request

JsonObject = dict[str, Any]
Deliverable = JsonObject | CandidateResult | result_body.ResultBody
CaseGradeBuilder = Callable[[int, list[JsonObject]], JsonObject]
AggregateAdapter = Callable[[str, tuple[int, ...]], Deliverable]
#: The async face (OME-1240): a judged benchmark's adapter awaits model calls, so its
#: endpoint must be awaited by the node on the RUN's own loop — see aggregate_endpoint.
AsyncAggregateAdapter = Callable[[str, tuple[int, ...]], Awaitable[Deliverable]]


@dataclass(frozen=True, slots=True)
class CandidateAnswer:
    """One Candidate Invocation with evaluator text and exact public outcome fields."""

    status: CandidateInvocationStatus
    text: str
    output: str | None
    finish_reason: str | None
    refusal: str | None
    execution: CorrectiveLoopOutcome | None
    operations: tuple[OperationOutput, ...] | None = None
    abstained: bool = False


def candidate_answer(value: str) -> CandidateAnswer:
    """Decode one invocation; refusals remain ordinary Benchmark-checkable text."""

    invocation = decode_candidate_invocation_record(value)
    return CandidateAnswer(
        status=invocation.status,
        text=invocation.refusal or invocation.output,
        output=invocation.output if invocation.status == "completed" else None,
        finish_reason=invocation.finish_reason,
        refusal=invocation.refusal,
        execution=invocation.execution,
        operations=None if invocation.operations is None else tuple(invocation.operations),
        abstained=invocation.abstained,
    )


def case_grade_endpoint(
    *,
    label: str,
    item_name: str,
    bind: CaseGradeBuilder,
    error_context_head: int | None = None,
) -> Callable[[Request], str]:
    """Adapt one non-empty collection of evaluator records into a Case envelope route."""

    @observe_phase(ActivityKind.GRADING)
    def endpoint(request: Request) -> str:
        try:
            case_id = positive_case_id(request.intent)
            raw_items = json_array(request.context, label)
            if not raw_items:
                raise ValueError(f"{label} must be a non-empty JSON array")
            items = []
            for index, item in enumerate(raw_items, start=1):
                decoded = json_object(item, f"{item_name} {index}")
                # WHY (OME-993, GH #740): a one-key `{"error": ...}` item is url4's
                # `on_error=collect` capture of an UPSTREAM failure (e.g. a Judge call
                # that 429'd or ran out of tokens) — re-raise that original cause here.
                # Treating it as an evaluator record would reject its SHAPE instead
                # ("invalid Criterion envelope"), burying the real failure.
                _raise_collected_failure(decoded, f"{item_name} {index}")
                items.append(decoded)
            result = bind(case_id, items)
        except (OSError, TypeError, ValueError) as exc:
            detail = str(exc)
            if error_context_head is not None:
                detail += f"; context head: {request.context[:error_context_head]!r}"
            raise benchmark_contract_error(detail) from exc
        return compact_json(result)

    return endpoint


def attempt_records_endpoint(
    *,
    label: str,
    item_name: str,
    bind: CaseGradeBuilder,
    error_context_head: int | None = None,
    observe_grading: bool = True,
) -> Callable[[Request], str]:
    """Adapt an ``attempt_1..attempt_N`` struct of evaluator records into a Case envelope.

    WHY (OME-1126): the sibling ``case_grade_endpoint`` takes a JSON *array*,
    which is what a rubric fan-out (``iterate``) naturally yields. A Benchmark whose Case
    holds a FIXED, named set of attempts renders ``struct({"attempt_1": ...})`` instead
    — an object — so it needs this shape. Both funnel into the same ``bind`` contract.
    """

    def endpoint(request: Request) -> str:
        try:
            case_id = positive_case_id(request.intent)
            payload = json_object(request.context, label)
            expected = tuple(f"attempt_{index}" for index in range(1, len(payload) + 1))
            if not expected or tuple(payload) != expected:
                raise ValueError(f"{label} fields must be consecutive attempt_1..attempt_N")
            items = []
            for index, field in enumerate(expected, start=1):
                decoded = json_object(payload[field], f"{item_name} {index}")
                # WHY (OME-993, GH #740): mirrors case_grade_endpoint — a one-key
                # {"error": ...} item is url4's `on_error=collect` capture of an UPSTREAM
                # failure; re-raise that cause instead of rejecting its shape.
                _raise_collected_failure(decoded, f"{item_name} {index}")
                items.append(decoded)
            result = bind(case_id, items)
        except (OSError, TypeError, ValueError) as exc:
            detail = str(exc)
            if error_context_head is not None:
                detail += f"; context head: {request.context[:error_context_head]!r}"
            raise benchmark_contract_error(detail) from exc
        return compact_json(result)

    # WHY: imported benchmarks only package attempts here; their scorer runs later.
    return observe_phase(ActivityKind.GRADING)(endpoint) if observe_grading else endpoint


def aggregate_endpoint(
    *,
    label: str,
    available_case_count: int,
    aggregate: AggregateAdapter,
) -> Callable[[Request], str]:
    """Adapt ordered Case evaluations and their exact selection into Aggregation.

    A CandidateResult is streamed into the run spool (memory fix 3, OME-1835).
    """

    positive_count(available_case_count, "available_case_count")

    @observe_phase(ActivityKind.AGGREGATION)
    def endpoint(request: Request) -> str:
        selection = _aggregate_selection(request.intent, available_case_count, label)
        try:
            result = aggregate(request.context, selection.case_ids)
        except (OSError, ValueError) as exc:
            raise benchmark_unavailable(str(exc)) from exc
        return deliver_result_sync(result)

    return endpoint


def async_aggregate_endpoint(
    *,
    label: str,
    available_case_count: int,
    aggregate: AsyncAggregateAdapter,
) -> Callable[[Request], Awaitable[str]]:
    """:func:`aggregate_endpoint`'s async face — awaited by the node on the run's loop.

    WHY (OME-1240): a judged benchmark's aggregate awaits model calls through the run's
    shared HTTP client; that client's pooled connections are bound to the run's own
    event loop, so the handler must be awaited there — never driven on a worker
    thread's second loop. url4 awaits async endpoint handlers natively.
    """

    positive_count(available_case_count, "available_case_count")

    @observe_phase(ActivityKind.AGGREGATION)
    async def endpoint(request: Request) -> str:
        selection = _aggregate_selection(request.intent, available_case_count, label)
        try:
            result = await aggregate(request.context, selection.case_ids)
        except (OSError, ValueError) as exc:
            raise benchmark_unavailable(str(exc)) from exc
        return await deliver_result(result)

    return endpoint


async def deliver_result(result: Deliverable) -> str:
    """Encode an aggregate's result for url4: today's string, or the run spool's reference.

    FEATURE memory fix 3 (OME-1835). A CandidateResult is written one Case at a time into the
    run's spool in a worker thread (the run loop keeps its heartbeats). The spool returns the
    text (at most the inline cap) or a ~90-char reference that build_result redeems for the
    artifact ticket. A plain mapping, no bound spool, or a call inside a Candidate invocation
    (where the endpoint cannot be the run's sink) takes today's path.
    FEATURE unit 2: a ResultBody, such as the parked body of benchmarks/result_builder.py, takes
    the CandidateResult path: streamed into the bound spool, else written whole with
    encode_result_body.
    INVARIANT: a store or disk failure propagates as itself. It is outside the (OSError,
    ValueError) guard of the endpoint, so it is never reported as benchmark_unavailable.
    Every CandidateResult delivery logs ``aggregate_delivered``, on the spool path or not.
    """

    if not isinstance(result, Mapping) and (spool := _run_spool()) is not None:
        text = await asyncio.to_thread(_spooled_text, spool, _as_body(result))
    else:
        text = _whole_text(result)
    _log_delivered(result)
    return text


def deliver_result_sync(result: Deliverable) -> str:
    """:func:`deliver_result`'s sync face, for :func:`aggregate_endpoint`.

    WHY on the calling thread: the sync face's whole aggregate already blocks the run loop
    (see benchmark_aggregation._run_sync, the pre-existing contract), and the batch routes
    that use it (MedXpertQA) give small results. Large benchmarks use the async face.
    FEATURE unit 2: a ResultBody takes the CandidateResult path, as in :func:`deliver_result`.
    INVARIANT: the same as :func:`deliver_result`; a store or disk failure propagates as itself.
    """

    if not isinstance(result, Mapping) and (spool := _run_spool()) is not None:
        text = _spooled_text(spool, _as_body(result))
    else:
        text = _whole_text(result)
    _log_delivered(result)
    return text


def _run_spool() -> ResultSpool | None:
    """The bound spool a CandidateResult streams into; ``None`` takes today's whole string.

    WHY ``None`` inside a Candidate invocation: there the endpoint is not the run's sink.
    """

    return None if in_candidate_invocation() else bound_result_spool()


def _as_body(result: CandidateResult | result_body.ResultBody) -> result_body.ResultBody:
    # WHY through the module object: tests replace result_body names at call time.
    if isinstance(result, CandidateResult):
        return result_body.HeldResultBody(result)
    return result


def _whole_text(result: Deliverable) -> str:
    # C15: a payload's `schema` names its encoder, so a v2 result is strict on every lane.
    if isinstance(result, Mapping):
        return result_body.payload_json(result)
    if isinstance(result, CandidateResult):
        return result_body.payload_json(result.as_payload())
    return result_body.encode_result_body(result)


def _spooled_text(spool: ResultSpool, body: result_body.ResultBody) -> str:
    # WHY through the module object: the unit 1 capture tests replace result_body.write_result_body
    # at call time.
    try:
        return spool.deliver(partial(result_body.write_result_body, body))
    except ResultTooLarge as exc:
        raise ResolutionError(str(exc), code="result_too_large", permanent=True) from exc


def _log_delivered(result: Deliverable) -> None:
    if isinstance(result, Mapping):
        return
    if isinstance(result, CandidateResult):
        cases = result.case_count
    else:
        cases = int(result.head()["case_count"])
    log_process_memory("aggregate_delivered", cases=cases)


def positive_case_id(value: object) -> int:
    """One shared definition of the positive integer Case identity used by built-ins."""

    if isinstance(value, bool) or not isinstance(value, int | str):
        raise ValueError("case_id must be a positive integer")
    try:
        selected = int(value)
    except ValueError:
        raise ValueError("case_id must be a positive integer") from None
    if selected < 1:
        raise ValueError("case_id must be a positive integer")
    return selected


def json_object(value: object, label: str) -> JsonObject:
    """Decode a URL4 value that must be one JSON object."""

    decoded = _decode_json(value, label)
    if not isinstance(decoded, dict):
        raise benchmark_contract_error(f"{label} must be a JSON object")
    return decoded


def json_array(value: object, label: str) -> list[object]:
    """Decode a URL4 value that must be one JSON array."""

    decoded = _decode_json(value, label)
    if not isinstance(decoded, list):
        raise benchmark_contract_error(f"{label} must be a JSON array")
    return decoded


def _decode_json(value: object, label: str) -> object:
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError as exc:
        raise benchmark_contract_error(f"{label} must be JSON: {exc}") from exc


def _raise_collected_failure(decoded: JsonObject, item_label: str) -> None:
    """Re-raise a url4 collected-error case as its original failure.

    INVARIANT: the detection mirrors the case-execution decoder's strictness — ONLY the
    exact one-key ``{"error": {...}}`` shape is a collected failure; anything else stays
    an evaluator record for the binder to validate. The re-raised error keeps the row's
    ``code`` and ``retryable`` (present since OME-924's url4 change) so retryability
    survives to the public CaseResult; a lean row (kind+message only) defaults to a
    retryable ``grading_dependency_failed``. With OME-924's fail-fast fan-outs an
    error case should no longer reach this route for the built-in benchmarks — this
    seam is the belt-and-braces guard for any other collect boundary.
    """
    if set(decoded) != {"error"}:
        return
    error = decoded.get("error")
    if not isinstance(error, dict):
        return
    kind = error.get("kind")
    message = error.get("message")
    detail = message if isinstance(message, str) and message.strip() else str(kind or "unknown")
    code = error.get("code")
    retryable = error.get("retryable")
    raise ResolutionError(
        f"{item_label} failed upstream: {detail}",
        code=code if isinstance(code, str) and code else "grading_dependency_failed",
        permanent=(not retryable) if isinstance(retryable, bool) else False,
    )


def benchmark_unavailable(detail: str) -> ResolutionError:
    """The bounded public failure for unavailable Benchmark assets or adapters."""

    return ResolutionError(detail, code="benchmark_unavailable", permanent=True)


def _aggregate_selection(intent: str, available: int, label: str) -> CaseSelection:
    """Read ``aggregate:<selection>`` — ``aggregate:3`` or ``aggregate:[3,17,42]`` (OME-1739)."""

    operation, separator, raw_selection = intent.partition(":")
    if operation != "aggregate" or not separator:
        raise _unsupported(label, intent)
    try:
        return CaseSelection.parse(raw_selection, available=available)
    except ValueError as exc:
        raise benchmark_definition_error(str(exc)) from exc


def _unsupported(label: str, intent: str) -> ResolutionError:
    return ResolutionError(
        f"unsupported {label} operation {intent!r}",
        code="benchmark_operation_unsupported",
        permanent=True,
    )


def positive_count(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{label} must be a positive integer")
    return value


__all__ = [
    "CandidateAnswer",
    "aggregate_endpoint",
    "async_aggregate_endpoint",
    "attempt_records_endpoint",
    "benchmark_unavailable",
    "candidate_answer",
    "case_grade_endpoint",
    "compact_json",
    "deliver_result",
    "deliver_result_sync",
    "json_array",
    "json_object",
    "positive_case_id",
    "positive_count",
]
