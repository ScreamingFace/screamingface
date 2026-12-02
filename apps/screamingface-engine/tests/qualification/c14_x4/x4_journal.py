from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

import asyncpg
from x4_models import RecoveryPolicy
from x4_protocol import authority_order_payload
from x4_schema import quota_drop, quota_move


class LostJournalAcknowledgement(RuntimeError):
    pass


class JournalEvidenceError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class JournalEvent:
    seq: int
    event_id: str
    kind: str
    data: dict[str, Any]


class FsyncJsonlJournal:
    lost_ack_error = LostJournalAcknowledgement

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._lose_ack = False
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=True)

    def lose_next_ack(self) -> None:
        self._lose_ack = True

    def events(self) -> tuple[JournalEvent, ...]:
        rows: list[JournalEvent] = []
        for line in self.path.read_text().splitlines():
            if line:
                value = json.loads(line)
                rows.append(JournalEvent(**value))
        return tuple(rows)

    def validated_events(self) -> tuple[JournalEvent, ...]:
        if not self.path.is_file():
            raise JournalEvidenceError("journal is missing")
        text = self.path.read_text()
        if not text or not text.endswith("\n"):
            raise JournalEvidenceError("journal is empty or truncated")
        try:
            events = self.events()
        except (json.JSONDecodeError, TypeError, KeyError) as exc:
            raise JournalEvidenceError("journal is malformed") from exc
        seen: set[str] = set()
        required = {
            "grant": {"run_id", "candidate", "epoch", "op_seq", "key_id", "claim_id"},
            "authority_order": {"run_id", "candidate", "op_seq", "operation", "decision"},
            "terminal": {"run_id", "candidate", "op_seq", "reason"},
            "restore_epoch": {"run_id", "candidate", "epoch", "op_seq"},
            "revoke": {"generation_id"},
            "tombstone": {"generation_id", "cutoff"},
        }
        for expected, event in enumerate(events, 1):
            if (
                event.seq != expected
                or event.event_id in seen
                or event.kind not in required
                or not isinstance(event.data, dict)
                or not required[event.kind] <= event.data.keys()
            ):
                raise JournalEvidenceError("journal sequence or event contract is inconsistent")
            seen.add(event.event_id)
        return events

    def append(self, event_id: str, kind: str, data: dict[str, Any]) -> JournalEvent:
        with self._lock:
            for event in self.events():
                if event.event_id == event_id:
                    return event
            events = self.events()
            event = JournalEvent(len(events) + 1, event_id, kind, data)
            line = json.dumps(asdict(event), sort_keys=True, separators=(",", ":"))
            with self.path.open("a", encoding="utf-8") as stream:
                stream.write(line + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            if self._lose_ack:
                self._lose_ack = False
                raise LostJournalAcknowledgement(event_id)
            return event

    def append_order(self, *parts: Any) -> JournalEvent:
        event_id = str(uuid5(NAMESPACE_URL, f"x4:{parts[0]}:{parts[1]}:{parts[2]}:{parts[3]}"))
        return self.append(event_id, "authority_order", authority_order_payload(*parts))

    async def append_decision(
        self, pool: asyncpg.Pool, run_id: str, candidate: int, op_seq: int
    ) -> None:
        args = run_id, candidate, op_seq
        sql = "SELECT * FROM c14_x4.authority_decisions WHERE run_id=$1 "
        row = await pool.fetchrow(sql + "AND candidate_index=$2 AND op_seq=$3", *args)
        if row is None:
            raise RuntimeError("committed authority decision disappeared before journal append")
        fields = "run_id candidate_index op_seq operation decision epoch".split()
        self.append_order(*(row[field] for field in fields))


async def replay_storage_event(  # noqa: C901, PLR0912, PLR0915
    conn: asyncpg.Connection, event: JournalEvent
) -> None:
    if event.kind in {"revoke", "tombstone"}:
        args = UUID(event.event_id), event.kind, json.dumps(event.data)
        await conn.execute(
            "INSERT INTO c14_x4.authority_events(event_id,kind,payload,journaled_at) "
            "VALUES($1,$2,$3::jsonb,clock_timestamp()) ON CONFLICT (event_id) DO NOTHING",
            *args,
        )
    if event.kind == "revoke":
        await conn.execute(
            "UPDATE c14_x4.generations "
            "SET revoked_at=COALESCE(revoked_at,clock_timestamp()) WHERE id=$1",
            UUID(event.data["generation_id"]),
        )
        return
    if event.kind != "tombstone":
        return
    row = await conn.fetchrow(
        "SELECT * FROM c14_x4.generations WHERE id=$1 FOR UPDATE",
        UUID(event.data["generation_id"]),
    )
    if row is None:
        raise RuntimeError("tombstone replay found a missing generation")
    cutoff = datetime.fromisoformat(event.data["cutoff"])
    await conn.execute(
        "DELETE FROM c14_x4.holds WHERE generation_id=$1 AND hold_until<=$2", row["id"], cutoff
    )
    remaining = await conn.fetchval(
        "SELECT count(*) FROM c14_x4.holds WHERE generation_id=$1", row["id"]
    )
    await conn.execute(
        "UPDATE c14_x4.generations SET active_holds=$2 WHERE id=$1", row["id"], remaining
    )
    if remaining:
        raise RuntimeError("tombstone replay found a still-live hold")
    if row["state"] != "tombstoned" or row["payload"] is not None:
        if row["state"] not in {"committed", "expired", "tombstoned"}:
            raise RuntimeError("tombstone replay found an invalid generation state")
        source = "held" if row["active_holds"] else row["state"]
        quota = row["principal_key"], row["quota_shard"], row["size_bytes"]
        if source in {"held", "committed"}:
            await quota_move(conn, *quota, source, "expired")
            await conn.execute(
                "UPDATE c14_x4.generations SET state='expired' WHERE id=$1", row["id"]
            )
        await quota_drop(conn, *quota, "expired")
        await conn.execute(
            "UPDATE c14_x4.generations SET state='tombstoned',payload=NULL WHERE id=$1",
            row["id"],
        )
    sql = "INSERT INTO c14_x4.tombstones(generation_id,event_id,journaled_at,confirmed_at) "
    sql += "VALUES($1,$2,clock_timestamp(),clock_timestamp()) ON CONFLICT (generation_id) "
    sql += "DO UPDATE SET event_id=EXCLUDED.event_id,journaled_at=EXCLUDED.journaled_at,"
    sql += "confirmed_at=EXCLUDED.confirmed_at"
    await conn.execute(sql, row["id"], UUID(event.event_id))


async def restore_grant(conn: asyncpg.Connection, event: JournalEvent) -> None:
    data = event.data
    payload = json.dumps(data)
    event_args = UUID(event.event_id), data["run_id"], data["candidate"], payload
    await conn.execute(
        "INSERT INTO c14_x4.authority_events"
        "(event_id,run_id,candidate_index,kind,payload,journaled_at) "
        "VALUES($1,$2,$3,'grant',$4::jsonb,clock_timestamp()) "
        "ON CONFLICT (event_id) DO NOTHING",
        *event_args,
    )
    grant_args = data["run_id"], data["candidate"], UUID(data["claim_id"])
    if await conn.fetchval(
        "SELECT EXISTS(SELECT 1 FROM c14_x4.claim_grants WHERE run_id=$1 "
        "AND candidate_index=$2 AND claim_id=$3)",
        *grant_args,
    ):
        return
    await conn.execute(
        "INSERT INTO c14_x4.claim_grants"
        "(run_id,candidate_index,claim_id,worker,capability_fingerprint,granted_epoch,"
        "incarnation,key_id,cutoff,state,authority_event_id,created_at) "
        "SELECT d->>'run_id',(d->>'candidate')::int,(d->>'claim_id')::uuid,d->>'worker',"
        "d->>'fingerprint',(d->>'epoch')::bigint,(d->>'incarnation')::uuid,d->>'key_id',"
        "(d->>'cutoff')::timestamptz,'superseded',$2,clock_timestamp() "
        "FROM (SELECT $1::jsonb d) source",
        payload,
        UUID(event.event_id),
    )


async def restore_fence(
    conn: asyncpg.Connection,
    fence: asyncpg.Record,
    events: list[JournalEvent],
    incarnation: UUID,
    key_id: str,
    policy: RecoveryPolicy,
    decision_high: int,
) -> int:
    grants = [event for event in events if event.kind == "grant"]
    epochs = [fence["current_epoch"], fence["epoch_high_water"]]
    if policy.include_journal_high_water:
        epochs.extend(int(event.data["epoch"]) for event in grants)
    restore_epochs = [int(e.data["epoch"]) for e in events if e.kind == "restore_epoch"]
    current = max(restore_epochs or [max(epochs) + policy.epoch_increment])
    terminals = [event for event in events if event.kind == "terminal"]
    terminal = terminals[-1].data if terminals else None
    reason = None if terminal is None else terminal["reason"]
    op_high = max([fence["op_seq"], decision_high] + [int(e.data.get("op_seq", 0)) for e in events])
    values = fence["id"], current, op_high, incarnation, key_id, reason
    await conn.execute(
        "UPDATE c14_x4.claim_fences SET current_epoch=$2,epoch_high_water=$2,op_seq=$3,"
        "incarnation=$4,key_id=$5,current_claim_id=NULL,current_worker=NULL,"
        "terminal_reason=COALESCE($6,terminal_reason),"
        "terminal_at=CASE WHEN $6::text IS NULL THEN terminal_at ELSE clock_timestamp() END "
        "WHERE id=$1",
        *values,
    )
    for event in grants:
        await restore_grant(conn, event)
    return current
