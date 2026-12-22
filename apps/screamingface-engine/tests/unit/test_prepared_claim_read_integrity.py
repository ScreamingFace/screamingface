"""The App's read of corrupt held bytes on PostgreSQL: ``invalid``, only for the slot's own read.

FEATURE: Unit 6 prepared Router inputs (C14). STORY: as a researcher whose prepared definition or
question was corrupted in storage, my run fails ``router_input_invalid``; as anyone else, I learn
nothing about those bytes.

INVARIANT: held bytes that are not whole (their size, digest or identity codec recomputed) answer
the slot's own, current, exact read with `Refusal.INVALID`, recorded as an ``invalid`` release.
INVARIANT: integrity is decided last. A read refused for its token, its claim, supersession, a
terminal slot, expiry, revocation, a tombstone or another group gets that refusal, never
``invalid``, and no ``invalid`` decision is recorded for it.
INVARIANT: integrity is also verified last: a read refused for any of those reasons hashes
nothing, and the slot's own read hashes its held bytes once.
WHY raw corrupt rows: the generation immutability trigger forbids changing digest, codec, size or
payload after commit, so a corrupt row can only be inserted as one.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import replace
from datetime import timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

import asyncpg
import pytest
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import (
    DEFINITION,
    KEY,
    OTHER_WORKER,
    QUESTION,
    Refusal,
    Slot,
    authority,
    decisions,
    granted,
    open_authority,
    sha,
    slot,
    stored,
)
from prepared_input_support import ALICE, POSTGRES, SCHEMA, World, world
from run_registry_support import postgres_server

from screamingface_engine.runs import prepared_authority
from screamingface_engine.runs.prepared_authority_rules import Released

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

OTHER_DEFINITION = b'{"policy":"router-policy","choices":["c"]}'
Fault = Literal["payload", "size", "codec"]
FAULTS: tuple[Fault, ...] = ("payload", "size", "codec")


@pytest.fixture
def hashed(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """Every held payload a read verified, in order.

    WHY the verification itself and not only the answer: a refused read must do no integrity
    work at all (eligibility first), which the refusal it returns cannot show.
    """
    seen: list[bytes] = []
    whole = prepared_authority._whole

    def spy(stored: Mapping[str, Any], payload: bytes) -> bool:
        seen.append(payload)
        return whole(stored, payload)

    monkeypatch.setattr(prepared_authority, "_whole", spy)
    return seen


async def _corrupt(conn: asyncpg.Connection, data: bytes, kind: str, fault: Fault | None) -> UUID:
    """One committed generation recorded as ``data`` (its true digest and size, identity codec)
    whose stored row carries ``fault``: a flipped payload byte, a size one too large, or a codec
    the App does not release. None stores it whole, the control."""
    digest = "sha256:" + sha(data)
    payload = bytes([data[0] ^ 1]) + data[1:] if fault == "payload" else data
    size = len(data) + 1 if fault == "size" else len(data)
    codec = "gzip" if fault == "codec" else "identity"
    key_id = await conn.fetchval(
        f"INSERT INTO {SCHEMA}.logical_keys (principal_key, kind, digest) "
        "VALUES ($1, $2, $3) RETURNING id",
        ALICE,
        kind,
        digest,
    )
    generation_id = uuid4()
    await conn.execute(
        f"INSERT INTO {SCHEMA}.generations (id, logical_key_id, generation_no, principal_key, "
        "kind, digest, codec, size_bytes, payload, state, staged_at, base_expiry, quota_shard) "
        "VALUES ($1, $2, 1, $3, $4, $5, $6, $7, $8, 'committed', clock_timestamp(), "
        "clock_timestamp() + interval '1 day', $9)",
        generation_id,
        key_id,
        ALICE,
        kind,
        digest,
        codec,
        size,
        payload,
        generation_id.int % 16,
    )
    return generation_id


async def _corrupt_definition(
    world: World, fault: Fault | None = "payload", *, read_in: timedelta = timedelta(hours=1)
) -> Slot:
    """A GET slot binding ``router_1`` and ``router_2`` to one generation stored with ``fault``."""
    await open_authority(world.conn)
    definition = await _corrupt(world.conn, DEFINITION, "definition", fault)
    return await slot(world, {"router_1": definition, "router_2": definition}, read_in=read_in)


async def _corrupt_question(world: World) -> Slot:
    await open_authority(world.conn)
    question = await _corrupt(world.conn, QUESTION, "question", "payload")
    return await slot(world, {"question": question})


async def _no_invalid_decision(world: World, target: Slot, hashed: list[bytes]) -> None:
    assert ("release", "invalid") not in await decisions(world.conn, target.admission_id)
    assert hashed == [], "a refused read verifies no bytes"


@pytest.mark.parametrize("fault", FAULTS)
async def test_the_slots_own_read_of_corrupt_bytes_is_invalid(
    world: World, fault: Fault, hashed: list[bytes]
) -> None:
    target = await _corrupt_definition(world, fault)
    auth = authority(world)
    token = await granted(auth, target)
    generation = target.generation("router_1")

    assert await auth.authorize(token, target.refs()) == (generation, generation)
    assert await auth.read(token, generation, target.refs()) is Refusal.INVALID
    assert (await decisions(world.conn, target.admission_id))[-1] == ("release", "invalid")
    assert len(hashed) == 1


async def test_the_same_row_stored_whole_is_released(world: World, hashed: list[bytes]) -> None:
    target = await _corrupt_definition(world, None)
    auth = authority(world)
    token = await granted(auth, target)

    data = await auth.read(token, target.generation("router_1"), target.refs())

    assert isinstance(data, Released)
    assert bytes(data) == DEFINITION
    assert (await decisions(world.conn, target.admission_id))[-1] == ("release", "granted")
    assert hashed == [DEFINITION]


async def test_a_corrupt_question_is_invalid_too(world: World) -> None:
    target = await _corrupt_question(world)
    auth = authority(world)
    token = await granted(auth, target)

    data = await auth.read(token, target.generation("question"), target.refs())

    assert data is Refusal.INVALID


async def test_a_superseded_grant_learns_nothing_of_corrupt_bytes(
    world: World, hashed: list[bytes]
) -> None:
    target = await _corrupt_definition(world)
    auth = authority(world)
    old = await granted(auth, target)
    await granted(auth, target, OTHER_WORKER)

    data = await auth.read(old, target.generation("router_1"), target.refs())

    assert data is Refusal.SUPERSEDED
    await _no_invalid_decision(world, target, hashed)


async def test_a_stopped_get_learns_nothing_of_corrupt_bytes(
    world: World, hashed: list[bytes]
) -> None:
    target = await _corrupt_question(world)
    auth = authority(world)
    token = await granted(auth, target)
    assert await world.conn.fetchval(
        f"SELECT {SCHEMA}.record_get_terminal($1, 'stopped', clock_timestamp())",
        target.admission_id,
    )

    data = await auth.read(token, target.generation("question"), target.refs())

    assert data is Refusal.TERMINAL
    await _no_invalid_decision(world, target, hashed)


async def test_a_revoked_corrupt_generation_is_revoked(world: World, hashed: list[bytes]) -> None:
    target = await _corrupt_definition(world)
    auth = authority(world)
    token = await granted(auth, target)
    await world.conn.execute(
        f"UPDATE {SCHEMA}.generations SET revoked_at = clock_timestamp() WHERE id = $1",
        target.generation("router_1"),
    )

    data = await auth.read(token, target.generation("router_1"), target.refs())

    assert data is Refusal.REVOKED
    await _no_invalid_decision(world, target, hashed)


async def test_a_tombstoned_corrupt_generation_is_unavailable(
    world: World, hashed: list[bytes]
) -> None:
    target = await _corrupt_definition(world)
    auth = authority(world)
    token = await granted(auth, target)
    await world.conn.execute(
        f"INSERT INTO {SCHEMA}.tombstones (generation_id, event_id) VALUES ($1, $2)",
        target.generation("router_1"),
        uuid4(),
    )

    data = await auth.read(token, target.generation("router_1"), target.refs())

    assert data is Refusal.UNAVAILABLE
    # WHY the recorded decision too: gone bytes are refused by readability, so the read records
    # `unavailable`, never a grant it did not give.
    assert (await decisions(world.conn, target.admission_id))[-1] == ("release", "unavailable")
    await _no_invalid_decision(world, target, hashed)


async def test_a_read_of_corrupt_bytes_at_t_read_is_expired(
    world: World, hashed: list[bytes]
) -> None:
    """WHY a real wait: ``t_read`` is immutable once admitted, so only the DB clock can pass it."""
    target = await _corrupt_definition(world, read_in=timedelta(seconds=2))
    auth = authority(world)
    token = await granted(auth, target)
    t_read = await world.conn.fetchval(
        f"SELECT t_read FROM {SCHEMA}.admission_decisions WHERE admission_id = $1",
        target.admission_id,
    )
    async with asyncio.timeout(10):
        while await world.conn.fetchval("SELECT clock_timestamp() < $1", t_read):
            await asyncio.sleep(0.1)

    data = await auth.read(token, target.generation("router_1"), target.refs())

    assert data is Refusal.EXPIRED
    await _no_invalid_decision(world, target, hashed)


async def test_a_group_that_omits_a_binding_learns_nothing_of_corrupt_bytes(
    world: World, hashed: list[bytes]
) -> None:
    target = await _corrupt_definition(world)
    auth = authority(world)
    token = await granted(auth, target)

    data = await auth.read(token, target.generation("router_1"), target.refs("router_1"))

    assert data is Refusal.UNAVAILABLE
    await _no_invalid_decision(world, target, hashed)


async def test_a_claim_no_longer_active_learns_nothing_of_corrupt_bytes(
    world: World, hashed: list[bytes]
) -> None:
    target = await _corrupt_definition(world)
    auth = authority(world)
    token = await granted(auth, target)
    await world.conn.execute(
        f"UPDATE {SCHEMA}.claim_grants SET state = 'minted' WHERE admission_id = $1",
        target.admission_id,
    )

    data = await auth.read(token, target.generation("router_1"), target.refs())

    assert data is Refusal.UNAVAILABLE
    await _no_invalid_decision(world, target, hashed)


async def test_a_grant_for_another_admission_learns_nothing_of_corrupt_bytes(
    world: World, hashed: list[bytes]
) -> None:
    target = await _corrupt_definition(world)
    other = await slot(
        world, {"router_1": await stored(world.conn, OTHER_DEFINITION, "definition")}
    )
    auth = authority(world)
    await granted(auth, target)
    foreign = await granted(auth, other)

    data = await auth.read(foreign, target.generation("router_1"), target.refs())

    assert data is Refusal.UNAVAILABLE
    await _no_invalid_decision(world, target, hashed)
    await _no_invalid_decision(world, other, hashed)


async def test_a_token_for_another_worker_learns_nothing_of_corrupt_bytes(
    world: World, hashed: list[bytes]
) -> None:
    target = await _corrupt_definition(world)
    auth = authority(world)
    genuine = KEY.verify(await granted(auth, target))
    assert genuine is not None
    forged = KEY.sign(replace(genuine, worker=OTHER_WORKER))

    data = await auth.read(forged, target.generation("router_1"), target.refs())

    assert data is Refusal.UNAVAILABLE
    await _no_invalid_decision(world, target, hashed)
