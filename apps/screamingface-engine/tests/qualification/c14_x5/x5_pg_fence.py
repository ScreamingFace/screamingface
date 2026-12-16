"""FEATURE: generalized PostgreSQL 16 C14 claim fence on `c14_g4_candidate_v2`.

STORY: runs M2 schedules and C1-C5 parity checks on one disposable `x4_postgres` container
against that pinned schema and the pure `x5_pg_decisions` tables, with the `NaivePgFence` control.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import x5_pg_decisions as d
import x5_pg_profiles as p
from x5_ledger import BeginEvent, DecisionRow
from x5_oracles import ClaimRefusal, ManualClock, PreparedKind, RefusalClass, VerifiedInput
from x5_pg_bootstrap import seed_admission

JournalHook = Callable[[BeginEvent], Awaitable[None]]
S, SQL = p.SCHEMA_NAME, p.FENCE_SQL
_RETRY = (asyncpg.SerializationError, asyncpg.DeadlockDetectedError)


async def _run_tx[T](pool: Any, fn: Callable[[Any], Awaitable[T]]) -> T:
    """Execute one SERIALIZABLE unit with bounded retries on 40001/40P01 contention."""
    for attempt in range(20):
        try:
            async with pool.acquire() as conn, conn.transaction(isolation="serializable"):
                return await fn(conn)
        except _RETRY:
            if attempt == 19:
                raise
            await asyncio.sleep(0.005 * (attempt + 1))
    raise AssertionError("unreachable")


def _as_dict(rec: Any) -> dict[str, Any] | None:
    return None if rec is None else dict(rec)


class PostgresGeneralizedFence:
    """Real PG claim fence over `c14_g4_candidate_v2` keyed by (admission_id, slot_index)."""

    _skip_epoch_check: bool = False

    def __init__(
        self,
        pool: Any,
        keys: Mapping[str, bytes],
        clock: ManualClock,
        *,
        incarnation: UUID,
        key_id: str = "k1",
        journal_hook: JournalHook | None = None,
    ) -> None:
        self._pool, self._signer, self.clock = pool, d.GeneralizedSigner(keys), clock
        self._incarnation, self._key_id, self._journal_hook = incarnation, key_id, journal_hook

    async def _admit(
        self, kind: d.AdmissionKind, slot: int, opts: dict[str, Any]
    ) -> tuple[str, d.GeneralizedCapability]:
        p.validate_slot(kind, slot)
        adm, now = uuid4(), self.clock.now
        t_read = opts.pop("cutoff", None) or (now + timedelta(hours=1))
        times = (now, t_read, t_read + timedelta(minutes=5))
        in_kind = opts.pop("kind", PreparedKind.DEFINITION).value
        base: dict[str, Any] = dict(
            adm_id=adm, kind=kind, run_id=None, topic=None, slot_index=slot, in_kind=in_kind
        )
        base.update(
            binding=opts.pop("router_binding", "router-a"), payload=opts.pop("payload", b"bytes")
        )
        base.update(times=times, incarnation=self._incarnation, key_id=self._key_id, **opts)
        digest = await _run_tx(self._pool, lambda c: seed_admission(c, **base))
        head = (kind, str(adm), slot, digest, t_read.isoformat())
        return str(adm), self._signer.issue_capability(*head, str(self._incarnation), self._key_id)

    async def admit_run(
        self, *, slot_index: int = 0, run_id: str | None = None, **opts: Any
    ) -> tuple[str, d.GeneralizedCapability]:
        opts["run_id"] = run_id or f"run-{uuid4().hex[:12]}"
        return await self._admit("run", slot_index, opts)

    async def admit_get(self, *, topic: str, **opts: Any) -> tuple[str, d.GeneralizedCapability]:
        opts["topic"] = topic
        return await self._admit("get", 0, opts)

    def _grant(
        self, row: dict[str, Any], cap: d.GeneralizedCapability, cid: UUID, worker: str, ep: int
    ) -> d.GeneralizedClaimGrant:
        head = (row["admission_kind"], cap.admission_id, cap.slot_index, cid, worker, ep)
        tail = (str(row["authority_incarnation"]), row["authority_key_id"], cap.cutoff)
        return self._signer.issue_grant(*head, *tail)

    async def _lock(self, conn: Any, adm: UUID, slot: int) -> dict[str, Any] | None:
        q = f"SELECT admission_kind FROM {S}.admission_decisions WHERE admission_id=$1"
        kind = await conn.fetchval(q, adm)
        sql = p.LOCK_AUTHORITY_RUN_SQL if kind == "run" else p.LOCK_AUTHORITY_GET_SQL
        return None if kind not in {"run", "get"} else _as_dict(await conn.fetchrow(sql, adm, slot))

    async def _decide(
        self,
        conn: Any,
        row: dict[str, Any],
        key: tuple[UUID, int],
        op: str,
        dec: str,
        claim: UUID | None,
        epoch: int | None,
    ) -> None:
        adm, slot, seq = key[0], key[1], int(row["op_seq"]) + 1
        await conn.execute(SQL["opseq"], adm, slot, seq)
        head = (adm, slot, seq, op, claim, epoch, dec, self.clock.now)
        await conn.execute(SQL["dec"], *head, row["authority_incarnation"], row["authority_key_id"])

    async def _mint_or_retry(
        self,
        conn: Any,
        row: dict[str, Any],
        rec: dict[str, Any] | None,
        cap: d.GeneralizedCapability,
        adm: UUID,
        cid: UUID,
        worker: str,
        fp: str,
    ) -> d.GeneralizedClaimGrant | dict[str, Any]:
        key = (adm, cap.slot_index)
        if rec is not None:
            ep = int(rec["granted_epoch"])
            await self._decide(conn, row, key, "begin_retry", "granted", cid, ep)
            return self._grant(row, cap, cid, worker, ep) if rec["state"] == "active" else rec
        ep, ev = max(int(row["current_epoch"]), int(row["epoch_high_water"])) + 1, uuid4()
        inc, kid = row["authority_incarnation"], row["authority_key_id"]
        await conn.execute(SQL["fupd"], adm, cap.slot_index, ep, cid, worker)
        g = (adm, cap.slot_index, cid, worker, fp, ep, inc, kid, row["t_read"], ev, self.clock.now)
        await conn.execute(SQL["mint"], *g)
        ev_args = (ev, adm, cap.slot_index, json.dumps({"claim_id": str(cid), "epoch": ep}))
        await conn.execute(SQL["ev"], *ev_args, self.clock.now)
        await self._decide(conn, row, key, "begin_mint", "granted", cid, ep)
        # WHY: confirm must act on exactly the row this transaction commits.
        return dict(await conn.fetchrow(SQL["grant"], adm, cap.slot_index, cid))

    async def _begin_phase(
        self, cap: d.GeneralizedCapability, adm: UUID, cid: UUID, worker: str, fp: str
    ) -> d.GeneralizedClaimGrant | ClaimRefusal | dict[str, Any]:
        async def _tx(conn: Any) -> d.GeneralizedClaimGrant | ClaimRefusal | dict[str, Any]:
            row = await self._lock(conn, adm, cap.slot_index)
            if row is None or not row["authority_open"]:
                return ClaimRefusal(RefusalClass.UNAVAILABLE)
            rec = _as_dict(await conn.fetchrow(SQL["grant"], adm, cap.slot_index, cid))
            q = f"SELECT kind,payload FROM {S}.authority_events WHERE admission_id IS NULL"
            evs = [(r["kind"], r["payload"]) for r in await conn.fetch(q)]
            ret = d.retirement_proved(evs, cap.incarnation, cap.key_id)
            rev = bool(await conn.fetchval(SQL["rev"], adm, cap.slot_index))
            f = d.BeginFacts(
                cap, worker, fp, row, rec, self.clock.now, d.terminal_state(row), ret, rev
            )
            ref = d.begin_refusal(f)
            if ref is not None:
                if rec is not None and ref is RefusalClass.SUPERSEDED:
                    await conn.execute(
                        f"UPDATE {S}.claim_grants SET state='superseded' WHERE id=$1", rec["id"]
                    )
                op, ep = ("begin_retry", int(rec["granted_epoch"])) if rec else ("begin_mint", None)
                await self._decide(conn, row, (adm, cap.slot_index), op, ref.value, cid, ep)
                return ClaimRefusal(ref)
            return await self._mint_or_retry(conn, row, rec, cap, adm, cid, worker, fp)

        return await _run_tx(self._pool, _tx)

    async def _confirm_phase(
        self, cap: d.GeneralizedCapability, adm: UUID, cid: UUID, worker: str, snap: dict[str, Any]
    ) -> d.GeneralizedClaimGrant | ClaimRefusal:
        key, epoch = (adm, cap.slot_index), int(snap["granted_epoch"])

        async def _tx(conn: Any) -> d.GeneralizedClaimGrant | ClaimRefusal:
            row = await self._lock(conn, adm, cap.slot_index)
            if row is None or not row["authority_open"]:
                return ClaimRefusal(RefusalClass.UNAVAILABLE)  # INVARIANT: no write while closed
            rec = _as_dict(await conn.fetchrow(SQL["grant"], adm, cap.slot_index, cid))
            inc, kid = row["authority_incarnation"], row["authority_key_id"]
            pair = d.same_pair(cap.incarnation, cap.key_id, inc, kid)
            rev = bool(await conn.fetchval(SQL["rev"], adm, cap.slot_index))
            ref, st, stamp = d.confirm_outcome(row, rec, snap, pair, rev, self.clock.now)
            if st is not None:
                await conn.execute(SQL["confirm"], adm, cap.slot_index, cid, st, stamp)
            dec = "granted" if ref is None else ref.value
            await self._decide(conn, row, key, "begin_confirm", dec, cid, epoch)
            return (
                ClaimRefusal(ref) if ref is not None else self._grant(row, cap, cid, worker, epoch)
            )

        return await _run_tx(self._pool, _tx)

    async def begin(
        self, cap: Any, claim_id: UUID, worker: str
    ) -> d.GeneralizedClaimGrant | ClaimRefusal:
        if not isinstance(cap, d.GeneralizedCapability) or not self._signer.valid_capability(cap):
            return ClaimRefusal(RefusalClass.UNAVAILABLE)
        adm, fp = UUID(cap.admission_id), self._signer.capability_fingerprint(cap)
        phase = await self._begin_phase(cap, adm, claim_id, worker, fp)
        if not isinstance(phase, dict):
            return phase
        if self._journal_hook is not None:
            ep = int(phase["granted_epoch"])
            await self._journal_hook(BeginEvent(cap.admission_id, cap.slot_index, claim_id, ep))
        return await self._confirm_phase(cap, adm, claim_id, worker, phase)

    async def release(
        self, grant: Any, router_binding: str, kind: PreparedKind
    ) -> VerifiedInput | ClaimRefusal:
        if not isinstance(grant, d.GeneralizedClaimGrant) or not self._signer.valid_grant(grant):
            return ClaimRefusal(RefusalClass.UNAVAILABLE)
        adm = UUID(grant.admission_id)

        async def _tx(conn: Any) -> VerifiedInput | ClaimRefusal:
            row = await self._lock(conn, adm, grant.slot_index)
            if row is None or not row["authority_open"]:
                return ClaimRefusal(RefusalClass.UNAVAILABLE)  # INVARIANT: no write while closed
            rec = _as_dict(await conn.fetchrow(SQL["grant"], adm, grant.slot_index, grant.claim_id))
            b_args = (adm, grant.slot_index, router_binding, kind.value)
            bnd = _as_dict(await conn.fetchrow(p.BINDING_AUTHORITY_SQL, *b_args))
            cur, inc, kid = (
                int(row["current_epoch"]),
                row["authority_incarnation"],
                row["authority_key_id"],
            )
            # INVARIANT: identity compares only the presented grant with its recorded grant, so a
            # genuine grant learns terminal, superseded, expired or revoked before current checks.
            ident = (
                rec is not None
                and rec["worker"] == grant.worker
                and int(rec["granted_epoch"]) == grant.epoch
                and d.same_pair(rec["incarnation"], rec["key_id"], grant.incarnation, grant.key_id)
                and d.same_instant(rec["cutoff"], grant.cutoff)
            )
            # WHY: the naive control drops both the epoch check and the current-grant check.
            naive, ver = self._skip_epoch_check, p.verified_payload(bnd)
            current = naive or (
                rec is not None and rec["state"] == "active" and d.record_current(rec, row)
            )
            rev = bnd is not None and bnd["revoked_at"] is not None
            ok = d.same_pair(grant.incarnation, grant.key_id, inc, kid) and ver is not None
            r_args = (
                bool(row["authority_open"]),
                ident,
                d.terminal_state(row),
                not naive and grant.epoch < cur,
                self.clock.now >= row["t_read"],
            )
            ref = d.release_refusal(d.ReleaseFacts(*r_args, rev, current, ok))
            dec = "granted" if ref is None else ref.value
            await self._decide(
                conn, row, (adm, grant.slot_index), "release", dec, grant.claim_id, grant.epoch
            )
            if ref is not None or bnd is None or ver is None:
                return ClaimRefusal(RefusalClass.UNAVAILABLE if ref is None else ref)
            return VerifiedInput(kind, str(bnd["digest"]), ver)

        return await _run_tx(self._pool, _tx)

    async def terminal(self, admission_id: str, slot_index: int, reason: str) -> None:
        """INVARIANT: the first terminal stands. A GET's `reason` is its outcome's status, which
        the SQL writer records or refuses; a refused write rolls back and stamps nothing."""
        adm = UUID(admission_id)

        async def _tx(conn: Any) -> None:
            row = await self._lock(conn, adm, slot_index)
            if row is None or row["terminal_reason"] is not None:
                return
            if row["admission_kind"] == "get" and not await conn.fetchval(
                f"SELECT {S}.record_get_terminal($1,$2,$3)", adm, reason, self.clock.now
            ):
                raise RuntimeError(f"GET {admission_id}: an earlier terminal kind already won")
            await conn.execute(SQL["term"], adm, slot_index, reason, self.clock.now)
            await self._decide(
                conn, row, (adm, slot_index), "terminal", RefusalClass.TERMINAL.value, None, None
            )

        await _run_tx(self._pool, _tx)

    async def revoke(
        self, admission_id: str, slot_index: int, router_binding: str, kind: PreparedKind
    ) -> None:
        args = (UUID(admission_id), slot_index, router_binding, kind.value, self.clock.now)
        await _run_tx(self._pool, lambda c: c.execute(SQL["revoke"], *args))

    async def _val(self, sql: str, *args: Any) -> Any:
        async with self._pool.acquire() as conn:
            return await conn.fetchval(sql, *args)

    async def read_rows(self, admission_id: str, slot_index: int) -> tuple[DecisionRow, ...]:
        async with self._pool.acquire() as conn:
            records = await conn.fetch(SQL["rows"], UUID(admission_id), slot_index)
        high, out = 0, []
        for r in records:
            ep = None if r["epoch"] is None else int(r["epoch"])
            high = max(high, ep) if r["operation"] == "begin_mint" and ep is not None else high
            a = (
                admission_id,
                slot_index,
                int(r["op_seq"]),
                str(r["operation"]),
                str(r["decision"]),
                ep,
            )
            b = (high, r["claim_id"], r["authority_at"], str(r["incarnation"]), str(r["key_id"]))
            out.append(DecisionRow(*a, *b))
        return tuple(out)

    async def read_grant_count(self, admission_id: str, slot_index: int) -> int:
        q = f"SELECT COUNT(*) FROM {S}.claim_grants WHERE admission_id=$1 AND slot_index=$2"
        return int(await self._val(q, UUID(admission_id), slot_index))

    async def read_epoch_high_water(self, admission_id: str, slot_index: int) -> int:
        q = f"SELECT epoch_high_water FROM {S}.claim_fences WHERE admission_id=$1 AND slot_index=$2"
        return int(await self._val(q, UUID(admission_id), slot_index))

    async def read_run_deadline(self, run_id: str) -> datetime | None:
        return await self._val("SELECT deadline_at FROM public.runs WHERE id=$1", run_id)

    async def read_admission_kind(self, admission_id: str) -> tuple[str, str | None]:
        async with self._pool.acquire() as conn:
            q = f"SELECT admission_kind,run_id FROM {S}.admission_decisions WHERE admission_id=$1"
            row = await conn.fetchrow(q, UUID(admission_id))
            assert row is not None
            return str(row["admission_kind"]), row["run_id"]

    async def read_input_holds(self, admission_id: str) -> tuple[tuple[str, datetime], ...]:
        q = f"SELECT input_kind,hold_until FROM {S}.input_holds WHERE admission_id=$1 ORDER BY 1"
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(q, UUID(admission_id))
        return tuple((str(r["input_kind"]), r["hold_until"]) for r in rows)

    async def insert_raw_slot(self, admission_id: str, kind: str, slot_index: int) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(SQL["slot"], UUID(admission_id), kind, slot_index)


class NaivePgFence(PostgresGeneralizedFence):
    """Planted control: skips the epoch check on SQL release, releasing stale bytes."""

    _skip_epoch_check: bool = True
