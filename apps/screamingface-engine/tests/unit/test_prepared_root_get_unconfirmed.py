"""A prepared root ``GET /?q=`` after its admission committed (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. The node of ``test_prepared_root_get_start``: the real
root handler, the real queue runner over an ordered queue double, and the prepared input store on
PostgreSQL.
STORY: as an SDK caller with a prepared Router input, a start the Engine cannot confirm says so
without asking me to resend, and a stop that wins while my start is pending says it was stopped.

INVARIANT: once the admission may stand, a failure with no committed stop of that admission is
``503 start_unconfirmed`` with no ``Retry-After``, and the holds stand for Runs to settle.
INVARIANT: a stop committed after the admission is ``409 cancelled``, never ``run_canceled``, even
when the commit's answer was lost; another admission's stop never answers it.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any
from uuid import UUID

import nats.errors
import pytest
from orm_cache_support import orm_cache_cleared
from prepared_input_support import POSTGRES, World, world
from run_registry_support import postgres_server
from test_prepared_root_get_start import (
    TOPIC,
    _admission,
    _answer,
    _get,
    _holds,
    _node,
    _publishing,
    _ready,
    _slot_is_free,
    _terminals,
)

from screamingface_engine.runner_queue import PublishOutcomeUnknown
from screamingface_engine.runs.prepared_inputs import PreparedInputStore

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]


class _LostAnswer:
    """The store, whose commit applies and whose answer never arrives."""

    def __init__(self, store: PreparedInputStore) -> None:
        self._store = store

    async def transact(self, work: Callable[..., Any]) -> Any:
        await self._store.transact(work)
        raise ConnectionResetError


async def test_a_commit_whose_answer_was_lost_is_start_unconfirmed_and_queues_nothing(
    world: World,
) -> None:
    node = _node(world.store())
    await _ready(world, node)
    node.app.state.prepared_inputs = _LostAnswer(world.store())

    body = _answer(await _get(node), 503, "start_unconfirmed")

    assert body["detail"] == "the start of the run could not be confirmed"
    assert await _admission(world.conn) is not None
    assert await _holds(world.conn) == 1
    assert node.queue.calls == 0
    assert await _slot_is_free(node)


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(PublishOutcomeUnknown(), id="outcome-unknown"),
        pytest.param(nats.errors.NoServersError(), id="definite-failure"),
    ],
)
async def test_a_publish_that_fails_after_the_commit_is_start_unconfirmed_and_keeps_the_holds(
    world: World, error: BaseException
) -> None:
    node = _node(world.store())
    await _ready(world, node)
    node.queue.fail_next(error)

    body = _answer(await _get(node), 503, "start_unconfirmed")

    assert "resend" not in body["detail"] and "retry" not in body["detail"]
    admitted = await _admission(world.conn)
    assert admitted is not None and admitted["admission_id"] is not None
    assert await _holds(world.conn) == 1
    assert node.queue.published == []


async def test_a_runner_stop_during_the_publish_with_no_committed_stop_is_start_unconfirmed(
    world: World,
) -> None:
    """WHY not 409: a stop attempt the queue saw does not prove which terminal won (C14); with
    no committed ``stopped``, the start is unconfirmed."""
    node = _node(world.store())
    await _ready(world, node)
    gate = node.queue.gate(0)
    start = asyncio.create_task(_get(node))
    await _publishing(node.queue)
    await node.runner.stop_bound(TOPIC)
    gate.set()

    _answer(await start, 503, "start_unconfirmed")

    admitted = await _admission(world.conn)
    assert admitted is not None and isinstance(admitted["admission_id"], UUID)
    assert await _holds(world.conn) == 1


async def test_a_stop_committed_during_the_publish_is_a_409_cancelled(world: World) -> None:
    store = world.store()
    node = _node(store)
    await _ready(world, node)
    gate = node.queue.gate(0)
    start = asyncio.create_task(_get(node))
    await _publishing(node.queue)
    decided = await _terminals(store).stop(TOPIC)
    assert decided is not None and decided.committed is not None and decided.committed.won
    gate.set()

    body = _answer(await start, 409, "cancelled")

    assert body["detail"] == "the run was stopped"
    assert len(node.queue.published) == 1


class _DownAfterPublish:
    """The store, unreachable once the run's publish began: the admission commits, and no later
    read is answered."""

    def __init__(self, store: PreparedInputStore, queue: Any) -> None:
        self._store = store
        self._queue = queue

    async def transact(self, work: Callable[..., Any]) -> Any:
        if self._queue.calls:
            raise ConnectionResetError
        return await self._store.transact(work)


@pytest.mark.parametrize("by", ["this App", "another App"])
async def test_a_stop_committed_during_the_publish_leaves_no_schedule_record(
    world: World, by: str
) -> None:
    """WHY another App: the runner reads the committed decision after its publish, never a mark
    of its own, so a stop no request to this App made still leaves no record and no held slot."""
    store = world.store()
    node = _node(store)
    await _ready(world, node)
    gate = node.queue.gate(0)
    start = asyncio.create_task(_get(node))
    await _publishing(node.queue)
    decided = await _terminals(store if by == "this App" else world.store()).stop(TOPIC)
    assert decided is not None and decided.committed is not None and decided.committed.won
    gate.set()

    _answer(await start, 409, "cancelled")

    assert len(node.queue.published) == 1
    # WHY the accept times: the queue double answers no sequence, so they alone show a record.
    assert TOPIC not in node.runner.accepted_ages()
    assert await _slot_is_free(node)


async def test_a_decision_unread_after_the_publish_keeps_the_record_and_the_slot(
    world: World,
) -> None:
    """WHY kept: an unknown decision frees nothing, as an unknown publish frees nothing."""
    node = _node(world.store())
    await _ready(world, node)
    node.app.state.prepared_inputs = _DownAfterPublish(world.store(), node.queue)

    assert (await _get(node)).status_code == 202

    assert TOPIC in node.runner.accepted_ages()
    assert not await _slot_is_free(node)


class _HungAfterPublish:
    """The store, which never answers once the run's publish began: the admission commits."""

    def __init__(self, store: PreparedInputStore, queue: Any) -> None:
        self._store = store
        self._queue = queue

    async def transact(self, work: Callable[..., Any]) -> Any:
        if self._queue.calls:
            await asyncio.Event().wait()
        return await self._store.transact(work)


async def test_a_store_hung_after_the_publish_is_the_202_within_the_synchronous_wait(
    world: World,
) -> None:
    """WHY (C14): confirmation uses the remaining wait, and the start's read of a stop after its
    publish holds the response no longer than its own short bound: no store timeout is added."""
    node = _node(world.store())
    await _ready(world, node)
    node.app.state.prepared_inputs = _HungAfterPublish(world.store(), node.queue)

    async with asyncio.timeout(5):
        resp = await _get(node, Prefer="wait=1")

    assert resp.status_code == 202
    assert TOPIC in node.runner.accepted_ages()
    assert not await _slot_is_free(node)


class _AnswerLostOnce:
    """The store, whose first commit applies, then ``between`` runs, and whose answer to that
    commit never arrives; every later transaction is answered."""

    def __init__(
        self, store: PreparedInputStore, between: Callable[[], Awaitable[None]] | None = None
    ) -> None:
        self._store = store
        self._between = between
        self._lost = False

    async def transact(self, work: Callable[..., Any]) -> Any:
        if self._lost:
            return await self._store.transact(work)
        self._lost = True
        await self._store.transact(work)
        if self._between is not None:
            await self._between()
        raise ConnectionResetError


async def _stop_committed(store: PreparedInputStore) -> None:
    decided = await _terminals(store).stop(TOPIC)
    assert decided is not None and decided.committed is not None and decided.committed.won


@pytest.mark.parametrize("prefer", ["respond-async", "wait=0"])
async def test_a_lost_commit_answer_whose_own_stop_committed_is_a_409_cancelled(
    world: World, prefer: str
) -> None:
    """WHY 409, not 503: the commit stood and a stop of that same admission committed, which is
    confirmable (C14). The run was never queued."""
    node = _node(world.store())
    await _ready(world, node)
    node.app.state.prepared_inputs = _AnswerLostOnce(
        world.store(), partial(_stop_committed, world.store())
    )

    body = _answer(await _get(node, Prefer=prefer), 409, "cancelled")

    assert body["detail"] == "the run was stopped"
    assert node.queue.calls == 0
    assert await _slot_is_free(node)


async def test_a_lost_commit_answer_is_cancelled_by_a_stop_during_a_synchronous_wait(
    world: World,
) -> None:
    """WHY pending: a stop that wins while the synchronous wait runs is this GET's (C14)."""
    node = _node(world.store())
    await _ready(world, node)
    node.app.state.prepared_inputs = _AnswerLostOnce(world.store())
    start = asyncio.create_task(_get(node, Prefer="wait=10"))
    async with asyncio.timeout(10):
        while await _admission(world.conn) is None:
            await asyncio.sleep(0.01)
    await _stop_committed(world.store())

    _answer(await start, 409, "cancelled")

    assert node.queue.calls == 0


class _RolledBackThenTaken:
    """The store, whose first commit is rolled back with its answer lost, while another App
    admits the same topic and stops that admission; every later transaction is answered."""

    def __init__(self, store: PreparedInputStore, other: Callable[[], Awaitable[None]]) -> None:
        self._store = store
        self._other = other
        self._lost = False

    async def transact(self, work: Callable[..., Any]) -> Any:
        if self._lost:
            return await self._store.transact(work)
        self._lost = True

        async def rolled_back(conn: Any) -> None:
            await work(conn)
            raise _RolledBack

        with contextlib.suppress(_RolledBack):
            await self._store.transact(rolled_back)
        await self._other()
        raise ConnectionResetError


class _RolledBack(Exception):
    pass


async def test_a_lost_commit_answer_never_takes_another_admissions_stop(world: World) -> None:
    """WHY 503: this GET's admission never stood; the topic's stop is another admission's, so
    this GET's own outcome stays unknown."""
    node, other = _node(world.store()), _node(world.store())
    await _ready(world, node)

    async def admitted_elsewhere_and_stopped() -> None:
        assert (await _get(other)).status_code == 202
        await _stop_committed(world.store())

    node.app.state.prepared_inputs = _RolledBackThenTaken(
        world.store(), admitted_elsewhere_and_stopped
    )

    _answer(await _get(node), 503, "start_unconfirmed")

    assert node.queue.calls == 0
    assert len(other.queue.published) == 1
    assert await _slot_is_free(node)


class _LostOnceAfterPublish:
    """The store, whose first transaction once the run's publish began is lost; every other is
    answered."""

    def __init__(self, store: PreparedInputStore, queue: Any) -> None:
        self._store = store
        self._queue = queue
        self._lost = False

    async def transact(self, work: Callable[..., Any]) -> Any:
        if self._queue.calls and not self._lost:
            self._lost = True
            raise ConnectionResetError
        return await self._store.transact(work)


async def test_a_stop_this_get_confirms_after_its_unread_decision_frees_the_record_and_slot(
    world: World,
) -> None:
    """WHY freed here: the runner's own read after the publish failed, so it kept its record and
    the slot; this GET's later read confirms the stop, which frees what that read would have."""
    store = world.store()
    node = _node(store)
    await _ready(world, node)
    node.app.state.prepared_inputs = _LostOnceAfterPublish(store, node.queue)
    gate = node.queue.gate(0)
    start = asyncio.create_task(_get(node))
    await _publishing(node.queue)
    await _stop_committed(store)
    gate.set()

    _answer(await start, 409, "cancelled")

    assert len(node.queue.published) == 1
    assert TOPIC not in node.runner.accepted_ages()
    assert await _slot_is_free(node)
