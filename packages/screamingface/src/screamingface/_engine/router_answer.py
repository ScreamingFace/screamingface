"""Private strict decoder for C13 ``router-answer.v1`` inline Router envelopes (Unit 6).

FEATURE: Router Recipe extension (contracts C5, C13). The Engine's `/ensemble/router/v1/answer`
adapter returns one closed `router-answer.v1` JSON document beside the completed C5 decision
record that JOIN published, for answered, abstained, and Router-failed outcomes alike.
STORY: as a dormant SDK reader, I strictly decode `router-answer.v1` envelopes using only the
standard library and existing SDK C5 validation, without adding public surface or dependencies.

INVARIANT: every envelope is a closed 6-key JSON object under `contract="router-answer.v1"` whose
status, payload, abstain reason, and failure billing flag agree with its embedded C5 decision
record. Repeated keys, non-UTF-8 bytes, lone surrogates, non-finite numbers, and mismatched fields
raise permanent `ExecutionError(code="engine_contract_error")` naming field and rule, never values.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, cast

from screamingface._evaluation.router_fields import strict_json
from screamingface._evaluation.router_records import check_router_decision
from screamingface._immutable_json import freeze_mapping
from screamingface.answer import AbstainReason
from screamingface.errors import ExecutionError

ROUTER_ANSWER_CONTRACT = "router-answer.v1"

type RouterAnswerStatus = Literal["answered", "abstained", "failed"]
type RouterAnswerRoute = Literal["selected", "default", "none", "failed"]
type RouterFailurePhase = Literal[
    "input", "admit", "classify", "decide", "generate", "default", "synthesize"
]

_ENVELOPE_KEYS = frozenset(
    {"contract", "status", "answer", "abstain_reason", "failure", "decision"}
)
_FAILURE_KEYS = frozenset({"phase", "code", "may_have_billed"})
_STATUSES = frozenset({"answered", "abstained", "failed"})
_CONTRACT_CODE = "engine_contract_error"


@dataclass(frozen=True, slots=True)
class RouterAnswerFailure:
    """The validated ``failure`` object of a failed ``router-answer.v1`` envelope."""

    phase: RouterFailurePhase
    code: str
    may_have_billed: bool


@dataclass(frozen=True, slots=True)
class DecodedRouterAnswer:
    """Strictly decoded ``router-answer.v1`` envelope with envelope-only C13 projections.

    INVARIANT (C13): ``route``, ``selected``, and ``selected_model`` are derived solely from the
    embedded C5 ``decision`` record, with no authored Router object in scope.
    """

    contract: Literal["router-answer.v1"]
    status: RouterAnswerStatus
    answer: str | None
    abstain_reason: AbstainReason | None
    failure: RouterAnswerFailure | None
    decision: Mapping[str, object]
    route: RouterAnswerRoute
    selected: tuple[tuple[str, str], ...]
    selected_model: str | None


def decode_router_answer(body: bytes | str, label: str = "router answer") -> DecodedRouterAnswer:
    """Decode one ``router-answer.v1`` document from strict UTF-8 bytes or text."""

    text = _decode_utf8(body, label)
    try:
        parsed = strict_json(text, label)
    except ExecutionError as exc:
        raise _contract_error(str(exc)) from None
    return check_router_answer(parsed, label)


def check_router_answer(value: object, label: str = "router answer") -> DecodedRouterAnswer:
    """Validate an already-decoded ``router-answer.v1`` mapping and project its C13 fields."""

    raw = _closed_object(value, _ENVELOPE_KEYS, label)
    if raw["contract"] != ROUTER_ANSWER_CONTRACT:
        raise _invalid(f"{label}.contract", "must be router-answer.v1")
    status = raw["status"]
    if not isinstance(status, str) or status not in _STATUSES:
        raise _invalid(f"{label}.status", "must be answered, abstained, or failed")
    typed_status = cast("RouterAnswerStatus", status)
    decision = _check_decision(raw["decision"], f"{label}.decision")
    if typed_status != decision["status"]:
        raise _invalid(f"{label}.status", "must equal decision.status")
    answer, abstain_reason, failure = _check_variant(raw, decision, typed_status, label)
    return _build(typed_status, answer, abstain_reason, failure, decision, label)


def _decode_utf8(body: object, label: str) -> str:
    # INVARIANT: match the Engine byte boundary; refuse UTF-16/32, BOM, and lone surrogates before
    # JSON decoding so Python's lenient json.loads(bytes) encoding detection cannot accept them.
    if isinstance(body, bytes):
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            raise _invalid(label, "must be valid UTF-8 bytes") from None
    elif isinstance(body, str):
        try:
            body.encode("utf-8")
        except UnicodeEncodeError:
            raise _invalid(label, "must be valid UTF-8 text") from None
        text = body
    else:
        raise _invalid(label, "must be UTF-8 bytes or text")
    if text.startswith("\ufeff"):
        raise _invalid(label, "must not begin with a UTF-8 byte order mark")
    return text


def _closed_object(value: object, required: frozenset[str], label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or set(value) != required:
        raise _invalid(label, "must be a closed object with the contract's keys")
    return cast("Mapping[str, object]", value)


def _check_decision(value: object, label: str) -> Mapping[str, Any]:
    # WHY reuse check_router_decision directly: C13 requires lock-step C5 validation without a
    # second copy of C5 rules; outer strict_json has already refused duplicate keys and NaN.
    try:
        return cast("Mapping[str, Any]", check_router_decision(value, label))
    except ExecutionError as exc:
        raise _contract_error(str(exc)) from None


def _check_variant(
    raw: Mapping[str, object],
    decision: Mapping[str, Any],
    status: RouterAnswerStatus,
    label: str,
) -> tuple[str | None, AbstainReason | None, RouterAnswerFailure | None]:
    if status == "answered":
        return _check_answered(raw, label), None, None
    if status == "abstained":
        return None, _check_abstained(raw, decision, label), None
    return None, None, _check_failed(raw, decision, label)


def _check_answered(raw: Mapping[str, object], label: str) -> str:
    answer = raw["answer"]
    if not isinstance(answer, str):
        raise _invalid(f"{label}.answer", "must be text when answered")
    try:
        # WHY encode after json.loads: JSON escapes like `\ud800` survive ASCII UTF-8 decoding and
        # yield Python lone surrogates that are not valid UTF-8 strings.
        answer.encode("utf-8")
    except UnicodeEncodeError:
        raise _invalid(f"{label}.answer", "must be valid UTF-8 text") from None
    if raw["abstain_reason"] is not None:
        raise _invalid(f"{label}.abstain_reason", "must be null when answered")
    if raw["failure"] is not None:
        raise _invalid(f"{label}.failure", "must be null when answered")
    return answer


def _check_abstained(
    raw: Mapping[str, object], decision: Mapping[str, Any], label: str
) -> AbstainReason:
    if raw["answer"] is not None:
        raise _invalid(f"{label}.answer", "must be null when abstained")
    if raw["failure"] is not None:
        raise _invalid(f"{label}.failure", "must be null when abstained")
    expected = (
        "no_selection"
        if decision["outcome"] == "no_selection"
        else str(decision["synthesis"]["reason"])
    )
    if raw["abstain_reason"] != expected:
        raise _invalid(f"{label}.abstain_reason", "must match the decision's abstain reason")
    return cast("AbstainReason", expected)


def _check_failed(
    raw: Mapping[str, object], decision: Mapping[str, Any], label: str
) -> RouterAnswerFailure:
    if raw["answer"] is not None:
        raise _invalid(f"{label}.answer", "must be null when failed")
    if raw["abstain_reason"] is not None:
        raise _invalid(f"{label}.abstain_reason", "must be null when failed")
    failure = _closed_object(raw["failure"], _FAILURE_KEYS, f"{label}.failure")
    return _check_failure_fields(failure, decision, f"{label}.failure")


def _check_failure_fields(
    failure: Mapping[str, object], decision: Mapping[str, Any], label: str
) -> RouterAnswerFailure:
    expected = decision["failure"]
    phase = failure["phase"]
    code = failure["code"]
    billed = failure["may_have_billed"]
    if phase != expected["phase"]:
        raise _invalid(f"{label}.phase", "must match decision.failure.phase")
    if code != expected["code"]:
        raise _invalid(f"{label}.code", "must match decision.failure.code")
    if not isinstance(billed, bool) or billed != _may_have_billed(decision):
        raise _invalid(f"{label}.may_have_billed", "must match the decision's billing evidence")
    return RouterAnswerFailure(
        phase=cast("RouterFailurePhase", phase),
        code=cast("str", code),
        may_have_billed=billed,
    )


def _may_have_billed(decision: Mapping[str, Any]) -> bool:
    """C13: false iff no ``Attempts`` entry in ``decision`` has ``possibly_billed`` true."""

    parts = [decision["classifier_call"], *decision["branches"], decision["synthesis"]]
    return any(part is not None and bool(part.get("possibly_billed", False)) for part in parts)


def _build(
    status: RouterAnswerStatus,
    answer: str | None,
    abstain_reason: AbstainReason | None,
    failure: RouterAnswerFailure | None,
    decision: Mapping[str, Any],
    label: str,
) -> DecodedRouterAnswer:
    outcome = str(decision["outcome"])
    route = cast("RouterAnswerRoute", "none" if outcome == "no_selection" else outcome)
    selected = tuple((str(entry["label"]), str(entry["model"])) for entry in decision["selected"])
    return DecodedRouterAnswer(
        contract=ROUTER_ANSWER_CONTRACT,
        status=status,
        answer=answer,
        abstain_reason=abstain_reason,
        failure=failure,
        decision=freeze_mapping(decision, f"{label}.decision"),
        route=route,
        selected=selected,
        selected_model=_selected_model(decision, status),
    )


def _selected_model(decision: Mapping[str, Any], status: RouterAnswerStatus) -> str | None:
    # WHY select=="one" only (contracts-entry.md C13): selected_model names the single chosen
    # branch model for answered single-select outcomes; subset and non-answered yield None.
    policy = decision["policy"]
    if status != "answered" or policy["select"] != "one":
        return None
    if decision["outcome"] == "selected":
        return str(decision["selected"][0]["model"])
    return str(decision["branches"][0]["model"])


def _invalid(field: str, rule: str) -> ExecutionError:
    return _contract_error(f"{field} is invalid ({rule})")


def _contract_error(message: str) -> ExecutionError:
    return ExecutionError(message, code=_CONTRACT_CODE, permanent=True)


__all__ = [
    "ROUTER_ANSWER_CONTRACT",
    "DecodedRouterAnswer",
    "RouterAnswerFailure",
    "RouterAnswerRoute",
    "RouterAnswerStatus",
    "RouterFailurePhase",
    "check_router_answer",
    "decode_router_answer",
]
