"""Checked Vote synthesis: the combine call's claim, its receipt and JOIN's reading (Router C4/C5).

FEATURE: Router Recipe extension, the standalone Vote slice (`select="all"`, an `sf.Vote`
synthesizer, a numeric quorum, no default).
STORY: as a benchmark reader, a Vote Router's record says what its combine call did: answered,
abstained with the evidence's reason, or failed with the combine error's code.

WHY a module of its own: the combine route adapter (`world/combine.py`) claims through it, and
JOIN reads through it, so both sides of the C4 consumption proof share one set of checks. It reuses
the Model guard's proof and admission reads (`world/router_synthesis.py`) unchanged.
INVARIANT (C4): a marked or reserved combine call is checked and claimed synchronously, before
the combine core runs and before any outcome, evidence or receipt is recorded.
INVARIANT (C4): the consumer kind is the admitted one: the guard runs no intent whose reducer is
not ``vote``, and JOIN publishes no answer or abstention from evidence of another reducer.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from screamingface_engine.benchmarks.failure_classes import benchmark_contract_error
from screamingface_engine.combine.endpoint import COMBINE_ROUTE, MAX_SPEC_BYTES
from screamingface_engine.combine.evidence import CombineEvidence
from screamingface_engine.combine.ports import SpecInvalid, utf8_exceeds
from screamingface_engine.combine.spec import parse_spec
from screamingface_engine.operation_calls import latest_attempt_fact, latest_operation_call
from screamingface_engine.operation_provenance import (
    CallOutcome,
    ProvenanceConflict,
    SynthesisClaim,
    SynthesisReceipt,
    claim_synthesis,
    consume_synthesis,
    synthesis_reservation,
)
from screamingface_engine.router_vocabulary import strict_json
from screamingface_engine.world.router_evidence import RowFailure, bounded_code, read_error_row
from screamingface_engine.world.router_floor import FloorProof
from screamingface_engine.world.router_provenance import url4_row
from screamingface_engine.world.router_synthesis import (
    MAX_SYNTHESIS_CONTEXT_BYTES,
    ROUTER_FLOOR_PARAM,
    _admission,
    _proof,
    _refusal,
)

VoteStatus = Literal["answered", "abstained", "failed"]
_MARKED = frozenset({"binding", ROUTER_FLOOR_PARAM})


@dataclass(frozen=True, slots=True)
class CheckedVoteSynthesis:
    """A claimed Vote call: the combine core gets ``egress_params``, the record keeps the source."""

    egress_params: dict[str, str]
    claim: SynthesisClaim


@dataclass(frozen=True, slots=True)
class VoteReading:
    """JOIN's reading of one consumed Vote synthesis."""

    text: str
    status: VoteStatus
    synthesis: dict[str, object]
    failure: tuple[str, bool] | None = None


def check_vote_synthesis(
    params: Mapping[str, str], context: str, intent: str
) -> CheckedVoteSynthesis | None:
    """Check and claim a marked or reserved combine call; None leaves it an ordinary call.

    Raises:
        ResolutionError: permanent `benchmark_contract_error` before any effect: a marker without
            its exact live Vote reservation (or a reserved binding without its marker, or with
            `phase`), an intent that is not a Vote spec, no FLOOR proof, a context that is not the
            checked input, or a second claim.
    """
    binding, router = params.get("binding"), params.get(ROUTER_FLOOR_PARAM)
    reservation = synthesis_reservation(binding) if isinstance(binding, str) else None
    if router is None and reservation is None:
        return None
    if (
        not isinstance(binding, str)
        or not isinstance(router, str)
        or params.keys() != _MARKED
        or reservation is None
        or (reservation.router, reservation.binding) != (router, binding)
        or (reservation.kind, reservation.model) != ("vote", COMBINE_ROUTE)
    ):
        raise _refusal("a combine call without its exact marker and live Vote reservation")
    _check_consumer(intent)
    proof = _proof(router)
    _check_context(context, _admission(router).question, proof)
    try:
        claim = claim_synthesis(reservation, proof)
    except ProvenanceConflict as conflict:
        raise _refusal(str(conflict)) from None
    return CheckedVoteSynthesis({"binding": binding}, claim)


def _check_consumer(intent: str) -> None:
    """The intent is a combine spec whose executable reducer is the admitted Vote (C4 step 2).

    WHY the core's own cap and parser: the guard then reads the reducer the core would run. Only a
    checked call pays this parse; an ordinary combine call never reaches it.
    INVARIANT: fail closed: an intent over the cap or not a spec has no provable consumer kind.
    """
    try:
        reducer = None if utf8_exceeds(intent, MAX_SPEC_BYTES) else parse_spec(intent).reducer
    except SpecInvalid:
        reducer = None
    if reducer != "vote":
        raise _refusal("the combine intent is not the admitted Vote consumer")


def _check_context(context: str, question: str, proof: FloorProof) -> None:
    """The context is strict JSON with exactly the accepted question and FLOOR's returned panel."""
    try:
        encoded = context.encode("utf-8")
        accepted = question.encode("utf-8")
    except UnicodeEncodeError:
        raise _refusal("the context is not strict UTF-8") from None
    if len(encoded) > MAX_SYNTHESIS_CONTEXT_BYTES:
        raise _refusal("the context exceeds the Router synthesis bound")
    try:
        document = strict_json(context)
    except ValueError:
        raise _refusal("the context is not strict JSON") from None
    if (
        not isinstance(document, dict)
        or document.keys() != {"input", "panel"}
        or not all(isinstance(value, str) for value in document.values())
    ):
        raise _refusal("the context is exactly two strings, input and panel")
    try:
        input_bytes, panel = document["input"].encode("utf-8"), document["panel"].encode("utf-8")
    except UnicodeEncodeError:
        raise _refusal("the context fields are not strict UTF-8") from None
    if input_bytes != accepted:
        raise _refusal("input is not the accepted question")
    if len(panel) != proof.byte_len or hashlib.sha256(panel).hexdigest() != proof.sha256:
        raise _refusal("panel is not the panel FLOOR returned")


def finish_vote_synthesis(
    checked: CheckedVoteSynthesis, outcome: CallOutcome, evidence: CombineEvidence | None
) -> None:
    """Consume the claim: the receipt links the recorded outcome and an answer's evidence."""
    try:
        consume_synthesis(checked.claim, outcome, evidence)
    except ProvenanceConflict as conflict:
        raise _refusal(str(conflict)) from None


def read_vote(
    row: str, router: str, outcome: CallOutcome, receipt: SynthesisReceipt
) -> VoteReading:
    """JOIN's Vote synthesis, when the row, the outcome, the receipt and the evidence agree.

    The evidence decides (C10): ``answered`` stays answered also for ``""``; ``abstain`` makes the
    Router abstain with its reason; a failed outcome fails at synthesize with its code, permanent.

    Raises:
        ResolutionError: `benchmark_contract_error` when any of them disagrees.
    """
    reservation = receipt.claim.reservation
    if (
        outcome.path != COMBINE_ROUTE
        or (reservation.kind, reservation.model) != ("vote", COMBINE_ROUTE)
        or latest_attempt_fact(outcome.binding) is not None
    ):
        raise _join_error("a Vote synthesis is not its combine call")
    if outcome.status == "failed":
        return _failed(row, outcome, receipt)
    evidence = _evidence(router, outcome)
    if (
        outcome.status != "answered"
        or receipt.evidence is not evidence
        or url4_row(outcome.output) != row
    ):
        raise _join_error("a Vote answer is not its combine call's evidence")
    result = evidence.result
    if result.status == "abstain":
        return VoteReading("", "abstained", _synthesis("abstained", reason=result.reason))
    return VoteReading(outcome.output, "answered", _synthesis("answered"))


def _failed(row: str, outcome: CallOutcome, receipt: SynthesisReceipt) -> VoteReading:
    failure = RowFailure(bounded_code(outcome.code), permanent=outcome.permanent is not False)
    if receipt.evidence is not None or read_error_row(row) != failure:
        raise _join_error("a Vote failure row is not its combine call's failure")
    synthesis = _synthesis("failed", code=failure.code)
    return VoteReading("", "failed", synthesis, (failure.code, failure.permanent))


def _evidence(router: str, outcome: CallOutcome) -> CombineEvidence:
    """The evidence the claimed combine call recorded in this scope, under its source params."""
    wanted = ("binding", outcome.binding)
    call = latest_operation_call(lambda found: found.combine is not None and wanted in found.params)
    if (
        call is None
        or call.combine is None
        or call.path != COMBINE_ROUTE
        or (ROUTER_FLOOR_PARAM, router) not in call.params
        or call.output != outcome.output
    ):
        raise _join_error("a Vote answer has no combine evidence of its own call")
    if call.combine.reducer != "vote":
        raise _join_error("a Vote answer's combine evidence ran another reducer")
    return call.combine


def _synthesis(
    status: VoteStatus, *, reason: str | None = None, code: str | None = None
) -> dict[str, object]:
    return {"kind": "vote", "status": status, "reason": reason, "code": code}


def _join_error(detail: str):
    return benchmark_contract_error(f"router join: {detail}")


__all__ = [
    "CheckedVoteSynthesis",
    "VoteReading",
    "VoteStatus",
    "check_vote_synthesis",
    "finish_vote_synthesis",
    "read_vote",
]
