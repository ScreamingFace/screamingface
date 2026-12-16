"""FEATURE: structural C14 X5 M2 fence protocol decoupled from DB and broker clients.

INVARIANT: this module imports only the standard library plus `x5_oracles` and `x5_ledger`.
Neither `asyncpg`, `nats`, `testcontainers`, nor `x4_world` may appear directly or transitively.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from x5_ledger import DecisionRow
from x5_oracles import ClaimRefusal, PreparedKind, VerifiedInput


class ClockLike(Protocol):
    now: datetime


class M2Fence(Protocol):
    """Minimal async fence contract shared by the in-memory and PostgreSQL M2 worlds."""

    @property
    def clock(self) -> ClockLike: ...

    async def begin(self, cap: Any, claim_id: UUID, worker: str) -> Any: ...

    async def release(
        self, grant: Any, router_binding: str, kind: PreparedKind
    ) -> VerifiedInput | ClaimRefusal: ...

    async def terminal(self, admission_id: str, slot_index: int, reason: str) -> None: ...

    async def revoke(
        self, admission_id: str, slot_index: int, router_binding: str, kind: PreparedKind
    ) -> None: ...

    async def read_rows(self, admission_id: str, slot_index: int) -> tuple[DecisionRow, ...]: ...

    async def read_grant_count(self, admission_id: str, slot_index: int) -> int: ...

    async def read_epoch_high_water(self, admission_id: str, slot_index: int) -> int: ...


class WorldFactory(Protocol):
    """Async per-test factory yielding a fresh M2 World on either memory or PostgreSQL."""

    async def __call__(
        self,
        *,
        naive: bool = False,
        journal_hook: Any = None,
        claims_max_age_s: float | None = None,
    ) -> Any: ...


class InMemoryFenceBridge:
    """Thin adapter letting `QualificationFence` satisfy `M2Fence` while preserving sync readers."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    @property
    def clock(self) -> ClockLike:
        return self._inner.clock

    async def begin(self, cap: Any, claim_id: UUID, worker: str) -> Any:
        return await self._inner.begin(cap, claim_id, worker)

    async def release(
        self, grant: Any, router_binding: str, kind: PreparedKind
    ) -> VerifiedInput | ClaimRefusal:
        return await self._inner.release(grant, router_binding, kind)

    async def terminal(self, admission_id: str, slot_index: int, reason: str) -> None:
        await self._inner.terminal(admission_id, slot_index, reason)

    async def revoke(
        self, admission_id: str, slot_index: int, router_binding: str, kind: PreparedKind
    ) -> None:
        await self._inner.revoke(admission_id, slot_index, router_binding, kind)

    def rows(self, admission_id: str, slot_index: int) -> tuple[DecisionRow, ...]:
        return tuple(self._inner.rows(admission_id, slot_index))

    def grant_count(self, admission_id: str, slot_index: int) -> int:
        return int(self._inner.grant_count(admission_id, slot_index))

    def epoch_high_water(self, admission_id: str, slot_index: int) -> int:
        return int(self._inner.epoch_high_water(admission_id, slot_index))

    async def read_rows(self, admission_id: str, slot_index: int) -> tuple[DecisionRow, ...]:
        return self.rows(admission_id, slot_index)

    async def read_grant_count(self, admission_id: str, slot_index: int) -> int:
        return self.grant_count(admission_id, slot_index)

    async def read_epoch_high_water(self, admission_id: str, slot_index: int) -> int:
        return self.epoch_high_water(admission_id, slot_index)


async def assert_durable_terminals(outcomes: Iterable[Any]) -> None:
    """INVARIANT: an outcome settles its Run only with exactly one committed `terminal` decision
    for that admission and slot, an expired delivery refused before any grant or read included.
    Its frame, outcome and ACK prove nothing: the Engine logs a failed outcome write and still
    acks. WHY decision rows, not grants: a missing grant never skips this check."""
    bad = []
    for out in outcomes:
        rows = await out.fence.read_rows(out.admission_id, out.slot_index)
        if out.seen and [r.decision for r in rows if r.operation == "terminal"] != ["terminal"]:
            seen = [(o.status, o.error_code) for _, o in out.seen]
            ops = [(r.operation, r.decision) for r in rows]
            bad.append(f"{out.admission_id}/{out.slot_index}: outcomes {seen}, decisions {ops}")
    assert not bad, f"settled without exactly one committed terminal: {'; '.join(bad)}"
