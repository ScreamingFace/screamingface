"""Wire names shared by Engine-owned Benchmarks and Candidate Invocation."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Literal, NamedTuple, cast

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    field_serializer,
    field_validator,
    model_validator,
)

from screamingface_engine.budget import CallCharge
from screamingface_engine.combine.decision import GateDecision
from screamingface_engine.combine.evidence import CombineEvidence
from screamingface_engine.operation_accounting import (
    OperationAccounting,
    OperationCache,
    OperationUsage,
)
from screamingface_engine.router_decision import RouterDecision, parse_router_decision
from screamingface_engine.router_definition import check_record_revisions, read_definition_rows
from screamingface_engine.router_vocabulary import strict_json

CANDIDATE_ROUTE = "/benchmarks/candidate"
# The source name a client binds its Candidate expression under, so the protocol's `$candidate`
# resolves. Published in every Benchmark resource: a client cannot be expected to infer it.
CANDIDATE_BINDING = "candidate"
CANDIDATE_INPUT_SCHEMA = "screamingface.candidate-input.v1"
# FEATURE (OME-1678): v2 lets a user message carry pictures and PDFs as inline data: URIs.
# A text-only Case stays v1, so each Case has exactly one valid encoding.
CANDIDATE_INPUT_V2_SCHEMA = "screamingface.candidate-input.v2"
CANDIDATE_INVOCATION_SCHEMA = "screamingface.candidate-invocation.v1"
CANDIDATE_RESULT_SCHEMA = "screamingface.candidate-result.v1"
# FEATURE (C15): the stored contract of every Router-bearing Candidate result. v1 keeps its value
# and its bytes: Benchmark revisions and imported fingerprints hash it.
CANDIDATE_RESULT_SCHEMA_V2 = "screamingface.candidate-result.v2"
CANDIDATE_MESSAGE_ROLES = frozenset({"system", "developer", "user", "assistant"})
CaseId = StrictInt | StrictStr
Outcome = Literal["MET", "UNMET", "PASS", "FAIL"]
FailureStage = Literal["candidate", "grading", "aggregation"]
# WHY only two values (OME-1037): `refused` meant "provider declined" in most
# benchmarks and "correct answer" in DRACO — a graded refusal is an ordinary scored
# Case carrying `refusal` text, and an ungradeable one is a failed Case whose
# failures include the `provider_refusal` code. The invocation-layer `refused`
# (CandidateInvocationStatus) stays: there it unambiguously means "did not answer".
CaseStatus = Literal["scored", "failed"]
CandidateInvocationStatus = Literal["completed", "refused"]
# FEATURE (OME-1234): the declared failure vocabulary — every code a published Failure
# may carry. A failed run tells the researcher which KIND of thing went wrong; a code
# nobody declared here cannot reach a report, so the names stay trustworthy instead of
# drifting one typo at a time (three grader spellings had already drifted).
# WHY a frozenset and not a Literal on Failure.code: one dynamic family
# (`aigateway_http_<status>`) is also declared, via `is_declared_failure_code` — a
# Literal cannot express it, and the validator enforces both together.
# INVARIANT: additions are deliberate — the conformance test pins this exact set, and
# the SDK keeps its own copy (`_report_primitives.py`, the FailureStage house pattern).
DECLARED_FAILURE_CODES: frozenset[str] = frozenset(
    {
        # engine-raised codes grandfathered at declaration time
        "benchmark_unavailable",
        "benchmark_operation_unsupported",
        "benchmark_retrieval_unavailable",
        "provider_refusal",
        "model_token_cap",
        "model_empty_content",
        "model_parameter_invalid",
        "aigateway_bad_response",
        "aigateway_empty_response",
        "aigateway_transport_error",
        # WHY declared (OME-939, owner decision 2026-10-02): the gateway family's one named
        # code — aigateway's catch-all 500. Sits beside `aigateway_http_<status>`: gateway-
        # attributed and retryable (permanent=False from the 5xx), never `upstream_error`.
        "gateway_internal_error",
        # WHY declared (OME-1458): a Benchmark that asks each Case several times marks a
        # Check met if any Attempt met it, which only means something for a Check graded 0
        # or 1. An Attempt whose Check scored anything else fails its Case by this name.
        "attempt_grade_not_pass_fail",
        # AIDEV-NOTE: keep time-based additions in failure_classes.TIME_BASED_CODES too.
        "provider_queue_timeout",
        "provider_execution_timeout",
        "caller_deadline_exceeded",
        "aigateway_deadline_exceeded",
        # WHY declared (OME-1307, F-B3): a replay's own failures. A case that the frozen copy
        # cannot answer, or a copy that is unknown or not sealed, fails as itself — a client must
        # not read either as `upstream_error`. Both are engine-authored. `frozen_copy_miss` is
        # permanent; `frozen_copy_unavailable` is permanent for an unknown or unsealed copy and
        # transient when the gateway did not answer a tool lookup.
        "frozen_copy_miss",
        "frozen_copy_unavailable",
        "invalid_candidate_input",
        "web_tool_loop_limit",
        "web_retrieval_invalid",
        "web_retrieval_unavailable",
        "result_too_large",
        "candidate_contract_error",
        "candidate_policy_invalid",
        "candidate_policy_escalation",
        "case_result_missing",
        "case_execution_failed",
        "corrective_role_failed",
        "judge_reply_invalid",
        "invalid_case_evaluation",
        # AIDEV-NOTE (OME-1527): nothing emits this since ifeval became a local Task; it stays
        # declared because the SDK refuses an undeclared code when it reads a Report, so an
        # ifeval Report made before the move must stay readable.
        "ifeval_checker_failed",
        # AIDEV-NOTE (OME-1527): nothing emits this since draco and draco-3pass became local
        # Tasks; it stays declared because the SDK refuses an undeclared code when it reads a
        # Report, so a draco Report made before the move must stay readable.
        "draco_grading_failed",
        # AIDEV-NOTE (OME-1527): nothing emits this since gdpval-text became a local Task; it
        # stays declared because the SDK refuses an undeclared code when it reads a Report, so
        # a gdpval-text Report made before the move must stay readable.
        "gdpval_grading_failed",
        "healthbench_grading_failed",
        "medxpert_grading_failed",
        "inspect_grading_failed",
        # WHY declared here (OME-1246): contracteval (PR #984) landed in flight with the
        # OME-1233 vocabulary close, so its two codes never joined the set — a polarity
        # mismatch then CRASHED report validation instead of failing the case.
        # AIDEV-NOTE (OME-1527, #1355): nothing emits these two since contracteval became a
        # local Task; they stay declared because the SDK refuses an undeclared code when it
        # reads a Report, so a contracteval Report made before the move must stay readable.
        "contracteval_grading_failed",
        "polarity_mismatch",
        "missing_answer_asset",
        "missing_target_asset",
        # shared-grading failure_messages table codes (shared_grading/benchmark_aggregation.py
        # `_failure`)
        "missing_case_row",
        "missing_rubric_asset",
        "case_error",
        "incomplete_verdicts",
        "no_positive_points",
        "missing_case_rubric",
        "scorer_error",
        "invalid_score_value",
        # fallback defaults (grading_endpoints.py upstream re-raise, aggregation.py default_code)
        "grading_dependency_failed",
        "grading_failed",
        # upstream pass-through codes observed in reports today (public_error keeps
        # these verbatim; unknown upstream codes map to upstream_error instead)
        "resolution_failed",
        "judge_unavailable",
        "asset_unavailable",
        "provider_error",
        "rate_limited",
        "candidate_failed",
        "checker_failed",
        "judge_failed",
        # classes introduced by OME-1234
        "benchmark_contract_error",
        "benchmark_definition_error",
        "upstream_error",
        # the combine endpoint declares three codes (OME-1289 E4a); judge_reply_invalid is reused,
        # not added. A step with no usable member abstains (a normal output), not a failure.
        "combine_spec_invalid",
        "combine_operator_unknown",
        "combine_input_too_large",
        # WHY declared (E4b part 3, ans:Q5): a member call that asked for token log-probabilities
        # and that the gateway refused for its parameters (HTTP 404 `unsupported_parameters`).
        # Engine-authored fixed text, permanent (no retry without logprobs).
        "logprobs_unsupported",
        # WHY declared (E4c, OME-1291): a guard took the sf.Gate word "fail_closed": the Case is
        # an error, never a scored decline (abstain). Engine-authored fixed text naming only the
        # gate id, permanent (the same Case takes the same guard again).
        "fail_closed",
        # WHY declared (E4c, OME-1291, skip members SM-11): fewer selected skip-Gate members
        # answered than a numeric quorum asks. Engine-authored counts only, permanent.
        "quorum_not_met",
        # WHY declared (E4c, OME-1291, 2026-11-12): a Gate with a recipe otherwise= read a number
        # that is missing (a reply with no log-probability), so it neither keeps the answer nor
        # escalates. Engine-authored fixed text naming only the gate id, permanent.
        "signal_missing",
        # WHY declared (OME-1970 PR 8, decision 5): a call sent a Case file by reference and the
        # gateway answered `blob_unknown` again after the Engine uploaded the file anew and
        # repeated the call once. Engine-authored fixed text naming digest prefixes, retryable.
        "x.blob_unknown",
        # WHY (OME-2183 OP-20): a similarity_vote step whose similarity result does not match its
        # voters; a combine error code, permanent.
        "similarity_mismatch",
        # WHY declared (OME-2183 unit 3, contracts C2 and C8): the similarity call of a
        # similarity_vote step. embedding_unavailable is retryable (a 429, a 5xx, a transport
        # failure or no time left); the other six are permanent. Engine-authored fixed texts that
        # name an HTTP status at most, never a key or an answer text.
        "embedding_unavailable",
        "embedding_input_too_long",
        "embedding_too_many_inputs",
        "embedding_refused",
        "embedding_model_unknown",
        "embedding_bad_response",
        "similarity_unsupported",
    }
)
# WHY a pattern beside the set: the connector mints one code PER HTTP status
# (`aigateway_http_{status}`, world/connector.py) and the number is load-bearing —
# 429 vs 500 drives retryability, and ifeval/grade.py already branches on this exact
# shape. A closed family, not an open axis.
_AIGATEWAY_HTTP_CODE = re.compile(r"aigateway_http_[1-5][0-9]{2}")


def is_declared_failure_code(code: str) -> bool:
    """Whether a failure code belongs to the declared vocabulary (set or the one family)."""
    return code in DECLARED_FAILURE_CODES or _AIGATEWAY_HTTP_CODE.fullmatch(code) is not None


class _StrictWireModel(BaseModel):
    """Closed producer value: every structural wire key is intentional."""

    model_config = ConfigDict(extra="forbid", strict=True)

    @field_validator("metadata", "metrics", check_fields=False)
    @classmethod
    def _validate_open_json_mapping(cls, value: object) -> object:
        return _json_value(value)


class EvidenceProducer(_StrictWireModel):
    """The deterministic or model-backed producer of one Evidence item."""

    type: str = Field(min_length=1)
    id: str = Field(min_length=1)


class Evidence(_StrictWireModel):
    """One auditable observation supporting a Check."""

    sequence: int = Field(ge=1)
    producer: EvidenceProducer
    valid: bool
    outcome: Outcome | None = Field(default=None, exclude_if=lambda value: value is None)
    explanation: str | None = Field(default=None, exclude_if=lambda value: value is None)
    raw_output: Any
    metadata: dict[str, Any]
    accounting: OperationAccounting | None

    @field_validator("raw_output")
    @classmethod
    def _validate_raw_output(cls, value: object) -> object:
        return _json_value(value)

    @model_validator(mode="after")
    def _enforce_validity(self) -> Evidence:
        if not self.valid and (self.outcome is not None or self.explanation is not None):
            raise ValueError("invalid Evidence cannot claim an outcome or explanation")
        return self


class Check(_StrictWireModel):
    """One named deterministic or rubric requirement."""

    type: str = Field(min_length=1)
    id: str = Field(min_length=1)
    label: str
    outcome: Literal["MET", "UNMET"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    score: float | None = Field(
        default=None, ge=0.0, le=1.0, exclude_if=lambda value: value is None
    )
    evidence: list[Evidence]
    metadata: dict[str, Any]

    @field_validator("score", mode="before")
    @classmethod
    def _validate_score(cls, value: object) -> object:
        return _finite_score(value)


class CaseGrade(_StrictWireModel):
    """Benchmark-specific grading projected into the shared Case envelope.

    FEATURE (OME-1268): ``scores`` carries the Benchmark's Named Scores for this Case, keyed
    by scorer name (SQuAD: ``f1``, ``exact``), the Headline Score first; ``score`` IS the
    headline. INVARIANT: absent unless set, so every single-scorer Benchmark's grade
    serializes byte-for-byte as before and no published Revision moves.
    """

    method: str = Field(min_length=1)
    # HealthBench deliberately permits negative penalty-bearing Case scores.
    score: float | None = Field(le=1.0)
    metrics: dict[str, Any]
    checks: list[Check]
    scores: dict[str, float | None] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )

    @field_validator("score", mode="before")
    @classmethod
    def _validate_score(cls, value: object) -> object:
        return _finite_score(value)

    @field_validator("scores", mode="before")
    @classmethod
    def _validate_scores(cls, value: object) -> object:
        return _named_scores(value)


class Failure(_StrictWireModel):
    """A bounded public failure attributable to a Case or Candidate."""

    stage: FailureStage
    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    retryable: bool | None
    case_id: CaseId | None
    metadata: dict[str, Any]

    @field_validator("code")
    @classmethod
    def _validate_code(cls, value: str) -> str:
        # INVARIANT (OME-1234): every published failure passes through this model,
        # whichever benchmark produced it — refusing an undeclared code HERE means it can
        # never reach a report, so the vocabulary cannot drift one typo at a time.
        # Unknown UPSTREAM codes never hit this: public_error maps them to
        # upstream_error before a Failure is built.
        if not is_declared_failure_code(value):
            raise ValueError(f"undeclared failure code {value!r}")
        return value

    @field_validator("case_id")
    @classmethod
    def _validate_case_id(cls, value: CaseId | None) -> CaseId | None:
        return validate_case_id(value, optional=True)


class CaseResult(_StrictWireModel):
    """One selected Case with an explicit scored or failed outcome."""

    status: CaseStatus
    case_id: CaseId
    input: str = Field(min_length=1)
    output: str | None
    finish_reason: str | None
    refusal: str | None
    stop_reason: Literal["passed", "max_rounds"] | None = None
    rounds_executed: int | None = Field(default=None, ge=1)
    grade: CaseGrade | None
    failures: list[Failure]
    metadata: dict[str, Any]
    # WHY: excluded when None so unattributed and pre-OME-843 artifacts stay byte-identical;
    # consumers see the key only when named model operations were attributed.
    operations: list[OperationOutput] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # FEATURE (OME-1458): every Attempt of a Benchmark that asks each Case N times, in order.
    # INVARIANT: excluded when None, so a Benchmark without Attempts serializes byte-for-byte
    # as before; `output` and `grade` above are the shown answer and the per-Check fold.
    attempts: list[CaseAttempt] | None = Field(default=None, exclude_if=lambda value: value is None)
    # FEATURE (OME-1289 E4a): the Candidate abstained, so the grader's score was replaced by 0.0.
    # Excluded when False so every other Case stays byte-identical (like `operations`).
    abstained: bool = Field(default=False, exclude_if=lambda value: not value)

    @field_validator("case_id")
    @classmethod
    def _validate_case_id(cls, value: CaseId) -> CaseId:
        validated = validate_case_id(value)
        assert validated is not None
        return validated

    @field_validator("refusal")
    @classmethod
    def _validate_refusal(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("refusal must be non-empty text or null")
        return value

    @field_validator("finish_reason")
    @classmethod
    def _validate_finish_reason(cls, value: str | None) -> str | None:
        return validate_finish_reason(value)

    @model_validator(mode="after")
    def _enforce_status(self) -> CaseResult:
        if (self.stop_reason is None) != (self.rounds_executed is None):
            raise ValueError("stop_reason and rounds_executed must be present together")
        _require_case_outcome(self)
        if self.attempts is not None:
            _require_case_attempts(self)
        if self.abstained:
            _require_abstained_case(self)
        return self


class OperationOutput(_StrictWireModel):
    """One Candidate operation's terminal output, keyed by its stable operation id.

    FEATURE: OME-843 member-output capture. ``output``/``finish_reason`` are null
    when the Engine could not attribute the call unambiguously — absence of
    evidence, never a positional guess.

    FEATURE: OME-1289 (E4a) ``combine`` is the evidence of a deterministic combine step. It is
    set only on a combine operation the Engine attributed to ONE binding, and it is left out of
    the wire (not written as null) when absent, so an envelope with no reducer is byte-identical
    to the pre-E4a contract.

    FEATURE: OME-1291 (E4c) ``decision`` is the ``gate-decision.v1`` record of one sf.Gate, set
    only on that Gate's JOIN operation ``op_gate_<n>``. Left out of the wire when absent (the
    ``combine`` rule), so an envelope with no Gate keeps its bytes.

    FEATURE: OME-1291 (E4c, ans:Q32) ``charges`` is what each provider call of the operation
    charged the candidate's Budget (a cache hit: its original cost), in call order. Set only when
    the candidate has a Budget and the operation has one claimant (the ``accounting`` rule), and
    left out of the wire when absent, so an envelope with no Budget keeps its bytes.

    FEATURE: Router Recipe extension (C15) ``router`` is the completed
    ``screamingface.router-decision.v1`` record of one Router, set only on that Router's JOIN
    operation ``op_router_<n>``. Left out of the wire when absent (the ``decision`` rule).
    """

    operation_id: str = Field(min_length=1)
    output: str | None
    finish_reason: str | None
    accounting: OperationAccounting | None
    combine: CombineEvidence | None = Field(default=None, exclude_if=lambda value: value is None)
    decision: GateDecision | None = Field(default=None, exclude_if=lambda value: value is None)
    charges: list[CallCharge] | None = Field(default=None, exclude_if=lambda value: value is None)
    router: RouterDecision | None = Field(default=None, exclude_if=lambda value: value is None)

    @field_validator("finish_reason")
    @classmethod
    def _validate_finish_reason(cls, value: str | None) -> str | None:
        return validate_finish_reason(value)

    @field_validator("router", mode="before")
    @classmethod
    def _read_router(cls, value: object) -> object:
        # WHY the record's own reader: one strict C5 rule set reads it wherever it is stored, and
        # its JSON reading takes a tuple field that strict Python validation would refuse.
        if value is None or isinstance(value, RouterDecision):
            return value
        if not isinstance(value, dict):
            raise ValueError("router is the completed router decision record")
        try:
            text = json.dumps(value, allow_nan=False)
        except (TypeError, ValueError):
            raise ValueError("router is not a JSON record") from None
        return parse_router_decision(text)

    @field_serializer("router")
    def _write_router(self, value: RouterDecision | None) -> dict[str, Any] | None:
        return None if value is None else value.document()

    @model_validator(mode="after")
    def _check_router_join(self) -> OperationOutput:
        # INVARIANT (C15): the record is its own JOIN's, and a JOIN is never a provider call.
        router = self.router
        if router is None:
            return self
        if self.operation_id != f"op_{router.router}":
            raise ValueError("a router record belongs to its own JOIN operation")
        if any(item is not None for item in (self.accounting, self.charges)):
            raise ValueError("a router JOIN carries no provider accounting")
        if any(item is not None for item in (self.combine, self.decision)):
            raise ValueError("a router JOIN is neither a combine step nor a Gate")
        return self


class CaseAttempt(_StrictWireModel):
    """One Attempt at a Case: what the Candidate answered that time, and its own grade.

    FEATURE (OME-1458): the SDK's ``CaseAttempt``, key for key. ``operations`` are this
    Attempt's cost records; under Attempts the Case carries none of its own, so every model
    call is billed exactly once. The outcome rules are a Case Result's, checked by the owning
    `CaseResult`, which knows the Case id.
    """

    attempt: int = Field(ge=1)
    status: CaseStatus
    output: str | None
    finish_reason: str | None
    refusal: str | None
    grade: CaseGrade | None
    failures: list[Failure]
    operations: list[OperationOutput] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class CorrectiveLoopOutcome(_StrictWireModel):
    """The final, benchmark-neutral execution outcome of one corrective Recipe."""

    schema_version: Literal["screamingface.corrective-execution.v1"] = Field(
        default="screamingface.corrective-execution.v1", alias="schema"
    )
    stop_reason: Literal["passed", "max_rounds"]
    rounds_executed: int = Field(ge=1)


class CandidateInvocation(_StrictWireModel):
    """One exact terminal Candidate outcome used inside Benchmark execution."""

    schema_version: Literal["screamingface.candidate-invocation.v1"] = Field(
        default="screamingface.candidate-invocation.v1", alias="schema"
    )
    status: CandidateInvocationStatus
    output: str
    finish_reason: str | None
    refusal: str | None
    execution: CorrectiveLoopOutcome | None
    # WHY: excluded when None so an unattributed Candidate envelope stays byte-identical to
    # the pre-OME-843 contract — the key exists only when the Engine attributed named operations.
    operations: list[OperationOutput] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # FEATURE (OME-1289 E4a): the expression's final node is a combine that abstained. Excluded
    # when False so every other envelope stays byte-identical (like `operations`).
    abstained: bool = Field(default=False, exclude_if=lambda value: not value)

    @field_validator("finish_reason")
    @classmethod
    def _validate_finish_reason(cls, value: str | None) -> str | None:
        return validate_finish_reason(value)

    @field_validator("refusal")
    @classmethod
    def _validate_refusal(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Candidate Invocation refusal must be non-empty text or null")
        return value

    @model_validator(mode="after")
    def _enforce_status(self) -> CandidateInvocation:
        if self.status == "completed" and self.refusal is not None:
            raise ValueError("a completed Candidate Invocation cannot carry refusal text")
        if self.status == "refused" and self.output:
            raise ValueError("a refused Candidate Invocation must carry an empty output")
        if self.abstained and (
            self.status != "completed" or self.output or self.refusal is not None
        ):
            raise ValueError("an abstained Candidate Invocation must be a completed empty answer")
        return self


def is_valid_corrective_execution(value: object) -> bool:
    """Whether a nullable value is one complete corrective execution envelope."""

    if value is None:
        return True
    try:
        validate_corrective_execution(value)
    except ValueError:
        return False
    return True


def validate_corrective_execution(value: object) -> CorrectiveLoopOutcome:
    """Decode the exact versioned envelope accepted at Engine wire boundaries."""

    if (
        not isinstance(value, Mapping)
        or set(value) != {"schema", "stop_reason", "rounds_executed"}
        or value.get("schema") != "screamingface.corrective-execution.v1"
    ):
        raise ValueError("corrective execution has an invalid shape or schema")
    return CorrectiveLoopOutcome.model_validate(value)


def _require_scored_case(case: CaseResult) -> None:
    # INVARIANT (OME-1037): a scored Case is either an answer that was graded or a
    # refusal that was graded — exactly one of output/refusal, never both or neither.
    if (
        case.grade is None
        or case.grade.score is None
        or (case.output is None) == (case.refusal is None)
        or case.failures
    ):
        raise ValueError(
            "a scored Case requires a numeric grade and exactly one of output and refusal, "
            "and cannot carry failures"
        )


def _require_case_attempts(case: CaseResult) -> None:
    """A Case's Attempts are numbered 1..N with N ≥ 2, carry its cost, and obey its rules.

    WHY N ≥ 2: one Attempt is spelled by absence, so a report has one shape per meaning.
    WHY no Case-level operations: each Attempt carries its own; a copy would bill twice.
    """

    assert case.attempts is not None
    numbers: list[int] = [attempt.attempt for attempt in case.attempts]
    if len(numbers) < 2 or numbers != list(range(1, len(numbers) + 1)):
        raise ValueError("Case attempts must be numbered 1..N with N of at least 2")
    if case.operations is not None:
        raise ValueError("a Case with attempts carries its operations on each attempt")
    for attempt in case.attempts:
        _require_case_outcome(
            CaseResult.model_construct(
                status=attempt.status,
                case_id=case.case_id,
                output=attempt.output,
                refusal=attempt.refusal,
                grade=attempt.grade,
                failures=attempt.failures,
            )
        )


def _require_case_outcome(case: CaseResult) -> None:
    """The scored-or-failed rules every Case Result, and every Attempt, obeys."""

    if any(failure.case_id != case.case_id for failure in case.failures):
        raise ValueError("every Case Failure must reference its own case_id")
    if case.status == "scored":
        _require_scored_case(case)
    else:
        _require_failed_case(case)


def _require_abstained_case(case: CaseResult) -> None:
    # INVARIANT (OME-1289): the mark and the Case must agree, so an impossible pairing fails
    # loudly here instead of publishing a report that contradicts itself.
    if (
        case.status != "scored"
        or case.grade is None
        or case.grade.score != 0.0
        or case.output != ""
        or case.refusal is not None
    ):
        raise ValueError("an abstained Case is a scored empty answer with score 0.0")


def _require_failed_case(case: CaseResult) -> None:
    if not case.failures or case.grade is not None and case.grade.score is not None:
        raise ValueError("a failed Case requires failures and no numeric grade")
    # INVARIANT (OME-1037): refusal text on a failed Case is evidence for its
    # provider_refusal failure; every other failed Case stays refusal-free.
    if case.refusal is not None and all(
        failure.code != "provider_refusal" for failure in case.failures
    ):
        raise ValueError("a failed Case carries refusal text only with a provider_refusal failure")


class CandidateResult(_StrictWireModel):
    """The Candidate result payload every Benchmark aggregate returns (`candidate-result.v1`,
    or `candidate-result.v2` when it carries Router data, C15).

    Mental model: this class IS the producer side of the wire contract. An aggregate
    that hand-builds the dict can silently drop a field the SDK renders from (that is
    how an all-pass run once displayed every case as INCORRECT); an aggregate that
    constructs this model cannot — a wrong shape fails in its own unit tests with a
    named validator error. Invariants enforced here, once, instead of as prose in
    three benchmarks:

    - top-level `coverage` is the exact fraction of selected Cases carrying a
      numeric Benchmark grade. Generic `metrics.coverage` is forbidden because
      Benchmarks had used it for incompatible meanings.
    - with any numeric Case grade, the Candidate publishes the Benchmark score
      over the selected Cases the declared failure policy counts (OME-1642) and may retain
      ungradeable failed Cases alongside it.
      Benchmark-specific metrics remain deliberately open.
    - with no numeric Case grade, `score is None`, `coverage == 0`, and
      `metrics == {}` — infrastructure failure never becomes a plausible zero.
    - `case_count` is EXACT: one entry per selected Case, scored or failed.

    Check-level MET/UNMET outcomes are pinned by ifeval's tests but not yet enforced
    here: draco's multi-run checks carry verdicts per judge pass and need a roll-up
    design before a single check-level outcome is honest (OME-773 follow-up).
    """

    model_config = ConfigDict(populate_by_name=True, extra="forbid", strict=True)

    schema_version: str = Field(default=CANDIDATE_RESULT_SCHEMA, alias="schema")
    benchmark_id: str
    benchmark_revision: str
    case_count: int = Field(ge=0)
    # WHY no lower bound: draco and ifeval scores live in [0, 1], but healthbench's
    # challenge metric is an UNCLIPPED mean over penalty-carrying rubrics — negative
    # scores are meaningful and rankable (clamping here would corrupt the metric).
    # Top-level coverage stays in [0, 1] regardless of a Benchmark's score range.
    score: float | None = Field(le=1.0)
    coverage: float = Field(ge=0.0, le=1.0)
    metrics: dict[str, Any]
    cases: list[CaseResult]
    failures: list[Failure]
    # FEATURE: the Benchmark-level refusal-rate mark (OME-1400). The run result carries it so a
    # replayed report — which reads nothing else — can show it.
    # INVARIANT: absent unless true. The SDK refuses unknown keys here, so emitting `false`
    # for every Benchmark would break every SDK that predates the mark.
    inverted_grade: bool = Field(default=False, exclude_if=lambda value: not value)
    # FEATURE (OME-1268): the Benchmark's Named Scores for this Candidate — each the mean of
    # its column over the Cases the failure policy counts, headline first; `score` IS the headline.
    # INVARIANT: absent unless set, for the same reason as the mark above.
    scores: dict[str, float | None] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    # FEATURE (C15): each prepared Router's definition `D` this result ran, as binding-sorted
    # `{binding, revision, definition}` rows, so a stored result rebuilds without its source.
    # INVARIANT: absent unless set, as above; when present, 1-256 rows, each `D` kept exactly as
    # read, so its revision recomputes from the stored bytes.
    router_definitions: list[dict[str, Any]] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )

    @field_validator("score", mode="before")
    @classmethod
    def _validate_score(cls, value: object) -> object:
        return _finite_score(value)

    @field_validator("scores", mode="before")
    @classmethod
    def _validate_scores(cls, value: object) -> object:
        return _named_scores(value)

    @field_validator("router_definitions", mode="before")
    @classmethod
    def _read_router_definitions(cls, value: object) -> object:
        # WHY before: a present list is read whole, so an explicit `[]` or `null` is refused
        # instead of meaning "no prepared Router", which only absence means.
        return read_definition_rows(value)

    @model_validator(mode="after")
    def _enforce_result_contract(self) -> CandidateResult:
        keyed, records = router_content(self.cases)
        defined = bool(self.router_definitions)
        check_result_partition(
            self.schema_version, keyed=keyed or defined, data=defined or bool(records)
        )
        if self.case_count != len(self.cases):
            raise ValueError("case_count must equal the number of retained cases")
        case_ids = [case.case_id for case in self.cases]
        if len(case_ids) != len(set(case_ids)):
            raise ValueError("CandidateResult cannot contain duplicate case_id values")
        if any(failure.case_id is not None for failure in self.failures):
            raise ValueError("a Candidate-level Failure cannot claim a case_id")
        _candidate_outcome(self)
        check_record_revisions(self.router_definitions, records)
        return self

    def as_payload(self) -> dict[str, Any]:
        """The wire dict — key names, order, and values as its `schema` expects."""

        return self.model_dump(by_alias=True)


def router_content(
    cases: Iterable[CaseResult],
) -> tuple[bool, tuple[tuple[str, str | None], ...]]:
    """Whether ``cases`` carry an operation ``router`` key, and each record's pair (C15).

    The pair is the record's ``(router, revision)``, as ``check_record_revisions`` reads it.
    INVARIANT: a key is present when the operation was given one, ``null`` included: an explicit
    ``router=None`` is in ``model_fields_set`` however the operation was read or copied.
    WHY each owner: a Case with Attempts keeps its operations on each Attempt only.
    """

    keyed = False
    records: list[tuple[str, str | None]] = []
    for case in cases:
        for owner in (case, *(case.attempts or ())):
            for operation in owner.operations or ():
                keyed = keyed or "router" in operation.model_fields_set
                if operation.router is not None:
                    records.append((operation.router.router, operation.router.revision))
    return keyed, tuple(records)


def check_result_partition(schema: str, *, keyed: bool, data: bool) -> None:
    """Refuse a Candidate result whose ``schema`` does not match its Router content (C15).

    ``keyed``: the result carries a Router key, a top-level ``router_definitions`` or an
    operation ``router``, ``null`` included. ``data``: it carries Router data, a non-empty
    ``router_definitions`` or a non-null operation ``router``.
    INVARIANT: the Client's reader gives the same verdict; only the top-level ``schema`` selects
    the contract, and nothing here derives it.

    Raises:
        ValueError: v1 with a Router key, v2 with no Router data, or any other ``schema``.
    """

    if schema == CANDIDATE_RESULT_SCHEMA:
        if keyed:
            raise ValueError("a candidate-result.v1 result carries no Router key")
    elif schema == CANDIDATE_RESULT_SCHEMA_V2:
        if not data:
            raise ValueError("a candidate-result.v2 result carries Router data")
    else:
        raise ValueError(
            f"CandidateResult schema must be {CANDIDATE_RESULT_SCHEMA!r} "
            f"or {CANDIDATE_RESULT_SCHEMA_V2!r}"
        )


def candidate_coverage(cases: Sequence[CaseResult], case_count: int) -> float:
    """The exact fraction of selected Cases carrying a numeric Benchmark grade.

    The ONE copy of the coverage formula: `finalize_candidate_result` produces with it
    and `_candidate_outcome` validates against it, so producer and validator cannot
    drift (they used to be two hand-synchronized `round(..., 4)` expressions).
    """

    gradeable = sum(1 for case in cases if case.grade is not None and case.grade.score is not None)
    return round(gradeable / case_count, 4) if case_count else 0.0


def _candidate_outcome(result: CandidateResult) -> None:
    if "coverage" in result.metrics:
        raise ValueError("metrics.coverage is replaced by top-level coverage")
    gradeable = [
        case for case in result.cases if case.grade is not None and case.grade.score is not None
    ]
    expected_coverage = candidate_coverage(result.cases, result.case_count)
    if result.coverage != expected_coverage:
        raise ValueError(
            f"coverage must equal numeric Case grades / selected Cases ({expected_coverage})"
        )
    if result.score is None:
        _unscored_candidate_outcome(result, gradeable)
        return
    if not gradeable:
        raise ValueError("a scored Candidate requires at least one numeric Case grade")


def _unscored_candidate_outcome(result: CandidateResult, gradeable: Sequence[CaseResult]) -> None:
    """An unscored Candidate publishes no number at all, and says why it has none."""

    if result.metrics:
        raise ValueError("a failed or unscored Candidate cannot contain metrics")
    if result.scores:
        # INVARIANT: like metrics — an infrastructure failure never becomes a plausible
        # number in any Named Score column.
        raise ValueError("a failed or unscored Candidate cannot contain scores")
    if gradeable:
        raise ValueError("an unscored Candidate cannot contain a numeric Case grade")
    if not result.failures and all(case.status == "scored" for case in result.cases):
        raise ValueError("an unscored Candidate must be explained by a non-scored Case or Failure")


def validate_case_id(value: CaseId | None, *, optional: bool = False) -> CaseId | None:
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, int | str):
        raise ValueError("case_id must be a non-boolean integer or non-blank string")
    if isinstance(value, str) and not value.strip():
        raise ValueError("case_id must be a non-boolean integer or non-blank string")
    return value


def validate_finish_reason(value: object) -> str | None:
    """Preserve any non-blank provider finish reason without freezing its vocabulary."""

    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError("finish_reason must be non-empty provider text or null")
    return value


def _json_value(value: object) -> object:
    if not _is_json_value(value):
        raise ValueError("open wire fields must contain JSON values")
    return value


def _is_json_value(value: object) -> bool:
    value_type = type(value)
    valid = value is None or value_type in {str, bool, int}
    if value_type is float:
        valid = math.isfinite(cast(float, value))
    elif value_type is list:
        valid = all(_is_json_value(item) for item in cast(list[object], value))
    elif value_type is dict:
        valid = all(
            type(key) is str and _is_json_value(item)
            for key, item in cast(dict[object, object], value).items()
        )
    return valid


def _finite_score(value: object) -> object:
    if isinstance(value, bool):
        raise ValueError("score must be a finite number or null")
    if isinstance(value, int | float) and not math.isfinite(value):
        raise ValueError("score must be a finite number or null")
    return value


def _named_scores(value: object) -> object:
    """Named Scores: non-blank names, each value a finite number or null (a scorer that
    could not grade); the key SET is the row's business, checked where the row is known."""

    if not isinstance(value, Mapping):
        raise ValueError("scores must be a mapping of score name to finite number or null")
    for name, item in value.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("scores must be keyed by a non-empty score name")
        if isinstance(item, bool) or (isinstance(item, int | float) and not math.isfinite(item)):
            raise ValueError(f"score {name!r} must be a finite number or null")
    return value


def validate_candidate_outcome(
    answer: object,
    output: object,
    refusal: object,
    *,
    status: CandidateInvocationStatus,
    benchmark: str,
) -> None:
    """Validate the evaluator-text/output/refusal triple every benchmark record binds.

    The ONE copy of the outcome-triple invariant (it used to live byte-identically in
    draco and healthbench records, with a drifted third variant in ifeval): the answer
    is the evaluator text, exactly one of output/refusal is carried, and the answer
    equals whichever one is present. `benchmark` only labels the error messages.
    """

    if not isinstance(answer, str):
        raise ValueError(f"{benchmark} Candidate answer must be text")
    if status == "completed":
        if not isinstance(output, str) or refusal is not None or answer != output:
            raise ValueError(
                f"{benchmark} completed Candidate must carry its exact evaluator text as output"
            )
        return
    if status != "refused":
        raise ValueError(f"{benchmark} Candidate status must be completed or refused")
    if output is not None:
        raise ValueError(f"{benchmark} refused Candidate cannot carry output")
    if refusal is not None and (not isinstance(refusal, str) or not refusal.strip()):
        raise ValueError(f"{benchmark} Candidate refusal must be non-empty text or null")
    if answer != (refusal or ""):
        raise ValueError(f"{benchmark} Candidate refusal must equal its evaluator text")


def encode_candidate_invocation(
    output: str,
    finish_reason: str | None,
    refusal: str | None,
    execution: CorrectiveLoopOutcome | None = None,
    *,
    status: CandidateInvocationStatus | None = None,
    operations: Sequence[OperationOutput] | None = None,
    abstained: bool = False,
) -> str:
    """Encode one Candidate answer without discarding its provider-originated outcome."""

    invocation = CandidateInvocation(
        status=status or ("refused" if refusal is not None else "completed"),
        output=output,
        finish_reason=finish_reason,
        refusal=refusal,
        execution=execution,
        operations=None if operations is None else list(operations),
        abstained=abstained,
    )
    return json.dumps(
        invocation.model_dump(by_alias=True),
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _require_invocation_shape(decoded: Mapping[str, object]) -> None:
    # WHY: `operations` (OME-843) and `abstained` (OME-1289) are the two optional keys — their
    # absence keeps the legacy shape valid, and no other deviation is tolerated.
    if set(decoded) - {"operations", "abstained"} != {
        "schema",
        "status",
        "output",
        "finish_reason",
        "refusal",
        "execution",
    }:
        raise ValueError("Candidate Invocation result has an invalid shape")
    # WHY: one encoding only — the key is written when true and never as false.
    if decoded.get("abstained", True) is not True:
        raise ValueError("Candidate Invocation result has an invalid shape")


class _Written(NamedTuple):
    """A JSON object as every key/value pair it was written with, repeated keys included."""

    pairs: list[tuple[str, Any]]


def _names_a_router(value: str) -> bool:
    """Whether any copy of a top-level operation record carries a `router` field.

    WHY every copy: a repeated key keeps only its last value, so a Router written in a dropped
    copy of `operations` or of one operation's fields would otherwise go unseen.
    """

    root = json.loads(value, object_pairs_hook=_Written)
    return isinstance(root, _Written) and any(
        key == "router"
        for name, operations in root.pairs
        if name == "operations" and isinstance(operations, list)
        for operation in cast("list[object]", operations)
        if isinstance(operation, _Written)
        for key, _ in operation.pairs
    )


def decode_candidate_invocation_record(value: str) -> CandidateInvocation:
    """Decode the exact Candidate Invocation envelope once into a typed value."""

    keys: set[str] = set()

    def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        keys.update(key for key, _ in pairs)
        return dict(pairs)

    try:
        decoded = json.loads(value, object_pairs_hook=_pairs)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Candidate Invocation result is not JSON: {exc}") from None
    # WHY scoped (C15): no writer before the Router wrote an operation's `router` field, so every
    # legacy envelope keeps its decoding, an authored map named `router` included; one whose
    # operation names a Router, in any copy, is strict JSON throughout.
    if "router" in keys and _names_a_router(value):
        try:
            strict_json(value)
        except ValueError:
            raise ValueError("Candidate Invocation result is not strict JSON") from None
    if not isinstance(decoded, Mapping) or decoded.get("schema") != CANDIDATE_INVOCATION_SCHEMA:
        raise ValueError("Candidate Invocation result has an unsupported schema")
    _require_invocation_shape(decoded)
    if decoded["execution"] is not None:
        validate_corrective_execution(decoded["execution"])
    try:
        return CandidateInvocation.model_validate(decoded)
    except ValueError as exc:
        raise ValueError(f"Candidate Invocation result is invalid: {exc}") from None


def decode_candidate_invocation(value: str) -> tuple[str, str | None, str | None]:
    """Decode and validate the internal value returned by the Candidate adapter."""

    decoded = decode_candidate_invocation_record(value)
    return decoded.output, decoded.finish_reason, decoded.refusal


def decode_loop_outcome(value: str) -> CorrectiveLoopOutcome | None:
    """Decode the optional execution provenance carried by a Candidate Invocation."""

    return decode_candidate_invocation_record(value).execution


__all__ = [
    "CANDIDATE_BINDING",
    "CANDIDATE_INPUT_SCHEMA",
    "CANDIDATE_INPUT_V2_SCHEMA",
    "CANDIDATE_INVOCATION_SCHEMA",
    "CANDIDATE_MESSAGE_ROLES",
    "CANDIDATE_RESULT_SCHEMA",
    "CANDIDATE_RESULT_SCHEMA_V2",
    "CANDIDATE_ROUTE",
    "CandidateInvocation",
    "CandidateInvocationStatus",
    "CaseId",
    "CaseGrade",
    "CaseAttempt",
    "CaseResult",
    "CandidateResult",
    "CorrectiveLoopOutcome",
    "OperationOutput",
    "OperationAccounting",
    "OperationCache",
    "OperationUsage",
    "Check",
    "Evidence",
    "EvidenceProducer",
    "Failure",
    "candidate_coverage",
    "check_result_partition",
    "decode_loop_outcome",
    "decode_candidate_invocation",
    "decode_candidate_invocation_record",
    "encode_candidate_invocation",
    "is_valid_corrective_execution",
    "router_content",
    "validate_candidate_outcome",
    "validate_corrective_execution",
    "validate_case_id",
    "validate_finish_reason",
]
