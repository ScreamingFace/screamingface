"""Internal evidence for one operation-capture scope (Router contracts C4 and C8).

The channel keeps attempt facts, terminal call outcomes, typed Router step documents and one-use
subset synthesis reservations/receipts. None enters an operation projection or public wire field.
Facts/outcomes reach every active scope; step and synthesis evidence stays in the innermost scope.
Every entry is single-assignment, and a duplicate outcome makes that binding ambiguous.

INVARIANT: an ended scope is a hard cut. A late task reads and writes neither it nor an enclosing
scope, so no late Router step or synthesis receipt can acquire authority.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Literal, Protocol

Step = Literal["admit", "decide", "floor"]
"""A Router step that records its document for later steps to prove against."""
RouterStep = Literal["admit", "classify", "decide", "floor", "join"]
"""A Router step that runs at most once per binding and scope."""
CallStatus = Literal["answered", "failed", "cancelled"]


@dataclass(frozen=True, slots=True)
class AttemptFact:
    """What the HTTP attempts of one bound logical model call did (C8); counters only.

    INVARIANT: ``upstream_attempts`` is ``None`` when unknown, never zero; ``possibly_billed`` is
    false only when every Engine attempt is known to have reached no provider.
    """

    binding: str
    status: Literal["answered", "failed"]
    code: str | None
    engine_attempts: int
    upstream_attempts: int | None
    possibly_billed: bool

    def document(self) -> dict[str, object]:
        """The C8 attempt-fact shape."""
        return {
            "binding": self.binding,
            "status": self.status,
            "code": self.code,
            "engine_attempts": self.engine_attempts,
            "upstream_attempts": self.upstream_attempts,
            "possibly_billed": self.possibly_billed,
        }


@dataclass(frozen=True, slots=True)
class CallOutcome:
    """How one bound logical call ended at its operation boundary.

    ``output`` is what the call returned: the reply of an answered call, a scoring
    classification's failure document, ``""`` for a failed model call. ``code`` and ``permanent``
    are what a failure carried to its url4 error row (``None`` when it carried none), so the row
    can be checked against them. A cancelled call (a control-plane ending) left no row at all.
    """

    binding: str
    path: str
    status: CallStatus
    output: str = ""
    code: str | None = None
    permanent: bool | None = None
    engine_entered_attempt: bool | None = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class SynthesisReservation:
    router: str
    binding: str
    kind: Literal["model", "vote"]
    model: str  # The admitted Model route, or the combine route for a Vote.


@dataclass(frozen=True, slots=True)
class SynthesisClaim:
    channel: _Channel = field(repr=False, compare=False)
    reservation: SynthesisReservation
    proof: object


@dataclass(frozen=True, slots=True)
class SynthesisReceipt:
    claim: SynthesisClaim
    outcome: CallOutcome
    evidence: object = None  # A Vote's recorded CombineEvidence, the very object; else None.


class ProvenanceConflict(ValueError):
    """Evidence written twice: a Router step document, or the outcome of one bound call."""


@dataclass(frozen=True, slots=True)
class _Recorded:
    """One step document: its canonical text and the typed value its step validated it as."""

    canonical: str
    value: object


@dataclass(slots=True)
class _Channel:
    facts: list[AttemptFact] = field(default_factory=list[AttemptFact])
    calls: dict[str, CallOutcome] = field(default_factory=dict[str, CallOutcome])
    ambiguous: set[str] = field(default_factory=set[str])
    steps: dict[tuple[Step, str], _Recorded] = field(
        default_factory=dict[tuple[Step, str], _Recorded]
    )
    claimed: set[tuple[RouterStep, str]] = field(default_factory=set[tuple[RouterStep, str]])
    reservations: dict[str, SynthesisReservation] = field(
        default_factory=dict[str, SynthesisReservation]
    )
    synthesis_claimed: set[str] = field(default_factory=set[str])
    receipts: dict[str, SynthesisReceipt] = field(default_factory=dict[str, SynthesisReceipt])
    ended: bool = False


_channels: contextvars.ContextVar[tuple[_Channel, ...]] = contextvars.ContextVar(
    "screamingface_engine_operation_provenance", default=()
)


@contextmanager
def open_provenance(*, isolated: bool) -> Iterator[None]:
    """Open this capture scope's channel; `capture_operation_calls` calls it, isolated alike."""
    channel = _Channel()
    token = _channels.set((channel,) if isolated else (*_channels.get(), channel))
    try:
        yield
    finally:
        channel.ended = True
        _channels.reset(token)


class _Ends(Protocol):
    ended: bool


def live_scopes[S: _Ends](scopes: tuple[S, ...]) -> tuple[S, ...]:
    """The scopes this task may read and write: only those inside the innermost ended scope.

    WHY a cut and not a filter: a task that outlived the scope it started in is late for that scope
    and for every scope enclosing it, none of which awaits its work; only a scope it opened itself
    afterwards (inside the ended one) still runs for it. The operation-call recorders cut alike.
    """
    for index in range(len(scopes) - 1, -1, -1):
        if scopes[index].ended:
            return scopes[index + 1 :]
    return scopes


def _active() -> tuple[_Channel, ...]:
    return live_scopes(_channels.get())


def provenance_open() -> bool:
    """Whether a capture scope is active, so a Router step can record and verify."""
    return bool(_active())


# --- attempt facts (C8) ---------------------------------------------------------------------------


def record_attempt_fact(fact: AttemptFact) -> None:
    """Publish one bound call's attempt fact to every active scope; a no-op outside every scope."""
    for channel in _active():
        channel.facts.append(fact)


def current_attempt_facts() -> tuple[AttemptFact, ...] | None:
    """A snapshot of the INNERMOST active scope's attempt facts, or None outside every scope."""
    active = _active()
    return tuple(active[-1].facts) if active else None


def latest_attempt_fact(binding: str) -> AttemptFact | None:
    """The newest attempt fact for ``binding`` in the INNERMOST active scope, or None.

    WHY the newest: JOIN (C4) reads the latest fact per binding, as it reads the latest call.
    """
    active = _active()
    if not active:
        return None
    return next((fact for fact in reversed(active[-1].facts) if fact.binding == binding), None)


# --- call outcomes --------------------------------------------------------------------------------


def ended(binding: str, path: str, failure: BaseException, output: str = "") -> CallOutcome:
    """The outcome of a call that ended with ``failure``.

    A cancellation is ``cancelled``; any other failure keeps exactly what url4 writes into the
    call's error row (`_error_payload`): a non-empty string ``code`` and a boolean ``permanent``,
    never the message.
    """
    if isinstance(failure, asyncio.CancelledError):
        return CallOutcome(binding, path, "cancelled")
    code = getattr(failure, "code", None)
    permanent = getattr(failure, "permanent", None)
    return CallOutcome(
        binding,
        path,
        "failed",
        output,
        code=str(code) if isinstance(code, str) and code else None,
        permanent=permanent if isinstance(permanent, bool) else None,
    )


async def outcome_of(
    binding: object,
    path: str,
    answer: Awaitable[str],
    *,
    attempt_witness: Callable[[], bool | None] | None = None,
    on_outcome: Callable[[CallOutcome], None] | None = None,
) -> str:
    """Await one endpoint call and, for a bound call, publish how it ended.

    INVARIANT (C8, C11): every terminal bound call publishes one outcome: its reply, its failure
    (one that made no HTTP attempt included) or its cancellation, so a Router step proves a row by
    its call. An unbound call is awaited unchanged; the outcome never changes what propagates.
    """
    if not isinstance(binding, str):
        return await answer
    try:
        reply = await answer
    except (Exception, asyncio.CancelledError) as failure:
        outcome = ended(binding, path, failure)
        _publish_outcome(outcome, attempt_witness, on_outcome)
        raise
    _publish_outcome(CallOutcome(binding, path, "answered", reply), attempt_witness, on_outcome)
    return reply


def _publish_outcome(
    outcome: CallOutcome,
    witness: Callable[[], bool | None] | None,
    callback: Callable[[CallOutcome], None] | None,
) -> None:
    if witness is not None:
        outcome = CallOutcome(
            outcome.binding,
            outcome.path,
            outcome.status,
            outcome.output,
            outcome.code,
            outcome.permanent,
            witness(),
        )
    record_call_outcome(outcome)
    if callback is not None and outcome.status != "cancelled":
        callback(outcome)


def record_call_outcome(outcome: CallOutcome) -> None:
    """Publish one bound call's terminal outcome to every active scope; a no-op outside them.

    INVARIANT: single assignment. A second outcome for a binding in a scope never replaces the
    first; it makes the binding ambiguous there (one logical call per Router binding and scope).
    """
    for channel in _active():
        if outcome.binding in channel.calls:
            channel.ambiguous.add(outcome.binding)
        else:
            channel.calls[outcome.binding] = outcome


def call_outcome(binding: str) -> CallOutcome | None:
    """The outcome ``binding``'s call recorded in the INNERMOST active scope, or None.

    Raises:
        ProvenanceConflict: the binding ended more than once in that scope.
    """
    active = _active()
    if not active:
        return None
    channel = active[-1]
    if binding in channel.ambiguous:
        raise ProvenanceConflict("a bound call ended twice in one scope")
    return channel.calls.get(binding)


# --- Router step documents ------------------------------------------------------------------------


def canonical_document(value: object) -> str:
    """The canonical text of one strict JSON value: sorted keys, compact, type-exact.

    WHY text and not the value: Python equality makes ``1 == 1.0 == True``; their JSON texts
    differ, so two documents compare equal only when their values and types do.
    """
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def claim_step(step: RouterStep, binding: str) -> None:
    """Claim this scope's one execution of ``step`` for ``binding``, before the step does any work.

    INVARIANT: synchronous and called before the step's first await, read, provider call or
    publication, so of two executions (sequential, or concurrent in one event loop) exactly one
    claims and the other refuses before any effect. Outside every scope nothing is claimed: there a
    Router step reads nothing, calls nothing and publishes nothing (C4 `router_unsupported`).

    Raises:
        ProvenanceConflict: the innermost scope already claimed that step for that binding.
    """
    active = _active()
    if not active:
        return
    claimed = active[-1].claimed
    if (step, binding) in claimed:
        raise ProvenanceConflict(f"router {step} ran twice for one binding")
    claimed.add((step, binding))


def record_step(
    step: Step,
    binding: str,
    value: object,
    typed: object = None,
    *,
    reservation: SynthesisReservation | None = None,
) -> None:
    """Keep ``value`` as this scope's ``step`` document for ``binding``, exactly once.

    ``typed`` is what the step validated the document as, kept beside it so a later step that
    proves its context is this document reads it instead of validating the document again.

    Raises:
        ProvenanceConflict: the innermost scope already holds a document for that step and
            binding (one execution per Router step and binding in a scope), or no scope is open.
    """
    active = _active()
    if not active:
        raise ProvenanceConflict(f"router {step} runs outside a capture scope")
    steps = active[-1].steps
    reservations = active[-1].reservations
    if (step, binding) in steps or (
        reservation is not None and reservation.binding in reservations
    ):
        raise ProvenanceConflict(f"router {step} ran twice for one binding")
    steps[(step, binding)] = _Recorded(canonical_document(value), typed)
    if reservation is not None:
        reservations[reservation.binding] = reservation


def recorded_step(step: Step, binding: str) -> str | None:
    """The canonical ``step`` document this scope recorded for ``binding``, or None."""
    recorded = _recorded(step, binding)
    return None if recorded is None else recorded.canonical


def step_payload(step: Step, binding: str, canonical: str) -> object | None:
    """The typed value recorded with ``step``'s document for ``binding``, when ``canonical`` is it.

    INVARIANT: canonical equality precedes the typed value: a context that is not the recorded
    document, by canonical text, never reaches the value its step recorded.
    """
    recorded = _recorded(step, binding)
    return recorded.value if recorded is not None and recorded.canonical == canonical else None


def _recorded(step: Step, binding: str) -> _Recorded | None:
    active = _active()
    return active[-1].steps.get((step, binding)) if active else None


def synthesis_reservation(binding: str) -> SynthesisReservation | None:
    active = _active()
    return active[-1].reservations.get(binding) if active else None


def claim_synthesis(reservation: SynthesisReservation, proof: object) -> SynthesisClaim:
    active = _active()
    if not active or active[-1].reservations.get(reservation.binding) is not reservation:
        raise ProvenanceConflict("a synthesis reservation is not in this live scope")
    channel = active[-1]
    if reservation.binding in channel.synthesis_claimed:
        raise ProvenanceConflict("a synthesizer was claimed twice in one scope")
    channel.synthesis_claimed.add(reservation.binding)
    return SynthesisClaim(channel, reservation, proof)


def synthesis_claim_live(claim: SynthesisClaim) -> bool:
    active = _active()
    return bool(active and active[-1] is claim.channel and not claim.channel.ended)


def consume_synthesis(claim: SynthesisClaim, outcome: CallOutcome, evidence: object = None) -> None:
    if not synthesis_claim_live(claim):
        return
    channel, binding = claim.channel, claim.reservation.binding
    if binding in channel.ambiguous or channel.calls.get(binding) is not outcome:
        raise ProvenanceConflict("a synthesis receipt does not name its recorded outcome")
    router = claim.reservation.router
    if router in channel.receipts:
        raise ProvenanceConflict("a synthesis receipt was recorded twice")
    channel.receipts[router] = SynthesisReceipt(claim, outcome, evidence)


def synthesis_receipt(router: str) -> SynthesisReceipt | None:
    active = _active()
    return active[-1].receipts.get(router) if active else None


__all__ = [
    "AttemptFact",
    "CallOutcome",
    "CallStatus",
    "ProvenanceConflict",
    "RouterStep",
    "SynthesisClaim",
    "SynthesisReceipt",
    "SynthesisReservation",
    "Step",
    "call_outcome",
    "canonical_document",
    "claim_step",
    "claim_synthesis",
    "consume_synthesis",
    "current_attempt_facts",
    "ended",
    "latest_attempt_fact",
    "live_scopes",
    "open_provenance",
    "outcome_of",
    "provenance_open",
    "record_attempt_fact",
    "record_call_outcome",
    "record_step",
    "recorded_step",
    "step_payload",
    "synthesis_claim_live",
    "synthesis_receipt",
    "synthesis_reservation",
]
