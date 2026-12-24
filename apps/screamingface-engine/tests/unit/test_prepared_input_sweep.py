"""The prepared Router input sweep on PostgreSQL: staged reclaim, physical cleanup, empty keys.

FEATURE: Unit 6 prepared Router inputs (C14). One pass reclaims staged reservations, deletes
stored generations no hold protects any more, then drops empty logical keys.
INVARIANT: a reservation is reclaimed when the DB clock reaches ``staged_at`` + 120 s, not
before; a commit against a reclaimed reservation refuses (503, ``Retry-After: 5``).
INVARIANT: a stored generation goes once the DB clock is past its own expiry and past
the latest ``t_cleanup`` of every hold on it; its holds, bindings and charge go with it.
INVARIANT: only a logical key with no generation and no pointer is deleted; a committed
generation is never deleted before both of the above.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import asyncpg
import pytest
from orm_cache_support import orm_cache_cleared
from prepared_hold_support import CLEANUP_SPAN, Admission, admission_rows, admit, db_now
from prepared_input_support import ALICE, BOB, POSTGRES, SCHEMA, Gate, World, body, digest, world
from run_registry_support import (
    DEADLINE,
    LOST_AFTER,
    ORPHAN_GRACE,
    T0,
    Clock,
    postgres_server,
    spec,
)

from screamingface_engine.runs import prepared_input_sweep
from screamingface_engine.runs.prepared_input_rows import Reservation
from screamingface_engine.runs.prepared_input_sweep import PreparedInputSweeper, SweepPass
from screamingface_engine.runs.prepared_inputs import ReservationLost
from screamingface_engine.runs.records import owner_key
from screamingface_engine.runs.store import TortoiseRunStore

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

QUESTION = b"Which branch answers this?"
OTHER = b"Which other branch answers this?"
ZERO_USAGE = {
    f"{bucket}_{measure}": 0
    for bucket in ("staged", "committed", "held", "expired")
    for measure in ("objects", "bytes")
}


def _sweeper(world: World) -> PreparedInputSweeper:
    return PreparedInputSweeper(world.store())


async def _reserve(world: World, data: bytes) -> Reservation:
    reservation = await world.store().reserve(ALICE, "question", digest(data), len(data))
    assert isinstance(reservation, Reservation)
    return reservation


async def _put(world: World, data: bytes, owner: str = ALICE) -> UUID:
    await world.store().put_question(owner, digest(data), len(data), body(data))
    generation_id = await world.conn.fetchval(
        f"SELECT current_generation_id FROM {SCHEMA}.logical_keys WHERE digest = $1",
        "sha256:" + digest(data),
    )
    assert isinstance(generation_id, UUID)
    return generation_id


async def _expire(world: World, generation_id: UUID) -> None:
    """Move the generation's own expiry 1 s into the DB clock's past."""
    await world.conn.execute(
        f"UPDATE {SCHEMA}.generations SET base_expiry = clock_timestamp() - interval '1 second' "
        "WHERE id = $1",
        generation_id,
    )


async def _run_id(world: World) -> str:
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


async def _hold(
    world: World, generation_id: UUID, cleanup_in: timedelta, *, kind: str = "run"
) -> Admission:
    """An admission holding the generation, whose ``t_cleanup`` is ``cleanup_in`` from now."""
    if kind == "run":
        t0 = await db_now(world.conn) + cleanup_in - CLEANUP_SPAN["run"]
        return await admit(world.conn, ALICE, t0, (generation_id,), run_id=await _run_id(world))
    t0 = await db_now(world.conn) + cleanup_in - CLEANUP_SPAN["get"]
    return await admit(world.conn, ALICE, t0, (generation_id,), kind="get")


async def _stored(world: World, generation_id: UUID) -> bool:
    count = await world.conn.fetchval(
        f"SELECT count(*) FROM {SCHEMA}.generations WHERE id = $1", generation_id
    )
    return count == 1


async def _keys(world: World) -> int:
    return int(await world.conn.fetchval(f"SELECT count(*) FROM {SCHEMA}.logical_keys") or 0)


# --- Staged reclaim --------------------------------------------------------------------------


async def test_a_reservation_is_reclaimed_at_staged_at_plus_120_s(world: World) -> None:
    store = world.store()
    reservation = await _reserve(world, QUESTION)
    await world.conn.execute(
        f"UPDATE {SCHEMA}.generations SET staged_at = clock_timestamp() - interval '120 seconds'"
    )

    report = await _sweeper(world).sweep_once()

    assert (report.reclaimed, report.removed) == (1, 0)
    assert await world.generations() == []
    assert await world.usage() == ZERO_USAGE
    assert await world.usage("global", "*") == ZERO_USAGE
    with pytest.raises(ReservationLost):
        await store.commit(reservation, QUESTION)
    assert await store.abort(reservation) is False


async def test_a_reservation_is_kept_at_staged_at_plus_119_s(world: World) -> None:
    store = world.store()
    reservation = await _reserve(world, QUESTION)
    staged_at = await world.conn.fetchval(
        f"UPDATE {SCHEMA}.generations SET staged_at = clock_timestamp() - interval '119 seconds' "
        "RETURNING staged_at"
    )
    assert isinstance(staged_at, datetime)
    usage = await world.usage()

    report = await _sweeper(world).sweep_once()

    # WHY: the 1 s margin is the test's own; a slower run proves nothing either way.
    assert await world.db_now() < staged_at + timedelta(seconds=120)
    assert report.reclaimed == 0
    assert await world.usage() == usage
    stored = await store.commit(reservation, QUESTION)
    assert stored.size_bytes == len(QUESTION)


async def test_a_put_whose_reservation_was_reclaimed_refuses_and_stores_nothing(
    world: World,
) -> None:
    gate = Gate(QUESTION)
    task = asyncio.create_task(
        world.store().put_question(ALICE, digest(QUESTION), len(QUESTION), gate.read)
    )
    await asyncio.wait_for(gate.reading.wait(), 10)
    await world.conn.execute(
        f"UPDATE {SCHEMA}.generations SET staged_at = clock_timestamp() - interval '121 seconds'"
    )
    report = await _sweeper(world).sweep_once()
    gate.go.set()

    with pytest.raises(ReservationLost):
        await task
    # The key the reservation left is empty, so the same pass dropped it.
    assert (report.reclaimed, report.keys) == (1, 1)
    assert await world.generations() == []
    assert await world.usage() == ZERO_USAGE


async def test_the_reclaim_never_touches_a_committed_generation(world: World) -> None:
    generation_id = await _put(world, QUESTION)
    await world.conn.execute(
        f"UPDATE {SCHEMA}.generations SET staged_at = clock_timestamp() - interval '1 day'"
    )
    usage = await world.usage()

    report = await _sweeper(world).sweep_once()

    assert report == SweepPass()
    assert await _stored(world, generation_id)
    assert await world.usage() == usage


# --- Physical cleanup --------------------------------------------------------------------------


async def test_a_held_generation_goes_once_its_hold_cleanup_has_passed(world: World) -> None:
    generation_id = await _put(world, QUESTION)
    await _expire(world, generation_id)
    admission = await _hold(world, generation_id, timedelta(seconds=-1))
    assert (await world.usage())["held_bytes"] == len(QUESTION)

    report = await _sweeper(world).sweep_once()

    assert (report.removed, report.removed_bytes) == (1, len(QUESTION))
    assert not await _stored(world, generation_id)
    assert await world.usage() == ZERO_USAGE
    assert await world.usage("global", "*") == ZERO_USAGE
    rows = await admission_rows(world.conn, admission.admission_id)
    assert (rows["input_holds"], rows["input_bindings"]) == (0, 0)
    # The admission and its slot are Run retention's, not the input sweep's.
    assert (rows["admission_decisions"], rows["admission_slots"]) == (1, 1)
    assert report.keys == 1 and await _keys(world) == 0


async def test_a_hold_whose_cleanup_is_ahead_keeps_every_byte(world: World) -> None:
    generation_id = await _put(world, QUESTION)
    await _expire(world, generation_id)
    admission = await _hold(world, generation_id, timedelta(seconds=2))
    usage = await world.usage()

    report = await _sweeper(world).sweep_once()

    assert await world.db_now() < admission.t_cleanup
    assert report.removed == 0
    (row,) = await world.generations()
    assert bytes(row["payload"]) == QUESTION
    assert await world.usage() == usage


@pytest.mark.parametrize("later_first", [False, True])
async def test_the_latest_cleanup_among_holds_decides(world: World, later_first: bool) -> None:
    generation_id = await _put(world, QUESTION)
    await _expire(world, generation_id)
    holds = [(timedelta(seconds=-1), "get"), (timedelta(seconds=2), "run")]
    for cleanup_in, kind in reversed(holds) if later_first else holds:
        await _hold(world, generation_id, cleanup_in, kind=kind)

    report = await _sweeper(world).sweep_once()

    assert report.removed == 0
    assert await _stored(world, generation_id)


async def test_an_unheld_generation_goes_at_its_own_expiry_only(world: World) -> None:
    gone = await _put(world, QUESTION)
    kept = await _put(world, OTHER, owner=BOB)
    await _expire(world, gone)

    report = await _sweeper(world).sweep_once()

    assert (report.removed, report.removed_bytes) == (1, len(QUESTION))
    assert not await _stored(world, gone)
    assert await _stored(world, kept)
    assert await world.usage() == ZERO_USAGE
    assert (await world.usage("principal", BOB))["committed_bytes"] == len(OTHER)


async def test_an_expired_generation_goes_and_its_key_stays_with_the_new_one(
    world: World,
) -> None:
    old = await _put(world, QUESTION)
    await _expire(world, old)
    new = await _put(world, QUESTION)
    assert (await world.usage())["expired_bytes"] == len(QUESTION)

    report = await _sweeper(world).sweep_once()

    assert (report.removed, report.keys) == (1, 0)
    assert not await _stored(world, old)
    assert await _stored(world, new)
    usage = await world.usage()
    assert (usage["expired_bytes"], usage["committed_bytes"]) == (0, len(QUESTION))


async def test_a_hold_committed_while_the_sweep_waits_keeps_the_generation(
    world: World,
) -> None:
    """The sweep locks a generation before it decides: a hold that commits first is seen."""
    generation_id = await _put(world, QUESTION)
    await _expire(world, generation_id)
    other = await asyncpg.connect(world.url)
    try:
        late = other.transaction()
        await late.start()
        await other.execute(
            f"SELECT 1 FROM {SCHEMA}.generations WHERE id = $1 FOR UPDATE", generation_id
        )
        t0 = await db_now(other) + timedelta(seconds=60) - CLEANUP_SPAN["get"]
        await admit(other, ALICE, t0, (generation_id,), kind="get")
        sweep = asyncio.create_task(_sweeper(world).sweep_once())
        await asyncio.sleep(0.5)
        assert not sweep.done(), "the sweep waits on the generation's lock"
        await late.commit()
        report = await asyncio.wait_for(sweep, 10)
    finally:
        await other.close()

    assert report.removed == 0
    assert await _stored(world, generation_id)


async def test_a_generation_a_tombstone_names_is_left_to_its_revocation(world: World) -> None:
    """Revocation owns a tombstoned row; the sweep leaves it and still deletes the others."""
    named = await _put(world, QUESTION)
    other = await _put(world, OTHER)
    for generation_id in (named, other):
        await _expire(world, generation_id)
    await world.conn.execute(
        f"INSERT INTO {SCHEMA}.tombstones (generation_id, event_id) VALUES ($1, $2)",
        named,
        uuid4(),
    )

    report = await _sweeper(world).sweep_once()

    assert (report.removed, report.removed_bytes) == (1, len(OTHER))
    assert await _stored(world, named) and not await _stored(world, other)


async def test_one_pass_runs_batch_after_batch_until_nothing_is_eligible(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(prepared_input_sweep, "BATCH", 2)
    generations = [await _put(world, f"question {n}".encode()) for n in range(5)]
    for generation_id in generations:
        await _expire(world, generation_id)

    report = await _sweeper(world).sweep_once()

    assert (report.removed, report.keys) == (5, 5)
    assert await world.generations() == []
    assert await world.usage() == ZERO_USAGE


# --- Empty logical keys --------------------------------------------------------------------


async def test_only_an_empty_key_is_dropped_and_the_digest_prepares_again(
    world: World,
) -> None:
    kept = await _put(world, OTHER)
    await world.conn.execute(
        f"INSERT INTO {SCHEMA}.logical_keys (principal_key, kind, digest) VALUES ($1, $2, $3)",
        ALICE,
        "question",
        "sha256:" + digest(QUESTION),
    )
    assert await _keys(world) == 2

    report = await _sweeper(world).sweep_once()

    assert (report.keys, report.removed) == (1, 0)
    assert await _keys(world) == 1 and await _stored(world, kept)
    stored = await world.store().put_question(
        ALICE, digest(QUESTION), len(QUESTION), body(QUESTION)
    )
    assert stored.size_bytes == len(QUESTION)


async def test_a_put_that_found_the_empty_key_still_locks_it(world: World) -> None:
    """The sweep takes the owner's guard first: a PUT between its key insert and lock keeps it."""
    identity = (ALICE, "question", "sha256:" + digest(QUESTION))
    # The committed rows `lock_key` leaves once the key's last generation is gone.
    await world.conn.execute(
        f"INSERT INTO {SCHEMA}.principal_guards (principal_key) VALUES ($1)", ALICE
    )
    await world.conn.execute(
        f"INSERT INTO {SCHEMA}.logical_keys (principal_key, kind, digest) VALUES ($1, $2, $3)",
        *identity,
    )
    put = await asyncpg.connect(world.url)
    try:
        paused = put.transaction()
        await paused.start()
        # WHY these statements: `prepared_input_rows.lock_key` up to the key's own lock. The
        # key insert takes no lock on a key that exists, so only the guard keeps the sweep out.
        await put.execute(
            f"SELECT id FROM {SCHEMA}.principal_guards WHERE principal_key = $1 FOR UPDATE", ALICE
        )
        await put.execute(
            f"INSERT INTO {SCHEMA}.logical_keys (principal_key, kind, digest) VALUES ($1, $2, $3) "
            "ON CONFLICT ON CONSTRAINT c14_logical_key_uq DO NOTHING",
            *identity,
        )
        sweep = asyncio.create_task(_sweeper(world).sweep_once())
        await asyncio.sleep(0.5)
        assert not sweep.done(), "the sweep waits on the owner's guard"
        found = await put.fetch(
            f"SELECT id FROM {SCHEMA}.logical_keys "
            "WHERE principal_key = $1 AND kind = $2 AND digest = $3 FOR UPDATE",
            *identity,
        )
        await paused.rollback()
        report = await asyncio.wait_for(sweep, 10)
    finally:
        await put.close()

    assert len(found) == 1
    assert report.keys == 1 and await _keys(world) == 0, "still empty once the PUT gave up"
