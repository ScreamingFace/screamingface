"""The typed `sf.RouterAnswer` of one strictly decoded `router-answer.v1` envelope (C13).

FEATURE: the inline Router entry (C13, Unit 6). The private decoder has checked the envelope
against its C5 record; this projects it into the public value types.

INVARIANT (C13): every routing field comes from the envelope (its C5 record), never from the
authored Router; a `failed` envelope is `RouterExecutionError` with the envelope's own billing
evidence. ``run_id`` is passed in, never derived: a call that registered no Run passes None.
INVARIANT: the capture fields are passed in already checked; the answer and the Router
failure carry the same three values.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, cast

from screamingface._evaluation.capture_metadata import NO_CAPTURE, CaptureFields
from screamingface.classification import LabelScore
from screamingface.errors import RouterExecutionError
from screamingface.routing import (
    RouterAnswer,
    RouterDecisionPolicy,
    RouterQuorum,
    RouterScoreEvidence,
    RouterSelectorEvidence,
    RouterSynthesis,
)

if TYPE_CHECKING:
    from screamingface._engine.router_answer import DecodedRouterAnswer


def router_answer(
    decoded: DecodedRouterAnswer, run_id: str | None, capture: CaptureFields = NO_CAPTURE
) -> RouterAnswer:
    """``decoded`` as `sf.RouterAnswer`; raises a failed envelope as `RouterExecutionError`."""

    failure = decoded.failure
    if failure is not None:
        raise RouterExecutionError(
            f"The sf.Router failed in its {failure.phase} step ({failure.code})",
            phase=failure.phase,
            code=failure.code,
            run_id=run_id,
            may_have_billed=failure.may_have_billed,
            pinned_cache=capture.pinned_cache,
            capture_status=capture.capture_status,
            capture_partial_reasons=capture.capture_partial_reasons,
        )
    record = cast("Mapping[str, Any]", decoded.decision)
    policy = record["policy"]
    # WHY the casts: the decoder has already checked each value against C5.
    return RouterAnswer(
        status=cast(Any, decoded.status),
        answer=decoded.answer,
        abstain_reason=decoded.abstain_reason,
        route=cast(Any, decoded.route),
        selected=decoded.selected,
        selected_model=decoded.selected_model,
        evidence=_evidence(record["evidence"]),
        policy=RouterDecisionPolicy(match=policy["match"], select=policy["select"]),
        reason=record["reason"],
        quorum=_quorum(record["quorum"]),
        synthesis=_synthesis(record["synthesis"]),
        revision=record["revision"],
        revision_scheme=record["revision_scheme"],
        run_id=run_id,
        pinned_cache=capture.pinned_cache,
        capture_status=capture.capture_status,
        capture_partial_reasons=capture.capture_partial_reasons,
    )


def _evidence(evidence: Mapping[str, Any]) -> RouterScoreEvidence | RouterSelectorEvidence:
    if evidence["source"] == "scoring":
        return RouterScoreEvidence(
            model=evidence["model"],
            contract=evidence["contract"],
            scores=tuple(
                LabelScore(row["label"], float(row["score"])) for row in evidence["scores"]
            ),
        )
    return RouterSelectorEvidence(
        source=evidence["source"],
        labels=tuple(evidence["labels"]),
        unknown=tuple(evidence["unknown"]),
        parse=evidence["parse"],
    )


def _quorum(quorum: Mapping[str, Any] | None) -> RouterQuorum | None:
    if quorum is None:
        return None
    return RouterQuorum(
        floor=quorum["floor"], selected=quorum["selected"], answered=quorum["answered"]
    )


def _synthesis(synthesis: Mapping[str, Any] | None) -> RouterSynthesis | None:
    if synthesis is None:
        return None
    return RouterSynthesis(
        kind=synthesis["kind"], status=synthesis["status"], reason=synthesis["reason"]
    )


__all__ = ["router_answer"]
