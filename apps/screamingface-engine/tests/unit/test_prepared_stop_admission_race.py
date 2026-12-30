"""A root stop that races a prepared GET's admission on the same topic (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. The real `DELETE /` and root GET handlers, the real queue
runner over its test queue, publisher and control, and the prepared input store on PostgreSQL.
STORY: as a client that stops a topic while a prepared GET on it is being admitted, my stop either
comes first (the GET is then refused) or stops the admitted run by its durable decision; it never
stops that run as ordinary work.
INVARIANT (C14): an admission that commits after the stop found nothing holding the topic, and
before the stop's runner check reads, is stopped by its durable decision first; no legacy terminal
frame and no stream purge reach the queue.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from _fakes import FixedGate
from httpx import ASGITransport
from orm_cache_support import orm_cache_cleared
from prepared_input_support import POSTGRES, World, world
from pydantic import SecretStr
from run_registry_support import postgres_server
from test_prepared_root_get_start import ALICE, GRANT, TOPIC, _get, _Node, _ready
from test_queue_schedule_unknown_publish import _Publisher, _Queue, _runner
from test_root_target_limit import SECRET, WINDOW_S, _token

from screamingface_engine.adapters.memory import InMemoryEventStream
from screamingface_engine.adapters.queue_runner import QueueJobRunner
from screamingface_engine.app import create_app
from screamingface_engine.config import Settings
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_stops import PreparedStops
from screamingface_engine.runs.prepared_terminals import PreparedTerminals, StopDecision

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]


class _Stream(InMemoryEventStream):
    """The App's event stream; records every stream it was asked to delete."""

    def __init__(self) -> None:
        super().__init__()
        self.deleted: list[str] = []

    async def delete_stream(self, topic: str) -> None:
        self.deleted.append(topic)
        await super().delete_stream(topic)


class _Pause:
    """Holds the first step that reaches it until the test resumes it; later steps pass."""

    def __init__(self) -> None:
        self.reached = asyncio.Event()
        self.resume = asyncio.Event()

    async def once(self) -> None:
        if not self.reached.is_set():
            self.reached.set()
            await self.resume.wait()


class _PausedAfterNothing(PreparedTerminals):
    """The real terminal decisions; a stop that finds nothing holding its topic meets the pause
    before it answers."""

    def __init__(self, store: PreparedInputStore, pause: _Pause | None) -> None:
        super().__init__(store, lost_after=timedelta(seconds=172800))
        self._pause = pause

    async def stop(self, topic: str) -> StopDecision | None:
        decided = await super().stop(topic)
        if decided is None and self._pause is not None:
            await self._pause.once()
        return decided


def _pause_the_runner_check(
    runner: QueueJobRunner, pause: _Pause, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The runner's live-work check meets the pause before it reads."""
    check: Callable[[str], Awaitable[bool]] = runner.exists

    async def exists(topic: str) -> bool:
        await pause.once()
        return await check(topic)

    monkeypatch.setattr(runner, "exists", exists)


def _node(store: PreparedInputStore, stream: _Stream, publisher: _Publisher) -> _Node:
    queue = _Queue()
    runner = _runner(queue, publisher)
    now = datetime.now(UTC)
    app = create_app(
        Settings(
            jwt_secret=SECRET,
            iat_window_s=WINDOW_S,
            prepared_input_grant_key=SecretStr(GRANT),
            advertised_capabilities=["router-v1", "router-placement-v1"],
        ),
        stream=stream,
        job_runner=runner,
        clock=lambda: now,
        interest=FixedGate(present=True),
    )
    # WHY set after create_app: the test transport runs no lifespan, so nothing resets it.
    app.state.prepared_inputs = store
    return _Node(app, queue, runner, now)


async def _delete(node: _Node) -> httpx.Response:
    headers = {"URL4-Capability": _token(TOPIC, at=node.at), "X-User-Email": ALICE}
    async with httpx.AsyncClient(transport=ASGITransport(app=node.app), base_url="http://t") as c:
        return await c.delete("/", params={"topic": TOPIC}, headers=headers)


# WHY two pause points: both lie between the decision that found nothing and the runner's read;
# a stop that decided again before that read would pass the first and fail the second.
@pytest.mark.parametrize("paused_in", ["decision", "runner check"])
async def test_an_admission_committed_while_a_stop_asks_the_runner_is_stopped_durably(
    world: World, monkeypatch: pytest.MonkeyPatch, paused_in: str
) -> None:
    stream, publisher, pause = _Stream(), _Publisher(), _Pause()
    node = _node(world.store(), stream, publisher)
    await _ready(world, node)
    terminals = _PausedAfterNothing(world.store(), pause if paused_in == "decision" else None)
    if paused_in == "runner check":
        _pause_the_runner_check(node.runner, pause, monkeypatch)
    node.app.state.prepared_stops = PreparedStops(terminals, node.runner)

    deleting = asyncio.create_task(_delete(node))
    async with asyncio.timeout(10):
        await pause.reached.wait()
    # WHY a whole GET here: its admission commits and its run is queued, so the runner now
    # reports live work on the topic that the stop already found nothing holding.
    assert (await _get(node)).status_code == 202
    assert await node.runner.exists(TOPIC)
    pause.resume.set()
    response = await deleting

    assert response.status_code == 204
    decided = await terminals.decision(TOPIC)
    assert decided is not None
    assert decided.admission_id is not None
    assert decided.kind == "stopped"
    assert publisher.frames == [], "no legacy terminal frame"
    assert stream.deleted == [], "no stream purge"
