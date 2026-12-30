"""The App's prepared input reads on PostgreSQL: a grant reads exactly its slot's bound bytes.

FEATURE: Unit 6 prepared Router inputs (C14). ``authorize`` maps a run's sources to the
generations its slot durably binds; ``read`` copies one generation's bytes for the whole group of
sources bound to it, rechecking the claim fence in the transaction that copies them.
INVARIANT: a token this key did not sign, or that is not the claim's recorded grant, reads nothing
and learns no lifecycle state.
INVARIANT: a group that omits a binding of its generation, names a digest or kind the slot does
not bind, or asks for another generation reads nothing.
INVARIANT: bytes are released only whole: their size and digest recomputed, in identity codec,
from a committed or expired generation no tombstone names.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import (
    DEFINITION,
    KEY,
    OTHER_KEY,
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
from prepared_input_support import POSTGRES, SCHEMA, World, world
from run_registry_support import postgres_server

from screamingface_engine.runs.prepared_authority import MAX_SOURCES
from screamingface_engine.world.router_prepared_input import SourceBinding

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

OTHER_DEFINITION = b'{"policy":"router-policy","choices":["c"]}'


async def _two_routers_one_definition(world: World) -> Slot:
    await open_authority(world.conn)
    definition = await stored(world.conn, DEFINITION, "definition")
    other = await stored(world.conn, OTHER_DEFINITION, "definition")
    return await slot(world, {"router_1": definition, "router_2": definition, "router_3": other})


async def test_authorize_answers_each_sources_generation_in_order(world: World) -> None:
    target = await _two_routers_one_definition(world)
    auth = authority(world)
    token = await granted(auth, target)
    refs = target.refs("router_3", "router_1", "router_2")

    generations = await auth.authorize(token, refs)

    assert generations == tuple(target.generation(ref.binding) for ref in refs)


async def test_authorize_refuses_a_source_the_slot_does_not_bind(world: World) -> None:
    target = await _two_routers_one_definition(world)
    auth = authority(world)
    token = await granted(auth, target)
    unbound = SourceBinding("router_9", "definition", sha(DEFINITION))
    wrong_digest = SourceBinding("router_1", "definition", sha(OTHER_DEFINITION))

    assert await auth.authorize(token, (unbound,)) is Refusal.UNAVAILABLE
    assert await auth.authorize(token, (wrong_digest,)) is Refusal.UNAVAILABLE


async def test_read_copies_the_whole_group_and_records_its_release(world: World) -> None:
    target = await _two_routers_one_definition(world)
    auth = authority(world)
    token = await granted(auth, target)

    data = await auth.read(
        token, target.generation("router_1"), target.refs("router_1", "router_2")
    )

    assert data == DEFINITION
    assert (await decisions(world.conn, target.admission_id))[-1] == ("release", "granted")


async def test_read_refuses_a_group_that_omits_an_equal_digest_binding(world: World) -> None:
    target = await _two_routers_one_definition(world)
    auth = authority(world)
    token = await granted(auth, target)

    data = await auth.read(token, target.generation("router_1"), target.refs("router_1"))

    assert data is Refusal.UNAVAILABLE
    assert (await decisions(world.conn, target.admission_id))[-1] == ("release", "unavailable")


@pytest.mark.parametrize("fault", ["generation", "digest", "kind", "binding"])
async def test_read_refuses_a_group_that_is_not_the_bound_one(world: World, fault: str) -> None:
    target = await _two_routers_one_definition(world)
    auth = authority(world)
    token = await granted(auth, target)
    group = target.refs("router_1", "router_2")
    generation = target.generation("router_1")
    if fault == "generation":
        generation = target.generation("router_3")
    elif fault == "digest":
        group = (group[0], replace(group[1], sha256=sha(OTHER_DEFINITION)))
    elif fault == "kind":
        group = (group[0], SourceBinding("question", "question", sha(DEFINITION)))
    else:
        group = (*group, SourceBinding("router_9", "definition", sha(DEFINITION)))

    assert await auth.read(token, generation, group) is Refusal.UNAVAILABLE


async def test_a_superseded_grant_reads_nothing(world: World) -> None:
    target = await _two_routers_one_definition(world)
    auth = authority(world)
    old = await granted(auth, target)
    await granted(auth, target, OTHER_WORKER)

    data = await auth.read(old, target.generation("router_3"), target.refs("router_3"))

    assert data is Refusal.SUPERSEDED


async def test_a_stopped_get_reads_nothing(world: World) -> None:
    await open_authority(world.conn)
    question = await stored(world.conn, QUESTION, "question")
    target = await slot(world, {"question": question})
    auth = authority(world)
    token = await granted(auth, target)
    assert await world.conn.fetchval(
        f"SELECT {SCHEMA}.record_get_terminal($1, 'stopped', clock_timestamp())",
        target.admission_id,
    )

    assert await auth.read(token, question, target.refs()) is Refusal.TERMINAL
    assert await auth.authorize(token, target.refs()) is Refusal.TERMINAL


async def test_a_revoked_generation_reads_nothing(world: World) -> None:
    target = await _two_routers_one_definition(world)
    auth = authority(world)
    token = await granted(auth, target)
    await world.conn.execute(
        f"UPDATE {SCHEMA}.generations SET revoked_at = clock_timestamp() WHERE id = $1",
        target.generation("router_3"),
    )

    data = await auth.read(token, target.generation("router_3"), target.refs("router_3"))

    assert data is Refusal.REVOKED


async def test_a_read_at_t_read_is_expired(world: World) -> None:
    """WHY a real wait: ``t_read`` is immutable once admitted, so only the DB clock can pass it."""
    await open_authority(world.conn)
    definition = await stored(world.conn, DEFINITION, "definition")
    target = await slot(world, {"router_1": definition}, read_in=timedelta(seconds=2))
    auth = authority(world)
    token = await granted(auth, target)
    t_read = await world.conn.fetchval(
        f"SELECT t_read FROM {SCHEMA}.admission_decisions WHERE admission_id = $1",
        target.admission_id,
    )
    async with asyncio.timeout(10):
        while await world.conn.fetchval("SELECT clock_timestamp() < $1", t_read):
            await asyncio.sleep(0.1)

    assert await auth.read(token, definition, target.refs()) is Refusal.EXPIRED


async def test_a_read_that_waits_for_its_generation_past_t_read_is_expired(world: World) -> None:
    """A read begun before ``t_read`` whose generation lock is only granted after it.

    WHY a held row lock: the cutoff is checked on the clock read once the read holds its
    generation, so a read that crosses the cutoff while it waits releases no bytes.
    """
    await open_authority(world.conn)
    definition = await stored(world.conn, DEFINITION, "definition")
    target = await slot(world, {"router_1": definition}, read_in=timedelta(seconds=2))
    auth = authority(world)
    token = await granted(auth, target)
    t_read = await world.conn.fetchval(
        f"SELECT t_read FROM {SCHEMA}.admission_decisions WHERE admission_id = $1",
        target.admission_id,
    )
    holder = world.conn.transaction()
    await holder.start()
    await world.conn.execute(
        f"SELECT 1 FROM {SCHEMA}.generations WHERE id = $1 FOR UPDATE", definition
    )
    read = asyncio.create_task(auth.read(token, definition, target.refs()))
    async with asyncio.timeout(10):
        while not await world.conn.fetchval(
            "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
            "AND query LIKE '%FOR SHARE OF g%'"
        ):
            # WHY the clear: this poll runs inside the holder's transaction, where PostgreSQL
            # keeps its first pg_stat_activity snapshot to the end, so a later wait is unseen.
            await world.conn.execute("SELECT pg_stat_clear_snapshot()")
            await asyncio.sleep(0.05)
        assert await world.conn.fetchval("SELECT clock_timestamp() < $1", t_read)
        while await world.conn.fetchval("SELECT clock_timestamp() < $1", t_read):
            await asyncio.sleep(0.1)
    await holder.rollback()

    assert await read is Refusal.EXPIRED
    assert (await decisions(world.conn, target.admission_id))[-1] == ("release", "expired")


@pytest.mark.parametrize("forgery", ["other key", "other worker", "tampered", "not a token"])
async def test_a_token_that_is_not_the_recorded_grant_reads_nothing(
    world: World, forgery: str
) -> None:
    target = await _two_routers_one_definition(world)
    auth = authority(world)
    genuine = KEY.verify(await granted(auth, target))
    assert genuine is not None
    if forgery == "other key":
        token = OTHER_KEY.sign(replace(genuine, key_id=OTHER_KEY.key_id))
    elif forgery == "other worker":
        token = KEY.sign(replace(genuine, worker=OTHER_WORKER))
    elif forgery == "tampered":
        signed = KEY.sign(genuine)
        # WHY never a fixed "0": a MAC that already ends in "0" would stay the genuine grant.
        token = signed[:-1] + ("1" if signed.endswith("0") else "0")
    else:
        token = "v1.e30." + "0" * 64
    before = await decisions(world.conn, target.admission_id)

    data = await auth.read(token, target.generation("router_3"), target.refs("router_3"))

    assert data is Refusal.UNAVAILABLE
    after = await decisions(world.conn, target.admission_id)
    assert after[len(before) :] in ([], [("release", "unavailable")])


async def test_a_grant_for_another_admission_reads_nothing(world: World) -> None:
    target = await _two_routers_one_definition(world)
    other = await slot(world, {"router_1": target.generation("router_3")})
    auth = authority(world)
    await granted(auth, target)
    foreign = await granted(auth, other)

    data = await auth.read(
        foreign, target.generation("router_1"), target.refs("router_1", "router_2")
    )

    assert data is Refusal.UNAVAILABLE


async def test_an_unconfirmed_grant_reads_nothing(world: World) -> None:
    target = await _two_routers_one_definition(world)
    auth = authority(world)
    begun = await auth.begin(target.topic, "worker-a", uuid4())
    assert not isinstance(begun, Refusal)
    grant = KEY.verify(await granted(auth, target, "worker-a", begun.claim_id))
    assert grant is not None
    await world.conn.execute(
        f"UPDATE {SCHEMA}.claim_grants SET state = 'minted' WHERE claim_id = $1", begun.claim_id
    )

    data = await auth.read(KEY.sign(grant), target.generation("router_3"), target.refs("router_3"))

    assert data is Refusal.UNAVAILABLE


@pytest.mark.parametrize("fault", ["digest", "tombstone"])
async def test_bytes_that_are_not_whole_are_not_released(world: World, fault: str) -> None:
    await open_authority(world.conn)
    lie = "sha256:" + sha(OTHER_DEFINITION) if fault == "digest" else None
    definition = await stored(world.conn, DEFINITION, "definition", digest=lie)
    target = await slot(world, {"router_1": definition})
    if fault == "tombstone":
        await world.conn.execute(
            f"INSERT INTO {SCHEMA}.tombstones (generation_id, event_id) VALUES ($1, $2)",
            definition,
            uuid4(),
        )
    auth = authority(world)
    token = await granted(auth, target)
    # WHY two answers: tombstoned bytes are gone (unavailable); held bytes whose recomputed digest
    # is not their recorded one are the slot's own corrupt input (invalid, C14).
    expected = Refusal.INVALID if fault == "digest" else Refusal.UNAVAILABLE

    assert await auth.read(token, definition, target.refs()) is expected


@pytest.mark.parametrize("count", [0, MAX_SOURCES + 1])
async def test_a_request_outside_one_to_256_sources_is_refused_unread(
    world: World, count: int
) -> None:
    target = await _two_routers_one_definition(world)
    auth = authority(world)
    token = await granted(auth, target)
    before = await decisions(world.conn, target.admission_id)
    refs = tuple(
        SourceBinding(f"router_{n}", "definition", sha(DEFINITION)) for n in range(1, count + 1)
    )

    assert await auth.authorize(token, refs) is Refusal.UNAVAILABLE
    assert await auth.read(token, target.generation("router_1"), refs) is Refusal.UNAVAILABLE
    assert await decisions(world.conn, target.admission_id) == before


async def test_no_key_reads_nothing(world: World) -> None:
    target = await _two_routers_one_definition(world)
    token = await granted(authority(world), target)

    data = await authority(world, None).read(
        token, target.generation("router_3"), target.refs("router_3")
    )

    assert data is Refusal.UNAVAILABLE
