from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime
from uuid import UUID, uuid4

import asyncpg
from x4_faults import journal_epoch, validate_recovery_evidence
from x4_journal import (
    FsyncJsonlJournal,
    JournalEvent,
    replay_storage_event,
    restore_fence,
)
from x4_metrics import replay_authority_decisions, wait_barrier
from x4_models import RecoveryPolicy, RestoreReceipt, TransactionReceipt
from x4_repository import X4Repository, move_quota_rows
from x4_schema import has_live_holds, quota_drop, quota_move


class X4Lifecycle:
    def __init__(self, repository: X4Repository, journal: FsyncJsonlJournal) -> None:
        self.repository = repository
        self.journal = journal
        self.sweep_barrier: tuple[asyncio.Event, asyncio.Event] | None = None
        self.hold_checker = has_live_holds

    async def _lock_generation(
        self, conn: asyncpg.Connection, generation_id: UUID
    ) -> asyncpg.Record | None:
        started = time.perf_counter()
        query = "SELECT * FROM c14_x4.generations WHERE id=$1 FOR UPDATE"
        row = await conn.fetchrow(query, generation_id)
        self.repository.metrics.lock_ms.append((time.perf_counter() - started) * 1000)
        return row

    async def _after_hold_delete(self, generation_id: UUID) -> None:
        await wait_barrier(self.sweep_barrier)

    async def sweep(self, now: datetime) -> None:
        async def expire(conn: asyncpg.Connection, receipt: TransactionReceipt) -> None:
            generation_ids = await conn.fetch(
                "SELECT DISTINCT generation_id FROM c14_x4.holds WHERE hold_until<=$1 "
                "ORDER BY generation_id",
                now,
            )
            ids = [row["generation_id"] for row in generation_ids]
            rows = [await self._lock_generation(conn, gen) for gen in ids]
            changes = []
            for row in rows:
                assert row is not None
                gone = await conn.fetchrow(
                    "SELECT count(*) deleted,max(hold_until) cutoff FROM c14_x4.holds "
                    "WHERE generation_id=$1 AND hold_until<=$2",
                    row["id"],
                    now,
                )
                assert gone is not None
                left = row["active_holds"] - gone["deleted"]
                target = "expired" if now >= row["base_expiry"] else "committed"
                changes.append((row, gone["cutoff"], left, row["state"] if left else target))
            await move_quota_rows(conn, [(r, "held", t) for r, _, left, t in changes if not left])
            await conn.fetch(
                "SELECT run_id,generation_id FROM c14_x4.holds WHERE generation_id=ANY($1::uuid[]) "
                "AND hold_until<=$2 ORDER BY run_id,generation_id FOR UPDATE",
                ids,
                now,
            )
            await conn.execute(
                "DELETE FROM c14_x4.holds WHERE generation_id=ANY($1::uuid[]) AND hold_until<=$2",
                ids,
                now,
            )
            for row, cutoff, remaining, target in changes:
                await self._after_hold_delete(row["id"])
                await conn.execute(
                    "UPDATE c14_x4.generations SET active_holds=$2,"
                    "hold_cutoff=GREATEST(hold_cutoff,$3),state=$4 WHERE id=$1",
                    row["id"],
                    remaining,
                    cutoff,
                    target,
                )

        await self.repository.run_serializable("hold-sweep", expire)

    async def expire_unheld(self, now: datetime) -> None:
        async def expire(conn: asyncpg.Connection, receipt: TransactionReceipt) -> None:
            sql = "SELECT id FROM c14_x4.generations WHERE state IN ('committed','staged') "
            rows = await conn.fetch(sql + "AND active_holds=0 AND base_expiry<=$1 ORDER BY id", now)
            ids = [row["id"] for row in rows]
            await conn.fetch(
                "SELECT id FROM c14_x4.logical_keys WHERE staged_generation_id=ANY($1::uuid[]) "
                "ORDER BY id FOR UPDATE",
                ids,
            )
            locked = [await self._lock_generation(conn, gen) for gen in ids]
            sources = {"committed", "staged"}
            expired = [r for r in locked if r and r["state"] in sources and not r["active_holds"]]
            await move_quota_rows(conn, [(r, r["state"], "expired") for r in expired])
            for row in expired:
                source = row["state"]
                await conn.execute(
                    "UPDATE c14_x4.generations SET state='expired' WHERE id=$1", row["id"]
                )
                if source == "staged":
                    sql = "UPDATE c14_x4.logical_keys SET staged_generation_id=NULL "
                    await conn.execute(sql + "WHERE staged_generation_id=$1", row["id"])

        await self.repository.run_serializable("expire-unheld", expire)

    async def revoke(self, generation_id: str) -> None:
        event_id = uuid4()
        data = {"generation_id": generation_id}

        async def mark(conn: asyncpg.Connection, receipt: TransactionReceipt) -> None:
            await conn.execute(
                "UPDATE c14_x4.generations SET revoked_at=clock_timestamp() WHERE id=$1",
                UUID(generation_id),
            )
            await conn.execute(
                "INSERT INTO c14_x4.authority_events(event_id,kind,payload) "
                "VALUES($1,'revoke',$2::jsonb)",
                event_id,
                json.dumps(data),
            )

        await self.repository.run_serializable("generation-revoke", mark)
        event = self.journal.append(str(event_id), "revoke", data)

        async def confirm(conn: asyncpg.Connection, receipt: TransactionReceipt) -> None:
            await conn.execute(
                "INSERT INTO c14_x4.journal_receipts VALUES($1,$2,clock_timestamp()) "
                "ON CONFLICT (event_id) DO NOTHING",
                event_id,
                event.seq,
            )
            await conn.execute(
                "UPDATE c14_x4.authority_events SET journaled_at=clock_timestamp() "
                "WHERE event_id=$1",
                event_id,
            )

        await self.repository.run_serializable("generation-revoke-confirm", confirm)

    async def expire_generation(self, generation_id: str) -> None:
        async def expire(conn: asyncpg.Connection, receipt: TransactionReceipt) -> None:
            row = await conn.fetchrow(
                "SELECT * FROM c14_x4.generations WHERE id=$1 FOR UPDATE", UUID(generation_id)
            )
            assert row is not None
            if row["active_holds"]:
                raise ValueError("held generation cannot expire")
            if row["state"] == "committed":
                await quota_move(
                    conn,
                    row["principal_key"],
                    row["quota_shard"],
                    row["size_bytes"],
                    "committed",
                    "expired",
                )
                await conn.execute(
                    "UPDATE c14_x4.generations SET state='expired' WHERE id=$1", row["id"]
                )

        await self.repository.run_serializable("generation-expire", expire)

    async def purge(self, generation_id: str) -> None:  # noqa: PLR0915
        event_id = uuid4()

        async def mark(
            conn: asyncpg.Connection, receipt: TransactionReceipt
        ) -> tuple[UUID, dict[str, str], bool]:
            row = await conn.fetchrow(
                "SELECT * FROM c14_x4.generations WHERE id=$1 FOR UPDATE", UUID(generation_id)
            )
            assert row is not None
            if row["state"] == "tombstoned":
                old = await conn.fetchrow(
                    "SELECT t.event_id,t.confirmed_at,e.payload FROM c14_x4.tombstones t "
                    "JOIN c14_x4.authority_events e ON e.event_id=t.event_id "
                    "WHERE t.generation_id=$1",
                    row["id"],
                )
                assert old is not None
                return old["event_id"], json.loads(old["payload"]), old["confirmed_at"] is not None
            if (
                row["state"] != "expired"
                or row["active_holds"] != 0
                or await self.hold_checker(conn, row["id"])
            ):
                raise ValueError("only expired unheld generations purge")
            cutoff = row["hold_cutoff"] or (await conn.fetchval("SELECT clock_timestamp()"))
            assert cutoff is not None
            data = {"generation_id": generation_id, "cutoff": cutoff.isoformat()}
            await conn.execute(
                "UPDATE c14_x4.generations SET state='tombstoned' WHERE id=$1", row["id"]
            )
            await conn.execute(
                "INSERT INTO c14_x4.tombstones(generation_id,event_id) VALUES($1,$2)",
                row["id"],
                event_id,
            )
            await conn.execute(
                "INSERT INTO c14_x4.authority_events(event_id,kind,payload) "
                "VALUES($1,'tombstone',$2::jsonb)",
                event_id,
                json.dumps(data),
            )
            return event_id, data, False

        event_id, data, confirmed = await self.repository.run_serializable("purge-mark", mark)
        if confirmed:
            return
        event = self.journal.append(str(event_id), "tombstone", data)

        async def confirm(conn: asyncpg.Connection, receipt: TransactionReceipt) -> None:
            row = await conn.fetchrow(
                "SELECT * FROM c14_x4.generations WHERE id=$1 FOR UPDATE", UUID(generation_id)
            )
            assert row is not None
            if row["payload"] is None:
                return
            if row["active_holds"] != 0 or await self.hold_checker(conn, row["id"]):
                raise ValueError("hold appeared before purge confirmation")
            await quota_drop(
                conn,
                row["principal_key"],
                row["quota_shard"],
                row["size_bytes"],
                "expired",
            )
            await conn.execute("UPDATE c14_x4.generations SET payload=NULL WHERE id=$1", row["id"])
            await conn.execute(
                "UPDATE c14_x4.tombstones SET journaled_at=clock_timestamp(),"
                "confirmed_at=clock_timestamp() WHERE generation_id=$1",
                row["id"],
            )
            await conn.execute(
                "INSERT INTO c14_x4.journal_receipts VALUES($1,$2,clock_timestamp()) "
                "ON CONFLICT (event_id) DO NOTHING",
                event_id,
                event.seq,
            )

        await self.repository.run_serializable("purge-confirm", confirm)


async def reconcile_journal_recovery(  # noqa: C901, PLR0915
    repository: X4Repository,
    journal: FsyncJsonlJournal,
    keys: dict[str, bytes],
    policy: RecoveryPolicy = RecoveryPolicy(),
) -> RestoreReceipt:
    started = time.perf_counter()
    new_incarnation, new_key = uuid4(), f"x4-key-{uuid4().hex}"
    keys[new_key] = os.urandom(32)

    async def close(conn: asyncpg.Connection, receipt: TransactionReceipt) -> str:
        state = await conn.fetchrow("SELECT * FROM c14_x4.authority_state FOR UPDATE")
        assert state is not None
        await conn.execute(
            "UPDATE c14_x4.authority_state SET open=false,incarnation=$1,key_id=$2",
            new_incarnation,
            new_key,
        )
        return state["key_id"]

    old_key = await repository.run_serializable("restore-close-rotate", close)
    events = journal.validated_events()
    await validate_recovery_evidence(repository.pool, events, old_key, keys, policy)
    fences = await repository.pool.fetch("SELECT * FROM c14_x4.claim_fences ORDER BY id")
    decision_rows = await repository.pool.fetch(
        "SELECT run_id,candidate_index,max(op_seq) op_seq FROM c14_x4.authority_decisions "
        "GROUP BY run_id,candidate_index"
    )
    decision_high = {
        (row["run_id"], row["candidate_index"]): row["op_seq"] for row in decision_rows
    }
    for fence in fences:
        high = journal_epoch(events, fence) if policy.include_journal_high_water else 0
        maximum = max(fence["current_epoch"], fence["epoch_high_water"], high)
        journal.append(
            str(uuid4()),
            "restore_epoch",
            {
                "run_id": fence["run_id"],
                "candidate": fence["candidate_index"],
                "epoch": maximum + policy.epoch_increment,
                "op_seq": max(
                    fence["op_seq"],
                    decision_high.get((fence["run_id"], fence["candidate_index"]), 0),
                ),
            },
        )
    events = journal.validated_events()
    by_candidate: dict[tuple[str, int], list[JournalEvent]] = {}
    for event in events:
        if event.kind in {"grant", "terminal", "restore_epoch", "authority_order"}:
            key = (event.data["run_id"], int(event.data["candidate"]))
            by_candidate.setdefault(key, []).append(event)

    async def replay(conn: asyncpg.Connection, receipt: TransactionReceipt) -> RestoreReceipt:
        fences = await conn.fetch("SELECT * FROM c14_x4.claim_fences ORDER BY id FOR UPDATE")
        current = 0
        for fence in fences:
            key = (fence["run_id"], fence["candidate_index"])
            signing_key = old_key if policy.reuse_retired_key else new_key
            current = await restore_fence(
                conn,
                fence,
                by_candidate.get(key, []),
                new_incarnation,
                signing_key,
                policy,
                decision_high.get(key, 0),
            )
            await replay_authority_decisions(
                conn, by_candidate.get(key, []), new_incarnation, signing_key
            )
        for event in events:
            await replay_storage_event(conn, event)
        signing_key = old_key if policy.reuse_retired_key else new_key
        invalid = await conn.fetchval(
            "SELECT count(*) FROM c14_x4.claim_fences WHERE current_claim_id IS NOT NULL "
            "OR current_epoch<>epoch_high_water OR incarnation<>$1 OR key_id<>$2",
            new_incarnation,
            signing_key,
        )
        if invalid:
            raise RuntimeError("recovery canary failed")
        await conn.execute(
            "UPDATE c14_x4.authority_state SET recovered_seq=$1,key_id=$2,open=true",
            max((event.seq for event in events), default=0),
            signing_key,
        )
        return RestoreReceipt("journal-recovery", 0.0, current, current, None)

    restored = await repository.run_serializable("restore-replay-open", replay)
    return RestoreReceipt(
        restored.method,
        (time.perf_counter() - started) * 1000,
        restored.current_epoch,
        restored.epoch_high_water,
        None,
    )
