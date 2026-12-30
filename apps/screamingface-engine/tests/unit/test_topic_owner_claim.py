"""One execution kind per root topic: the owner claim and the ordinary root GET, offline (C14).

FEATURE: Unit 6 prepared Router inputs. A root topic starts an ordinary run or a prepared one,
never both: the first committed claim in `public.c14_topic_owners` fixes the topic's kind.
STORY: as a caller who reuses a capability for the other kind of run, I get the existing
code-less 409 and nothing of mine runs; the first run is unchanged.

INVARIANT: a claim inserts when the topic has no owner, else reads the owner with a separate
`SELECT ... FOR UPDATE` (a conflict can be invisible to the INSERT's snapshot under READ
COMMITTED). An owner removed between the two is unknown, never a win.
INVARIANT: the ordinary claim runs in its own transaction, READ COMMITTED stated first, its lock
wait bounded; a new reservation rechecks the token's expiry on the DB clock under the lock.
INVARIANT: the ordinary root GET claims after every existing check and before the topic claim,
the queue read, the audience hold and scheduling; with no claim published (the fleet switch off,
a local or Runs-off App) it takes the legacy path with no lookup.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest
from _fakes import FixedGate, RecordingJobRunner
from fastapi import FastAPI
from httpx import ASGITransport
from pydantic import SecretStr
from test_root_target_limit import SECRET, T0, WINDOW_S, _token
from test_router_prepared_executor import _body, _prepared
from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.app import create_app
from screamingface_engine.auth import JwtCodec
from screamingface_engine.config import Settings
from screamingface_engine.runs import topic_owners
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_wiring import open_prepared, publish_prepared
from screamingface_engine.runs.topic_owners import (
    LOCK_TIMEOUT,
    OWNERS,
    READ_COMMITTED,
    Kind,
    OrdinaryClaim,
    OwnerLost,
    TopicOwners,
    claim_kind,
)
from screamingface_engine.testing import InMemoryEventStream

TOPIC = "o" * 64
ORDINARY_Q = "'hi'"
GRANT = "prepared-input-grant-key-for-tests!!"


class _Conn:
    """A transaction's connection: records each statement and answers the owner table's."""

    def __init__(self, *, inserted: bool, locked: str | None = None, now: datetime = T0) -> None:
        self.inserted = inserted
        self.locked = locked
        self.now = now
        self.statements: list[str] = []

    async def execute_script(self, sql: str) -> None:
        self.statements.append(sql)

    async def execute_query_dict(
        self, sql: str, values: list[Any] | None = None
    ) -> list[dict[str, Any]]:
        self.statements.append(sql)
        if sql.startswith(f"INSERT INTO {OWNERS}"):
            assert values is not None
            return [{"kind": values[1]}] if self.inserted else []
        if sql.startswith(f"SELECT kind FROM {OWNERS}"):
            return [] if self.locked is None else [{"kind": self.locked}]
        if "clock_timestamp()" in sql:
            return [{"now": self.now}]
        raise AssertionError(f"unexpected statement: {sql}")


class _Store:
    """`PreparedInputStore.transact`: runs the work on one connection, commits unless it raises."""

    def __init__(self, conn: _Conn | None = None) -> None:
        self.conn = conn
        self.committed = 0
        self.rolled_back = 0

    async def transact(self, work: Callable[[Any], Awaitable[Any]]) -> Any:
        try:
            result = await work(self.conn)
        except BaseException:
            self.rolled_back += 1
            raise
        self.committed += 1
        return result


def _db(conn: _Conn) -> BaseDBAsyncClient:
    """The fake as the connection type a claim takes: it answers every statement a claim sends."""
    return cast(BaseDBAsyncClient, conn)


def _store(store: _Store) -> PreparedInputStore:
    return cast(PreparedInputStore, store)


# --- the claim ----------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", list(Kind))
async def test_a_first_claim_inserts_the_owner_and_reads_nothing_back(kind: Kind) -> None:
    conn = _Conn(inserted=True)

    owner = await claim_kind(_db(conn), TOPIC, kind)

    assert (owner.kind, owner.new) == (kind, True)
    assert len(conn.statements) == 1
    assert "ON CONFLICT (topic) DO NOTHING" in conn.statements[0]
    assert "'infinity'" in conn.statements[0]


@pytest.mark.asyncio
@pytest.mark.parametrize(("mine", "theirs"), [(k, o) for k in Kind for o in Kind])
async def test_a_claimed_topic_answers_its_owner_read_under_a_row_lock(
    mine: Kind, theirs: Kind
) -> None:
    conn = _Conn(inserted=False, locked=theirs.value)

    owner = await claim_kind(_db(conn), TOPIC, mine)

    assert (owner.kind, owner.new) == (theirs, False)
    insert, lock = conn.statements
    assert insert.startswith(f"INSERT INTO {OWNERS}")
    assert lock.endswith("FOR UPDATE")


@pytest.mark.asyncio
async def test_an_owner_removed_between_insert_and_lock_is_unknown() -> None:
    conn = _Conn(inserted=False, locked=None)

    with pytest.raises(OwnerLost):
        await claim_kind(_db(conn), TOPIC, Kind.ORDINARY)


def test_no_claim_statement_can_change_a_kind_or_shorten_a_retention() -> None:
    """INVARIANT: the first committed claim fixes the kind; nothing here updates or deletes."""
    source = inspect.getsource(topic_owners).upper()

    assert "UPDATE" not in source.replace("FOR UPDATE", "")
    assert "DELETE" not in source


# --- the ordinary claim's transaction -----------------------------------------------------------


@pytest.mark.asyncio
async def test_the_ordinary_claim_states_read_committed_first_and_bounds_its_lock_wait() -> None:
    conn = _Conn(inserted=True)
    store = _Store(conn)

    claim = await TopicOwners(_store(store)).claim_ordinary(TOPIC, None)

    assert claim is OrdinaryClaim.OWNED
    assert conn.statements[:2] == [READ_COMMITTED, LOCK_TIMEOUT]
    assert READ_COMMITTED == "SET TRANSACTION ISOLATION LEVEL READ COMMITTED"
    assert LOCK_TIMEOUT == "SET LOCAL lock_timeout = '3000ms'"
    assert store.committed == 1


@pytest.mark.asyncio
async def test_an_ordinary_owner_lets_an_ordinary_start_go_on_without_a_clock_read() -> None:
    conn = _Conn(inserted=False, locked="ordinary")
    store = _Store(conn)

    claim = await TopicOwners(_store(store)).claim_ordinary(TOPIC, T0)

    assert claim is OrdinaryClaim.OWNED
    assert not any("clock_timestamp" in s for s in conn.statements)


@pytest.mark.asyncio
async def test_a_prepared_owner_refuses_the_ordinary_start_and_writes_nothing() -> None:
    conn = _Conn(inserted=False, locked="prepared")
    store = _Store(conn)

    claim = await TopicOwners(_store(store)).claim_ordinary(TOPIC, T0 + timedelta(hours=1))

    assert claim is OrdinaryClaim.PREPARED
    assert conn.statements[:2] == [READ_COMMITTED, LOCK_TIMEOUT]
    insert, lock = conn.statements[2:]
    assert (insert.startswith("INSERT"), lock.endswith("FOR UPDATE")) == (True, True)


@pytest.mark.asyncio
async def test_a_new_ordinary_reservation_with_an_expired_token_rolls_back() -> None:
    """A request paused after its authentication: its token expired before it reserved."""
    conn = _Conn(inserted=True, now=T0 + timedelta(seconds=1))
    store = _Store(conn)

    claim = await TopicOwners(_store(store)).claim_ordinary(TOPIC, T0)

    assert claim is OrdinaryClaim.EXPIRED
    assert (store.committed, store.rolled_back) == (0, 1)


@pytest.mark.asyncio
async def test_a_new_ordinary_reservation_at_its_expiry_instant_rolls_back() -> None:
    conn = _Conn(inserted=True, now=T0)
    store = _Store(conn)

    claim = await TopicOwners(_store(store)).claim_ordinary(TOPIC, T0)

    assert claim is OrdinaryClaim.EXPIRED


@pytest.mark.asyncio
async def test_a_new_ordinary_reservation_before_expiry_commits() -> None:
    conn = _Conn(inserted=True, now=T0 - timedelta(seconds=1))
    store = _Store(conn)

    claim = await TopicOwners(_store(store)).claim_ordinary(TOPIC, T0)

    assert claim is OrdinaryClaim.OWNED
    assert (store.committed, store.rolled_back) == (1, 0)


# --- the fleet switch publishes the claim -------------------------------------------------------


def _settings(*, fleet: bool) -> Settings:
    return Settings(
        jwt_secret=SECRET,
        iat_window_s=WINDOW_S,
        prepared_input_grant_key=SecretStr(GRANT),
        prepared_input_fleet_enabled=fleet,
    )


def test_the_switch_on_with_a_settlement_store_publishes_the_ordinary_claim() -> None:
    state = SimpleNamespace()
    settling = _store(_Store())

    parts = open_prepared(_settings(fleet=True), None, None, job_runner=None, settling=settling)
    publish_prepared(state, parts)

    assert isinstance(state.topic_owners, TopicOwners)


@pytest.mark.parametrize("fleet", [True, False])
def test_no_settlement_store_or_the_switch_off_publishes_no_claim(fleet: bool) -> None:
    state = SimpleNamespace()
    settling = None if fleet else _store(_Store())

    parts = open_prepared(_settings(fleet=fleet), None, None, job_runner=None, settling=settling)
    publish_prepared(state, parts)

    assert state.topic_owners is None


# --- the ordinary root GET ----------------------------------------------------------------------


class _Owners:
    """The published ordinary claim: answers as scripted and records each call."""

    def __init__(self, answer: OrdinaryClaim | None = None, error: Exception | None = None) -> None:
        self.answer = answer
        self.error = error
        self.calls: list[tuple[str, datetime | None]] = []

    async def claim_ordinary(self, topic: str, expires_at: datetime | None) -> OrdinaryClaim:
        self.calls.append((topic, expires_at))
        if self.error is not None:
            raise self.error
        assert self.answer is not None
        return self.answer


class _Runner(RecordingJobRunner):
    """Records every queue read, so a refusal before the topic claim can be shown to read none."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.reads: list[str] = []

    async def exists(self, topic: str) -> bool:
        self.reads.append(topic)
        return await super().exists(topic)


def _app(runner: _Runner, owners: _Owners | None, *, present: bool = True) -> FastAPI:
    app = create_app(
        Settings(jwt_secret=SECRET, iat_window_s=WINDOW_S),
        stream=InMemoryEventStream(),
        job_runner=runner,
        clock=lambda: T0,
        interest=FixedGate(present=present),
    )
    # WHY set after create_app: the test transport runs no lifespan, so nothing resets it.
    app.state.topic_owners = owners
    return app


async def _get(app: FastAPI, q: str = ORDINARY_Q, **headers: str) -> httpx.Response:
    sent = {"URL4-Capability": _token(TOPIC), "Prefer": "respond-async", **headers}
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        return await c.get("/", params={"q": q}, headers=sent)


def _expiry() -> datetime:
    """The signed ``exp`` of the capability `_get` sends."""
    codec = JwtCodec(secret=SECRET, iat_window_s=WINDOW_S, capability_lifetime_s=58_800)
    exp = codec.verify(_token(TOPIC), T0)["exp"]
    assert isinstance(exp, int)
    return datetime.fromtimestamp(exp, UTC)


@pytest.mark.asyncio
async def test_an_ordinary_start_on_a_prepared_topic_is_the_code_less_409_before_any_effect() -> (
    None
):
    runner, owners = _Runner(), _Owners(OrdinaryClaim.PREPARED)

    resp = await _get(_app(runner, owners))

    assert resp.status_code == 409
    body = resp.json()
    assert body["detail"] == "a run already exists"
    assert "code" not in body
    assert "retry-after" not in resp.headers
    assert (runner.reads, runner.scheduled) == ([], [])
    assert owners.calls == [(TOPIC, _expiry())]


@pytest.mark.asyncio
async def test_an_unreadable_owner_fails_the_ordinary_start_closed_with_the_retryable_503() -> None:
    runner, owners = _Runner(), _Owners(error=TimeoutError())

    resp = await _get(_app(runner, owners))

    assert resp.status_code == 503
    assert resp.headers["retry-after"] == "5"
    assert "code" not in resp.json()
    assert (runner.reads, runner.scheduled) == ([], [])


@pytest.mark.asyncio
async def test_an_expired_new_reservation_is_the_capability_401_and_schedules_nothing() -> None:
    runner, owners = _Runner(), _Owners(OrdinaryClaim.EXPIRED)

    resp = await _get(_app(runner, owners))

    assert resp.status_code == 401
    assert resp.json()["detail"] == "missing, invalid, or expired capability token"
    assert (runner.reads, runner.scheduled) == ([], [])


@pytest.mark.asyncio
async def test_an_owned_ordinary_topic_keeps_every_existing_answer() -> None:
    """O->O: the existing checks decide, the claim adds no success and no duplicate check."""
    fresh, again = _Runner(), _Runner(exists=True)

    started = await _get(_app(fresh, _Owners(OrdinaryClaim.OWNED)))
    repeated = await _get(_app(again, _Owners(OrdinaryClaim.OWNED)))

    assert started.status_code == 202
    assert [run.topic for run in fresh.scheduled] == [TOPIC]
    assert repeated.status_code == 409
    assert (again.reads, again.scheduled) == ([TOPIC], [])


@pytest.mark.asyncio
async def test_with_no_published_claim_the_ordinary_start_looks_nothing_up() -> None:
    runner = _Runner()

    resp = await _get(_app(runner, None))

    assert resp.status_code == 202
    assert [run.topic for run in runner.scheduled] == [TOPIC]


@pytest.mark.asyncio
async def test_a_refusal_before_the_claim_claims_nothing() -> None:
    """The subscriber 428 and a malformed header come first: no owner row for a refused GET."""
    owners = _Owners(OrdinaryClaim.OWNED)

    no_socket = await _get(_app(_Runner(), owners, present=False))
    malformed = await _get(_app(_Runner(), owners), **{"X-Answer-Seed": "not-a-number"})

    assert no_socket.status_code == 428
    assert malformed.status_code == 400
    assert owners.calls == []


@pytest.mark.asyncio
async def test_a_prepared_root_never_takes_the_ordinary_claim() -> None:
    """A prepared root on a node with no store is the dormant 400, before any claim."""
    owners = _Owners(OrdinaryClaim.OWNED)

    resp = await _get(_app(_Runner(), owners), q=_prepared(_body(), b"question"))

    assert resp.status_code == 400
    assert owners.calls == []
