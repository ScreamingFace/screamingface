"""FEATURE: generalized C14 HMAC signing and pure authority decision tables.

INVARIANT: claim decisions are pure functions of their facts, re-keying capability/grant
signing and refusal precedence to (admission_id, slot_index). Reuses `x5_oracles.RefusalClass` and
`PreparedKind` so `is RefusalClass.*` matches across memory and PostgreSQL. Zero I/O.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from x5_oracles import PreparedKind, RefusalClass

RETIRE = "authority_retire"
COMPLETE = "authority_restore_complete"
GET_SLOT_INDEX = 0
LIVE_CANDIDATE_STATES = frozenset({"pending", "scheduled", "running"})
LIVE_GRANT_STATES = frozenset({"minted", "active"})
LIFECYCLE_COLUMNS = frozenset({"state", "journaled_at", "confirmed_at"})

AdmissionKind = Literal["run", "get"]
Row = Mapping[str, Any]


def _validate_slot(admission_kind: AdmissionKind, slot_index: int) -> None:
    if slot_index < 0:
        raise ValueError("slot_index must be nonnegative")
    if admission_kind == "get" and slot_index != GET_SLOT_INDEX:
        raise ValueError(f"GET admission requires slot_index={GET_SLOT_INDEX}, got {slot_index}")


@dataclass(frozen=True, slots=True)
class GeneralizedCapability:
    admission_id: str
    slot_index: int
    accepted_ref: str
    cutoff: str
    incarnation: str
    key_id: str
    signature: str


@dataclass(frozen=True, slots=True)
class GeneralizedClaimGrant:
    admission_id: str
    slot_index: int
    claim_id: UUID
    worker: str
    epoch: int
    incarnation: str
    key_id: str
    cutoff: str
    signature: str


class GeneralizedSigner:
    """HMAC-SHA256 signer over generalized (admission_id, slot_index) fields."""

    def __init__(self, keys: Mapping[str, bytes]) -> None:
        self.keys = dict(keys)

    @staticmethod
    def _encoded(parts: tuple[object, ...]) -> bytes:
        return json.dumps(parts, separators=(",", ":"), default=str).encode("utf-8")

    @staticmethod
    def _cap_parts(cap: GeneralizedCapability) -> tuple[object, ...]:
        return (
            cap.admission_id,
            cap.slot_index,
            cap.accepted_ref,
            cap.cutoff,
            cap.incarnation,
            cap.key_id,
        )

    @staticmethod
    def _grant_parts(grant: GeneralizedClaimGrant) -> tuple[object, ...]:
        return (
            grant.admission_id,
            grant.slot_index,
            str(grant.claim_id),
            grant.worker,
            grant.epoch,
            grant.incarnation,
            grant.key_id,
            grant.cutoff,
        )

    def _hmac(self, key: bytes, parts: tuple[object, ...]) -> str:
        return hmac.new(key, self._encoded(parts), hashlib.sha256).hexdigest()

    def issue_capability(
        self,
        admission_kind: AdmissionKind,
        admission_id: str,
        slot_index: int,
        accepted_ref: str,
        cutoff: str,
        incarnation: str,
        key_id: str,
    ) -> GeneralizedCapability:
        _validate_slot(admission_kind, slot_index)
        parts = (admission_id, slot_index, accepted_ref, cutoff, incarnation, key_id)
        return GeneralizedCapability(*parts, self._hmac(self.keys[key_id], parts))

    def issue_grant(
        self,
        admission_kind: AdmissionKind,
        admission_id: str,
        slot_index: int,
        claim_id: UUID,
        worker: str,
        epoch: int,
        incarnation: str,
        key_id: str,
        cutoff: str,
    ) -> GeneralizedClaimGrant:
        _validate_slot(admission_kind, slot_index)
        parts = (
            admission_id,
            slot_index,
            str(claim_id),
            worker,
            epoch,
            incarnation,
            key_id,
            cutoff,
        )
        sig = self._hmac(self.keys[key_id], parts)
        return GeneralizedClaimGrant(
            admission_id,
            slot_index,
            claim_id,
            worker,
            epoch,
            incarnation,
            key_id,
            cutoff,
            sig,
        )

    def valid_capability(self, cap: GeneralizedCapability) -> bool:
        key = self.keys.get(cap.key_id)
        return key is not None and hmac.compare_digest(
            cap.signature, self._hmac(key, self._cap_parts(cap))
        )

    def valid_grant(self, grant: GeneralizedClaimGrant) -> bool:
        key = self.keys.get(grant.key_id)
        return key is not None and hmac.compare_digest(
            grant.signature, self._hmac(key, self._grant_parts(grant))
        )

    def capability_fingerprint(self, cap: GeneralizedCapability) -> str:
        return hashlib.sha256(self._encoded(self._cap_parts(cap))).hexdigest()


def instant(value: object) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    return value if isinstance(value, datetime) and value.tzinfo is not None else None


def uuid_text(value: object) -> str | None:
    if isinstance(value, UUID):
        return str(value)
    try:
        return str(UUID(str(value)))
    except ValueError:
        return None


def same_instant(left: object, right: object) -> bool:
    moment = instant(left)
    return moment is not None and moment == instant(right)


def load_payload(value: object) -> dict[str, Any] | None:
    """Parse a stored JSONB payload safely; return None on unreadable text."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


def same_pair(
    incarnation: object, key_id: object, other_incarnation: object, other_key: object
) -> bool:
    left = uuid_text(incarnation)
    return left is not None and left == uuid_text(other_incarnation) and key_id == other_key


def terminal_state(row: Row) -> bool:
    """Kind-aware terminal check preserving independent Run Candidate terminals."""
    if row.get("terminal_at") is not None:
        return True
    if row["admission_kind"] == "get":
        return (
            row.get("admission_terminal_kind") is not None
            or row.get("admission_terminal_at") is not None
        )
    return bool(
        row.get("canceled")
        or row.get("stopped_by")
        or row.get("candidate_state") not in LIVE_CANDIDATE_STATES
    )


def record_current(record: Row, row: Row) -> bool:
    cid = uuid_text(record["claim_id"])
    return (
        record["granted_epoch"] <= row["current_epoch"]
        and cid is not None
        and cid == uuid_text(row["current_claim_id"])
        and same_pair(
            record["incarnation"],
            record["key_id"],
            row["authority_incarnation"],
            row["authority_key_id"],
        )
    )


def retirement_proved(events: Iterable[tuple[str, object]], incarnation: str, key_id: str) -> bool:
    """One completed restore must durably name this exact retired (incarnation, key) pair."""
    retired: set[str | None] = set()
    completed: set[str | None] = set()
    for kind, payload in events:
        data = load_payload(payload)
        if data is None:
            continue
        restore = uuid_text(data.get("restore_id"))
        if kind == RETIRE and same_pair(
            data.get("prior_incarnation"), data.get("prior_key_id"), incarnation, key_id
        ):
            retired.add(restore)
        elif kind == COMPLETE:
            completed.add(restore)
    return bool((retired & completed) - {None})


@dataclass(frozen=True, slots=True)
class BeginFacts:
    cap: GeneralizedCapability
    worker: str
    fingerprint: str
    current: Row
    record: Row | None
    now: datetime
    terminal: bool
    retired: bool
    revoked: bool


def _same_identity(record: Row, facts: BeginFacts) -> bool:
    """A grant record is the same claim: worker, fingerprint, (incarnation, key) pair, cutoff."""
    cap = facts.cap
    return (
        record["worker"] == facts.worker
        and record["capability_fingerprint"] == facts.fingerprint
        and same_pair(record["incarnation"], record["key_id"], cap.incarnation, cap.key_id)
        and same_instant(record["cutoff"], cap.cutoff)
    )


def begin_refusal(facts: BeginFacts) -> RefusalClass | None:
    """Begin refusal precedence, keyed by (admission_id, slot_index)."""
    record, cap, row = facts.record, facts.cap, facts.current
    absent = record is None
    pair_current = same_pair(
        cap.incarnation,
        cap.key_id,
        row["authority_incarnation"],
        row["authority_key_id"],
    )
    accepted = cap.accepted_ref == row["intent_fingerprint"] and same_instant(
        cap.cutoff, row["t_read"]
    )
    statuses = (
        (record is not None and not _same_identity(record, facts), RefusalClass.UNAVAILABLE),
        (facts.terminal, RefusalClass.TERMINAL),
        (
            record is not None and record["granted_epoch"] < row["current_epoch"],
            RefusalClass.SUPERSEDED,
        ),
        (absent and not pair_current and facts.retired, RefusalClass.SUPERSEDED),
        (facts.now >= row["t_read"], RefusalClass.EXPIRED),
        (facts.revoked, RefusalClass.REVOKED),
        (not accepted, RefusalClass.UNAVAILABLE),
        (absent and not pair_current, RefusalClass.UNAVAILABLE),
        (
            record is not None
            and not (record_current(record, row) and record["state"] in LIVE_GRANT_STATES),
            RefusalClass.UNAVAILABLE,
        ),
    )
    return next((refusal for applies, refusal in statuses if applies), None)


def confirm_outcome(
    row: Row, record: Row | None, snapshot: Row, cap_pair: bool, revoked: bool, now: datetime
) -> tuple[RefusalClass | None, str | None, datetime | None]:
    """Confirm on open authority: (refusal, grant state to write, `confirmed_at` to write).

    INVARIANT: a missing or changed begin record writes no grant state; only an activation
    stamps `confirmed_at`, and a refusal keeps the record's existing stamp.
    """
    if record is None or any(
        record.get(k) != v for k, v in snapshot.items() if k not in LIFECYCLE_COLUMNS
    ):
        return RefusalClass.UNAVAILABLE, None, None
    current = record["state"] in LIVE_GRANT_STATES and record_current(record, row)
    statuses = (
        (terminal_state(row), RefusalClass.TERMINAL),
        (record["granted_epoch"] < row["current_epoch"], RefusalClass.SUPERSEDED),
        (now >= row["t_read"], RefusalClass.EXPIRED),
        (revoked, RefusalClass.REVOKED),
        (not (cap_pair and current), RefusalClass.UNAVAILABLE),
    )
    ref = next((refusal for applies, refusal in statuses if applies), None)
    state = {None: "active", RefusalClass.SUPERSEDED: "superseded"}.get(ref, "denied")
    return ref, state, record["confirmed_at"] or (now if ref is None else None)


@dataclass(frozen=True, slots=True)
class ReleaseFacts:
    open: bool
    identical: bool
    terminal: bool
    lower: bool
    expired: bool
    revoked: bool
    integral: bool
    matches: bool


def release_refusal(facts: ReleaseFacts) -> RefusalClass | None:
    """Identity-first release: an unissued grant learns no lifecycle state."""
    statuses = (
        (not facts.open, RefusalClass.UNAVAILABLE),
        (not facts.identical, RefusalClass.UNAVAILABLE),
        (facts.terminal, RefusalClass.TERMINAL),
        (facts.lower, RefusalClass.SUPERSEDED),
        (facts.expired, RefusalClass.EXPIRED),
        (facts.revoked, RefusalClass.REVOKED),
        (not facts.integral, RefusalClass.UNAVAILABLE),
        (not facts.matches, RefusalClass.UNAVAILABLE),
    )
    return next((refusal for applies, refusal in statuses if applies), None)


__all__ = [
    "AdmissionKind",
    "BeginFacts",
    "COMPLETE",
    "GeneralizedCapability",
    "GeneralizedClaimGrant",
    "GeneralizedSigner",
    "LIFECYCLE_COLUMNS",
    "LIVE_CANDIDATE_STATES",
    "LIVE_GRANT_STATES",
    "PreparedKind",
    "RETIRE",
    "RefusalClass",
    "ReleaseFacts",
    "begin_refusal",
    "confirm_outcome",
    "instant",
    "load_payload",
    "record_current",
    "release_refusal",
    "retirement_proved",
    "same_instant",
    "same_pair",
    "terminal_state",
    "uuid_text",
]
