"""FEATURE: ordered Run + generalized C14 test-only PG bootstrap (c14_g4_candidate_v2)."""

from __future__ import annotations

import hashlib
import sys
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import UUID, uuid4

BASE_COMMIT = "4169f44c759de873a3eb8aaea004f45b199199e0"
SCHEMA_NAME = "c14_g4_candidate_v2"
EXACT_IMAGE = (
    "postgres:16-alpine@sha256:f2f98726820d0342055351c6e9d36e705f5bfffb3dd53ff556325114b08afb6d"
)
INDEX_DIGEST = "sha256:f2f98726820d0342055351c6e9d36e705f5bfffb3dd53ff556325114b08afb6d"
PLATFORM_DIGESTS: dict[str, str] = {
    "amd64": "sha256:9d9e487c1bd6413c52ccb3c02f46c8e37fa1e1d1a32a84519eb4e68d0ad1da30",
    "arm64": "sha256:ddc1c45d23db7f0702f5a2727e28f24cbb75746f625c8c5083a190e50cf01740",
}
REQUIRED_SERVER_VERSION_NUM = 160016

SQL_FILES: tuple[str, str] = ("x5_c14_schema.sql", "x5_c14_writers.sql")
EXPECTED_SCHEMA_SHA256 = "febeaeea76f13b618e1b1afff71baad4f0f8c3b4bcf234c59f68d5e051e60521"
EXPECTED_WRITERS_SHA256 = "98e18f9616a7ff147757521fae526f16e8bf1d1b9950c2d1d281541d4071625f"
EXPECTED_COMBINED_SHA256 = "e8fa438ed034a0f56d75fc238b98f866e8c1833780005bcbc6fd89434f4005dd"
EXPECTED_TABLES: frozenset[str] = frozenset(
    "principal_guards logical_keys quota_shards generations admission_decisions admission_slots "
    "input_holds input_bindings stop_obligations authority_state claim_fences claim_grants "
    "authority_decisions authority_events journal_receipts tombstones".split()
)
PROPOSED_PG_DUMP_RULE: dict[str, Any] = {
    "binary": "/usr/local/bin/pg_dump inside pinned postgres:16-alpine container",
    "flags": (
        "--schema-only --schema=public --schema=c14_g4_candidate_v2 "
        "--no-owner --no-privileges --no-comments"
    ).split(),
    "normalization": (
        "Strip empty lines, '--' header/comment lines, and SET/SELECT pg_catalog.set_config "
        "preamble lines; normalize CRLF to LF; UTF-8 encode before SHA-256."
    ),
    "comparison": "Exact SHA-256 equality of normalized dump bytes between G4, G5, and G6.",
}

_S = SCHEMA_NAME
_SEED_SQL = {
    "guard": f"INSERT INTO {_S}.principal_guards(principal_key) VALUES($1) ON CONFLICT DO NOTHING",
    "lkey": (
        f"INSERT INTO {_S}.logical_keys(principal_key,kind,digest) VALUES($1,$2,$3) "
        "ON CONFLICT (principal_key,kind,digest) DO UPDATE SET next_generation="
        "logical_keys.next_generation+1 RETURNING id,next_generation"
    ),
    "gen": (
        f"INSERT INTO {_S}.generations(id,logical_key_id,generation_no,principal_key,kind,digest,"
        "codec,size_bytes,payload,state,staged_at,base_expiry,hold_cutoff,active_holds,quota_shard)"
        " VALUES($1,$2,$3,$4,$5,$6,'identity',$7,$8,'committed',$9,$10,$10,1,0)"
    ),
    "run": (
        "INSERT INTO public.runs(id,owner,client_key,benchmark,case_count,client_version,"
        "canceled,created_at,last_activity_at,detached,deadline_at) "
        "VALUES($1,$2,$3,'gsm8k',1,'1.0.0',FALSE,$4,$4,$5,$6)"
    ),
    "cand": (
        "INSERT INTO public.run_candidates(index,name,topic,state,run_id,stop_owed) "
        "VALUES($1,'x5',$2,'scheduled',$3,FALSE)"
    ),
    "adm": (
        f"INSERT INTO {_S}.admission_decisions(topic,admission_id,admission_kind,run_id,"
        "principal_key,intent_fingerprint,t0,t_read,t_cleanup,horizon_version,duplicate_until) "
        "VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,1,$10)"
    ),
    "slot": (
        f"INSERT INTO {_S}.admission_slots(admission_id,admission_kind,slot_index) VALUES($1,$2,$3)"
    ),
    "hold": (
        f"INSERT INTO {_S}.input_holds(admission_id,generation_id,principal_key,input_kind,"
        "hold_until) VALUES($1,$2,$3,$4,$5)"
    ),
    "bind": (
        f"INSERT INTO {_S}.input_bindings(admission_id,slot_index,router_binding,input_kind,"
        "generation_id) VALUES($1,$2,$3,$4,$5)"
    ),
    "fence": (
        f"INSERT INTO {_S}.claim_fences(admission_id,slot_index,incarnation,key_id) "
        "VALUES($1,$2,$3,$4)"
    ),
}


@dataclass(frozen=True, slots=True)
class CandidateSqlBundle:
    schema_name: str
    schema_sql: str
    writers_sql: str
    schema_sha256: str
    writers_sha256: str
    combined_literal_sha256: str


def load_sql_bundle(root: Path | None = None) -> CandidateSqlBundle:
    """Read the ordered SQL files from disk and assert their exact pinned SHA-256 digests."""
    base = Path(__file__).resolve().parent if root is None else root
    s_bytes = (base / SQL_FILES[0]).read_bytes()
    w_bytes = (base / SQL_FILES[1]).read_bytes()
    s_sha = hashlib.sha256(s_bytes).hexdigest()
    w_sha = hashlib.sha256(w_bytes).hexdigest()
    c_sha = hashlib.sha256(s_bytes + b"\n" + w_bytes).hexdigest()
    expected = (EXPECTED_SCHEMA_SHA256, EXPECTED_WRITERS_SHA256, EXPECTED_COMBINED_SHA256)
    if (s_sha, w_sha, c_sha) != expected:
        raise AssertionError(f"SQL digest mismatch: {(s_sha, w_sha, c_sha)}")
    return CandidateSqlBundle(
        SCHEMA_NAME, s_bytes.decode("utf-8"), w_bytes.decode("utf-8"), s_sha, w_sha, c_sha
    )


def assert_loopback_dsn(dsn: str) -> None:
    parsed = urlparse(dsn)
    scheme, host = (parsed.scheme or "").lower(), (parsed.hostname or "").lower()
    if scheme not in {"postgresql", "postgres"}:
        raise ValueError(f"Refusing non-PostgreSQL DSN scheme: {scheme!r}")
    if host not in {"127.0.0.1", "localhost"}:
        raise ValueError(f"Refusing non-loopback PostgreSQL DSN host: {host!r}")
    if parsed.port is None or not (1 <= parsed.port <= 65535):
        raise ValueError("Refusing PostgreSQL DSN without an explicit port")


def _verify_pre_write_ownership(dsn: str, container_id: str | None) -> None:
    if not isinstance(container_id, str) or not container_id.strip():
        raise RuntimeError("Refusing schema write without fixture container_id")
    verifier = getattr(sys.modules.get("ma1_sitecustomize"), "verify_pre_write_ownership", None)
    if not callable(verifier):
        raise RuntimeError("Refusing schema write: active MA-1 ownership guard is missing")
    verifier(dsn, container_id)


def reset_schemas_sql() -> str:
    return f"DROP SCHEMA IF EXISTS {_S} CASCADE; DROP SCHEMA public CASCADE; CREATE SCHEMA public"


def seed_authority_state_sql() -> str:
    return f"INSERT INTO {SCHEMA_NAME}.authority_state(incarnation, key_id) VALUES($1, $2)"


async def bootstrap_generalized_schema(
    dsn: str,
    *,
    incarnation: UUID,
    key_id: str,
    root: Path | None = None,
    container_id: str | None = None,
) -> CandidateSqlBundle:
    """Verify ownership, reset schemas, run `runs.db.migrate`, load sealed DDL, seed authority."""
    import asyncpg

    from screamingface_engine.runs.db import migrate

    assert_loopback_dsn(dsn)
    _verify_pre_write_ownership(dsn, container_id)
    bundle = load_sql_bundle(root)
    conn = await asyncpg.connect(dsn)
    try:
        version_num = int(await conn.fetchval("SHOW server_version_num"))
        if version_num != REQUIRED_SERVER_VERSION_NUM:
            raise AssertionError(f"Expected {REQUIRED_SERVER_VERSION_NUM}, got {version_num}")
        async with conn.transaction(isolation="serializable"):
            await conn.execute(reset_schemas_sql())
    finally:
        await conn.close()
    await migrate(dsn)
    conn = await asyncpg.connect(dsn)
    try:
        async with conn.transaction(isolation="serializable"):
            await conn.execute(bundle.schema_sql)
            await conn.execute(bundle.writers_sql)
            await conn.execute(seed_authority_state_sql(), incarnation, key_id)
    finally:
        await conn.close()
    return bundle


async def seed_admission(
    conn: Any,
    *,
    adm_id: UUID,
    kind: str,
    run_id: str | None,
    topic: str | None,
    slot_index: int,
    in_kind: str,
    binding: str,
    payload: bytes,
    times: tuple[Any, Any, Any],
    incarnation: UUID,
    key_id: str,
    detached: bool = False,
    deadline_at: Any = None,
    principal: str = "principal:c14-ma1",
) -> str:
    """Seed one committed generation + Run/GET admission + slot + hold + binding + claim fence."""
    now, t_read, t_clean = times
    digest, gen_id = f"sha256:{hashlib.sha256(payload).hexdigest()}", uuid4()
    await conn.execute(_SEED_SQL["guard"], principal)
    lk = await conn.fetchrow(_SEED_SQL["lkey"], principal, in_kind, digest)
    g = (gen_id, lk["id"], lk["next_generation"], principal, in_kind, digest, len(payload))
    await conn.execute(_SEED_SQL["gen"], *g, payload, now, t_clean)
    if kind == "run":
        r = (run_id, principal, f"ck-{adm_id.hex[:12]}", now, detached, deadline_at)
        await conn.execute(_SEED_SQL["run"], *r)
        await conn.execute(_SEED_SQL["cand"], slot_index, f"run-{adm_id.hex}", run_id)
    dup = (now + timedelta(hours=1)) if kind == "get" else None
    a = (topic, adm_id, kind, run_id, principal, digest, now, t_read, t_clean, dup)
    await conn.execute(_SEED_SQL["adm"], *a)
    await conn.execute(_SEED_SQL["slot"], adm_id, kind, slot_index)
    await conn.execute(_SEED_SQL["hold"], adm_id, gen_id, principal, in_kind, t_clean)
    await conn.execute(_SEED_SQL["bind"], adm_id, slot_index, binding, in_kind, gen_id)
    await conn.execute(_SEED_SQL["fence"], adm_id, slot_index, incarnation, key_id)
    return digest
