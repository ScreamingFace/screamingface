"""The prepared Router input store's preparation path on PostgreSQL (C14).

FEATURE: Unit 6 prepared Router inputs, explicit preparation.
STORY: as an SDK caller, I prepare a Router definition or question once, and every repeat while
it is valid answers the same receipt without storing or charging it again.
INVARIANT: expiry is the commit's DB clock + 24 h, written once; a retry never moves it.
INVARIANT: no committed generation is deleted; re-preparation after expiry moves an unheld
current generation committed -> expired (still charged) and stores a new one.
INVARIANT: a failed or abandoned PUT leaves nothing: its own staged row is rolled back.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

import anyio
import pytest
from prepared_input_support import (
    ALICE,
    BOB,
    POSTGRES,
    QUESTION_CAP,
    SCHEMA,
    Gate,
    World,
    body,
    digest,
    no_body,
    world,
)
from router_support import fixed_definition
from run_registry_support import postgres_server

from screamingface_engine.router_definition import Definition, UniqueArgmax, canonical
from screamingface_engine.runs.prepared_input_quota import (
    CapacityRefused,
    Ceiling,
    QuotaLimits,
)
from screamingface_engine.runs.prepared_inputs import (
    BodyRejected,
    ReservationLost,
    StoredInput,
    StoreUnavailable,
)

pytestmark = POSTGRES
__all__ = ["postgres_server", "world"]

QUESTION = b"Which branch answers this?"
W = timedelta(hours=24)


async def test_a_first_put_stores_the_bytes_and_expires_24_hours_after_its_commit(
    world: World,
) -> None:
    before = await world.db_now()
    stored = await world.store().put_question(
        ALICE, digest(QUESTION), len(QUESTION), body(QUESTION)
    )
    after = await world.db_now()

    assert (stored.kind, stored.sha256, stored.size_bytes) == ("question", digest(QUESTION), 26)
    assert before + W <= stored.expires_at <= after + W
    (row,) = await world.generations()
    assert (row["state"], bytes(row["payload"]), row["base_expiry"]) == (
        "committed",
        QUESTION,
        stored.expires_at,
    )
    assert row["principal_key"] == ALICE and row["digest"] == "sha256:" + digest(QUESTION)
    assert (await world.usage())["committed_objects"] == 1
    assert (await world.usage("global", "*"))["committed_bytes"] == 26
    assert (await world.usage())["staged_objects"] == 0


async def test_a_retry_while_valid_reads_no_body_charges_nothing_and_keeps_the_receipt(
    world: World,
) -> None:
    store = world.store()
    first = await store.put_question(ALICE, digest(QUESTION), len(QUESTION), body(QUESTION))
    usage = await world.usage()

    again = await store.put_question(ALICE, digest(QUESTION), None, no_body())

    assert again == first
    assert await world.usage() == usage
    # The stored expiry itself, not only the receipt, stays where the commit wrote it.
    (row,) = await world.generations()
    assert row["base_expiry"] == first.expires_at


async def test_the_identity_lookup_comes_before_capacity_at_the_ceiling(world: World) -> None:
    store = world.store(QuotaLimits(principal=Ceiling(1, 134_217_728)))
    first = await store.put_question(ALICE, digest(QUESTION), len(QUESTION), body(QUESTION))

    # The retry with no Content-Length at the ceiling is answered, not refused.
    assert await store.put_question(ALICE, digest(QUESTION), None, no_body()) == first
    with pytest.raises(CapacityRefused):
        await store.put_question(ALICE, digest(b"another"), 7, no_body())


async def test_reprepare_after_expiry_moves_the_unheld_current_to_expired_and_stores_anew(
    world: World,
) -> None:
    store = world.store()
    first = await store.put_question(ALICE, digest(QUESTION), len(QUESTION), body(QUESTION))
    await world.conn.execute(
        f"UPDATE {SCHEMA}.generations SET base_expiry = clock_timestamp() - interval '1 second'"
    )

    again = await store.put_question(ALICE, digest(QUESTION), len(QUESTION), body(QUESTION))

    assert again.expires_at > first.expires_at
    old, new = await world.generations()
    assert (old["state"], bytes(old["payload"]), old["generation_no"]) == ("expired", QUESTION, 1)
    assert (new["state"], new["generation_no"]) == ("committed", 2)
    assert new["id"] != old["id"]
    current = await world.conn.fetchval(f"SELECT current_generation_id FROM {SCHEMA}.logical_keys")
    assert current == new["id"]
    usage = await world.usage()
    assert (usage["committed_objects"], usage["expired_objects"]) == (1, 1)
    assert (usage["committed_bytes"], usage["expired_bytes"]) == (26, 26)


async def test_reprepare_leaves_a_held_current_committed_and_charged_as_held(world: World) -> None:
    store = world.store()
    await store.put_question(ALICE, digest(QUESTION), len(QUESTION), body(QUESTION))
    shard = await world.conn.fetchval(f"SELECT quota_shard FROM {SCHEMA}.generations")
    await world.conn.execute(
        f"UPDATE {SCHEMA}.generations SET active_holds = 1, "
        "base_expiry = clock_timestamp() - interval '1 second'"
    )
    await world.conn.execute(
        f"UPDATE {SCHEMA}.quota_shards SET committed_objects = committed_objects - 1, "
        "committed_bytes = committed_bytes - 26, held_objects = held_objects + 1, "
        "held_bytes = held_bytes + 26 WHERE shard = $1",
        shard,
    )

    await store.put_question(ALICE, digest(QUESTION), len(QUESTION), body(QUESTION))

    old, new = await world.generations()
    assert (old["state"], new["state"]) == ("committed", "committed")
    usage = await world.usage()
    assert (usage["held_objects"], usage["committed_objects"], usage["expired_objects"]) == (
        1,
        1,
        0,
    )


async def test_concurrent_first_puts_converge_on_one_object_and_one_charge(world: World) -> None:
    store = world.store()
    first, second = Gate(QUESTION), Gate(QUESTION)
    hex_ = digest(QUESTION)
    winner = asyncio.create_task(store.put_question(ALICE, hex_, len(QUESTION), first.read))
    loser = asyncio.create_task(store.put_question(ALICE, hex_, len(QUESTION), second.read))
    await asyncio.wait_for(asyncio.gather(first.reading.wait(), second.reading.wait()), 10)
    assert (await world.usage())["staged_objects"] == 2

    first.go.set()
    stored = await winner
    second.go.set()

    assert await loser == stored
    (row,) = await world.generations()
    assert row["state"] == "committed"
    usage = await world.usage()
    assert (usage["staged_objects"], usage["staged_bytes"]) == (0, 0)
    assert (usage["committed_objects"], usage["committed_bytes"]) == (1, 26)


async def test_a_rejected_body_releases_the_reservation_and_leaves_nothing(world: World) -> None:
    with pytest.raises(BodyRejected):
        await world.store().put_question(ALICE, digest(QUESTION), 5, body(b"other"))

    assert await world.generations() == []
    assert (await world.usage())["staged_objects"] == 0
    staged = await world.conn.fetchval(f"SELECT staged_generation_id FROM {SCHEMA}.logical_keys")
    assert staged is None


async def test_a_reader_failure_releases_the_reservation_and_propagates_unchanged(
    world: World,
) -> None:
    async def stalled() -> bytes:
        raise TimeoutError

    with pytest.raises(TimeoutError):
        await world.store().put_question(ALICE, digest(QUESTION), len(QUESTION), stalled)

    assert await world.generations() == []
    assert (await world.usage("global", "*"))["staged_bytes"] == 0


async def test_an_undeclared_body_reserves_the_kind_cap_and_commits_its_actual_size(
    world: World,
) -> None:
    gate = Gate(QUESTION)
    task = asyncio.create_task(world.store().put_question(ALICE, digest(QUESTION), None, gate.read))
    await asyncio.wait_for(gate.reading.wait(), 10)
    (staged,) = await world.generations()
    assert (staged["state"], staged["size_bytes"]) == ("staged", QUESTION_CAP)
    assert (await world.usage())["staged_bytes"] == QUESTION_CAP

    gate.go.set()
    stored = await task

    (row,) = await world.generations()
    assert stored.size_bytes == row["size_bytes"] == 26
    assert row["id"] != staged["id"] and row["generation_no"] == 2
    usage = await world.usage()
    assert (usage["staged_objects"], usage["staged_bytes"]) == (0, 0)
    assert (usage["committed_objects"], usage["committed_bytes"]) == (1, 26)


async def test_a_commit_against_a_reclaimed_reservation_refuses_and_stores_nothing(
    world: World,
) -> None:
    gate = Gate(QUESTION)
    task = asyncio.create_task(
        world.store().put_question(ALICE, digest(QUESTION), len(QUESTION), gate.read)
    )
    await asyncio.wait_for(gate.reading.wait(), 10)
    # The reclaim, as the later sweeper does it: the reservation is gone before the commit.
    await world.conn.execute(
        f"UPDATE {SCHEMA}.logical_keys SET staged_generation_id = NULL; "
        f"DELETE FROM {SCHEMA}.generations; "
        f"UPDATE {SCHEMA}.quota_shards SET staged_objects = 0, staged_bytes = 0"
    )
    gate.go.set()

    with pytest.raises(ReservationLost):
        await task
    assert await world.generations() == []


async def test_a_definition_is_checked_by_the_closed_schema_admit_uses(world: World) -> None:
    store = world.store()
    valid = canonical(fixed_definition())
    stored = await store.put_definition(ALICE, digest(valid), len(valid), body(valid))
    assert (stored.kind, stored.size_bytes) == ("definition", len(valid))

    for data in (canonical({"policy": "none"}), b'{"a": 1}', b"[]"):
        with pytest.raises(BodyRejected):
            await store.put_definition(ALICE, digest(data), len(data), body(data))
    assert len(await world.generations()) == 1


async def test_a_definition_whose_policy_is_not_a_router_policy_is_rejected_and_releases(
    world: World,
) -> None:
    # WHY: `D` also parses a named profile's `unique-argmax-v1` policy, which the router spec
    # codec, admission and the stored definition reader all refuse (C2, C15). Such a body is never
    # a prepared Router, so it must hold no quota.
    data = canonical(fixed_definition(policy={"type": "unique-argmax-v1"}))
    # The control: the body is a schema-valid `D`, so only its policy kind can refuse it.
    assert isinstance(Definition.model_validate_json(data).policy, UniqueArgmax)

    with pytest.raises(BodyRejected):
        await world.store().put_definition(ALICE, digest(data), len(data), body(data))

    assert await world.generations() == []
    assert (await world.usage())["staged_objects"] == 0
    assert (await world.usage("global", "*"))["staged_bytes"] == 0


async def test_a_question_is_strict_utf8_and_never_empty(world: World) -> None:
    store = world.store()
    for data in (b"", b"\xff\xfe", b"\xed\xa0\x80"):
        with pytest.raises(BodyRejected):
            await store.put_question(ALICE, digest(data), len(data), body(data))
    accent = "\u00e9".encode()
    assert (await store.put_question(ALICE, digest(accent), 2, body(accent))).size_bytes == 2


async def test_each_owner_and_each_kind_is_its_own_object(world: World) -> None:
    store = world.store()
    text = b'"same bytes"'
    mine = await store.put_question(ALICE, digest(text), len(text), body(text))
    theirs = await store.put_question(BOB, digest(text), len(text), body(text))

    assert isinstance(theirs, StoredInput) and theirs.sha256 == mine.sha256
    assert len(await world.generations()) == 2
    assert (await world.usage("principal", BOB))["committed_objects"] == 1
    with pytest.raises(BodyRejected):
        # A JSON string is a valid question but never a definition (C4).
        await store.put_definition(ALICE, digest(text), len(text), body(text))


async def test_the_expiry_counts_from_the_commit_not_the_reservation(world: World) -> None:
    gate = Gate(QUESTION)
    task = asyncio.create_task(
        world.store().put_question(ALICE, digest(QUESTION), len(QUESTION), gate.read)
    )
    await asyncio.wait_for(gate.reading.wait(), 10)
    released = await world.db_now()
    gate.go.set()
    stored = await task

    (row,) = await world.generations()
    assert row["staged_at"] < released
    assert stored.expires_at >= released + W


async def test_a_body_shorter_than_its_declared_length_is_rejected_and_releases(
    world: World,
) -> None:
    with pytest.raises(BodyRejected):
        await world.store().put_question(ALICE, digest(QUESTION), len(QUESTION) + 1, body(QUESTION))

    assert await world.generations() == []
    assert (await world.usage())["staged_objects"] == 0


async def test_a_cancelled_put_still_releases_its_reservation(world: World) -> None:
    # WHY an anyio scope: it cancels again at every await until it ends, as a request's task
    # group does, so only the store's shield lets the rollback reach the database.
    gate = Gate(QUESTION)
    store = world.store()
    scope = anyio.CancelScope()

    async def put() -> None:
        with scope:
            await store.put_question(ALICE, digest(QUESTION), len(QUESTION), gate.read)

    task = asyncio.create_task(put())
    await asyncio.wait_for(gate.reading.wait(), 10)
    scope.cancel()
    await asyncio.wait_for(task, 10)

    assert await world.generations() == []
    assert (await world.usage())["staged_objects"] == 0


async def test_a_declared_length_over_the_kind_cap_is_refused_before_any_row(world: World) -> None:
    # INVARIANT: the route answers 413 first; the store still never reserves past the cap.
    with pytest.raises(ValueError, match="kind cap"):
        await world.store().put_question(ALICE, digest(QUESTION), QUESTION_CAP + 1, no_body())

    assert await world.generations() == []
    assert (await world.usage())["staged_objects"] == 0


async def test_a_commit_that_cannot_reach_the_database_is_unavailable_and_releases(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The route answers 503 retry-in-5; the abort still releases the reservation.
    store = world.store()

    async def unreachable(*_: object) -> StoredInput:
        raise ConnectionResetError("the connection dropped")

    monkeypatch.setattr(store, "commit", unreachable)

    with pytest.raises(StoreUnavailable) as caught:
        await store.put_question(ALICE, digest(QUESTION), len(QUESTION), body(QUESTION))

    assert isinstance(caught.value.__cause__, ConnectionResetError)
    assert await world.generations() == []
    assert (await world.usage())["staged_objects"] == 0


async def test_an_abort_that_cannot_reach_the_database_logs_only_its_type(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # INVARIANT: the request's own error still surfaces, and the log names no owner or digest;
    # the staged row is left for the later sweeper's reclaim.
    store = world.store()

    async def unreachable(*_: object) -> bool:
        raise ConnectionResetError(f"{ALICE} {digest(QUESTION)}")

    monkeypatch.setattr(store, "abort", unreachable)

    with (
        caplog.at_level(logging.WARNING, logger="screamingface_engine.runs.prepared_inputs"),
        pytest.raises(BodyRejected),
    ):
        await store.put_question(ALICE, digest(QUESTION), len(QUESTION) + 1, body(QUESTION))

    assert "ConnectionResetError" in caplog.text
    assert ALICE not in caplog.text and digest(QUESTION) not in caplog.text
    (row,) = await world.generations()
    assert row["state"] == "staged"
