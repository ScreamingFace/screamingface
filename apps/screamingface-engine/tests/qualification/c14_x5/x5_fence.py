"""FEATURE: the local C14 X5 M1 ClaimFence reference model and frozen protocol."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from uuid import UUID

from x5_ledger import BeginEvent, DecisionLedger, DecisionRow
from x5_ledger import LostJournalAcknowledgement as LostJournalAcknowledgement
from x5_oracles import REFUSAL_PRIORITY as REFUSAL_PRIORITY
from x5_oracles import (
    AcceptedInput,
    CapabilityBase,
    ClaimGrant,
    ClaimRefusal,
    ManualClock,
    PreparedKind,
    RefusalClass,
    VerifiedInput,
)


@dataclass(slots=True)
class _ClaimRecord:
    grant: ClaimGrant
    fingerprint: str
    state: str = "minted"


@dataclass(slots=True)
class _CandidateState:
    capability: CapabilityBase
    accepted: dict[tuple[str, PreparedKind], AcceptedInput]
    cutoff: datetime
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    current_epoch: int = 0
    epoch_high_water: int = 0
    current_claim_id: UUID | None = None
    claims: dict[UUID, _ClaimRecord] = field(default_factory=dict)
    revoked: set[tuple[str, PreparedKind]] = field(default_factory=set)
    terminal_reason: str | None = None
    swept_expired: bool = False


JournalHook = Callable[[BeginEvent], Awaitable[None]]


async def _journal_ok(event: BeginEvent) -> None:
    del event


class InMemoryClaimFence:
    """Reference ClaimFence: one event-loop lock and no external authority or I/O."""

    def __init__(
        self,
        keys: dict[str, bytes],
        clock: ManualClock,
        *,
        journal_hook: JournalHook = _journal_ok,
    ) -> None:
        self.keys = keys
        self.clock = clock
        self.journal_hook = journal_hook
        self.ledger = DecisionLedger()
        self._states: dict[tuple[str, int], _CandidateState] = {}

    @staticmethod
    def _encoded(parts: tuple[object, ...]) -> bytes:
        return json.dumps(parts, separators=(",", ":"), default=str).encode()

    def _sign(self, key_id: str, parts: tuple[object, ...]) -> str:
        return hmac.new(self.keys[key_id], self._encoded(parts), hashlib.sha256).hexdigest()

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

    def _valid(self, key_id: str, parts: tuple[object, ...], signature: str) -> bool:
        key = self.keys.get(key_id)
        expected = (
            "" if key is None else hmac.new(key, self._encoded(parts), hashlib.sha256).hexdigest()
        )
        return key is not None and hmac.compare_digest(signature, expected)

    def _valid_capability(self, cap: CapabilityBase) -> bool:
        return self._valid(cap.key_id, self._cap_parts(cap), cap.signature)

    def _valid_grant(self, grant: ClaimGrant) -> bool:
        return self._valid(grant.key_id, self._grant_parts(grant), grant.signature)

    def _fingerprint(self, cap: CapabilityBase) -> str:
        return hashlib.sha256(self._encoded(self._cap_parts(cap))).hexdigest()

    @staticmethod
    def _accepted_ref(accepted: Iterable[AcceptedInput]) -> str:
        values = sorted(
            (item.router_binding, item.kind.value, item.generation, item.digest)
            for item in accepted
        )
        return hashlib.sha256(InMemoryClaimFence._encoded(tuple(values))).hexdigest()

    def admit(
        self,
        *,
        run_id: str,
        candidate: int,
        accepted: tuple[AcceptedInput, ...],
        cutoff: datetime,
        incarnation: str,
        key_id: str,
    ) -> CapabilityBase:
        """Fixture-only admission; the frozen ClaimFence port deliberately starts at begin."""
        if not accepted or key_id not in self.keys:
            raise ValueError("an admitted Candidate needs accepted inputs and a signing key")
        accepted_ref = self._accepted_ref(accepted)
        parts = run_id, candidate, accepted_ref, cutoff.isoformat(), incarnation, key_id
        capability = CapabilityBase(*parts, self._sign(key_id, parts))
        key = run_id, candidate
        if key in self._states:
            raise ValueError("the Candidate is already admitted")
        mapping = {(item.router_binding, item.kind): item for item in accepted}
        if len(mapping) != len(accepted):
            raise ValueError("accepted Router binding and kind pairs must be unique")
        self._states[key] = _CandidateState(capability, mapping, cutoff)
        return capability

    def _grant(self, cap: CapabilityBase, claim_id: UUID, worker: str, epoch: int) -> ClaimGrant:
        parts = (
            cap.run_id,
            cap.candidate,
            claim_id,
            worker,
            epoch,
            cap.incarnation,
            cap.key_id,
            cap.cutoff,
        )
        return ClaimGrant(*parts, self._sign(cap.key_id, parts))

    def _record(
        self,
        state: _CandidateState,
        operation: str,
        decision: str,
        epoch: int | None,
        claim_id: UUID | None,
    ) -> DecisionRow:
        cap = state.capability
        return self.ledger.record(
            cap.run_id,
            cap.candidate,
            operation,
            decision,
            epoch,
            state.current_epoch,
            claim_id,
            self.clock.now,
            cap.incarnation,
            cap.key_id,
        )

    def _begin_refusal(
        self,
        state: _CandidateState,
        refusal: RefusalClass,
        claim_id: UUID,
        epoch: int | None,
    ) -> ClaimRefusal:
        operation = "begin_retry" if claim_id in state.claims else "begin_mint"
        self._record(state, operation, refusal.value, epoch, claim_id)
        return ClaimRefusal(refusal)

    def _expired(self, state: _CandidateState) -> bool:
        return state.swept_expired or self.clock.now >= state.cutoff

    def _begin_status(
        self,
        state: _CandidateState,
        cap: CapabilityBase,
        existing: _ClaimRecord | None,
        worker: str,
        fingerprint: str,
    ) -> RefusalClass | None:
        stale = existing is not None and existing.grant.epoch < state.current_epoch
        changed = existing is not None and (
            existing.grant.worker != worker or existing.fingerprint != fingerprint
        )
        future = existing is not None and existing.grant.epoch > state.current_epoch
        statuses = (
            (state.terminal_reason is not None, RefusalClass.TERMINAL),
            (stale, RefusalClass.SUPERSEDED),
            (self._expired(state), RefusalClass.EXPIRED),
            (bool(state.revoked), RefusalClass.REVOKED),
            (cap != state.capability or changed or future, RefusalClass.UNAVAILABLE),
        )
        return next((refusal for applies, refusal in statuses if applies), None)

    def _pending(
        self,
        state: _CandidateState,
        cap: CapabilityBase,
        claim_id: UUID,
        worker: str,
        fingerprint: str,
        existing: _ClaimRecord | None,
    ) -> _ClaimRecord:
        if existing is not None:
            self._record(state, "begin_retry", "granted", existing.grant.epoch, claim_id)
            return existing
        epoch = max(state.current_epoch, state.epoch_high_water) + 1
        record = _ClaimRecord(self._grant(cap, claim_id, worker, epoch), fingerprint)
        state.claims[claim_id] = record
        state.current_epoch = state.epoch_high_water = epoch
        state.current_claim_id = claim_id
        self._record(state, "begin_mint", "granted", epoch, claim_id)
        return record

    async def begin(
        self, cap: CapabilityBase, claim_id: UUID, worker: str
    ) -> ClaimGrant | ClaimRefusal:
        state = (
            self._states.get((cap.run_id, cap.candidate)) if self._valid_capability(cap) else None
        )
        if state is None:
            return ClaimRefusal(RefusalClass.UNAVAILABLE)
        fingerprint = self._fingerprint(cap)
        async with state.lock:
            existing = state.claims.get(claim_id)
            epoch = None if existing is None else existing.grant.epoch
            refusal = self._begin_status(state, cap, existing, worker, fingerprint)
            if refusal is not None:
                if existing is not None and refusal is RefusalClass.SUPERSEDED:
                    existing.state = "superseded"
                return self._begin_refusal(state, refusal, claim_id, epoch)
            pending = self._pending(state, cap, claim_id, worker, fingerprint, existing)
            event = BeginEvent(cap.run_id, cap.candidate, claim_id, pending.grant.epoch)
        await self.journal_hook(event)
        return await self._confirm(state, pending)

    async def _confirm(
        self, state: _CandidateState, record: _ClaimRecord
    ) -> ClaimGrant | ClaimRefusal:
        grant = record.grant
        async with state.lock:
            refusal: RefusalClass | None = None
            if state.terminal_reason is not None:
                refusal = RefusalClass.TERMINAL
            elif grant.epoch != state.current_epoch or state.current_claim_id != grant.claim_id:
                refusal = RefusalClass.SUPERSEDED
            elif self._expired(state):
                refusal = RefusalClass.EXPIRED
            elif state.revoked:
                refusal = RefusalClass.REVOKED
            elif (
                grant.incarnation != state.capability.incarnation
                or grant.key_id != state.capability.key_id
            ):
                refusal = RefusalClass.UNAVAILABLE
            if refusal is not None:
                record.state = "superseded" if refusal is RefusalClass.SUPERSEDED else "denied"
                self._record(state, "begin_confirm", refusal.value, grant.epoch, grant.claim_id)
                return ClaimRefusal(refusal)
            record.state = "active"
            self._record(state, "begin_confirm", "granted", grant.epoch, grant.claim_id)
            return grant

    async def release(
        self, grant: ClaimGrant, router_binding: str, kind: PreparedKind
    ) -> VerifiedInput | ClaimRefusal:
        state = (
            self._states.get((grant.run_id, grant.candidate)) if self._valid_grant(grant) else None
        )
        if state is None:
            return ClaimRefusal(RefusalClass.UNAVAILABLE)
        async with state.lock:
            accepted = state.accepted.get((router_binding, kind))
            record = state.claims.get(grant.claim_id)
            recorded = record is not None and grant == record.grant
            current = record is not None and (
                grant == record.grant
                and record.state == "active"
                and grant.epoch == state.current_epoch
                and state.current_claim_id == grant.claim_id
                and grant.incarnation == state.capability.incarnation
                and grant.key_id == state.capability.key_id
            )
            integrity_failure = (
                not recorded
                or grant.epoch > state.current_epoch
                or (grant.epoch == state.current_epoch and not current)
            )
            statuses = (
                (integrity_failure, RefusalClass.UNAVAILABLE),
                (state.terminal_reason is not None, RefusalClass.TERMINAL),
                (grant.epoch < state.current_epoch, RefusalClass.SUPERSEDED),
                (self._expired(state), RefusalClass.EXPIRED),
                ((router_binding, kind) in state.revoked, RefusalClass.REVOKED),
                (accepted is None, RefusalClass.UNAVAILABLE),
            )
            refusal = next((value for applies, value in statuses if applies), None)
            if refusal is not None:
                self._record(state, "release", refusal.value, grant.epoch, grant.claim_id)
                return ClaimRefusal(refusal)
            assert accepted is not None
            self._record(state, "release", "granted", grant.epoch, grant.claim_id)
            return VerifiedInput(kind, accepted.digest, accepted.data)

    async def terminal(self, run_id: str, candidate: int, reason: str) -> None:
        state = self._states[(run_id, candidate)]
        async with state.lock:
            if state.terminal_reason is None:
                state.terminal_reason = reason
                self._record(state, "terminal", "terminal", state.current_epoch, None)

    async def sweep(self, now: datetime) -> None:
        for state in self._states.values():
            async with state.lock:
                state.swept_expired = state.swept_expired or now >= state.cutoff


class ClaimFence(Protocol):
    async def begin(
        self, cap: CapabilityBase, claim_id: UUID, worker: str
    ) -> ClaimGrant | ClaimRefusal: ...

    async def release(
        self, grant: ClaimGrant, router_binding: str, kind: PreparedKind
    ) -> VerifiedInput | ClaimRefusal: ...

    async def terminal(self, run_id: str, candidate: int, reason: str) -> None: ...

    async def sweep(self, now: datetime) -> None: ...
