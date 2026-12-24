"""A copy's begin after an older claim's inputs were released: no second execution.

FEATURE: Unit 6 prepared Router inputs (C14). When a worker dies after its run read its prepared
inputs, the queue delivers a copy. The copy's claim must not read them again, or the run's model
calls would be sent twice. Begin checks for a granted release under another claim in the same
transaction that would mint, and refuses ``released`` instead (the worker then proposes
``failed(worker_lost)``).
INVARIANT: a refused copy mints nothing: no new epoch, no grant row, and the old grant keeps reading
as it did.
INVARIANT: a release refused, or never asked for, does not count.
INVARIANT: a release and a copy's begin take the slot's fence lock first, so the one in flight
decides for the other: a copy waits for the release and is refused ``released``; a release waits
for the copy's mint and is refused ``superseded``. The inputs are released once.
"""

from __future__ import annotations

import asyncio
from uuid import uuid4

from orm_cache_support import orm_cache_cleared
from prepared_claim_support import (
    KEY,
    OTHER_WORKER,
    QUESTION,
    Refusal,
    Slot,
    authority,
    decisions,
    grant_states,
    granted,
    open_authority,
    slot,
    stored,
)
from prepared_input_support import POSTGRES, SCHEMA, World, world
from run_registry_support import postgres_server
from test_prepared_get_terminal import HELD_S, _Paused

from screamingface_engine.runs.prepared_authority import ClaimAuthority, Minted

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]


async def _target(world: World) -> Slot:
    await open_authority(world.conn)
    return await slot(world, {"question": await stored(world.conn, QUESTION, "question")})


async def _epoch(world: World, target: Slot) -> int:
    epoch = await world.conn.fetchval(
        f"SELECT epoch_high_water FROM {SCHEMA}.claim_fences WHERE admission_id = $1",
        target.admission_id,
    )
    assert isinstance(epoch, int)
    return epoch


async def test_a_copy_after_a_granted_release_is_refused_released(world: World) -> None:
    target, auth = await _target(world), authority(world)
    old = uuid4()
    token = await granted(auth, target, claim_id=old)
    assert await auth.read(token, target.generation("question"), target.refs()) == QUESTION

    copy = uuid4()
    assert await auth.begin(target.topic, OTHER_WORKER, copy) is Refusal.RELEASED

    assert await _epoch(world, target) == 1
    assert await grant_states(world.conn, target.admission_id) == {old: "active"}
    assert (await decisions(world.conn, target.admission_id))[-1] == ("begin_mint", "released")
    assert await auth.read(token, target.generation("question"), target.refs()) == QUESTION


async def test_a_copy_after_an_authorize_without_a_read_still_runs(world: World) -> None:
    target, auth = await _target(world), authority(world)
    token = await granted(auth, target)
    assert isinstance(await auth.authorize(token, target.refs()), tuple)

    assert isinstance(await auth.begin(target.topic, OTHER_WORKER, uuid4()), Minted)
    assert await _epoch(world, target) == 2


async def test_a_copy_after_a_refused_read_still_runs(world: World) -> None:
    target, auth = await _target(world), authority(world)
    token = await granted(auth, target)
    assert await auth.read(token, uuid4(), target.refs()) is Refusal.UNAVAILABLE

    assert isinstance(await auth.begin(target.topic, OTHER_WORKER, uuid4()), Minted)


async def test_the_releasing_claims_own_retry_still_answers_its_grant(world: World) -> None:
    target, auth = await _target(world), authority(world)
    claim_id = uuid4()
    token = await granted(auth, target, claim_id=claim_id)
    assert await auth.read(token, target.generation("question"), target.refs()) == QUESTION

    assert await granted(auth, target, claim_id=claim_id) == token


async def _releases(world: World, target: Slot) -> int:
    return (await decisions(world.conn, target.admission_id)).count(("release", "granted"))


async def test_a_copy_racing_a_release_in_flight_waits_and_is_refused_released(
    world: World,
) -> None:
    target, auth = await _target(world), authority(world)
    old = uuid4()
    token = await granted(auth, target, claim_id=old)
    paused = _Paused(world)
    reading = asyncio.ensure_future(
        ClaimAuthority(paused, KEY).read(token, target.generation("question"), target.refs())
    )
    await asyncio.wait_for(paused.inside.wait(), 10)

    copy = asyncio.ensure_future(auth.begin(target.topic, OTHER_WORKER, uuid4()))
    await asyncio.sleep(HELD_S)
    assert not copy.done(), "the copy's begin must wait for the fence the release holds"
    paused.go.set()

    assert await reading == QUESTION
    assert await copy is Refusal.RELEASED
    assert await _epoch(world, target) == 1
    assert await grant_states(world.conn, target.admission_id) == {old: "active"}
    assert await _releases(world, target) == 1


async def test_a_release_racing_a_copy_begin_in_flight_waits_and_is_refused(
    world: World,
) -> None:
    target, auth = await _target(world), authority(world)
    token = await granted(auth, target)
    paused = _Paused(world)
    beginning = asyncio.ensure_future(
        ClaimAuthority(paused, KEY).begin(target.topic, OTHER_WORKER, uuid4())
    )
    await asyncio.wait_for(paused.inside.wait(), 10)

    reading = asyncio.ensure_future(auth.read(token, target.generation("question"), target.refs()))
    await asyncio.sleep(HELD_S)
    assert not reading.done(), "the release must wait for the fence the copy's begin holds"
    paused.go.set()

    begun = await beginning
    assert isinstance(begun, Minted)
    assert await reading is Refusal.SUPERSEDED
    assert await _releases(world, target) == 0
    copy_token = await auth.confirm(begun)
    assert isinstance(copy_token, str)
    assert await auth.read(copy_token, target.generation("question"), target.refs()) == QUESTION
    assert await _releases(world, target) == 1
