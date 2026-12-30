"""Both root GET kinds on one topic, through two Apps on one PostgreSQL database (C14).

FEATURE: Unit 6 prepared Router inputs. Each App runs the real root handler, its own queue runner
over its own ordered queue double, and the owner claim its fleet switch publishes; they share
only the database, so neither can see the other's queue (the empty tail two Apps can see).
STORY: as a caller who reuses one capability for the other kind of run, on any App, before or
after a restart, my second GET is the existing code-less 409 and queues nothing; the first run
is unchanged.

INVARIANT: per topic, exactly one kind is queued, the kind its owner row names; the other GET
queues nothing and writes nothing. Both orders, both at once, and from an App started after.
INVARIANT: the owner is committed before the first kind's publish, and outlives a held, lost or
failed publish and a lost commit answer: the other kind is refused through all of them.
INVARIANT: a prepared GET takes the topic's decision first: a marker's cancellation answers even
on an ordinary topic; a marker alone does not block an ordinary start.
INVARIANT: the same-kind answers are unchanged: an ordinary repeat is the queue's 409, a prepared
repeat the decision's 409.
INVARIANT: an owner the ordinary GET cannot read in time fails it closed: the retryable 503.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any, cast

import asyncpg
import httpx
import nats.errors
import pytest
from httpx import ASGITransport
from orm_cache_support import orm_cache_cleared
from prepared_input_support import POSTGRES, World, world
from pydantic import SecretStr
from run_registry_support import postgres_server
from test_prepared_get_admission import _marker
from test_prepared_root_get_start import (
    ALICE,
    GRANT,
    TOPIC,
    _admission,
    _answer,
    _get,
    _Node,
    _node,
    _publishing,
    _ready,
    _rows,
)
from test_root_target_limit import SECRET, WINDOW_S, _token

from screamingface_engine import job_env
from screamingface_engine.config import Settings
from screamingface_engine.runner_queue import PublishOutcomeUnknown, decode_message
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_wiring import open_prepared, publish_prepared
from screamingface_engine.runs.topic_owners import TopicOwners

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

ORDINARY_Q = "'hi'"
CONFLICT = "a run already exists"
OWNERS = "public.c14_topic_owners"
PUBLISH_FAILURES = [
    pytest.param(PublishOutcomeUnknown(), id="outcome-unknown"),
    pytest.param(nats.errors.NoServersError(), id="definite-failure"),
]


def _fleet(world: World, *, cap: int = 1) -> _Node:
    """An App with the fleet switch on: the root handler claims ordinary topics too."""
    store = world.store()
    node = _node(store, cap=cap)
    settings = Settings(
        jwt_secret=SECRET,
        iat_window_s=WINDOW_S,
        prepared_input_grant_key=SecretStr(GRANT),
        prepared_input_fleet_enabled=True,
    )
    parts = open_prepared(settings, store, None, job_runner=node.runner, settling=store)
    publish_prepared(node.app.state, parts)
    return node


async def _ordinary(
    node: _Node, *, topic: str = TOPIC, prefer: str = "respond-async"
) -> httpx.Response:
    sent = {
        "URL4-Capability": _token(topic, at=node.at),
        "X-User-Email": ALICE,
        "Prefer": prefer,
    }
    async with httpx.AsyncClient(transport=ASGITransport(app=node.app), base_url="http://t") as c:
        return await c.get("/", params={"q": ORDINARY_Q}, headers=sent)


def _conflict(resp: httpx.Response) -> None:
    """The ordinary path's own 409: no code, no retry hint."""
    assert resp.status_code == 409
    body = resp.json()
    assert (body["detail"], body.get("code")) == (CONFLICT, None)
    assert "retry-after" not in resp.headers


async def _owner(conn: asyncpg.Connection, topic: str = TOPIC) -> str | None:
    return await conn.fetchval(f"SELECT kind FROM {OWNERS} WHERE topic = $1", topic)


def _queued(node: _Node) -> list[tuple[str, bool]]:
    """Each run the App queued: its topic and whether it is a prepared admission's."""
    envs = [decode_message(message) for message in node.queue.published]
    return [(env[job_env.TOPIC], job_env.PREPARED_ADMISSION in env) for env in envs]


async def _later[T](delay_s: float, send: Awaitable[T]) -> T:
    await asyncio.sleep(delay_s)
    return await send


class _LostAnswer:
    """The settlement store, whose commit applies and whose answer never arrives."""

    def __init__(self, store: PreparedInputStore) -> None:
        self._store = store

    async def transact(self, work: Callable[..., Any]) -> Any:
        await self._store.transact(work)
        raise ConnectionResetError


# --- one order, then the other ------------------------------------------------------------------


async def test_an_ordinary_get_after_a_prepared_one_on_another_app_queues_nothing(
    world: World,
) -> None:
    prepared, ordinary = _fleet(world), _fleet(world)
    await _ready(world, prepared)
    assert (await _get(prepared)).status_code == 202
    before = await _rows(world.conn)

    _conflict(await _ordinary(ordinary))

    assert (_queued(prepared), _queued(ordinary)) == ([(TOPIC, True)], [])
    assert await _rows(world.conn) == before
    assert await _owner(world.conn) == "prepared"


async def test_a_sync_ordinary_get_on_a_prepared_topic_queues_nothing(world: World) -> None:
    prepared, ordinary = _fleet(world), _fleet(world)
    await _ready(world, prepared)
    assert (await _get(prepared)).status_code == 202

    _conflict(await _ordinary(ordinary, prefer="wait=0"))

    assert _queued(ordinary) == []
    assert ordinary.app.state.registry.sync_holders == 0


async def test_a_prepared_get_after_an_ordinary_one_on_another_app_admits_nothing(
    world: World,
) -> None:
    ordinary, prepared = _fleet(world), _fleet(world)
    await _ready(world, prepared)
    assert (await _ordinary(ordinary)).status_code == 202

    body = _answer(await _get(prepared), 409, None)

    assert body["detail"] == CONFLICT
    assert (_queued(ordinary), _queued(prepared)) == ([(TOPIC, False)], [])
    assert set((await _rows(world.conn)).values()) == {0}
    assert await _owner(world.conn) == "ordinary"


async def test_an_app_started_after_either_kind_refuses_the_other(world: World) -> None:
    """A restart or a new replica: the owner is in the database, not in any App."""
    first = _fleet(world)
    await _ready(world, first)
    assert (await _get(first, topic="p" * 64)).status_code == 202
    second = _fleet(world, cap=2)
    assert (await _ordinary(second, topic="o" * 64)).status_code == 202

    third = _fleet(world, cap=2)
    _conflict(await _ordinary(third, topic="p" * 64))
    _answer(await _get(third, topic="o" * 64), 409, None)

    assert _queued(third) == []
    assert await _owner(world.conn, "p" * 64) == "prepared"
    assert await _owner(world.conn, "o" * 64) == "ordinary"


# --- while the first kind's publish is held, lost or failed -------------------------------------


async def test_an_ordinary_get_during_a_held_prepared_publish_is_refused(world: World) -> None:
    prepared, ordinary = _fleet(world), _fleet(world)
    await _ready(world, prepared)
    gate = prepared.queue.gate(0)
    start = asyncio.create_task(_get(prepared))
    await _publishing(prepared.queue)

    _conflict(await _ordinary(ordinary))
    gate.set()

    assert (await start).status_code == 202
    assert (_queued(prepared), _queued(ordinary)) == ([(TOPIC, True)], [])


async def test_a_prepared_get_during_a_held_ordinary_publish_is_refused(world: World) -> None:
    ordinary, prepared = _fleet(world), _fleet(world)
    await _ready(world, prepared)
    gate = ordinary.queue.gate(0)
    start = asyncio.create_task(_ordinary(ordinary))
    await _publishing(ordinary.queue)

    _answer(await _get(prepared), 409, None)
    gate.set()

    assert (await start).status_code == 202
    assert (_queued(ordinary), _queued(prepared)) == ([(TOPIC, False)], [])
    assert set((await _rows(world.conn)).values()) == {0}


@pytest.mark.parametrize("error", PUBLISH_FAILURES)
async def test_a_failed_prepared_publish_keeps_the_topic_prepared(
    world: World, error: BaseException
) -> None:
    prepared, ordinary = _fleet(world), _fleet(world)
    await _ready(world, prepared)
    prepared.queue.fail_next(error)
    _answer(await _get(prepared), 503, "start_unconfirmed")

    _conflict(await _ordinary(ordinary))

    assert _queued(ordinary) == []
    assert await _owner(world.conn) == "prepared"


@pytest.mark.parametrize("error", PUBLISH_FAILURES)
async def test_a_failed_ordinary_publish_keeps_the_topic_ordinary(
    world: World, error: BaseException
) -> None:
    """Sticky ordinary: the owner is exclusion, not evidence that the run started."""
    ordinary, prepared = _fleet(world), _fleet(world)
    await _ready(world, prepared)
    ordinary.queue.fail_next(error)
    assert (await _ordinary(ordinary)).status_code == 503

    _answer(await _get(prepared), 409, None)

    assert set((await _rows(world.conn)).values()) == {0}
    assert await _owner(world.conn) == "ordinary"


async def test_a_lost_ordinary_claim_answer_schedules_nothing_and_keeps_the_owner(
    world: World,
) -> None:
    ordinary, prepared = _fleet(world), _fleet(world)
    await _ready(world, prepared)
    lost = cast(PreparedInputStore, _LostAnswer(world.store()))
    ordinary.app.state.topic_owners = TopicOwners(lost)

    resp = await _ordinary(ordinary)

    assert (resp.status_code, resp.headers["retry-after"]) == (503, "5")
    assert ordinary.queue.calls == 0
    assert await _owner(world.conn) == "ordinary"
    _answer(await _get(prepared), 409, None)


# --- both at once -------------------------------------------------------------------------------


async def test_simultaneous_kinds_on_two_apps_queue_exactly_the_owner_kind(world: World) -> None:
    """WHY one topic's pair at a time: the process scans at most two prepared roots at once, and
    a third is refused before it reaches any owner (`runs.scan_pool`)."""
    topics = [f"{n:02d}" * 32 for n in range(12)]
    prepared, ordinary = _fleet(world, cap=len(topics)), _fleet(world, cap=len(topics))
    await _ready(world, prepared)

    for n, topic in enumerate(topics):
        # WHY the ordinary GET a little later each time: the prepared one scans its root off the
        # loop first, so with no head start the ordinary one would win every race.
        by_prepared, by_ordinary = await asyncio.gather(
            _get(prepared, topic=topic), _later(n * 0.005, _ordinary(ordinary, topic=topic))
        )
        statuses = sorted((by_prepared.status_code, by_ordinary.status_code))
        assert statuses == [202, 409], (topic, statuses)
        winner = "prepared" if by_prepared.status_code == 202 else "ordinary"
        assert await _owner(world.conn, topic) == winner
        loser = by_ordinary if winner == "prepared" else by_prepared
        assert loser.json()["detail"] == CONFLICT
        assert (await _admission(world.conn, topic) is not None) == (winner == "prepared")
    queued = _queued(prepared) + _queued(ordinary)
    assert sorted(topic for topic, _ in queued) == sorted(topics)
    assert all(kind for _, kind in _queued(prepared))
    assert not any(kind for _, kind in _queued(ordinary))


# --- markers, same-kind controls and an unreadable owner ----------------------------------------


async def test_a_marker_cancels_a_prepared_get_and_lets_an_ordinary_start(world: World) -> None:
    ordinary, prepared = _fleet(world), _fleet(world)
    await _ready(world, prepared)
    await _marker(world.conn, TOPIC)

    assert (await _ordinary(ordinary)).status_code == 202
    _answer(await _get(prepared), 409, "run_canceled")

    assert _queued(prepared) == []
    assert await _owner(world.conn) == "ordinary"


async def test_an_ordinary_repeat_keeps_the_queue_409(world: World) -> None:
    node = _fleet(world, cap=2)

    assert (await _ordinary(node)).status_code == 202
    _conflict(await _ordinary(node))

    assert _queued(node) == [(TOPIC, False)]
    assert await _owner(world.conn) == "ordinary"


async def test_a_prepared_repeat_on_another_app_keeps_the_decision_409(world: World) -> None:
    first, second = _fleet(world), _fleet(world)
    await _ready(world, first)

    assert (await _get(first)).status_code == 202
    body = _answer(await _get(second), 409, None)

    assert body["detail"] == CONFLICT
    assert (_queued(first), _queued(second)) == ([(TOPIC, True)], [])
    assert (await _rows(world.conn))["admission_decisions"] == 1


async def test_an_owner_held_past_the_lock_bound_fails_the_ordinary_get_closed(
    world: World,
) -> None:
    node = _fleet(world)
    holder = await asyncpg.connect(world.url)
    claim = holder.transaction()
    await claim.start()
    try:
        await holder.execute(
            f"INSERT INTO {OWNERS} (topic, kind, retain_until) VALUES ($1, 'prepared', 'infinity')",
            TOPIC,
        )
        started = time.monotonic()
        resp = await asyncio.wait_for(_ordinary(node), 20)
        waited = time.monotonic() - started
    finally:
        await claim.rollback()
        await holder.close()

    assert resp.status_code == 503
    assert resp.headers["retry-after"] == "5"
    assert "code" not in resp.json()
    assert 2.5 <= waited < 15
    assert _queued(node) == []
    assert await _owner(world.conn) is None
