"""Admission slots and an open authority written straight into the C14 rows, for the claim tests.

WHY raw rows: the claim fence is proved against the authority's own rows, so a check never depends
on the admission code that later writes them. The rows follow the frozen schema's foreign keys.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

import asyncpg
from prepared_hold_support import READ_SPAN, Kind, admit, db_now
from prepared_input_support import ALICE, SCHEMA, World
from run_registry_support import DEADLINE, LOST_AFTER, ORPHAN_GRACE, T0, Clock, spec

from screamingface_engine.runs.prepared_authority import ClaimAuthority, Minted
from screamingface_engine.runs.prepared_authority_rules import Refusal
from screamingface_engine.runs.prepared_grant import GrantKey
from screamingface_engine.runs.records import owner_key
from screamingface_engine.runs.store import TortoiseRunStore
from screamingface_engine.world.router_prepared_input import SourceBinding

KEY = GrantKey(b"prepared-input-grant-key-for-tests!!")
OTHER_KEY = GrantKey(b"another-prepared-input-grant-key!!!!")
WORKER = "worker-a"
OTHER_WORKER = "worker-b"
DEFINITION = b'{"policy":"router-policy","choices":["a","b"]}'
QUESTION = b"Which branch answers this?"


@dataclass(frozen=True)
class Slot:
    """One admission's slot with a claim fence, and the sources it durably binds."""

    admission_id: UUID
    slot_index: int
    topic: str
    sources: tuple[tuple[SourceBinding, UUID], ...]

    def refs(self, *names: str) -> tuple[SourceBinding, ...]:
        wanted = names or tuple(source.binding for source, _ in self.sources)
        return tuple(source for source, _ in self.sources if source.binding in wanted)

    def generation(self, name: str) -> UUID:
        return next(generation for source, generation in self.sources if source.binding == name)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def open_authority(
    conn: asyncpg.Connection, *, key_id: str = KEY.key_id, is_open: bool = True
) -> UUID:
    incarnation = uuid4()
    await conn.execute(
        f"INSERT INTO {SCHEMA}.authority_state (incarnation, key_id, open) VALUES ($1, $2, $3)",
        incarnation,
        key_id,
        is_open,
    )
    return incarnation


async def stored(
    conn: asyncpg.Connection, data: bytes, kind: str, *, digest: str | None = None
) -> UUID:
    """One committed generation of ``data``; ``digest`` overrides the true one (a corrupt row)."""
    true_digest = "sha256:" + sha(data)
    key_id = await conn.fetchval(
        f"INSERT INTO {SCHEMA}.logical_keys (principal_key, kind, digest) "
        "VALUES ($1, $2, $3) RETURNING id",
        ALICE,
        kind,
        digest or true_digest,
    )
    generation_id = uuid4()
    await conn.execute(
        f"INSERT INTO {SCHEMA}.generations (id, logical_key_id, generation_no, principal_key, "
        "kind, digest, size_bytes, payload, state, staged_at, base_expiry, quota_shard) "
        "VALUES ($1, $2, 1, $3, $4, $5, $6, $7, 'committed', clock_timestamp(), "
        "clock_timestamp() + interval '1 day', $8)",
        generation_id,
        key_id,
        ALICE,
        kind,
        digest or true_digest,
        len(data),
        data,
        generation_id.int % 16,
    )
    return generation_id


async def run_id(world: World) -> str:
    store = TortoiseRunStore(
        clock=Clock(),
        lost_after=LOST_AFTER,
        outcomes_survive_restart=True,
        started_at=T0,
        orphan_grace=ORPHAN_GRACE,
        default_deadline=DEADLINE,
        context=world.context,
    )
    return (await store.create(owner_key(ALICE), spec("c0"))).id


async def slot(
    world: World,
    bindings: dict[str, UUID],
    *,
    kind: Kind = "get",
    read_in: timedelta = timedelta(hours=1),
) -> Slot:
    """An admission of ``kind`` on slot 0 binding each name to its generation, with a fence.

    ``read_in`` puts ``t_read`` that far from the DB clock (negative: already past).
    """
    conn = world.conn
    t0 = await db_now(conn) + read_in - READ_SPAN[kind]
    run = await run_id(world) if kind == "run" else None
    admission = await admit(conn, ALICE, t0, kind=kind, run_id=run, charged=False)
    state = await conn.fetchrow(f"SELECT incarnation, key_id FROM {SCHEMA}.authority_state")
    assert state is not None
    await conn.execute(
        f"INSERT INTO {SCHEMA}.claim_fences (admission_id, slot_index, incarnation, key_id) "
        "VALUES ($1, 0, $2, $3)",
        admission.admission_id,
        state["incarnation"],
        state["key_id"],
    )
    sources = []
    for generation_id in dict.fromkeys(bindings.values()):
        row = await conn.fetchrow(
            f"SELECT kind, digest FROM {SCHEMA}.generations WHERE id = $1", generation_id
        )
        assert row is not None
        await conn.execute(
            f"INSERT INTO {SCHEMA}.input_holds (admission_id, generation_id, principal_key, "
            "input_kind, hold_until) VALUES ($1, $2, $3, $4, $5)",
            admission.admission_id,
            generation_id,
            ALICE,
            row["kind"],
            admission.t_cleanup,
        )
        for name in (name for name, bound in bindings.items() if bound == generation_id):
            await conn.execute(
                f"INSERT INTO {SCHEMA}.input_bindings (admission_id, slot_index, "
                "router_binding, input_kind, generation_id) VALUES ($1, 0, $2, $3, $4)",
                admission.admission_id,
                name,
                row["kind"],
                generation_id,
            )
            source = SourceBinding(name, row["kind"], row["digest"].removeprefix("sha256:"))
            sources.append((source, generation_id))
    topic = uuid4().hex
    if kind == "run":
        await conn.execute(
            "UPDATE public.run_candidates SET topic = $2 WHERE run_id = $1 AND index = 0",
            run,
            topic,
        )
    else:
        topic = str(
            await conn.fetchval(
                f"SELECT topic FROM {SCHEMA}.admission_decisions WHERE admission_id = $1",
                admission.admission_id,
            )
        )
    return Slot(admission.admission_id, 0, topic, tuple(sources))


def authority(world: World, key: GrantKey | None = KEY) -> ClaimAuthority:
    return ClaimAuthority(world.store(), key)


async def minted(
    auth: ClaimAuthority, target: Slot, worker: str = WORKER, claim_id: UUID | None = None
) -> Minted:
    begun = await auth.begin(target.topic, worker, claim_id or uuid4())
    assert isinstance(begun, Minted), begun
    return begun


async def granted(
    auth: ClaimAuthority, target: Slot, worker: str = WORKER, claim_id: UUID | None = None
) -> str:
    confirmed = await auth.confirm(await minted(auth, target, worker, claim_id))
    assert isinstance(confirmed, str), confirmed
    return confirmed


async def decisions(conn: asyncpg.Connection, admission_id: UUID) -> list[tuple[str, str]]:
    rows = await conn.fetch(
        f"SELECT operation, decision FROM {SCHEMA}.authority_decisions "
        "WHERE admission_id = $1 ORDER BY op_seq",
        admission_id,
    )
    return [(row["operation"], row["decision"]) for row in rows]


async def grant_states(conn: asyncpg.Connection, admission_id: UUID) -> dict[UUID, str]:
    rows = await conn.fetch(
        f"SELECT claim_id, state FROM {SCHEMA}.claim_grants WHERE admission_id = $1",
        admission_id,
    )
    return {row["claim_id"]: row["state"] for row in rows}


__all__ = [
    "DEFINITION",
    "KEY",
    "OTHER_KEY",
    "OTHER_WORKER",
    "QUESTION",
    "WORKER",
    "Refusal",
    "Slot",
    "authority",
    "decisions",
    "grant_states",
    "granted",
    "minted",
    "open_authority",
    "run_id",
    "sha",
    "slot",
    "stored",
]
