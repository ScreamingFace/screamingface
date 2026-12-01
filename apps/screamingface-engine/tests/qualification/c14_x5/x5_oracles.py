"""FEATURE: frozen C14 X5 values and pure qualification oracles."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from x5_ledger import DecisionRow


class PreparedKind(StrEnum):
    DEFINITION = "definition"
    QUESTION = "question"


class RefusalClass(StrEnum):
    SUPERSEDED = "superseded"
    TERMINAL = "terminal"
    EXPIRED = "expired"
    REVOKED = "revoked"
    UNAVAILABLE = "unavailable"


class ChildDisposition(StrEnum):
    STEP_ASIDE = "step_aside"
    FAIL_CLOSED = "fail_closed"


# INVARIANT: authentication precedes this state-revealing order; invalid objects get unavailable.
REFUSAL_PRIORITY = (
    RefusalClass.TERMINAL,
    RefusalClass.SUPERSEDED,
    RefusalClass.EXPIRED,
    RefusalClass.REVOKED,
    RefusalClass.UNAVAILABLE,
)


@dataclass(frozen=True, slots=True)
class CapabilityBase:
    run_id: str
    candidate: int
    accepted_ref: str
    cutoff: str
    incarnation: str
    key_id: str
    signature: str


@dataclass(frozen=True, slots=True)
class ClaimGrant:
    run_id: str
    candidate: int
    claim_id: UUID
    worker: str
    epoch: int
    incarnation: str
    key_id: str
    cutoff: str
    signature: str


@dataclass(frozen=True, slots=True)
class ClaimRefusal:
    refusal: RefusalClass
    bytes_released: int = 0
    data: None = None


@dataclass(frozen=True, slots=True)
class VerifiedInput:
    kind: PreparedKind
    digest: str
    data: bytes


@dataclass(frozen=True, slots=True)
class AcceptedInput:
    router_binding: str
    kind: PreparedKind
    generation: str
    digest: str
    data: bytes


class ManualClock:
    def __init__(self, now: datetime) -> None:
        self.now = now


def assert_authority_order(rows: tuple[DecisionRow, ...]) -> None:
    """Assert total order and that only the current epoch grants confirmation or bytes."""
    assert [row.op_seq for row in rows] == list(range(1, len(rows) + 1))
    terminal_seen = False
    mint_high = 0
    decisions = {"granted", *(item.value for item in RefusalClass)}
    for row in rows:
        assert row.decision in decisions
        assert row.authority_time.tzinfo is not None and row.incarnation and row.key_id
        if terminal_seen:
            assert not (
                row.operation in {"begin_mint", "begin_confirm", "release"}
                and row.decision == "granted"
            )
        if row.operation == "begin_mint" and row.epoch is not None:
            mint_high = max(mint_high, row.epoch)
        if row.operation in {"begin_confirm", "release"} and row.decision == "granted":
            assert row.epoch == row.current_epoch == mint_high
        terminal_seen = terminal_seen or (
            row.operation == "terminal" and row.decision == RefusalClass.TERMINAL
        )


def assert_zero_byte_refusal(result: object, expected: RefusalClass) -> None:
    """Assert the exact refusal without permitting hidden payload or prepared bytes."""
    assert isinstance(result, ClaimRefusal)
    assert result.refusal is expected
    assert result.bytes_released == 0
    assert result.data is None


def child_disposition(result: ClaimRefusal) -> ChildDisposition:
    """Map only stale/terminal children to the non-poisoning step-aside exit."""
    if result.refusal in {RefusalClass.SUPERSEDED, RefusalClass.TERMINAL}:
        return ChildDisposition.STEP_ASIDE
    return ChildDisposition.FAIL_CLOSED
