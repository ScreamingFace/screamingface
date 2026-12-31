"""How a Candidate ended, on its way from whichever process saw the end to the App (E5 P1 spec R3).

FEATURE: first-class Runs (OME-1785). Every producer (the in-process runner, a worker's
supervisor, the App's own terminal writers) publishes a `CandidateOutcome` to the
`CandidateOutcomeStream`, and one App consumer writes it to the Run registry (spec D3, D4).

LAYERING: a shared leaf, standard library only. The runners import this and never the registry,
so nothing they execute holds a database connection (`.claude/scripts/check_layering.py`).
"""

from __future__ import annotations

import json
import logging
import math
import re
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import (
    ROUND_CEILING,
    Context,
    Decimal,
    DecimalException,
    DivisionByZero,
    InvalidOperation,
    Overflow,
)
from typing import Any, Literal, Protocol, cast, get_args
from uuid import UUID

# INVARIANT: exactly the statuses a terminal frame can carry (url4 `TerminatedData.status`).
# `lost` is not one: only the registry's reconcile writes it, once no outcome can still arrive.
OutcomeStatus = Literal["succeeded", "failed", "stopped", "timed_out"]
OUTCOME_STATUSES: frozenset[str] = frozenset(get_args(OutcomeStatus))

# The registry's column widths (`runs/models/candidate.py`). WHY here: an outcome is checked
# against them before it is published, so a value Postgres would refuse never reaches the writer.
ERROR_CODE_LENGTH = 128
# WHY 12 places: costs are fractions of a cent per call; 24 digits leave 12 for whole dollars.
COST_DIGITS = 24
COST_PLACES = 12
# Built from strings, which is exact in any context.
_MAX_COST = Decimal(f"1E{COST_DIGITS - COST_PLACES}")
_COST_QUANTUM = Decimal(f"1E-{COST_PLACES}")


# WHY a fixed context: rounding must not depend on the process's or task's ambient one, which
# any library may change (more traps, less precision). One more digit than the column holds, so a
# cost rounded up onto the bound is still exact and the bound check refuses it.
_COST_CONTEXT = Context(
    prec=COST_DIGITS + 1,
    rounding=ROUND_CEILING,
    traps=[InvalidOperation, Overflow, DivisionByZero],
)


def stored_cost(cost: Decimal) -> Decimal:
    """``cost`` as the registry stores it: rounded up to `COST_PLACES`, so a cost below the
    column's precision stays visible, never 0. `ValueError` for one that cannot be rounded."""
    try:
        stored = cost.quantize(_COST_QUANTUM, context=_COST_CONTEXT)
    except DecimalException as exc:
        raise ValueError(f"a cost the registry cannot store: {cost}") from exc
    if not stored.is_finite():
        raise ValueError(f"a cost the registry cannot store: {cost}")
    return stored


def check_topic(topic: object) -> str:
    """``topic`` if an outcome may name it: a non-empty string the registry can store
    (`storable_text`). Both adapters and the codec apply this one rule, so neither accepts an
    outcome the other would drop, nor one the registry could never write (#1759 review)."""
    if not isinstance(topic, str) or not topic:
        raise ValueError("an outcome names its topic")
    if not storable_text(topic):
        raise ValueError("an outcome's topic has no NUL and no lone surrogate")
    return topic


UNSTORABLE_ERROR_CODE = "error_code_unstorable"
"""Stands in for a terminal frame's error code that is too long for the registry, or is text it
cannot store (`storable_text`). url4 does not bound a code, so a producer names the case instead of
losing the outcome."""


def storable_error_code(code: str | None) -> str | None:
    """``code`` if the registry can store it as it is, else `UNSTORABLE_ERROR_CODE`."""
    if code is None or (len(code) <= ERROR_CODE_LENGTH and storable_text(code)):
        return code
    return UNSTORABLE_ERROR_CODE


# What Postgres JSONB refuses in text and SQLite keeps: a NUL, and a lone surrogate.
_UNSTORABLE_TEXT = re.compile("[\x00\ud800-\udfff]")


def storable_text(text: str) -> bool:
    """Whether both registry databases can hold ``text``: no NUL and no lone surrogate (half of
    a truncated emoji). INVARIANT: the one rule for every text the registry stores, so a request
    is refused, and an outcome cleaned, by the same definition (review round 4)."""
    return _UNSTORABLE_TEXT.search(text) is None


MAX_RECORD_DEPTH = 32
"""How deeply a record nests. The Engine's fold nests three levels; the bound keeps a hostile one
from exhausting the stack, which would read as a crash and not as a malformed outcome."""


def _storable(value: Any, depth: int) -> Any:
    result = value
    if isinstance(value, str):
        result = _UNSTORABLE_TEXT.sub("\ufffd", value)
    elif isinstance(value, float) and not math.isfinite(value):
        result = None
    elif isinstance(value, Mapping | list | tuple):
        if depth >= MAX_RECORD_DEPTH:
            raise ValueError(f"a record nests at most {MAX_RECORD_DEPTH} levels")
        if isinstance(value, Mapping):
            result = {
                _storable(key, depth): _storable(item, depth + 1) for key, item in value.items()
            }
        else:
            result = [_storable(item, depth + 1) for item in value]
    return result


def storable_record(record: Mapping[str, Any]) -> dict[str, Any]:
    """``record`` as either registry database stores it: U+FFFD for a NUL or a lone surrogate
    in any text, and null for a number that is not finite.

    WHY changed and not refused: the text is a provider's error message, and an outcome that
    Postgres could never write would be redelivered for a day, holding back the outcomes fetched
    with it. Its state, error code and cost must land.

    Raises:
        ValueError: ``record`` nests more than `MAX_RECORD_DEPTH` levels.
    """
    return _storable(record, 0)


logger = logging.getLogger(__name__)

MAX_OUTCOME_BYTES = 64 * 1024
"""The largest outcome payload. An outcome is ~200 bytes; the stream refuses a larger message
(`max_msg_size`), and the decoder drops one as malformed."""

DEFAULT_OUTCOMES_MAX_AGE_S = 86_400.0
"""How long `url4-candidate-outcomes` keeps an unacked outcome. Reconcile's cutoff must
outlast it (spec R6)."""


@dataclass(frozen=True, slots=True)
class EndReport:
    """The grant a prepared run's child reported to its supervisor before it ended: the claim and
    its epoch (Unit 6, C14). Its arrival is the proof that this grant's paid work ended."""

    claim_id: UUID
    epoch: int

    def __post_init__(self) -> None:
        if not isinstance(self.claim_id, UUID):
            raise ValueError("an end report names its claim by a UUID")
        # WHY bool apart: it is an int to Python, never an epoch to the fence.
        if isinstance(self.epoch, bool) or not isinstance(self.epoch, int) or self.epoch < 1:
            raise ValueError("an end report's epoch is a positive integer")


@dataclass(frozen=True, slots=True)
class CandidateOutcome:
    """A Candidate's end: its status, the error code when it failed, and the exact cost when
    known. INVARIANT: cost is exact only, as on the wire (spec R3); an unknown cost is `None`,
    never an estimate.

    FEATURE: Unit 6 prepared Router inputs (C14). An outcome that names ``admission_id`` is a
    prepared root GET's terminal proposal, which the App commits before anything appends it.
    """

    status: OutcomeStatus
    error_code: str | None = None
    cost_usd: Decimal | None = None
    # WHEN the producer saw the end, so a Candidate's `finished_at` is not the time a delayed
    # outcome was written (after a database outage, hours later). WHY not compared: two outcomes
    # with one verdict are the same outcome, whenever each was seen.
    finished_at: datetime = field(default_factory=lambda: datetime.now(UTC), compare=False)
    # The Candidate's record (E5 P2 spec §4.3), a JSON object, when a runner reported one. WHY
    # not compared: it describes the run, not the verdict, and a dict would make the outcome
    # unhashable.
    record: Mapping[str, Any] | None = field(default=None, compare=False)
    # The admission of the prepared root GET this outcome proposes a terminal for; None for every
    # other run. WHY compared: it names which GET the verdict is for.
    admission_id: UUID | None = None
    # The grant the run's child reported, when it reported one. WHY not compared: copies of one
    # verdict may carry it or not.
    end_report: EndReport | None = field(default=None, compare=False)
    # Whether the run's own terminal frame called its failure permanent; None when unknown. WHY
    # not compared: copies of one verdict from an older producer do not carry it.
    permanent: bool | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        _check_carried(self)
        if self.record is not None:
            if not isinstance(self.record, Mapping):
                raise ValueError("an outcome's record is a JSON object")
            # INVARIANT: every outcome's record can be written on either database, whoever
            # built it: a producer here, or the codec reading another's.
            object.__setattr__(self, "record", storable_record(self.record))
        if self.status not in OUTCOME_STATUSES:
            raise ValueError(f"an outcome status is one of {sorted(OUTCOME_STATUSES)}")
        cost = self.cost_usd
        # WHY the stored value: rounding up can carry a cost just below the bound onto it, which
        # the column cannot hold. WHY the plain bound first: `quantize` raises `InvalidOperation`
        # on a huge exponent, which the writer does not drop as malformed.
        if cost is not None and (
            not cost.is_finite() or cost < 0 or cost >= _MAX_COST or stored_cost(cost) >= _MAX_COST
        ):
            raise ValueError(f"a cost must be a finite amount from 0 up to {_MAX_COST} USD")
        if storable_error_code(self.error_code) != self.error_code:
            raise ValueError(
                f"an error code is at most {ERROR_CODE_LENGTH} characters, with no NUL and no "
                "lone surrogate"
            )
        if self.finished_at.utcoffset() is None:
            raise ValueError("an outcome's finished_at must be timezone-aware")


def _check_carried(outcome: CandidateOutcome) -> None:
    """Refuse an end report without its admission, and a permanence that is not a bool."""
    if outcome.end_report is not None and outcome.admission_id is None:
        raise ValueError("an end report rides only a proposal that names its admission")
    if outcome.permanent is not None and not isinstance(outcome.permanent, bool):
        raise ValueError("an outcome's permanent is a bool")


def encode_outcome(topic: str, outcome: CandidateOutcome) -> bytes:
    """The outcome's wire form. WHY the cost as a string: a JSON number is a float to most
    readers, and a float cannot hold an exact cost.

    `ValueError` for one over `MAX_OUTCOME_BYTES`, which the stream would refuse. Producers
    publish `within_cap(topic, outcome)`, which leaves out a record that takes it over (E5 P2
    spec §4.3).
    """
    cost = None if outcome.cost_usd is None else str(outcome.cost_usd)
    body: dict[str, Any] = {
        "topic": check_topic(topic),
        "status": outcome.status,
        "error_code": outcome.error_code,
        "cost_usd": cost,
        "finished_at": outcome.finished_at.isoformat(),
    }
    # INVARIANT (E5 P2 plan E2): written only when set, so an outcome without one is P1's.
    if outcome.record is not None:
        body["record"] = outcome.record
    # INVARIANT (Unit 6, C14): written only when set, so every other outcome keeps its wire form.
    if outcome.admission_id is not None:
        body["admission_id"] = str(outcome.admission_id)
    if outcome.end_report is not None:
        report = outcome.end_report
        body["end_report"] = {"claim_id": str(report.claim_id), "epoch": report.epoch}
    if outcome.permanent is not None:
        body["permanent"] = outcome.permanent
    payload = json.dumps(body, separators=(",", ":")).encode()
    if len(payload) > MAX_OUTCOME_BYTES:
        raise ValueError(f"an outcome is at most {MAX_OUTCOME_BYTES} bytes; this one is larger")
    return payload


def decode_outcome(payload: bytes) -> tuple[str, CandidateOutcome]:
    """The topic and outcome in ``payload``; `ValueError` for anything else."""
    if len(payload) > MAX_OUTCOME_BYTES:
        raise ValueError(f"an outcome must be a JSON object of at most {MAX_OUTCOME_BYTES} bytes")
    try:
        body = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        # WHY RecursionError too: deeply nested JSON exhausts the parser, and an error the writer
        # does not drop would stop every outcome behind it.
        raise ValueError("an outcome must be a JSON object") from exc
    if not isinstance(body, dict):
        raise ValueError("an outcome must be a JSON object")
    topic, status, error_code = body.get("topic"), body.get("status"), body.get("error_code")
    topic = check_topic(topic)
    # WHY the type first: a list or object is unhashable, and `in` would raise TypeError, which
    # the writer does not drop, so one such message would stop every outcome behind it.
    if not isinstance(status, str) or status not in OUTCOME_STATUSES:
        raise ValueError(f"an outcome status is one of {sorted(OUTCOME_STATUSES)}")
    if error_code is not None and not isinstance(error_code, str):
        raise ValueError("an error code is a string")
    record = body.get("record")
    if record is not None and not isinstance(record, dict):
        raise ValueError("an outcome's record is a JSON object")
    permanent = body.get("permanent")
    # WHY bool apart: 1 and 0 are ints to JSON readers, never a permanence.
    if permanent is not None and not isinstance(permanent, bool):
        raise ValueError("an outcome's permanent is a JSON boolean")
    outcome = CandidateOutcome(
        cast(OutcomeStatus, status),
        error_code,
        _decimal(body.get("cost_usd")),
        _finished_at(body.get("finished_at")),
        cast(dict[str, Any] | None, record),
        _admission_id(body.get("admission_id")),
        _end_report(body.get("end_report")),
        permanent,
    )
    return topic, outcome


def _admission_id(value: object) -> UUID | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("an outcome's admission id is a UUID string")
    try:
        return UUID(value)
    except ValueError as exc:
        raise ValueError("an outcome's admission id is a UUID string") from exc


def _end_report(value: object) -> EndReport | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("an outcome's end report is a JSON object")
    body = cast(dict[str, object], value)
    claim_id, epoch = body.get("claim_id"), body.get("epoch")
    if not isinstance(claim_id, str) or not isinstance(epoch, int):
        raise ValueError("an outcome's end report names a claim id and an epoch")
    try:
        return EndReport(UUID(claim_id), epoch)
    except ValueError as exc:
        raise ValueError(f"an outcome's end report is malformed: {exc}") from exc


def _finished_at(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("an outcome's finished_at is an ISO 8601 string")
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("an outcome's finished_at is an ISO 8601 string") from exc


def _decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("a cost travels as a decimal string")
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("a cost travels as a decimal string") from exc


class OutcomeNotAccepted(RuntimeError):
    """The stream could not take an outcome now: its broker is unreachable, or it is full.

    FEATURE: a detached Run (OME-1837), E5 P2 spec R6. The worker publishes a driver-started run's
    outcome again until the stream takes it; any other refusal is final, as before.
    """


@dataclass(frozen=True, slots=True)
class OutcomeDelivery:
    """One outcome handed to the writer. INVARIANT (spec R4): the writer calls `ack` only after
    its commit; an outcome never acked is delivered again."""

    topic: str
    outcome: CandidateOutcome
    _ack: Callable[[], Awaitable[None]] = field(repr=False, compare=False)

    async def ack(self) -> None:
        await self._ack()


class CandidateOutcomeStream(Protocol):
    """Where producers publish outcomes and the App's writer consumes them (spec §4.2).

    Backed by JetStream (`url4-candidate-outcomes`) or held in memory, like `EventStream`; which
    one is an adapter choice, never a mode branch.
    """

    @property
    def survives_restart(self) -> bool:
        """Whether an unacked outcome outlives this process. Reconcile (spec R6) reads it."""
        ...

    async def ensure_stream(self, *, update: bool = False, update_consumer: bool = True) -> None:
        """Create the stream if missing (spec R11). ``update`` also applies changed limits: the App
        and the runner pool pass it at startup; only the App sets the writer's consumer."""
        ...

    async def publish(self, topic: str, outcome: CandidateOutcome) -> None: ...

    def consume(self) -> AsyncGenerator[OutcomeDelivery, None]:
        """Deliveries in publish order, then redeliveries of those not acked in time."""
        ...


def within_cap(topic: str, outcome: CandidateOutcome) -> CandidateOutcome:
    """``outcome`` as it can be published: without its record when the record takes it over
    `MAX_OUTCOME_BYTES` (E5 P2 spec §4.3). WHY: its state, error code and cost must land; the
    Candidate then settles as one no runner reported a record for. Anything else `encode_outcome`
    refuses is left for the publish to refuse."""
    if outcome.record is None:
        return outcome
    try:
        encode_outcome(topic, outcome)
    except ValueError:
        logger.warning(
            "the outcome of %s is over %d bytes with its record; it is published without it",
            topic,
            MAX_OUTCOME_BYTES,
        )
        return replace(outcome, record=None)
    return outcome


async def publish_outcome(
    stream: CandidateOutcomeStream | None, topic: str, outcome: CandidateOutcome
) -> None:
    """Publish ``outcome`` when a stream is wired; a failure is logged, never raised.

    WHY never raised: the outcome is the run's record, not the run. A lost one leaves the
    Candidate live until reconcile settles it `lost` (spec R6), while a raise here would fail a
    terminal writer that already did its job.
    """
    if stream is None:
        return
    try:
        await stream.publish(topic, within_cap(topic, outcome))
    except Exception:
        logger.exception("could not publish the candidate outcome of %s", topic)


__all__ = [
    "DEFAULT_OUTCOMES_MAX_AGE_S",
    "MAX_OUTCOME_BYTES",
    "OUTCOME_STATUSES",
    "CandidateOutcome",
    "CandidateOutcomeStream",
    "EndReport",
    "OutcomeNotAccepted",
    "OutcomeDelivery",
    "OutcomeStatus",
    "decode_outcome",
    "encode_outcome",
    "publish_outcome",
    "storable_text",
    "within_cap",
]
