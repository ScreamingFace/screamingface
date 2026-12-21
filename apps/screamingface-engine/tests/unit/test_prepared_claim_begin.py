"""The App's claim fence on PostgreSQL: begin mints, confirm activates, a later claim fences off.

FEATURE: Unit 6 prepared Router inputs (C14). A claim's begin binds it to the slot's durable
claim fence at a new epoch; confirm makes its grant active and answers the grant token.
INVARIANT: the newest begin's epoch fences every older claim: an older begin, confirm or read is
superseded, whatever order its steps reach the database in.
INVARIANT: a repeated begin of one claim mints nothing new: it answers the same grant.
INVARIANT: no key, no authority row, a closed authority or another key's authority opens nothing.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import (
    DEFINITION,
    KEY,
    OTHER_KEY,
    OTHER_WORKER,
    QUESTION,
    WORKER,
    Refusal,
    Slot,
    authority,
    decisions,
    grant_states,
    granted,
    minted,
    open_authority,
    slot,
    stored,
)
from prepared_input_support import POSTGRES, SCHEMA, World, world
from run_registry_support import postgres_server

from screamingface_engine.runs.prepared_authority import Minted
from screamingface_engine.runs.prepared_grant import ClaimGrant

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]


async def _get_slot(world: World, read_in: timedelta = timedelta(hours=1)) -> Slot:
    question = await stored(world.conn, QUESTION, "question")
    return await slot(world, {"question": question}, read_in=read_in)


async def test_begin_mints_epoch_one_and_confirm_answers_its_grant(world: World) -> None:
    incarnation = await open_authority(world.conn)
    target = await _get_slot(world)
    claim_id = uuid4()
    auth = authority(world)

    begun = await minted(auth, target, claim_id=claim_id)
    assert await grant_states(world.conn, target.admission_id) == {claim_id: "minted"}
    token = await auth.confirm(begun)

    assert isinstance(token, str)
    t_read = await world.conn.fetchval(
        f"SELECT t_read FROM {SCHEMA}.admission_decisions WHERE admission_id = $1",
        target.admission_id,
    )
    assert isinstance(t_read, datetime)
    assert KEY.verify(token) == ClaimGrant(
        target.admission_id, 0, claim_id, WORKER, 1, incarnation, KEY.key_id, t_read
    )
    assert await grant_states(world.conn, target.admission_id) == {claim_id: "active"}
    assert await decisions(world.conn, target.admission_id) == [
        ("begin_mint", "granted"),
        ("begin_confirm", "granted"),
    ]


async def test_a_run_candidate_begins_on_its_own_topic(world: World) -> None:
    await open_authority(world.conn)
    definition = await stored(world.conn, DEFINITION, "definition")
    target = await slot(world, {"router_1": definition}, kind="run")

    token = await granted(authority(world), target)

    grant = KEY.verify(token)
    assert grant is not None and grant.admission_id == target.admission_id


@pytest.mark.parametrize("change", ["canceled", "stopped_by", "state"])
async def test_a_stopped_or_ended_candidate_refuses_begin_as_terminal(
    world: World, change: str
) -> None:
    await open_authority(world.conn)
    definition = await stored(world.conn, DEFINITION, "definition")
    target = await slot(world, {"router_1": definition}, kind="run")
    run = await world.conn.fetchval(
        f"SELECT run_id FROM {SCHEMA}.admission_decisions WHERE admission_id = $1",
        target.admission_id,
    )
    if change == "state":
        await world.conn.execute(
            "UPDATE public.run_candidates SET state = 'succeeded' WHERE run_id = $1", run
        )
    else:
        value = True if change == "canceled" else "alice"
        await world.conn.execute(f"UPDATE public.runs SET {change} = $2 WHERE id = $1", run, value)

    assert await authority(world).begin(target.topic, WORKER, uuid4()) is Refusal.TERMINAL


async def test_a_stopped_get_refuses_begin_as_terminal(world: World) -> None:
    await open_authority(world.conn)
    target = await _get_slot(world)
    assert await world.conn.fetchval(
        f"SELECT {SCHEMA}.record_get_terminal($1, 'stopped', clock_timestamp())",
        target.admission_id,
    )

    assert await authority(world).begin(target.topic, WORKER, uuid4()) is Refusal.TERMINAL
    assert await decisions(world.conn, target.admission_id) == [("begin_mint", "terminal")]


@pytest.mark.parametrize("kind", ["succeeded", "failed", "stopped"])
async def test_a_get_ended_with_any_committed_kind_refuses_begin_as_terminal(
    world: World, kind: str
) -> None:
    """INVARIANT: every committed end reads as terminal, not only a stop. The worker acks a copy
    whose terminal frame is on the stream; a missing one the App repairs from the committed kind,
    so a begin never infers a cancel."""
    await open_authority(world.conn)
    target = await _get_slot(world)
    assert await world.conn.fetchval(
        f"SELECT {SCHEMA}.record_get_terminal($1, $2, clock_timestamp())",
        target.admission_id,
        kind,
    )

    assert await authority(world).begin(target.topic, WORKER, uuid4()) is Refusal.TERMINAL
    assert await decisions(world.conn, target.admission_id) == [("begin_mint", "terminal")]
    assert await grant_states(world.conn, target.admission_id) == {}


@pytest.mark.parametrize("state", ["succeeded", "failed", "timed_out", "stopped", "lost"])
async def test_a_candidate_in_any_ended_state_refuses_begin_as_terminal(
    world: World, state: str
) -> None:
    await open_authority(world.conn)
    definition = await stored(world.conn, DEFINITION, "definition")
    target = await slot(world, {"router_1": definition}, kind="run")
    run = await world.conn.fetchval(
        f"SELECT run_id FROM {SCHEMA}.admission_decisions WHERE admission_id = $1",
        target.admission_id,
    )
    await world.conn.execute(
        "UPDATE public.run_candidates SET state = $2 WHERE run_id = $1", run, state
    )

    assert await authority(world).begin(target.topic, WORKER, uuid4()) is Refusal.TERMINAL
    assert await grant_states(world.conn, target.admission_id) == {}


async def test_a_begin_at_or_after_t_read_is_expired(world: World) -> None:
    await open_authority(world.conn)
    target = await _get_slot(world, read_in=timedelta(seconds=-1))

    assert await authority(world).begin(target.topic, WORKER, uuid4()) is Refusal.EXPIRED


async def test_a_revoked_bound_generation_refuses_begin(world: World) -> None:
    await open_authority(world.conn)
    target = await _get_slot(world)
    await world.conn.execute(
        f"UPDATE {SCHEMA}.generations SET revoked_at = clock_timestamp() WHERE id = $1",
        target.generation("question"),
    )

    assert await authority(world).begin(target.topic, WORKER, uuid4()) is Refusal.REVOKED


async def test_an_unknown_topic_is_unavailable_and_writes_nothing(world: World) -> None:
    await open_authority(world.conn)
    target = await _get_slot(world)

    assert await authority(world).begin("no-such-topic", WORKER, uuid4()) is Refusal.UNAVAILABLE
    assert await decisions(world.conn, target.admission_id) == []


@pytest.mark.parametrize("worker", ["", "w" * 257])
async def test_a_worker_no_grant_can_name_is_unavailable(world: World, worker: str) -> None:
    await open_authority(world.conn)
    target = await _get_slot(world)

    assert await authority(world).begin(target.topic, worker, uuid4()) is Refusal.UNAVAILABLE
    assert await decisions(world.conn, target.admission_id) == []


async def test_no_key_refuses_before_any_row_is_read(world: World) -> None:
    await open_authority(world.conn)
    target = await _get_slot(world)

    assert await authority(world, None).begin(target.topic, WORKER, uuid4()) is (
        Refusal.UNAVAILABLE
    )
    assert await decisions(world.conn, target.admission_id) == []


@pytest.mark.parametrize("state", ["missing", "closed", "other key"])
async def test_an_authority_that_is_not_this_keys_and_open_refuses(
    world: World, state: str
) -> None:
    if state != "missing":
        await open_authority(
            world.conn,
            is_open=state != "closed",
            key_id=OTHER_KEY.key_id if state == "other key" else KEY.key_id,
        )
        target = await _get_slot(world)
    else:
        await open_authority(world.conn)
        target = await _get_slot(world)
        await world.conn.execute(f"DELETE FROM {SCHEMA}.authority_state")

    assert await authority(world).begin(target.topic, WORKER, uuid4()) is Refusal.UNAVAILABLE
    assert await grant_states(world.conn, target.admission_id) == {}


async def test_a_later_claim_supersedes_an_active_one(world: World) -> None:
    await open_authority(world.conn)
    target = await _get_slot(world)
    auth = authority(world)
    first, second = uuid4(), uuid4()
    await granted(auth, target, claim_id=first)

    later = KEY.verify(await granted(auth, target, OTHER_WORKER, second))

    assert later is not None
    assert later.epoch == 2
    assert await auth.begin(target.topic, WORKER, first) is Refusal.SUPERSEDED
    assert await grant_states(world.conn, target.admission_id) == {
        first: "superseded",
        second: "active",
    }


async def test_a_takeover_between_begin_and_confirm_fences_the_old_claim(world: World) -> None:
    """The old claim passed every check up to its confirm; the new claim's mint still wins."""
    await open_authority(world.conn)
    target = await _get_slot(world)
    auth = authority(world)
    old, new = uuid4(), uuid4()
    old_begun = await minted(auth, target, claim_id=old)
    new_begun = await minted(auth, target, OTHER_WORKER, new)

    assert await auth.confirm(old_begun) is Refusal.SUPERSEDED
    assert isinstance(await auth.confirm(new_begun), str)
    assert await grant_states(world.conn, target.admission_id) == {
        old: "superseded",
        new: "active",
    }


async def test_a_takeover_after_confirm_supersedes_the_confirmed_grant(world: World) -> None:
    await open_authority(world.conn)
    target = await _get_slot(world)
    auth = authority(world)
    old = uuid4()
    old_begun = await minted(auth, target, claim_id=old)
    assert isinstance(await auth.confirm(old_begun), str)
    await granted(auth, target, OTHER_WORKER)

    assert await auth.confirm(old_begun) is Refusal.SUPERSEDED


async def test_a_repeated_begin_of_one_claim_answers_the_same_grant(world: World) -> None:
    await open_authority(world.conn)
    target = await _get_slot(world)
    auth = authority(world)
    claim_id = uuid4()

    first = await granted(auth, target, claim_id=claim_id)
    again = await granted(auth, target, claim_id=claim_id)

    assert again == first
    assert await grant_states(world.conn, target.admission_id) == {claim_id: "active"}
    epoch = await world.conn.fetchval(
        f"SELECT epoch_high_water FROM {SCHEMA}.claim_fences WHERE admission_id = $1",
        target.admission_id,
    )
    assert epoch == 1
    assert await decisions(world.conn, target.admission_id) == [
        ("begin_mint", "granted"),
        ("begin_confirm", "granted"),
        ("begin_retry", "granted"),
        ("begin_confirm", "granted"),
    ]


async def test_a_repeated_begin_by_another_worker_is_unavailable(world: World) -> None:
    await open_authority(world.conn)
    target = await _get_slot(world)
    auth = authority(world)
    claim_id = uuid4()
    await granted(auth, target, claim_id=claim_id)

    assert await auth.begin(target.topic, OTHER_WORKER, claim_id) is Refusal.UNAVAILABLE


async def test_a_confirm_after_the_authority_closes_writes_nothing(world: World) -> None:
    await open_authority(world.conn)
    target = await _get_slot(world)
    auth = authority(world)
    begun = await minted(auth, target)
    await world.conn.execute(f"UPDATE {SCHEMA}.authority_state SET open = false")

    assert await auth.confirm(begun) is Refusal.UNAVAILABLE
    assert await grant_states(world.conn, target.admission_id) == {begun.claim_id: "minted"}
    assert await decisions(world.conn, target.admission_id) == [("begin_mint", "granted")]


async def test_minted_carries_no_token(world: World) -> None:
    await open_authority(world.conn)
    target = await _get_slot(world)

    begun = await minted(authority(world), target)

    assert isinstance(begun, Minted)
    assert all("v1." not in str(value) for value in begun.snapshot.values())
