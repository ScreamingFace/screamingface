from __future__ import annotations

import asyncio
import json
from datetime import datetime
from uuid import UUID, uuid4

import asyncpg
import x4_models as models
from x4_journal import FsyncJsonlJournal, JournalEvent
from x4_lifecycle import reconcile_journal_recovery
from x4_metrics import sweep_claim_grants, wait_barrier
from x4_protocol import (
    CapabilityBase,
    CapabilitySigner,
    ClaimGrant,
    ClaimRefusal,
    PreparedKind,
    RefusalClass,
    VerifiedInput,
)
from x4_repository import X4Repository
from x4_schema import (
    binding_authority,
    has_revocation,
    load_binding_payload,
    lock_authority,
    record_decision,
    terminal_state,
    verified_payload,
)


class PostgresClaimFence(CapabilitySigner):
    def __init__(
        self,
        repository: X4Repository,
        journal: FsyncJsonlJournal,
        keys: dict[str, bytes],
    ) -> None:
        super().__init__(keys)
        self.repository = repository
        self.pool = repository.pool
        self.journal = journal
        self.release_barrier: tuple[asyncio.Event, asyncio.Event] | None = None
        self.decision_recorder = record_decision

    async def capability(self, run_id: str, candidate: int) -> CapabilityBase:
        row = await self.pool.fetchrow(
            "SELECT a.intent_fingerprint,a.t_read,s.incarnation,s.key_id,s.open "
            "FROM c14_x4.acceptances a CROSS JOIN c14_x4.authority_state s WHERE a.run_id=$1",
            run_id,
        )
        if row is None or not row["open"]:
            raise RuntimeError("authority closed")
        return self._capability(
            run_id,
            candidate,
            row["intent_fingerprint"],
            row["t_read"].isoformat(),
            str(row["incarnation"]),
            row["key_id"],
        )

    async def begin(  # noqa: C901, PLR0911, PLR0915
        self, cap: CapabilityBase, claim_id: UUID, worker: str
    ) -> ClaimGrant | ClaimRefusal:
        if not self._valid_capability(cap):
            return ClaimRefusal(RefusalClass.UNAVAILABLE)
        fingerprint = self._cap_fingerprint(cap)
        decision_seq = 0

        async def classify(  # noqa: C901, PLR0911, PLR0912, PLR0915
            conn: asyncpg.Connection, receipt: models.TransactionReceipt
        ) -> ClaimGrant | ClaimRefusal | models.PendingGrant:
            nonlocal decision_seq
            decision_seq = 0  # Retries cannot publish a decision from an aborted transaction.
            row = await lock_authority(conn, cap.run_id, cap.candidate)
            if row is None or not row["authority_open"]:
                return ClaimRefusal(RefusalClass.UNAVAILABLE)

            async def decide(
                operation: str, decision: str, retry_claim: UUID | None, epoch: int | None
            ) -> int:
                nonlocal decision_seq
                decision_seq = await self.decision_recorder(
                    conn, row, operation, decision, retry_claim, epoch
                )
                return decision_seq

            existing = await conn.fetchrow(
                "SELECT * FROM c14_x4.claim_grants WHERE run_id=$1 AND candidate_index=$2 "
                "AND claim_id=$3 FOR UPDATE",
                cap.run_id,
                cap.candidate,
                claim_id,
            )
            if existing is not None and (
                existing["worker"] != worker or existing["capability_fingerprint"] != fingerprint
            ):
                await decide("begin_retry", "unavailable", claim_id, None)
                return ClaimRefusal(RefusalClass.UNAVAILABLE)
            if terminal_state(row):
                await decide("begin_retry", "terminal", claim_id, None)
                return ClaimRefusal(RefusalClass.TERMINAL)
            if existing is not None and existing["granted_epoch"] < row["current_epoch"]:
                await conn.execute(
                    "UPDATE c14_x4.claim_grants SET state='superseded' WHERE id=$1", existing["id"]
                )
                await decide("begin_retry", "superseded", claim_id, existing["granted_epoch"])
                return ClaimRefusal(RefusalClass.SUPERSEDED)
            current_identity = (str(row["authority_incarnation"]), row["authority_key_id"])
            if (cap.incarnation, cap.key_id) != current_identity:
                await decide("begin_retry", "superseded", claim_id, None)
                return ClaimRefusal(RefusalClass.SUPERSEDED)
            now = await conn.fetchval("SELECT clock_timestamp()")
            if now >= row["t_read"]:
                await decide("begin_retry", "expired", claim_id, None)
                return ClaimRefusal(RefusalClass.EXPIRED)
            if await has_revocation(conn, cap.run_id, cap.candidate):
                await decide("begin_retry", "revoked", claim_id, None)
                return ClaimRefusal(RefusalClass.REVOKED)
            if not row["authority_open"] or cap.accepted_ref != row["intent_fingerprint"]:
                await decide("begin_retry", "unavailable", claim_id, None)
                return ClaimRefusal(RefusalClass.UNAVAILABLE)
            if existing is not None:
                if existing["granted_epoch"] > row["current_epoch"]:
                    await decide("begin_retry", "unavailable", claim_id, None)
                    return ClaimRefusal(RefusalClass.UNAVAILABLE)
                identity = (
                    existing["granted_epoch"],
                    str(existing["incarnation"]),
                    existing["key_id"],
                    existing["cutoff"],
                )
                grant = self._grant(cap.run_id, cap.candidate, claim_id, worker, *identity)
                await decide("begin_retry", "granted", claim_id, existing["granted_epoch"])
                if existing["state"] == "active":
                    return grant
                event_id = str(existing["authority_event_id"])
                payload = await conn.fetchval(
                    "SELECT payload FROM c14_x4.authority_events WHERE event_id=$1",
                    existing["authority_event_id"],
                )
                assert isinstance(payload, str)
                return models.PendingGrant(grant, fingerprint, event_id, json.loads(payload))
            epoch = max(row["current_epoch"], row["epoch_high_water"]) + 1
            event_id = uuid4()
            event_data = {
                "run_id": cap.run_id,
                "candidate": cap.candidate,
                "claim_id": str(claim_id),
                "worker": worker,
                "fingerprint": fingerprint,
                "epoch": epoch,
                "incarnation": cap.incarnation,
                "key_id": cap.key_id,
                "cutoff": cap.cutoff,
                "op_seq": row["op_seq"] + 1,
            }
            await conn.execute(
                "UPDATE c14_x4.claim_fences SET current_epoch=$2,epoch_high_water=$2,"
                "current_claim_id=$3,current_worker=$4 WHERE id=$1",
                row["id"],
                epoch,
                claim_id,
                worker,
            )
            await conn.execute(
                "INSERT INTO c14_x4.claim_grants"
                "(run_id,candidate_index,claim_id,worker,capability_fingerprint,granted_epoch,"
                "incarnation,key_id,cutoff,state,authority_event_id,created_at) "
                "VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,'minted',$10,clock_timestamp())",
                cap.run_id,
                cap.candidate,
                claim_id,
                worker,
                fingerprint,
                epoch,
                UUID(cap.incarnation),
                cap.key_id,
                datetime.fromisoformat(cap.cutoff),
                event_id,
            )
            event_data["op_seq"] = await decide("begin_mint", "granted", claim_id, epoch)
            await conn.execute(
                "INSERT INTO c14_x4.authority_events"
                "(event_id,run_id,candidate_index,kind,payload) VALUES($1,$2,$3,'grant',$4::jsonb)",
                event_id,
                cap.run_id,
                cap.candidate,
                json.dumps(event_data),
            )
            identity = epoch, cap.incarnation, cap.key_id, cap.cutoff
            grant = self._grant(cap.run_id, cap.candidate, claim_id, worker, *identity)
            return models.PendingGrant(grant, fingerprint, str(event_id), event_data)

        decision = await self.repository.run_serializable("claim-begin", classify)
        if isinstance(decision, models.PendingGrant):
            journal_event = self.journal.append(decision.event_id, "grant", decision.event_data)
            if decision_seq != decision.event_data["op_seq"]:
                await self.journal.append_decision(
                    self.pool, cap.run_id, cap.candidate, decision_seq
                )
            decision = await self._confirm(decision, journal_event)  # WHY: TX2 may race closure.
        elif decision_seq:
            await self.journal.append_decision(self.pool, cap.run_id, cap.candidate, decision_seq)
        if not await self.pool.fetchval("SELECT open FROM c14_x4.authority_state"):
            return ClaimRefusal(RefusalClass.UNAVAILABLE)
        return decision

    async def _confirm(  # noqa: C901
        self, pending: models.PendingGrant, journal_event: JournalEvent
    ) -> ClaimGrant | ClaimRefusal:
        grant = pending.grant

        async def confirm(
            conn: asyncpg.Connection, receipt: models.TransactionReceipt
        ) -> tuple[ClaimGrant | ClaimRefusal, int, str]:
            row = await lock_authority(conn, grant.run_id, grant.candidate)
            stored = await conn.fetchrow(
                "SELECT * FROM c14_x4.claim_grants WHERE run_id=$1 AND candidate_index=$2 "
                "AND claim_id=$3 FOR UPDATE",
                grant.run_id,
                grant.candidate,
                grant.claim_id,
            )
            if row is None or not row["authority_open"] or stored is None:
                return ClaimRefusal(RefusalClass.UNAVAILABLE), 0, "unavailable"
            await conn.execute(
                "INSERT INTO c14_x4.journal_receipts VALUES($1,$2,clock_timestamp()) "
                "ON CONFLICT (event_id) DO NOTHING",
                UUID(pending.event_id),
                journal_event.seq,
            )
            await conn.execute(
                "UPDATE c14_x4.authority_events SET journaled_at=clock_timestamp() "
                "WHERE event_id=$1",
                UUID(pending.event_id),
            )
            refusal: RefusalClass | None = None
            if terminal_state(row):
                refusal = RefusalClass.TERMINAL
            elif stored["granted_epoch"] != row["current_epoch"]:
                refusal = RefusalClass.SUPERSEDED
            elif await conn.fetchval("SELECT clock_timestamp()") >= row["t_read"]:
                refusal = RefusalClass.EXPIRED
            elif await has_revocation(conn, grant.run_id, grant.candidate):
                refusal = RefusalClass.REVOKED
            elif (
                str(row["authority_incarnation"]) != grant.incarnation
                or row["authority_key_id"] != grant.key_id
                or row["current_claim_id"] != grant.claim_id
            ):
                refusal = RefusalClass.SUPERSEDED
            if refusal is not None:
                await conn.execute(
                    "UPDATE c14_x4.claim_grants SET state=$2,journaled_at=clock_timestamp() "
                    "WHERE id=$1",
                    stored["id"],
                    "superseded" if refusal is RefusalClass.SUPERSEDED else "denied",
                )
                op_seq = await self.decision_recorder(
                    conn, row, "begin_confirm", refusal, grant.claim_id, grant.epoch
                )
                return ClaimRefusal(refusal), op_seq, refusal
            await conn.execute(
                "UPDATE c14_x4.claim_grants SET state='active',journaled_at=clock_timestamp(),"
                "confirmed_at=clock_timestamp() WHERE id=$1",
                stored["id"],
            )
            op_seq = await self.decision_recorder(
                conn, row, "begin_confirm", "granted", grant.claim_id, grant.epoch
            )
            return grant, op_seq, "granted"

        result, op_seq, decision = await self.repository.run_serializable("claim-confirm", confirm)
        if op_seq:
            self.journal.append_order(
                grant.run_id, grant.candidate, op_seq, "begin_confirm", decision, grant.epoch
            )
        return result

    async def release(  # noqa: C901, PLR0915
        self, grant: ClaimGrant, router_binding: str, kind: PreparedKind
    ) -> VerifiedInput | ClaimRefusal:
        if not self._valid_grant(grant):
            return ClaimRefusal(RefusalClass.UNAVAILABLE)
        if not await self.pool.fetchval("SELECT open FROM c14_x4.authority_state"):
            return ClaimRefusal(RefusalClass.UNAVAILABLE)
        buffered = await load_binding_payload(
            self.pool, grant.run_id, grant.candidate, router_binding, kind
        )
        payload = verified_payload(buffered)
        await wait_barrier(self.release_barrier)

        async def check(
            conn: asyncpg.Connection, receipt: models.TransactionReceipt
        ) -> tuple[VerifiedInput | ClaimRefusal, int, str]:
            row = await lock_authority(conn, grant.run_id, grant.candidate)
            stored = await conn.fetchrow(
                "SELECT * FROM c14_x4.claim_grants WHERE run_id=$1 AND candidate_index=$2 "
                "AND claim_id=$3 FOR UPDATE",
                grant.run_id,
                grant.candidate,
                grant.claim_id,
            )
            current = await binding_authority(
                conn, grant.run_id, grant.candidate, router_binding, kind
            )
            decision = RefusalClass.UNAVAILABLE
            if row is not None and stored is not None:
                if not row["authority_open"]:
                    decision = RefusalClass.UNAVAILABLE
                elif terminal_state(row):
                    decision = RefusalClass.TERMINAL
                elif (
                    grant.epoch != row["current_epoch"]
                    or row["current_claim_id"] != grant.claim_id
                    or grant.incarnation != str(row["authority_incarnation"])
                    or grant.key_id != row["authority_key_id"]
                ):
                    decision = RefusalClass.SUPERSEDED
                elif await conn.fetchval("SELECT clock_timestamp()") >= row["t_read"]:
                    decision = RefusalClass.EXPIRED
                elif current is not None and current["revoked_at"] is not None:
                    decision = RefusalClass.REVOKED
                elif (
                    current is not None
                    and buffered is not None
                    and current["generation_id"] == buffered["generation_id"]
                    and current["digest"] == buffered["digest"]
                    and current["size_bytes"] == buffered["size_bytes"]
                    and payload is not None
                    and await conn.fetchval(
                        "SELECT EXISTS(SELECT 1 FROM c14_x4.holds "
                        "WHERE run_id=$1 AND generation_id=$2)",
                        grant.run_id,
                        current["generation_id"],
                    )
                ):
                    op_seq = await self.decision_recorder(
                        conn, row, "release", "granted", grant.claim_id, grant.epoch
                    )
                    return (
                        VerifiedInput(kind, buffered["digest"], payload or b""),
                        op_seq,
                        "granted",
                    )
                op_seq = await self.decision_recorder(
                    conn, row, "release", decision, grant.claim_id, grant.epoch
                )
                return ClaimRefusal(decision), op_seq, decision
            return ClaimRefusal(decision), 0, decision

        result, op_seq, decision = await self.repository.run_serializable("claim-release", check)
        if op_seq:
            self.journal.append_order(
                grant.run_id, grant.candidate, op_seq, "release", decision, grant.epoch
            )
        return result

    async def terminal(self, run_id: str, candidate: int, reason: str) -> None:
        async def mark(
            conn: asyncpg.Connection, receipt: models.TransactionReceipt
        ) -> tuple[str, dict[str, object]]:
            row = await lock_authority(conn, run_id, candidate)
            if row is None:
                raise ValueError(run_id)
            existing = await conn.fetchrow(
                "SELECT event_id,payload FROM c14_x4.authority_events "
                "WHERE run_id=$1 AND candidate_index=$2 AND kind='terminal' ORDER BY seq LIMIT 1",
                run_id,
                candidate,
            )
            if existing is not None:
                return str(existing["event_id"]), dict(existing["payload"])
            event_id = uuid4()
            data = {
                "run_id": run_id,
                "candidate": candidate,
                "reason": reason,
                "epoch": row["current_epoch"],
                "op_seq": row["op_seq"] + 1,
            }
            await conn.execute(
                "UPDATE c14_x4.claim_fences SET terminal_reason=$2,terminal_at=clock_timestamp() "
                "WHERE id=$1",
                row["id"],
                reason,
            )
            data["op_seq"] = await self.decision_recorder(
                conn, row, "terminal", "terminal", None, row["current_epoch"]
            )
            await conn.execute(
                "INSERT INTO c14_x4.authority_events"
                "(event_id,run_id,candidate_index,kind,payload) "
                "VALUES($1,$2,$3,'terminal',$4::jsonb)",
                event_id,
                run_id,
                candidate,
                json.dumps(data),
            )
            return str(event_id), data

        event_id, data = await self.repository.run_serializable("claim-terminal", mark)
        self.journal.append(event_id, "terminal", data)

    async def sweep(self, now: datetime) -> None:
        await sweep_claim_grants(self.repository, now)

    async def reconcile_journal_recovery(
        self, policy: models.RecoveryPolicy = models.RecoveryPolicy()
    ) -> models.RestoreReceipt:
        return await reconcile_journal_recovery(self.repository, self.journal, self.keys, policy)

    async def reconcile_full_database_restore(
        self, restore: object, policy: models.RecoveryPolicy = models.RecoveryPolicy()
    ) -> models.RestoreReceipt:
        return models.full_restore_receipt(restore, await self.reconcile_journal_recovery(policy))
