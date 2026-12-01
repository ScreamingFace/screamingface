from __future__ import annotations

import hashlib
from uuid import UUID, uuid4

import asyncpg

DDL = """
CREATE SCHEMA c14_x4;
CREATE TABLE c14_x4.principal_guards (
    id BIGSERIAL PRIMARY KEY,
    principal_key TEXT NOT NULL,
    CONSTRAINT x4_principal_guard_uq UNIQUE (principal_key)
);
CREATE TABLE c14_x4.logical_keys (
    id BIGSERIAL PRIMARY KEY,
    principal_key TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('definition', 'question')),
    digest TEXT NOT NULL,
    current_generation_id UUID,
    staged_generation_id UUID,
    next_generation BIGINT NOT NULL DEFAULT 1,
    CONSTRAINT x4_logical_key_uq UNIQUE (principal_key, kind, digest)
);

CREATE TABLE c14_x4.quota_shards (
    scope TEXT NOT NULL CHECK (scope IN ('global', 'principal')),
    subject TEXT NOT NULL,
    shard SMALLINT NOT NULL CHECK (shard BETWEEN 0 AND 15),
    cap_objects BIGINT NOT NULL CHECK (cap_objects > 0),
    cap_bytes BIGINT NOT NULL CHECK (cap_bytes > 0),
    staged_objects BIGINT NOT NULL DEFAULT 0,
    staged_bytes BIGINT NOT NULL DEFAULT 0,
    committed_objects BIGINT NOT NULL DEFAULT 0,
    committed_bytes BIGINT NOT NULL DEFAULT 0,
    held_objects BIGINT NOT NULL DEFAULT 0,
    held_bytes BIGINT NOT NULL DEFAULT 0,
    expired_objects BIGINT NOT NULL DEFAULT 0,
    expired_bytes BIGINT NOT NULL DEFAULT 0,
    CONSTRAINT x4_quota_shard_uq UNIQUE (scope, subject, shard)
);
CREATE TABLE c14_x4.generations (
    id UUID PRIMARY KEY,
    logical_key_id BIGINT NOT NULL REFERENCES c14_x4.logical_keys(id),
    generation_no BIGINT NOT NULL,
    principal_key TEXT NOT NULL,
    kind TEXT NOT NULL,
    digest TEXT NOT NULL,
    codec TEXT NOT NULL DEFAULT 'identity',
    size_bytes BIGINT NOT NULL,
    payload BYTEA,
    state TEXT NOT NULL CHECK (state IN ('staged', 'committed', 'expired', 'tombstoned')),
    staged_at TIMESTAMPTZ NOT NULL,
    base_expiry TIMESTAMPTZ NOT NULL,
    hold_cutoff TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    active_holds BIGINT NOT NULL DEFAULT 0 CHECK (active_holds >= 0),
    quota_shard SMALLINT NOT NULL CHECK (quota_shard BETWEEN 0 AND 15),
    CONSTRAINT x4_generation_uq UNIQUE (logical_key_id, generation_no)
);
ALTER TABLE c14_x4.logical_keys
    ADD CONSTRAINT x4_current_generation_fk FOREIGN KEY (current_generation_id)
    REFERENCES c14_x4.generations(id);
ALTER TABLE c14_x4.logical_keys
    ADD CONSTRAINT x4_staged_generation_fk FOREIGN KEY (staged_generation_id)
    REFERENCES c14_x4.generations(id);

CREATE FUNCTION c14_x4.guard_generation_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.logical_key_id <> NEW.logical_key_id OR OLD.generation_no <> NEW.generation_no
       OR OLD.principal_key <> NEW.principal_key OR OLD.kind <> NEW.kind
       OR OLD.digest <> NEW.digest OR OLD.codec <> NEW.codec OR OLD.size_bytes <> NEW.size_bytes
       OR (OLD.state <> 'staged' AND NEW.payload IS DISTINCT FROM OLD.payload
           AND NOT (NEW.state = 'tombstoned' AND NEW.payload IS NULL))
       OR (OLD.state = 'committed' AND NEW.state NOT IN ('committed', 'expired'))
       OR (OLD.state = 'expired' AND NEW.state NOT IN ('expired', 'tombstoned'))
       OR (OLD.state = 'tombstoned' AND NEW.state <> 'tombstoned') THEN
        RAISE EXCEPTION 'immutable generation identity or committed payload';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER x4_generation_immutable BEFORE UPDATE ON c14_x4.generations
FOR EACH ROW EXECUTE FUNCTION c14_x4.guard_generation_identity();
CREATE TABLE c14_x4.acceptances (
    run_id VARCHAR(36) PRIMARY KEY REFERENCES public.runs(id) ON DELETE RESTRICT,
    principal_key TEXT NOT NULL,
    intent_fingerprint TEXT NOT NULL,
    t0 TIMESTAMPTZ NOT NULL,
    t_read TIMESTAMPTZ NOT NULL,
    t_cleanup TIMESTAMPTZ NOT NULL,
    horizon_version INTEGER NOT NULL
);

CREATE TABLE c14_x4.bindings (
    id BIGSERIAL PRIMARY KEY,
    run_id VARCHAR(36) NOT NULL REFERENCES c14_x4.acceptances(run_id) ON DELETE RESTRICT,
    candidate_index INTEGER NOT NULL,
    router_binding TEXT NOT NULL,
    kind TEXT NOT NULL,
    generation_id UUID NOT NULL REFERENCES c14_x4.generations(id) ON DELETE RESTRICT,
    digest TEXT NOT NULL,
    size_bytes BIGINT NOT NULL,
    CONSTRAINT x4_binding_uq UNIQUE (run_id, candidate_index, router_binding, kind)
);

CREATE TABLE c14_x4.holds (
    id BIGSERIAL PRIMARY KEY,
    run_id VARCHAR(36) NOT NULL,
    generation_id UUID NOT NULL REFERENCES c14_x4.generations(id) ON DELETE RESTRICT,
    hold_until TIMESTAMPTZ NOT NULL,
    CONSTRAINT x4_hold_uq UNIQUE (run_id, generation_id)
);

CREATE TABLE c14_x4.authority_state (
    singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
    incarnation UUID NOT NULL,
    key_id TEXT NOT NULL,
    recovered_seq BIGINT NOT NULL DEFAULT 0,
    open BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE c14_x4.claim_fences (
    id BIGSERIAL PRIMARY KEY,
    run_id VARCHAR(36) NOT NULL,
    candidate_index INTEGER NOT NULL,
    current_epoch BIGINT NOT NULL DEFAULT 0,
    epoch_high_water BIGINT NOT NULL DEFAULT 0,
    op_seq BIGINT NOT NULL DEFAULT 0,
    incarnation UUID NOT NULL,
    key_id TEXT NOT NULL,
    current_claim_id UUID,
    current_worker TEXT,
    terminal_reason TEXT,
    terminal_at TIMESTAMPTZ,
    CONSTRAINT x4_claim_fence_uq UNIQUE (run_id, candidate_index)
);

CREATE TABLE c14_x4.claim_grants (
    id BIGSERIAL PRIMARY KEY,
    run_id VARCHAR(36) NOT NULL,
    candidate_index INTEGER NOT NULL,
    claim_id UUID NOT NULL,
    worker TEXT NOT NULL,
    capability_fingerprint TEXT NOT NULL,
    granted_epoch BIGINT NOT NULL,
    incarnation UUID NOT NULL,
    key_id TEXT NOT NULL,
    cutoff TIMESTAMPTZ NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('minted', 'active', 'superseded', 'denied')),
    authority_event_id UUID NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    journaled_at TIMESTAMPTZ,
    confirmed_at TIMESTAMPTZ,
    CONSTRAINT x4_claim_grant_uq UNIQUE (run_id, candidate_index, claim_id)
);

CREATE TABLE c14_x4.authority_events (
    seq BIGSERIAL PRIMARY KEY,
    event_id UUID NOT NULL UNIQUE,
    run_id VARCHAR(36),
    candidate_index INTEGER,
    kind TEXT NOT NULL,
    payload JSONB NOT NULL,
    journaled_at TIMESTAMPTZ
);

CREATE TABLE c14_x4.authority_decisions (
    id BIGSERIAL PRIMARY KEY,
    run_id VARCHAR(36) NOT NULL,
    candidate_index INTEGER NOT NULL,
    op_seq BIGINT NOT NULL,
    operation TEXT NOT NULL,
    claim_id UUID,
    epoch BIGINT,
    decision TEXT NOT NULL,
    authority_at TIMESTAMPTZ NOT NULL,
    incarnation UUID NOT NULL,
    key_id TEXT NOT NULL,
    CONSTRAINT x4_authority_order_uq UNIQUE (run_id, candidate_index, op_seq)
);

CREATE TABLE c14_x4.journal_receipts (
    event_id UUID PRIMARY KEY,
    journal_seq BIGINT NOT NULL UNIQUE,
    fsynced_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE c14_x4.tombstones (
    generation_id UUID PRIMARY KEY REFERENCES c14_x4.generations(id) ON DELETE RESTRICT,
    event_id UUID NOT NULL UNIQUE,
    journaled_at TIMESTAMPTZ,
    confirmed_at TIMESTAMPTZ
);
"""


async def create_schema(conn: asyncpg.Connection) -> tuple[str, str]:
    incarnation = str(uuid4())
    key_id = f"x4-key-{uuid4().hex}"
    await conn.execute(DDL)
    await conn.execute(
        "INSERT INTO c14_x4.authority_state(incarnation, key_id) VALUES($1, $2)",
        incarnation,
        key_id,
    )
    return incarnation, key_id


class QuotaExceeded(RuntimeError):
    pass


async def quota_add(
    conn: asyncpg.Connection, principal: str, shard: int, size: int, bucket: str
) -> None:
    for scope, subject in (("global", "*"), ("principal", principal)):
        status = await conn.execute(
            f"UPDATE c14_x4.quota_shards SET {bucket}_objects={bucket}_objects+1,"
            f"{bucket}_bytes={bucket}_bytes+$4 WHERE scope=$1 AND subject=$2 AND shard=$3 "
            "AND staged_objects+committed_objects+held_objects+expired_objects+1<=cap_objects "
            "AND staged_bytes+committed_bytes+held_bytes+expired_bytes+$4<=cap_bytes",
            scope,
            subject,
            shard,
            size,
        )
        if status != "UPDATE 1":
            raise QuotaExceeded(f"{scope}:{subject}:{shard}")


async def quota_move(
    conn: asyncpg.Connection,
    principal: str,
    shard: int,
    size: int,
    source: str,
    target: str,
) -> None:
    for scope, subject in (("global", "*"), ("principal", principal)):
        await conn.execute(
            f"UPDATE c14_x4.quota_shards SET {source}_objects={source}_objects-1,"
            f"{source}_bytes={source}_bytes-$4,{target}_objects={target}_objects+1,"
            f"{target}_bytes={target}_bytes+$4 WHERE scope=$1 AND subject=$2 AND shard=$3",
            scope,
            subject,
            shard,
            size,
        )


async def quota_drop(
    conn: asyncpg.Connection, principal: str, shard: int, size: int, bucket: str
) -> None:
    for scope, subject in (("global", "*"), ("principal", principal)):
        status = await conn.execute(
            f"UPDATE c14_x4.quota_shards SET {bucket}_objects={bucket}_objects-1,"
            f"{bucket}_bytes={bucket}_bytes-$4 WHERE scope=$1 AND subject=$2 AND shard=$3 "
            f"AND {bucket}_objects>0 AND {bucket}_bytes>=$4",
            scope,
            subject,
            shard,
            size,
        )
        if status != "UPDATE 1":
            raise RuntimeError(f"invalid {bucket} quota decrement for {scope}:{subject}:{shard}")


async def lock_authority(
    conn: asyncpg.Connection, run_id: str, candidate: int
) -> asyncpg.Record | None:
    return await conn.fetchrow(
        "SELECT r.canceled,r.stopped_by,c.state AS candidate_state,a.intent_fingerprint,"
        "a.t_read,f.*,s.open AS authority_open,s.incarnation AS authority_incarnation,"
        "s.key_id AS authority_key_id FROM public.runs r "
        "JOIN public.run_candidates c ON c.run_id=r.id AND c.index=$2 "
        "JOIN c14_x4.acceptances a ON a.run_id=r.id "
        "JOIN c14_x4.claim_fences f ON f.run_id=r.id AND f.candidate_index=$2 "
        "CROSS JOIN c14_x4.authority_state s WHERE r.id=$1 FOR UPDATE OF r,c,a,f",
        run_id,
        candidate,
    )


async def record_decision(
    conn: asyncpg.Connection,
    row: asyncpg.Record,
    operation: str,
    decision: str,
    claim_id: UUID | None,
    epoch: int | None,
) -> int:
    op_seq = await conn.fetchval(
        "UPDATE c14_x4.claim_fences SET op_seq=op_seq+1 WHERE id=$1 RETURNING op_seq", row["id"]
    )
    assert isinstance(op_seq, int)
    await conn.execute(
        "INSERT INTO c14_x4.authority_decisions"
        "(run_id,candidate_index,op_seq,operation,claim_id,epoch,decision,authority_at,"
        "incarnation,key_id) VALUES($1,$2,$3,$4,$5,$6,$7,clock_timestamp(),$8,$9)",
        row["run_id"],
        row["candidate_index"],
        op_seq,
        operation,
        claim_id,
        epoch,
        decision,
        row["incarnation"],
        row["key_id"],
    )
    return op_seq


async def has_revocation(conn: asyncpg.Connection, run_id: str, candidate: int) -> bool:
    return bool(
        await conn.fetchval(
            "SELECT EXISTS(SELECT 1 FROM c14_x4.bindings b JOIN c14_x4.generations g "
            "ON g.id=b.generation_id WHERE b.run_id=$1 AND b.candidate_index=$2 "
            "AND g.revoked_at IS NOT NULL)",
            run_id,
            candidate,
        )
    )


async def has_live_holds(conn: asyncpg.Connection, generation_id: UUID) -> bool:
    exists = await conn.fetchval(
        "SELECT EXISTS(SELECT 1 FROM c14_x4.holds WHERE generation_id=$1)", generation_id
    )
    return bool(exists)


def terminal_state(row: asyncpg.Record) -> bool:
    return bool(
        row["terminal_at"]
        or row["canceled"]
        or row["stopped_by"]
        or row["candidate_state"] not in {"pending", "scheduled", "running"}
    )


async def binding_authority(
    conn: asyncpg.Connection, run_id: str, candidate: int, binding: str, kind: str
) -> asyncpg.Record | None:
    return await conn.fetchrow(
        "SELECT b.generation_id,b.digest,b.size_bytes,g.revoked_at "
        "FROM c14_x4.bindings b JOIN c14_x4.generations g ON g.id=b.generation_id "
        "WHERE b.run_id=$1 AND b.candidate_index=$2 AND b.router_binding=$3 AND b.kind=$4",
        run_id,
        candidate,
        binding,
        kind,
    )


async def load_binding_payload(
    conn: asyncpg.Pool | asyncpg.Connection,
    run_id: str,
    candidate: int,
    binding: str,
    kind: str,
) -> asyncpg.Record | None:
    return await conn.fetchrow(
        "SELECT b.generation_id,b.digest,b.size_bytes,g.payload,g.revoked_at "
        "FROM c14_x4.bindings b JOIN c14_x4.generations g ON g.id=b.generation_id "
        "WHERE b.run_id=$1 AND b.candidate_index=$2 AND b.router_binding=$3 AND b.kind=$4",
        run_id,
        candidate,
        binding,
        kind,
    )


def verified_payload(row: asyncpg.Record | None) -> bytes | None:
    if row is None or row["payload"] is None:
        return None
    payload = bytes(row["payload"])
    if len(payload) != row["size_bytes"] or hashlib.sha256(payload).hexdigest() != row["digest"]:
        return None
    return payload
