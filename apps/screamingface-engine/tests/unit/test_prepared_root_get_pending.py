"""A prepared root ``GET /?q=`` answered by its committed terminal kind, over PostgreSQL (C14).

FEATURE: Unit 6 prepared Router inputs. The real root handler, the real queue runner over an
ordered queue double and the store on PostgreSQL. Once the admission commits, the response reads
the committed kind: a ``respond-async`` start once, a synchronous one on each frame, commit signal
and poll within its wait.
STORY: as an SDK caller, a stop that won my GET's terminal decision while my response was pending
is a ``409 cancelled``, even when the Engine could not confirm the publish; a failure decided
with no frame is a 502 from the decision, never a 202 or a 503.
INVARIANT: a committed ``stopped`` or ``failed`` read by the final read is never a 202 or a 503.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

from _chat_app import result_frame, terminated_frame
from orm_cache_support import orm_cache_cleared
from prepared_input_support import POSTGRES, World, world
from run_registry_support import postgres_server
from test_prepared_root_get_start import (
    TOPIC,
    _admission,
    _answer,
    _get,
    _Node,
    _node,
    _publishing,
    _ready,
    _terminals,
)

from screamingface_engine.rest.prepared_pending import POLL_S
from screamingface_engine.runner_queue import PublishOutcomeUnknown
from screamingface_engine.runs.prepared_signals import TerminalSignals

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

COMMIT_502 = "the run failed; it may have run and been billed"


async def _holding(node: _Node) -> None:
    """Until the synchronous response holds its audience: its wait has begun."""
    async with asyncio.timeout(10):
        while node.app.state.registry.sync_holders < 1:
            await asyncio.sleep(0.01)


async def _admitted(world: World) -> UUID:
    admitted = await _admission(world.conn)
    assert admitted is not None
    return admitted["admission_id"]


@contextlib.asynccontextmanager
async def _signals(world: World, node: _Node) -> AsyncIterator[None]:
    """The App's commit signals, listening: what its lifespan would start."""
    signals = TerminalSignals(world.context)
    first = asyncio.Event()
    with signals.waiting(uuid4(), first):
        task = asyncio.create_task(signals.run())
        async with asyncio.timeout(10):
            await first.wait()
    node.app.state.prepared_signals = signals
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def _publish(node: _Node, frame: Any) -> None:
    await node.app.state.stream.publish(TOPIC, frame)


# --- a synchronous wait --------------------------------------------------------------------------


async def test_a_stop_committed_during_a_synchronous_wait_is_a_409_cancelled(world: World) -> None:
    store = world.store()
    node = _node(store)
    await _ready(world, node)
    start = asyncio.create_task(_get(node, Prefer="wait=30"))
    await _holding(node)

    decided = await _terminals(store).stop(TOPIC)

    assert decided is not None and decided.committed is not None and decided.committed.won
    async with asyncio.timeout(5):
        body = _answer(await start, 409, "cancelled")
    assert body["detail"] == "the run was stopped"
    assert node.app.state.registry.sync_holders == 0


async def test_a_signalled_stop_answers_a_synchronous_wait_before_its_next_poll(
    world: World,
) -> None:
    store = world.store()
    node = _node(store)
    await _ready(world, node)
    async with _signals(world, node):
        start = asyncio.create_task(_get(node, Prefer="wait=30"))
        await _holding(node)
        # WHY a pause: the wait's first read finds no kind, so only a wake answers before the poll.
        await asyncio.sleep(0.2)
        loop = asyncio.get_running_loop()
        began = loop.time()

        await _terminals(store).stop(TOPIC)

        _answer(await start, 409, "cancelled")
        assert loop.time() - began < POLL_S * 0.6


async def test_a_result_frame_with_a_committed_success_is_a_200_with_its_body(
    world: World,
) -> None:
    store = world.store()
    node = _node(store)
    await _ready(world, node)
    start = asyncio.create_task(_get(node, Prefer="wait=30"))
    await _holding(node)

    assert await _terminals(store).commit(await _admitted(world), "succeeded") is not None
    await _publish(node, result_frame(TOPIC, body='{"answer": 4}', media_type="application/json"))

    async with asyncio.timeout(5):
        resp = await start
    assert resp.status_code == 200
    assert resp.json() == {"answer": 4}


async def test_a_committed_failure_with_no_frame_is_a_502_from_the_commit_at_the_end(
    world: World,
) -> None:
    store = world.store()
    node = _node(store)
    await _ready(world, node)
    start = asyncio.create_task(_get(node, Prefer="wait=1"))
    await _holding(node)

    assert await _terminals(store).commit(await _admitted(world), "failed") is not None

    body = _answer(await start, 502, "internal_error")
    assert body["detail"] == COMMIT_502


async def test_a_timed_out_frame_with_a_committed_failure_is_the_frames_504(world: World) -> None:
    store = world.store()
    node = _node(store)
    await _ready(world, node)
    start = asyncio.create_task(_get(node, Prefer="wait=30"))
    await _holding(node)

    assert await _terminals(store).commit(await _admitted(world), "failed") is not None
    await _publish(node, terminated_frame(TOPIC, "timed_out", code="deadline_exceeded"))

    async with asyncio.timeout(5):
        resp = await start
    assert resp.status_code == 504


async def test_a_success_with_no_result_by_the_end_is_a_202(world: World) -> None:
    store = world.store()
    node = _node(store)
    await _ready(world, node)
    start = asyncio.create_task(_get(node, Prefer="wait=0.5"))
    await _holding(node)

    assert await _terminals(store).commit(await _admitted(world), "succeeded") is not None

    resp = await start
    assert resp.status_code == 202
    assert resp.headers["location"] == f"/?topic={TOPIC}"


# --- respond-async: the publish's end is the decision point --------------------------------------


async def test_a_failure_committed_during_a_confirmed_publish_is_a_502_never_a_202(
    world: World,
) -> None:
    store = world.store()
    node = _node(store)
    await _ready(world, node)
    gate = node.queue.gate(0)
    start = asyncio.create_task(_get(node))
    await _publishing(node.queue)
    assert await _terminals(store).commit(await _admitted(world), "failed") is not None
    gate.set()

    body = _answer(await start, 502, "internal_error")

    assert body["detail"] == COMMIT_502
    assert len(node.queue.published) == 1


async def test_a_stop_committed_while_the_publish_is_unconfirmed_is_a_409_cancelled(
    world: World,
) -> None:
    """C14: stop wins after admission, so the pending GET is ``409 cancelled`` even though the
    publish acknowledgement was lost."""
    store = world.store()
    node = _node(store)
    await _ready(world, node)
    gate = node.queue.gate(0)
    node.queue.fail_next(PublishOutcomeUnknown())
    start = asyncio.create_task(_get(node))
    await _publishing(node.queue)
    decided = await _terminals(store).stop(TOPIC)
    assert decided is not None and decided.committed is not None
    gate.set()

    body = _answer(await start, 409, "cancelled")

    assert body["detail"] == "the run was stopped"
    assert node.queue.published == []


async def test_a_failure_committed_while_the_publish_is_unconfirmed_is_a_502_never_a_503(
    world: World,
) -> None:
    store = world.store()
    node = _node(store)
    await _ready(world, node)
    gate = node.queue.gate(0)
    node.queue.fail_next(PublishOutcomeUnknown())
    start = asyncio.create_task(_get(node))
    await _publishing(node.queue)
    assert await _terminals(store).commit(await _admitted(world), "failed") is not None
    gate.set()

    body = _answer(await start, 502, "internal_error")

    assert body["detail"] == COMMIT_502
