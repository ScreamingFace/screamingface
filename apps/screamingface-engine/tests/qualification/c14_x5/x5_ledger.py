"""FEATURE: total-order evidence for the local C14 X5 M1 authority model."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True, slots=True)
class DecisionRow:
    run_id: str
    candidate: int
    op_seq: int
    operation: str
    decision: str
    epoch: int | None
    current_epoch: int
    claim_id: UUID | None
    authority_time: datetime
    incarnation: str
    key_id: str


@dataclass(frozen=True, slots=True)
class BeginEvent:
    run_id: str
    candidate: int
    claim_id: UUID
    epoch: int


class LostJournalAcknowledgement(RuntimeError):
    """The journal durably accepted a mint but its acknowledgement was lost."""


class DecisionLedger:
    """Append-only rows whose sequence is allocated while the Candidate lock is held."""

    def __init__(self) -> None:
        self._rows: list[DecisionRow] = []
        self._next: dict[tuple[str, int], int] = {}

    def next_sequence(self, run_id: str, candidate: int) -> int:
        return self._next.get((run_id, candidate), 0) + 1

    def record(
        self,
        run_id: str,
        candidate: int,
        operation: str,
        decision: str,
        epoch: int | None,
        current_epoch: int,
        claim_id: UUID | None,
        authority_time: datetime,
        incarnation: str,
        key_id: str,
    ) -> DecisionRow:
        key = run_id, candidate
        op_seq = self.next_sequence(run_id, candidate)
        self._next[key] = op_seq
        return self.record_unchecked(
            run_id,
            candidate,
            op_seq,
            operation,
            decision,
            epoch,
            current_epoch,
            claim_id,
            authority_time,
            incarnation,
            key_id,
        )

    def record_unchecked(
        self,
        run_id: str,
        candidate: int,
        op_seq: int,
        operation: str,
        decision: str,
        epoch: int | None,
        current_epoch: int,
        claim_id: UUID | None,
        authority_time: datetime,
        incarnation: str,
        key_id: str,
    ) -> DecisionRow:
        """Append a supplied sequence for negative controls; production-like code uses record."""
        row = DecisionRow(
            run_id,
            candidate,
            op_seq,
            operation,
            decision,
            epoch,
            current_epoch,
            claim_id,
            authority_time,
            incarnation,
            key_id,
        )
        self._rows.append(row)
        key = run_id, candidate
        self._next[key] = max(self._next.get(key, 0), op_seq)
        return row

    def rows(self, run_id: str, candidate: int) -> tuple[DecisionRow, ...]:
        return tuple(
            row for row in self._rows if (row.run_id, row.candidate) == (run_id, candidate)
        )
