from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID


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


def authority_order_payload(
    run_id: str, candidate: int, op_seq: int, operation: str, decision: str, epoch: int | None
) -> dict[str, object]:
    return {
        "run_id": run_id,
        "candidate": candidate,
        "op_seq": op_seq,
        "operation": operation,
        "decision": decision,
        "epoch": epoch,
    }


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


ClaimDecision = ClaimGrant | ClaimRefusal
ReleaseDecision = VerifiedInput | ClaimRefusal


class CapabilitySigner:
    def __init__(self, keys: dict[str, bytes]) -> None:
        self.keys = keys

    @staticmethod
    def _encoded(parts: tuple[object, ...]) -> bytes:
        return json.dumps(parts, separators=(",", ":"), default=str).encode()

    @staticmethod
    def _cap_parts(cap: CapabilityBase) -> tuple[object, ...]:
        return (
            cap.run_id,
            cap.candidate,
            cap.accepted_ref,
            cap.cutoff,
            cap.incarnation,
            cap.key_id,
        )

    @staticmethod
    def _grant_parts(grant: ClaimGrant) -> tuple[object, ...]:
        return (
            grant.run_id,
            grant.candidate,
            grant.claim_id,
            grant.worker,
            grant.epoch,
            grant.incarnation,
            grant.key_id,
            grant.cutoff,
        )

    def _sign(self, key_id: str, parts: tuple[object, ...]) -> str:
        return hmac.new(self.keys[key_id], self._encoded(parts), hashlib.sha256).hexdigest()

    def _valid_capability(self, cap: CapabilityBase) -> bool:
        key = self.keys.get(cap.key_id)
        expected = (
            ""
            if key is None
            else hmac.new(key, self._encoded(self._cap_parts(cap)), hashlib.sha256).hexdigest()
        )
        return key is not None and hmac.compare_digest(cap.signature, expected)

    def _valid_grant(self, grant: ClaimGrant) -> bool:
        key = self.keys.get(grant.key_id)
        expected = (
            ""
            if key is None
            else hmac.new(key, self._encoded(self._grant_parts(grant)), hashlib.sha256).hexdigest()
        )
        return key is not None and hmac.compare_digest(grant.signature, expected)

    def _cap_fingerprint(self, cap: CapabilityBase) -> str:
        return hashlib.sha256(self._encoded(self._cap_parts(cap))).hexdigest()

    def _capability(
        self,
        run_id: str,
        candidate: int,
        accepted_ref: str,
        cutoff: str,
        incarnation: str,
        key_id: str,
    ) -> CapabilityBase:
        unsigned = CapabilityBase(run_id, candidate, accepted_ref, cutoff, incarnation, key_id, "")
        return CapabilityBase(
            run_id,
            candidate,
            accepted_ref,
            cutoff,
            incarnation,
            key_id,
            self._sign(key_id, self._cap_parts(unsigned)),
        )

    def _grant(
        self,
        run_id: str,
        candidate: int,
        claim_id: UUID,
        worker: str,
        epoch: int,
        incarnation: str,
        key_id: str,
        cutoff: datetime | str,
    ) -> ClaimGrant:
        cutoff_text = cutoff if isinstance(cutoff, str) else cutoff.isoformat()
        unsigned = ClaimGrant(
            run_id, candidate, claim_id, worker, epoch, incarnation, key_id, cutoff_text, ""
        )
        parts = self._grant_parts(unsigned)
        return ClaimGrant(
            run_id,
            candidate,
            claim_id,
            worker,
            epoch,
            incarnation,
            key_id,
            cutoff_text,
            self._sign(key_id, parts),
        )


def child_disposition(refusal: ClaimRefusal) -> ChildDisposition:
    if refusal.refusal in (RefusalClass.SUPERSEDED, RefusalClass.TERMINAL):
        return ChildDisposition.STEP_ASIDE
    return ChildDisposition.FAIL_CLOSED


class ClaimFence(Protocol):
    async def begin(
        self, cap: CapabilityBase, claim_id: UUID, worker: str
    ) -> ClaimGrant | ClaimRefusal: ...

    async def release(
        self, grant: ClaimGrant, router_binding: str, kind: PreparedKind
    ) -> VerifiedInput | ClaimRefusal: ...

    async def terminal(self, run_id: str, candidate: int, reason: str) -> None: ...

    async def sweep(self, now: datetime) -> None: ...


@dataclass(frozen=True, slots=True)
class FakeWorker:
    """DB-free child behavior pinned to the shared refusal contract."""

    provider_calls: int = 0

    def disposition(self, result: ReleaseDecision) -> ChildDisposition | None:
        return child_disposition(result) if isinstance(result, ClaimRefusal) else None
