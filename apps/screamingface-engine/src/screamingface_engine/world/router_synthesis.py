"""Checked Model-synthesizer input, one-use claim and terminal receipt (Router C4/C5)."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from screamingface_engine.benchmarks.failure_classes import benchmark_contract_error
from screamingface_engine.operation_provenance import (
    CallOutcome,
    ProvenanceConflict,
    SynthesisClaim,
    SynthesisReservation,
    claim_synthesis,
    consume_synthesis,
    recorded_step,
    step_payload,
    synthesis_claim_live,
    synthesis_reservation,
)
from screamingface_engine.router_vocabulary import strict_json
from screamingface_engine.world.models.registry import decode_route_id
from screamingface_engine.world.router_floor import FloorProof
from screamingface_engine.world.router_steps import Accepted

ROUTER_FLOOR_PARAM = "router_floor"
MAX_SYNTHESIS_CONTEXT_BYTES = 12 * 1024 * 1024 + 65_536


@dataclass(frozen=True, slots=True)
class CheckedModelSynthesis:
    path: str
    context: str
    intent: str
    source_params: dict[str, str]
    attachments: tuple[Any, ...]
    egress_params: dict[str, str]
    claim: SynthesisClaim


def check_model_synthesis(
    path: str,
    context: str,
    intent: str,
    params: Mapping[str, str],
    attachments: tuple[Any, ...],
) -> CheckedModelSynthesis | None:
    """Synchronously validate and claim a marked/reserved Model call before any effect."""
    source_params = dict(params)
    selected = _reservation(path, source_params)
    if selected is None:
        return None
    router, reservation = selected
    proof = _proof(router)
    admission = _admission(router)
    _check_context(context, admission.question, proof)
    try:
        claim = claim_synthesis(reservation, proof)
    except ProvenanceConflict as conflict:
        raise _refusal(str(conflict)) from None
    egress = dict(source_params)
    egress.pop(ROUTER_FLOOR_PARAM)
    return CheckedModelSynthesis(
        path,
        context,
        intent,
        source_params,
        tuple(attachments),
        egress,
        claim,
    )


def _reservation(path: str, params: dict[str, str]) -> tuple[str, SynthesisReservation] | None:
    binding, router = params.get("binding"), params.get(ROUTER_FLOOR_PARAM)
    reservation = synthesis_reservation(binding) if isinstance(binding, str) else None
    if router is None and reservation is None:
        return None
    if (
        not isinstance(binding, str)
        or not isinstance(router, str)
        or reservation is None
        or reservation.router != router
        or reservation.binding != binding
        or reservation.kind != "model"
        or reservation.model != decode_route_id(path.removeprefix("/"))
    ):
        raise _refusal("a marker without its exact live Model reservation")
    return router, reservation


def _proof(router: str) -> FloorProof:
    proof_text = recorded_step("floor", router)
    proof = None if proof_text is None else step_payload("floor", router, proof_text)
    if not isinstance(proof, FloorProof):
        raise _refusal("the occurrence has no successful FLOOR proof")
    return proof


def _admission(router: str) -> Accepted:
    text = recorded_step("admit", router)
    admission = None if text is None else step_payload("admit", router, text)
    if not isinstance(admission, Accepted):
        raise _refusal("the occurrence has no accepted ADMIT result")
    return admission


def _check_context(context: str, accepted_question: str, proof: FloorProof) -> None:
    try:
        encoded = context.encode("utf-8")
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
        or set(document) != {"input", "outputs"}
        or not all(isinstance(value, str) for value in document.values())
    ):
        raise _refusal("the context is exactly two strings, input and outputs")
    input_text, outputs = document["input"], document["outputs"]
    try:
        input_bytes = input_text.encode("utf-8")
        output_bytes = outputs.encode("utf-8")
        accepted_bytes = accepted_question.encode("utf-8")
    except UnicodeEncodeError:
        raise _refusal("the context fields are not strict UTF-8") from None
    if input_bytes != accepted_bytes:
        raise _refusal("input is not the accepted question")
    if (
        len(output_bytes) != proof.byte_len
        or hashlib.sha256(output_bytes).hexdigest() != proof.sha256
    ):
        raise _refusal("outputs is not the panel FLOOR returned")


def require_live_synthesis(checked: CheckedModelSynthesis) -> None:
    if not synthesis_claim_live(checked.claim):
        raise _refusal("the synthesis scope ended during request preparation")


def finish_model_synthesis(checked: CheckedModelSynthesis, outcome: CallOutcome) -> None:
    try:
        consume_synthesis(checked.claim, outcome)
    except ProvenanceConflict as conflict:
        raise _refusal(str(conflict)) from None


def _refusal(detail: str):
    return benchmark_contract_error(f"router synthesis input: {detail}")


__all__ = [
    "MAX_SYNTHESIS_CONTEXT_BYTES",
    "ROUTER_FLOOR_PARAM",
    "CheckedModelSynthesis",
    "check_model_synthesis",
    "finish_model_synthesis",
    "require_live_synthesis",
]
