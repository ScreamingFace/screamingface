"""A prepared root ``GET /?q=`` admitted and started over PostgreSQL (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. The real root handler, the real queue runner over an
ordered queue double, and the prepared input store on PostgreSQL. The input is prepared through
the real ``PUT``, so the admission holds what its caller uploaded under its own owner key.
STORY: as an SDK caller with a prepared Router input, my GET is admitted once and its run is
queued marked with that admission; a refusal before the commit leaves nothing behind. What
follows the commit is in ``test_prepared_root_get_unconfirmed``.

INVARIANT (order): the admission's refusals, then capacity, then its commit, then the publish of
the marked run; the commit is visible to any reader once the publish begins.
INVARIANT: a refusal before the commit (duplicate, marker, expiry, authority, input, capacity, a
store outage) leaves no admission row, hold or queued run.
INVARIANT: ``409 run_canceled`` only before an admission.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import httpx
import pytest
from _fakes import FixedGate
from fastapi import FastAPI
from httpx import ASGITransport
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import KEY, open_authority
from prepared_hold_support import ADMISSION_TABLES
from prepared_input_support import POSTGRES, SCHEMA, World, world
from pydantic import SecretStr
from router_block_support import QUESTION
from router_inputs_support import head, path, put
from run_registry_support import postgres_server
from test_queue_schedule_unknown_publish import _Queue, _runner
from test_root_target_limit import SECRET, WINDOW_S, _token
from test_router_prepared_executor import _body, _prepared

from screamingface_engine import job_env
from screamingface_engine.adapters.queue_runner import QueueJobRunner
from screamingface_engine.app import create_app
from screamingface_engine.config import Settings
from screamingface_engine.rest.prepared_get import PREPARED_INPUT_UNAVAILABLE
from screamingface_engine.runner_queue import decode_message
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_terminals import PreparedTerminals
from screamingface_engine.runs.records import owner_key
from screamingface_engine.testing import InMemoryEventStream
from url4.streaming.interfaces import JobRunnerAtCapacity

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

GRANT = "prepared-input-grant-key-for-tests!!"
ALICE = "alice@example.com"
BOB = "bob@example.com"
TOPIC = "prepared-start-topic"
DATA = QUESTION.encode()
Q = _prepared(_body(), DATA)
INTERNAL = ("internal_error", "the run could not be started")


@dataclass
class _Node:
    app: FastAPI
    queue: _Queue
    runner: QueueJobRunner
    at: datetime


def _node(store: Any, *, cap: int = 1, at: datetime | None = None) -> _Node:
    queue = _Queue()
    runner = _runner(queue, caller_inflight_cap=cap)
    now = at or datetime.now(UTC)
    app = create_app(
        Settings(
            jwt_secret=SECRET,
            iat_window_s=WINDOW_S,
            prepared_input_grant_key=SecretStr(GRANT),
            advertised_capabilities=["router-v1", "router-placement-v1"],
        ),
        stream=InMemoryEventStream(),
        job_runner=runner,
        clock=lambda: now,
        interest=FixedGate(present=True),
    )
    # WHY set after create_app: the test transport runs no lifespan, so nothing resets it.
    app.state.prepared_inputs = store
    return _Node(app, queue, runner, now)


async def _ready(world: World, node: _Node, owner: str = ALICE) -> None:
    """The authority open under the node's key, and the question prepared by ``owner``."""
    await open_authority(world.conn, key_id=KEY.key_id)
    await _upload(node, owner)


async def _upload(node: _Node, owner: str = ALICE) -> None:
    target = path("question", hashlib.sha256(DATA).hexdigest())
    resp = await put(node.app, target, head(**{"X-User-Email": owner}), DATA)
    assert resp.status_code == 200


async def _get(node: _Node, *, topic: str = TOPIC, **headers: str) -> httpx.Response:
    sent = {
        "URL4-Capability": _token(topic, at=node.at),
        "X-User-Email": ALICE,
        "Prefer": "respond-async",
        **headers,
    }
    async with httpx.AsyncClient(transport=ASGITransport(app=node.app), base_url="http://t") as c:
        return await c.get("/", params={"q": Q}, headers=sent)


async def _rows(conn: asyncpg.Connection) -> dict[str, int]:
    """Every admission table's rows, whatever admission they belong to."""
    return {
        table: int(await conn.fetchval(f"SELECT count(*) FROM {SCHEMA}.{table}") or 0)
        for table in ADMISSION_TABLES
    }


async def _admission(conn: asyncpg.Connection, topic: str = TOPIC) -> asyncpg.Record | None:
    return await conn.fetchrow(
        f"SELECT admission_id, admission_kind, principal_key FROM {SCHEMA}.admission_decisions "
        "WHERE topic = $1",
        topic,
    )


async def _holds(conn: asyncpg.Connection) -> int:
    return int(await conn.fetchval(f"SELECT count(*) FROM {SCHEMA}.input_holds") or 0)


async def _nothing_admitted(conn: asyncpg.Connection) -> None:
    assert set((await _rows(conn)).values()) == {0}


def _answer(resp: httpx.Response, status: int, code: str | None) -> dict[str, Any]:
    """The body, after the checks every prepared answer shares."""
    assert resp.status_code == status
    assert resp.headers["cache-control"] == "private, no-store"
    assert resp.headers["vary"] == "X-User-Email"
    assert "retry-after" not in resp.headers
    body = resp.json()
    assert body.get("code") == code
    return body


async def _publishing(queue: _Queue) -> None:
    """Until the run's publish has begun. WHY by time: the scan's thread and the admission's
    transaction come first, which a count of loop turns does not bound."""
    async with asyncio.timeout(10):
        while queue.calls < 1:
            await asyncio.sleep(0.01)


async def _slot_is_free(node: _Node) -> bool:
    """Whether the caller (cap 1) can still start a run: the public read of a freed slot."""
    try:
        await node.runner.schedule("t-next", "'hi'", 60, identity={"X-User-Email": ALICE})
    except JobRunnerAtCapacity:
        return False
    return True


def _terminals(store: PreparedInputStore) -> PreparedTerminals:
    return PreparedTerminals(store, lost_after=timedelta(seconds=172800))


# --- an admitted start ---------------------------------------------------------------------------


async def test_the_admission_commits_before_its_marked_run_is_queued(world: World) -> None:
    node = _node(world.store())
    await _ready(world, node)
    gate = node.queue.gate(0)

    start = asyncio.create_task(_get(node))
    await _publishing(node.queue)
    # The publish has begun and is held: the admission is already committed and visible.
    admitted = await _admission(world.conn)
    assert admitted is not None
    assert (admitted["admission_kind"], admitted["principal_key"]) == ("get", owner_key(ALICE))
    assert await _holds(world.conn) == 1
    gate.set()
    resp = await start

    assert resp.status_code == 202
    assert resp.headers["location"] == f"/?topic={TOPIC}"
    (message,) = node.queue.published
    env = decode_message(message)
    assert env[job_env.PREPARED_ADMISSION] == str(admitted["admission_id"])
    assert env[job_env.TOPIC] == TOPIC
    assert await node.runner.status(TOPIC) == "scheduled"


async def test_an_admitted_get_is_queued_as_a_claimed_start_that_stores_no_result(
    world: World,
) -> None:
    node = _node(world.store())
    await _ready(world, node)
    node.queue.gate(0).set()

    assert (await _get(node)).status_code == 202

    (message,) = node.queue.published
    env = decode_message(message)
    # WHY claimed: a worker begins a prepared run only for a claim it confirmed, and only a
    # claimed start has one. No result prefix: the run stores no Candidate result.
    assert (env[job_env.EXCLUSIVE], env[job_env.SPEC_VERSION]) == ("1", job_env.ROUTER_SPEC_VERSION)
    assert job_env.RESULT_PREFIX not in env
    assert job_env.exclusive_from_env(env) and job_env.result_prefix_from_env(env) is None


async def test_a_sync_prepared_get_holds_its_audience_only_after_its_run_is_queued(
    world: World,
) -> None:
    node = _node(world.store())
    await _ready(world, node)
    gate = node.queue.gate(0)

    start = asyncio.create_task(_get(node, Prefer="wait=0"))
    await _publishing(node.queue)
    # Committed and publishing, and still no audience: the hold begins after the publish.
    assert await _admission(world.conn) is not None
    assert node.app.state.registry.sync_holders == 0
    gate.set()
    resp = await start

    # The bound of 0 s passes at once: the sync caller falls back to the 202.
    assert resp.status_code == 202
    assert len(node.queue.published) == 1


# --- refusals before the commit ------------------------------------------------------------------


async def test_a_repeated_get_on_an_admitted_topic_is_a_code_less_409_that_queues_nothing(
    world: World,
) -> None:
    # WHY a cap of 2: the first run keeps its slot, and the duplicate is the decision's to refuse.
    node = _node(world.store(), cap=2)
    await _ready(world, node)
    assert (await _get(node)).status_code == 202

    body = _answer(await _get(node), 409, None)

    assert body["detail"] == "a run already exists"
    assert len(node.queue.published) == 1
    assert (await _rows(world.conn))["admission_decisions"] == 1


async def test_a_stop_marker_on_the_topic_is_a_409_run_canceled_with_nothing_admitted(
    world: World,
) -> None:
    node = _node(world.store())
    await _ready(world, node)
    await world.conn.execute(
        f"INSERT INTO {SCHEMA}.admission_decisions (topic, marker_token_expires_at, "
        "marker_keep_until) VALUES ($1, clock_timestamp() + interval '1 hour', "
        "clock_timestamp() + interval '2 hours')",
        TOPIC,
    )

    _answer(await _get(node), 409, "run_canceled")

    marker = await _admission(world.conn)
    assert marker is not None and marker["admission_id"] is None
    assert await _holds(world.conn) == 0
    assert node.queue.calls == 0
    assert await _slot_is_free(node)


async def test_a_stop_before_the_start_is_a_409_run_canceled_with_nothing_admitted(
    world: World,
) -> None:
    node = _node(world.store())
    await _ready(world, node)
    await node.runner.stop_bound(TOPIC)

    _answer(await _get(node), 409, "run_canceled")

    await _nothing_admitted(world.conn)
    assert node.queue.calls == 0


async def test_a_token_expired_on_the_database_clock_is_a_401_with_nothing_admitted(
    world: World,
) -> None:
    # The App's clock still passes the token; the database's, read after the topic, does not.
    node = _node(world.store(), at=datetime.now(UTC) - timedelta(days=2))
    await _ready(world, node)

    body = _answer(await _get(node), 401, None)

    assert body["detail"] == "missing, invalid, or expired capability token"
    await _nothing_admitted(world.conn)
    assert node.queue.calls == 0


async def test_no_open_authority_is_a_503_internal_error_with_nothing_admitted(
    world: World,
) -> None:
    node = _node(world.store())
    await _upload(node)

    body = _answer(await _get(node), 503, INTERNAL[0])

    assert body["detail"] == INTERNAL[1]
    await _nothing_admitted(world.conn)
    assert node.queue.calls == 0
    assert await _slot_is_free(node)


@pytest.mark.parametrize("owner", [None, BOB], ids=["never prepared", "prepared by another"])
async def test_an_input_the_caller_cannot_hold_is_a_400_that_names_no_input(
    world: World, owner: str | None
) -> None:
    node = _node(world.store())
    await open_authority(world.conn, key_id=KEY.key_id)
    if owner is not None:
        await _upload(node, owner)

    body = _answer(await _get(node), 400, "invalid_request")

    assert body["detail"] == PREPARED_INPUT_UNAVAILABLE
    await _nothing_admitted(world.conn)
    assert node.queue.calls == 0


async def test_a_caller_at_capacity_is_a_503_internal_error_that_never_admits(
    world: World,
) -> None:
    node = _node(world.store(), cap=1)
    await _ready(world, node)
    await node.runner.schedule("t0", "'hi'", 60, identity={"X-User-Email": ALICE})

    body = _answer(await _get(node), 503, INTERNAL[0])

    assert body["detail"] == INTERNAL[1]
    await _nothing_admitted(world.conn)
    assert len(node.queue.published) == 1


class _Down:
    """A store that fails before its transaction does any work."""

    async def transact(self, work: Callable[..., Any]) -> Any:
        raise TimeoutError


async def test_a_store_outage_before_the_commit_is_a_503_internal_error_never_unconfirmed(
    world: World,
) -> None:
    node = _node(world.store())
    await _ready(world, node)
    node.app.state.prepared_inputs = _Down()

    body = _answer(await _get(node), 503, INTERNAL[0])

    assert body["detail"] == INTERNAL[1]
    await _nothing_admitted(world.conn)
    assert node.queue.calls == 0
    assert await _slot_is_free(node)
