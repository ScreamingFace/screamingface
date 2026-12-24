"""A prepared root GET's admission on PostgreSQL: one transaction on the topic's decision (C14).

FEATURE: Unit 6 prepared Router inputs. The admission, its slot and claim fence, its holds and its
bindings commit together before the run is queued, or nothing stands.
INVARIANT (order): the topic's decision (a duplicate, a marker's cancellation), then the token's
expiry on the DB clock, then the authority, then the inputs; each refusal leaves zero rows.
INVARIANT: the authority is read, never opened; a missing, closed or other-key one refuses.
INVARIANT: one hold per generation until the cleanup; a first hold moves its charge to held.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

import asyncpg
import pytest
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import DEFINITION, KEY, OTHER_KEY, QUESTION, open_authority, sha, stored
from prepared_hold_support import ADMISSION_TABLES
from prepared_input_support import ALICE, BOB, POSTGRES, SCHEMA, World, body, world
from run_registry_support import postgres_server
from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.runs.prepared_admission import (
    GET_CLEANUP_SPAN,
    GET_READ_SPAN,
    AdmissionRefusal,
    AdmissionRefused,
    AdmissionUncertain,
    GetAdmission,
    admit_get,
)
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.world.router_prepared_input import SourceBinding

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

QUESTION_SOURCE = SourceBinding("question", "question", sha(QUESTION))
FIRST_ROUTER = SourceBinding("router_1", "definition", sha(DEFINITION))
SECOND_ROUTER = SourceBinding("router_2", "definition", sha(DEFINITION))
FINGERPRINT = "sha256:" + "ab" * 32


def _request(
    *sources: SourceBinding, topic: str = "t" * 64, owner: str = ALICE, exp_in: float = 3_600
) -> Callable[[datetime], GetAdmission]:
    """The admission of ``sources`` on ``topic``, its token expiring ``exp_in`` s after ``now``."""

    def at(now: datetime) -> GetAdmission:
        expires_at = now + timedelta(seconds=exp_in)
        return GetAdmission(topic, owner, FINGERPRINT, expires_at, sources or (QUESTION_SOURCE,))

    return at


async def _admit(world: World, request: Callable[[datetime], GetAdmission]) -> UUID:
    return await admit_get(world.store(), KEY.key_id, request(await world.db_now()))


async def _refused(world: World, request: Callable[[datetime], GetAdmission]) -> AdmissionRefusal:
    with pytest.raises(AdmissionRefused) as refused:
        await _admit(world, request)
    return refused.value.refusal


async def _counts(conn: asyncpg.Connection) -> dict[str, int]:
    """Every admission table's rows, whatever admission they belong to."""
    return {
        table: int(await conn.fetchval(f"SELECT count(*) FROM {SCHEMA}.{table}") or 0)
        for table in ADMISSION_TABLES
    }


async def _holds_of(conn: asyncpg.Connection, generation_id: UUID) -> int:
    holds = await conn.fetchval(
        f"SELECT active_holds FROM {SCHEMA}.generations WHERE id = $1", generation_id
    )
    assert holds is not None
    return int(holds)


async def _current(conn: asyncpg.Connection, data: bytes, kind: str) -> UUID:
    """One committed generation of ``data``, its key's current one as a committed PUT leaves it."""
    generation = await stored(conn, data, kind)
    await conn.execute(
        f"UPDATE {SCHEMA}.logical_keys SET current_generation_id = $1 WHERE id = "
        f"(SELECT logical_key_id FROM {SCHEMA}.generations WHERE id = $1)",
        generation,
    )
    return generation


async def _marker(conn: asyncpg.Connection, topic: str) -> None:
    await conn.execute(
        f"INSERT INTO {SCHEMA}.admission_decisions (topic, marker_token_expires_at, "
        "marker_keep_until) VALUES ($1, clock_timestamp() + interval '1 hour', "
        "clock_timestamp() + interval '2 hours')",
        topic,
    )


# --- an admitted GET ---------------------------------------------------------------------------


async def test_an_admission_commits_its_decision_slot_fence_holds_and_bindings(
    world: World,
) -> None:
    incarnation = await open_authority(world.conn, key_id=KEY.key_id)
    question = await _current(world.conn, QUESTION, "question")
    definition = await _current(world.conn, DEFINITION, "definition")
    before = await world.db_now()
    request = _request(QUESTION_SOURCE, FIRST_ROUTER)(before)

    admission_id = await admit_get(world.store(), KEY.key_id, request)

    after = await world.db_now()
    row = await world.conn.fetchrow(
        f"SELECT * FROM {SCHEMA}.admission_decisions WHERE admission_id = $1", admission_id
    )
    assert row is not None
    assert (row["topic"], row["admission_kind"], row["run_id"]) == (request.topic, "get", None)
    assert (row["principal_key"], row["intent_fingerprint"]) == (ALICE, FINGERPRINT)
    assert before <= row["t0"] <= after
    assert row["t_read"] - row["t0"] == GET_READ_SPAN == timedelta(seconds=115_290)
    assert row["t_cleanup"] - row["t0"] == GET_CLEANUP_SPAN == timedelta(seconds=118_890)
    assert (row["horizon_version"], row["duplicate_until"]) == (1, request.expires_at)
    assert (row["marker_token_expires_at"], row["terminal_kind"]) == (None, None)
    fence = await world.conn.fetchrow(
        f"SELECT slot_index, incarnation, key_id, current_epoch, current_claim_id "
        f"FROM {SCHEMA}.claim_fences WHERE admission_id = $1",
        admission_id,
    )
    assert fence is not None
    assert tuple(fence) == (0, incarnation, KEY.key_id, 0, None)
    holds = await world.conn.fetch(
        f"SELECT generation_id, principal_key, input_kind, hold_until FROM {SCHEMA}.input_holds "
        "WHERE admission_id = $1 ORDER BY input_kind",
        admission_id,
    )
    assert [tuple(hold) for hold in holds] == [
        (definition, ALICE, "definition", row["t_cleanup"]),
        (question, ALICE, "question", row["t_cleanup"]),
    ]
    bindings = await world.conn.fetch(
        "SELECT slot_index, router_binding, input_kind, generation_id "
        f"FROM {SCHEMA}.input_bindings WHERE admission_id = $1 ORDER BY router_binding",
        admission_id,
    )
    assert [tuple(binding) for binding in bindings] == [
        (0, "question", "question", question),
        (0, "router_1", "definition", definition),
    ]
    assert (await _holds_of(world.conn, question), await _holds_of(world.conn, definition)) == (
        1,
        1,
    )
    assert (await _counts(world.conn))["admission_slots"] == 1


async def test_two_bindings_of_one_definition_share_one_hold(world: World) -> None:
    await open_authority(world.conn, key_id=KEY.key_id)
    definition = await _current(world.conn, DEFINITION, "definition")

    admission_id = await _admit(world, _request(FIRST_ROUTER, SECOND_ROUTER))

    counts = await _counts(world.conn)
    assert (counts["input_holds"], counts["input_bindings"]) == (1, 2)
    assert await _holds_of(world.conn, definition) == 1
    names = await world.conn.fetch(
        f"SELECT router_binding FROM {SCHEMA}.input_bindings WHERE admission_id = $1 "
        "AND generation_id = $2 ORDER BY router_binding",
        admission_id,
        definition,
    )
    assert [name["router_binding"] for name in names] == ["router_1", "router_2"]


async def test_a_first_hold_moves_the_charge_to_held_and_a_second_moves_nothing(
    world: World,
) -> None:
    await open_authority(world.conn, key_id=KEY.key_id)
    await world.store().put_question(ALICE, sha(QUESTION), len(QUESTION), body(QUESTION))
    committed = await world.usage()
    size = len(QUESTION)

    await _admit(world, _request(topic="a" * 64))
    first = await world.usage()
    await _admit(world, _request(topic="b" * 64))

    assert (committed["committed_objects"], committed["held_objects"]) == (1, 0)
    assert (first["committed_objects"], first["held_objects"], first["held_bytes"]) == (0, 1, size)
    assert await world.usage() == first
    assert await world.usage("global", "*") == first
    (generation,) = await world.generations()
    assert generation["active_holds"] == 2


# --- refusals: the decision first ----------------------------------------------------------------


async def test_a_topic_already_admitted_is_a_duplicate_and_writes_nothing_more(
    world: World,
) -> None:
    await open_authority(world.conn, key_id=KEY.key_id)
    question = await _current(world.conn, QUESTION, "question")
    await _admit(world, _request())
    before = await _counts(world.conn)

    assert await _refused(world, _request()) is AdmissionRefusal.DUPLICATE
    assert await _counts(world.conn) == before
    assert await _holds_of(world.conn, question) == 1


async def test_a_topic_whose_admission_ended_is_still_a_duplicate(world: World) -> None:
    await open_authority(world.conn, key_id=KEY.key_id)
    await _current(world.conn, QUESTION, "question")
    admission_id = await _admit(world, _request())
    await world.conn.execute(
        f"UPDATE {SCHEMA}.admission_decisions SET terminal_kind = 'succeeded', "
        "terminal_at = clock_timestamp() WHERE admission_id = $1",
        admission_id,
    )

    assert await _refused(world, _request()) is AdmissionRefusal.DUPLICATE


async def test_a_stop_marker_on_the_topic_cancels_with_zero_rows(world: World) -> None:
    await open_authority(world.conn, key_id=KEY.key_id)
    question = await _current(world.conn, QUESTION, "question")
    await _marker(world.conn, "t" * 64)
    before = await _counts(world.conn)

    assert await _refused(world, _request()) is AdmissionRefusal.CANCELED
    assert await _counts(world.conn) == before
    assert await _holds_of(world.conn, question) == 0


@pytest.mark.parametrize("decided", ["admitted", "marked"])
async def test_the_decision_answers_before_an_expired_token(world: World, decided: str) -> None:
    await open_authority(world.conn, key_id=KEY.key_id)
    await _current(world.conn, QUESTION, "question")
    if decided == "admitted":
        await _admit(world, _request())
    else:
        await _marker(world.conn, "t" * 64)
    want = AdmissionRefusal.DUPLICATE if decided == "admitted" else AdmissionRefusal.CANCELED

    assert await _refused(world, _request(exp_in=-1)) is want


# --- refusals after the decision is won ----------------------------------------------------------


@pytest.mark.parametrize("exp_in", [-3_600, -1, 0])
async def test_a_token_expired_on_the_db_clock_writes_nothing(world: World, exp_in: float) -> None:
    await open_authority(world.conn, key_id=KEY.key_id)
    question = await _current(world.conn, QUESTION, "question")

    assert await _refused(world, _request(exp_in=exp_in)) is AdmissionRefusal.EXPIRED
    assert set((await _counts(world.conn)).values()) == {0}
    assert await _holds_of(world.conn, question) == 0


async def test_an_expired_token_answers_before_the_authority(world: World) -> None:
    await _current(world.conn, QUESTION, "question")

    assert await _refused(world, _request(exp_in=-1)) is AdmissionRefusal.EXPIRED


@pytest.mark.parametrize("authority", ["missing", "closed", "another key"])
async def test_an_authority_this_key_cannot_use_refuses_and_is_never_opened(
    world: World, authority: str
) -> None:
    if authority == "closed":
        await open_authority(world.conn, key_id=KEY.key_id, is_open=False)
    elif authority == "another key":
        await open_authority(world.conn, key_id=OTHER_KEY.key_id)
    question = await _current(world.conn, QUESTION, "question")
    state = await world.conn.fetch(f"SELECT * FROM {SCHEMA}.authority_state")

    assert await _refused(world, _request()) is AdmissionRefusal.AUTHORITY_UNAVAILABLE
    assert set((await _counts(world.conn)).values()) == {0}
    assert await _holds_of(world.conn, question) == 0
    assert await world.conn.fetch(f"SELECT * FROM {SCHEMA}.authority_state") == state


async def test_the_authority_answers_before_the_inputs(world: World) -> None:
    assert await _refused(world, _request()) is AdmissionRefusal.AUTHORITY_UNAVAILABLE


# Each turns the question's current generation ($1) into one its caller cannot hold.
_UNHOLDABLE: Final = {
    "past its base expiry": (
        f"UPDATE {SCHEMA}.generations SET base_expiry = clock_timestamp() WHERE id = $1"
    ),
    "revoked": f"UPDATE {SCHEMA}.generations SET revoked_at = clock_timestamp() WHERE id = $1",
    "expired": f"UPDATE {SCHEMA}.generations SET state = 'expired' WHERE id = $1",
    "another principal's": (
        f"UPDATE {SCHEMA}.logical_keys SET principal_key = '{BOB}' WHERE current_generation_id = $1"
    ),
    "staged, never committed": (
        f"UPDATE {SCHEMA}.logical_keys SET current_generation_id = NULL, "
        "staged_generation_id = $1 WHERE current_generation_id = $1"
    ),
    "no longer current": (
        f"UPDATE {SCHEMA}.logical_keys SET current_generation_id = NULL "
        "WHERE current_generation_id = $1"
    ),
}


@pytest.mark.parametrize("change", list(_UNHOLDABLE.values()), ids=list(_UNHOLDABLE))
async def test_an_input_the_caller_cannot_hold_refuses_with_zero_rows(
    world: World, change: str
) -> None:
    await open_authority(world.conn, key_id=KEY.key_id)
    definition = await _current(world.conn, DEFINITION, "definition")
    question = await _current(world.conn, QUESTION, "question")
    await world.conn.execute(change, question)

    refusal = await _refused(world, _request(FIRST_ROUTER, QUESTION_SOURCE))

    assert refusal is AdmissionRefusal.INPUT_UNAVAILABLE
    assert set((await _counts(world.conn)).values()) == {0}
    assert (await _holds_of(world.conn, definition), await _holds_of(world.conn, question)) == (
        0,
        0,
    )


async def test_a_missing_input_refuses_with_zero_rows(world: World) -> None:
    await open_authority(world.conn, key_id=KEY.key_id)
    definition = await _current(world.conn, DEFINITION, "definition")

    refusal = await _refused(world, _request(FIRST_ROUTER, QUESTION_SOURCE))

    assert refusal is AdmissionRefusal.INPUT_UNAVAILABLE
    assert set((await _counts(world.conn)).values()) == {0}
    assert await _holds_of(world.conn, definition) == 0


async def test_an_admission_names_one_to_256_sources() -> None:
    exp = datetime(2026, 1, 1)
    with pytest.raises(ValueError, match="1 to 256"):
        GetAdmission("t", ALICE, FINGERPRINT, exp, ())
    with pytest.raises(ValueError, match="1 to 256"):
        GetAdmission("t", ALICE, FINGERPRINT, exp, (QUESTION_SOURCE,) * 257)


# --- the commit ---------------------------------------------------------------------------------


class _LostCommitAnswer(PreparedInputStore):
    """A store whose commit lands and whose answer is then lost."""

    async def transact[T](self, work: Callable[[BaseDBAsyncClient], Awaitable[T]]) -> T:
        await super().transact(work)
        raise ConnectionResetError("the commit's answer was lost")


class _DownBeforeWork(PreparedInputStore):
    async def transact[T](self, work: Callable[[BaseDBAsyncClient], Awaitable[T]]) -> T:
        raise TimeoutError


def _like(world: World, cls: type[PreparedInputStore]) -> PreparedInputStore:
    store = world.store()
    return cls(context=vars(store)["_context"], limits=vars(store)["_limits"])


async def test_a_commit_whose_answer_is_lost_is_uncertain_and_its_admission_stands(
    world: World,
) -> None:
    await open_authority(world.conn, key_id=KEY.key_id)
    await _current(world.conn, QUESTION, "question")
    request = _request()(await world.db_now())

    with pytest.raises(AdmissionUncertain):
        await admit_get(_like(world, _LostCommitAnswer), KEY.key_id, request)

    assert (await _counts(world.conn))["admission_decisions"] == 1


async def test_an_outage_before_the_work_is_no_uncertainty(world: World) -> None:
    await open_authority(world.conn, key_id=KEY.key_id)
    request = _request()(await world.db_now())

    with pytest.raises(TimeoutError):
        await admit_get(_like(world, _DownBeforeWork), KEY.key_id, request)

    assert set((await _counts(world.conn)).values()) == {0}


async def test_a_failure_inside_the_work_rolls_it_all_back_and_is_no_uncertainty(
    world: World,
) -> None:
    await open_authority(world.conn, key_id=KEY.key_id)
    question = await _current(world.conn, QUESTION, "question")
    # WHY the last write: the decision, slot, fence and hold are written when it fails.
    await world.conn.execute(
        f"CREATE FUNCTION {SCHEMA}.refuse_binding() RETURNS trigger LANGUAGE plpgsql AS "
        "$$BEGIN RAISE EXCEPTION 'binding refused'; END$$"
    )
    await world.conn.execute(
        f"CREATE TRIGGER refuse_binding BEFORE INSERT ON {SCHEMA}.input_bindings "
        f"FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.refuse_binding()"
    )

    with pytest.raises(asyncpg.exceptions.RaiseError, match="binding refused"):
        await _admit(world, _request())

    assert set((await _counts(world.conn)).values()) == {0}
    assert await _holds_of(world.conn, question) == 0


async def test_two_concurrent_gets_of_one_topic_admit_once(world: World) -> None:
    await open_authority(world.conn, key_id=KEY.key_id)
    question = await _current(world.conn, QUESTION, "question")
    request = _request()(await world.db_now())

    outcomes = await asyncio.gather(
        admit_get(world.store(), KEY.key_id, request),
        admit_get(world.store(), KEY.key_id, request),
        return_exceptions=True,
    )

    admitted = [each for each in outcomes if isinstance(each, UUID)]
    refused = [each.refusal for each in outcomes if isinstance(each, AdmissionRefused)]
    assert (len(admitted), refused) == (1, [AdmissionRefusal.DUPLICATE])
    assert await _holds_of(world.conn, question) == 1
    assert (await _counts(world.conn))["admission_decisions"] == 1


async def test_an_uncertain_commit_names_the_admission_it_may_stand_under(world: World) -> None:
    # WHY the id: only its own decision may answer the GET, never a later admission of the topic.
    await open_authority(world.conn, key_id=KEY.key_id)
    await _current(world.conn, QUESTION, "question")
    request = _request()(await world.db_now())

    with pytest.raises(AdmissionUncertain) as uncertain:
        await admit_get(_like(world, _LostCommitAnswer), KEY.key_id, request)

    rows = await world.conn.fetch(f"SELECT admission_id FROM {SCHEMA}.admission_decisions")
    assert [row["admission_id"] for row in rows] == [uncertain.value.admission_id]
