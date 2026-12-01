"""Planted defects that prove the C14 X5 M1 contract tests bite."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any
from uuid import UUID

from x5_fence import (
    BeginEvent,
    CapabilityBase,
    ClaimGrant,
    ClaimRefusal,
    InMemoryClaimFence,
    PreparedKind,
    VerifiedInput,
)
from x5_ledger import DecisionRow


class QualificationFence(InMemoryClaimFence):
    """Fixture controls that arrange authority state without widening the frozen port."""

    def resigned_capability(
        self, capability: CapabilityBase, *, accepted_ref: str
    ) -> CapabilityBase:
        changed = replace(capability, accepted_ref=accepted_ref, signature="")
        return replace(
            changed,
            signature=self._sign(changed.key_id, self._cap_parts(changed)),
        )

    def resigned_grant(
        self,
        grant: ClaimGrant,
        *,
        claim_id: UUID | None = None,
        worker: str | None = None,
        epoch: int | None = None,
        incarnation: str | None = None,
        key_id: str | None = None,
    ) -> ClaimGrant:
        changed = replace(
            grant,
            claim_id=claim_id or grant.claim_id,
            worker=worker or grant.worker,
            epoch=grant.epoch if epoch is None else epoch,
            incarnation=incarnation or grant.incarnation,
            key_id=key_id or grant.key_id,
            signature="",
        )
        return replace(
            changed,
            signature=self._sign(changed.key_id, self._grant_parts(changed)),
        )

    async def rotate_authority(
        self, run_id: str, candidate: int, *, incarnation: str, key_id: str
    ) -> None:
        state = self._states[(run_id, candidate)]
        async with state.lock:
            changed = replace(
                state.capability, incarnation=incarnation, key_id=key_id, signature=""
            )
            state.capability = replace(
                changed,
                signature=self._sign(changed.key_id, self._cap_parts(changed)),
            )

    def recorded_grant(self, run_id: str, candidate: int, claim_id: UUID) -> ClaimGrant | None:
        record = self._states[(run_id, candidate)].claims.get(claim_id)
        return None if record is None else record.grant

    def grant_count(self, run_id: str, candidate: int) -> int:
        return len(self._states[(run_id, candidate)].claims)

    def epoch_high_water(self, run_id: str, candidate: int) -> int:
        return self._states[(run_id, candidate)].epoch_high_water

    def rows(self, run_id: str, candidate: int) -> tuple[DecisionRow, ...]:
        return self.ledger.rows(run_id, candidate)

    @asynccontextmanager
    async def hold_candidate(self, run_id: str, candidate: int) -> AsyncIterator[None]:
        """Expose the fixture lock so tests prove operations wait and preserve queue order."""
        async with self._states[(run_id, candidate)].lock:
            yield

    async def revoke(
        self,
        run_id: str,
        candidate: int,
        router_binding: str,
        kind: PreparedKind,
    ) -> None:
        state = self._states[(run_id, candidate)]
        async with state.lock:
            state.revoked.add((router_binding, kind))

    async def inject_recorded_epoch(
        self, run_id: str, candidate: int, claim_id: UUID, epoch: int
    ) -> None:
        state = self._states[(run_id, candidate)]
        async with state.lock:
            record = state.claims[claim_id]
            grant = record.grant
            record.grant = self._grant(state.capability, claim_id, grant.worker, epoch)


class RetryMintsFence(InMemoryClaimFence):
    """Defect: a stale retry takes a fresh epoch instead of stepping aside."""

    async def begin(
        self, cap: CapabilityBase, claim_id: UUID, worker: str
    ) -> ClaimGrant | ClaimRefusal:
        state = (
            self._states.get((cap.run_id, cap.candidate)) if self._valid_capability(cap) else None
        )
        pending = None
        if state is not None:
            async with state.lock:
                existing = state.claims.get(claim_id)
                if existing is not None and existing.grant.epoch < state.current_epoch:
                    epoch = max(state.current_epoch, state.epoch_high_water) + 1
                    grant = self._grant(cap, claim_id, worker, epoch)
                    pending = type(existing)(grant, self._fingerprint(cap))
                    state.claims[claim_id] = pending
                    state.current_epoch = state.epoch_high_water = epoch
                    state.current_claim_id = claim_id
                    self._record(state, "begin_mint", "granted", epoch, claim_id)
        if pending is None:
            return await super().begin(cap, claim_id, worker)
        assert state is not None
        await self.journal_hook(
            BeginEvent(cap.run_id, cap.candidate, claim_id, pending.grant.epoch)
        )
        return await self._confirm(state, pending)


class NoConfirmRecheckFence(InMemoryClaimFence):
    """Defect: confirmation returns the journaled grant without re-reading authority."""

    async def _confirm(self, state: Any, record: Any) -> ClaimGrant | ClaimRefusal:
        async with state.lock:
            record.state = "active"
            grant = record.grant
            self._record(state, "begin_confirm", "granted", grant.epoch, grant.claim_id)
            return grant


class NoLockSeqFence(InMemoryClaimFence):
    """Defect: read and append an operation sequence outside the Candidate lock."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._outside_lock_gate = asyncio.Barrier(2)

    async def record_outside_lock(
        self,
        run_id: str,
        candidate: int,
        operation: str,
        *,
        wait_for_peer: bool = True,
    ) -> DecisionRow:
        """Plant the frozen race: read, wait for a peer, then append the stale next value."""
        state = self._states[(run_id, candidate)]
        cap = state.capability
        sequence = self.ledger.next_sequence(run_id, candidate)
        if wait_for_peer:
            await self._outside_lock_gate.wait()
        return self.ledger.record_unchecked(
            run_id,
            candidate,
            sequence,
            operation,
            "granted",
            state.current_epoch,
            state.current_epoch,
            None,
            self.clock.now,
            cap.incarnation,
            cap.key_id,
        )


class AnyBindingFence(InMemoryClaimFence):
    """Defect: release returns the first accepted input of a kind, ignoring its binding."""

    async def release(
        self, grant: ClaimGrant, router_binding: str, kind: PreparedKind
    ) -> VerifiedInput | ClaimRefusal:
        state = self._states.get((grant.run_id, grant.candidate))
        if state is not None:
            router_binding = next(
                (binding for binding, accepted_kind in state.accepted if accepted_kind is kind),
                router_binding,
            )
        return await super().release(grant, router_binding, kind)
