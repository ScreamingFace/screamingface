"""The claim fence's decisions as pure functions of the rows one transaction locked (C14, Unit 6).

FEATURE: Unit 6 prepared Router inputs. Begin, confirm and release decide from the locked fence,
admission and grant rows alone, with the refusal precedence the C14 X5 claim-fault qualification
proved (`tests/qualification/c14_x5/x5_pg_decisions.py`), re-keyed to (admission, slot).

WHY smaller than the qualified table: there the worker presented an admission capability; here
the App derives it from the locked rows at begin, so its accepted reference and its key pair are
the rows' own. The qualified branches for a foreign reference or a retired pair cannot apply, and
a capability's identity is its fingerprint alone.

INVARIANT: a presented grant that is not the recorded grant learns no lifecycle state.
INVARIANT: terminal and superseded outrank expiry and revocation.
INVARIANT: zero I/O; callers pass the rows they hold locked.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Final, Self
from uuid import UUID

Row = Mapping[str, Any]

# A registered Run's Candidate that can still start or read.
LIVE_CANDIDATE_STATES: Final = frozenset({"pending", "scheduled", "running"})
# A grant whose claim may still be confirmed (minted) or read with (active).
LIVE_GRANT_STATES: Final = frozenset({"minted", "active"})
# Grant columns a confirm may see changed since its begin: they record that begin's progress.
LIFECYCLE_COLUMNS: Final = frozenset({"state", "journaled_at", "confirmed_at"})


class Refusal(StrEnum):
    """Why the fence refused. Superseded and terminal step a run aside; the rest fail it closed."""

    SUPERSEDED = "superseded"
    TERMINAL = "terminal"
    EXPIRED = "expired"
    REVOKED = "revoked"
    UNAVAILABLE = "unavailable"
    # A begin only: another claim of the slot already read its inputs. WHY a class of its own:
    # the worker proposes `failed(worker_lost)` for it, and must not run a second execution.
    RELEASED = "released"
    # A read only: the slot's own held, readable bytes are not whole (size, digest or codec).
    # The run presents it as `router_input_invalid`, permanent (C14).
    INVALID = "invalid"


class Released(bytes):
    """The bytes a read released, and ``leave_by``: the App's monotonic instant (the clock its
    `ClaimAuthority` reads) past which none of them may leave it, the read's ``t_read`` carried
    over from the database's clock.

    WHY a bytes: the instant travels with the bytes it bounds, so nothing hands them on without
    it; a copy, ``bytes(released)``, is plain bytes again.
    """

    _leave_by: float

    def __new__(cls, payload: bytes, leave_by: float) -> Self:
        released = super().__new__(cls, payload)
        released._leave_by = leave_by
        return released

    @property
    def leave_by(self) -> float:
        return self._leave_by


def uuid_text(value: object) -> str | None:
    """The canonical text of a UUID or UUID-like value, else None."""
    if isinstance(value, UUID):
        return str(value)
    try:
        return str(UUID(str(value)))
    except ValueError:
        return None


def same_pair(
    incarnation: object, key_id: object, other_incarnation: object, other: object
) -> bool:
    """Whether two (authority incarnation, key id) pairs are the same, the first one valid."""
    left = uuid_text(incarnation)
    return left is not None and left == uuid_text(other_incarnation) and key_id == other


def same_instant(left: object, right: object) -> bool:
    """Whether two aware instants are the same moment."""
    return (
        isinstance(left, datetime)
        and isinstance(right, datetime)
        and left.utcoffset() is not None
        and right.utcoffset() is not None
        and left == right
    )


def terminal_state(row: Row) -> bool:
    """Whether the slot has ended: its fence, its GET admission, or its Run Candidate.

    WHY per kind: a GET carries one admission-level terminal; a registered Run keeps each
    Candidate's own, so one Candidate's end never ends its siblings.
    """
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
    """Whether a recorded grant is the fence's current claim, at or below its epoch and pair."""
    claim = uuid_text(record["claim_id"])
    return (
        record["granted_epoch"] <= row["current_epoch"]
        and claim is not None
        and claim == uuid_text(row["current_claim_id"])
        and same_pair(
            record["incarnation"],
            record["key_id"],
            row["authority_incarnation"],
            row["authority_key_id"],
        )
    )


@dataclass(frozen=True, slots=True)
class BeginFacts:
    """What begin knows under its locks: the claimant, the derived capability's fingerprint, the
    locked authority row, the claim's recorded grant (if a retry), the clock and revocation."""

    worker: str
    fingerprint: str
    current: Row
    record: Row | None
    now: datetime
    revoked: bool
    # Whether another claim of the slot has a granted release: a copy after a granted release
    # runs no second execution.
    released: bool = False


def _same_identity(record: Row, facts: BeginFacts) -> bool:
    """A recorded grant is this claim's: same worker, capability, key pair and read cutoff."""
    row = facts.current
    return (
        record["worker"] == facts.worker
        and record["capability_fingerprint"] == facts.fingerprint
        and same_pair(
            record["incarnation"],
            record["key_id"],
            row["authority_incarnation"],
            row["authority_key_id"],
        )
        and same_instant(record["cutoff"], row["t_read"])
    )


def begin_refusal(facts: BeginFacts) -> Refusal | None:
    """Why begin refuses, in the qualified precedence; None grants (mints or retries)."""
    record, row = facts.record, facts.current
    statuses = (
        (record is not None and not _same_identity(record, facts), Refusal.UNAVAILABLE),
        (terminal_state(row), Refusal.TERMINAL),
        (
            record is not None and record["granted_epoch"] < row["current_epoch"],
            Refusal.SUPERSEDED,
        ),
        (facts.released, Refusal.RELEASED),
        (facts.now >= row["t_read"], Refusal.EXPIRED),
        (facts.revoked, Refusal.REVOKED),
        (
            record is not None
            and not (record_current(record, row) and record["state"] in LIVE_GRANT_STATES),
            Refusal.UNAVAILABLE,
        ),
    )
    return next((refusal for applies, refusal in statuses if applies), None)


def confirm_outcome(
    row: Row, record: Row | None, snapshot: Row, pair: bool, revoked: bool, now: datetime
) -> tuple[Refusal | None, str | None, datetime | None]:
    """Confirm on open authority: (refusal, grant state to write, ``confirmed_at`` to write).

    ``snapshot`` is the grant row begin committed; ``pair`` whether begin's key pair is still the
    authority's.

    INVARIANT: a missing or changed begin record writes no grant state; only an activation stamps
    ``confirmed_at``, and a refusal keeps the record's existing stamp.
    """
    if record is None or any(
        record.get(column) != value
        for column, value in snapshot.items()
        if column not in LIFECYCLE_COLUMNS
    ):
        return Refusal.UNAVAILABLE, None, None
    current = record["state"] in LIVE_GRANT_STATES and record_current(record, row)
    statuses = (
        (terminal_state(row), Refusal.TERMINAL),
        (record["granted_epoch"] < row["current_epoch"], Refusal.SUPERSEDED),
        (now >= row["t_read"], Refusal.EXPIRED),
        (revoked, Refusal.REVOKED),
        (not (pair and current), Refusal.UNAVAILABLE),
    )
    refusal = next((refusal for applies, refusal in statuses if applies), None)
    state = {None: "active", Refusal.SUPERSEDED: "superseded"}.get(refusal, "denied")
    return refusal, state, record["confirmed_at"] or (now if refusal is None else None)


@dataclass(frozen=True, slots=True)
class ReleaseFacts:
    """What a read knows under its locks, each fact already decided by the caller.

    ``readable``: the generation still holds bytes a read may release (a readable state, no
    tombstone, its hold not ended, a payload). ``integral``: those bytes are whole (size, digest
    and identity codec). WHY two facts: a generation that is gone is ``unavailable``, while bytes
    that are there but corrupt are ``invalid``, which only the slot's own read may learn.
    WHY ``readable`` defaults to True: the X5 table names the eight facts before it; a caller
    that decides readability passes it, and a release built without it keeps that table's order.
    """

    open: bool
    identical: bool
    terminal: bool
    lower: bool
    expired: bool
    revoked: bool
    integral: bool
    matches: bool
    readable: bool = True


def release_refusal(facts: ReleaseFacts) -> Refusal | None:
    """Why a read refuses, identity first; None releases the bytes.

    INVARIANT: integrity is decided last. ``invalid`` answers only a read that passed identity,
    terminal, supersession, expiry, revocation, readability and the slot's own group, so a read
    refused for any of them learns nothing about the bytes.
    """
    statuses = (
        (not facts.open, Refusal.UNAVAILABLE),
        (not facts.identical, Refusal.UNAVAILABLE),
        (facts.terminal, Refusal.TERMINAL),
        (facts.lower, Refusal.SUPERSEDED),
        (facts.expired, Refusal.EXPIRED),
        (facts.revoked, Refusal.REVOKED),
        (not facts.readable, Refusal.UNAVAILABLE),
        (not facts.matches, Refusal.UNAVAILABLE),
        (not facts.integral, Refusal.INVALID),
    )
    return next((refusal for applies, refusal in statuses if applies), None)


__all__ = [
    "LIFECYCLE_COLUMNS",
    "LIVE_CANDIDATE_STATES",
    "LIVE_GRANT_STATES",
    "BeginFacts",
    "Refusal",
    "ReleaseFacts",
    "Released",
    "Row",
    "begin_refusal",
    "confirm_outcome",
    "record_current",
    "release_refusal",
    "same_instant",
    "same_pair",
    "terminal_state",
    "uuid_text",
]
