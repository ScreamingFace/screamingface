"""Where the App runs the prepared Router input sweep: on every hosted node on PostgreSQL.

FEATURE: Unit 6 prepared Router inputs, hosted maintenance (C14).
INVARIANT: the sweep runs whatever the node advertises, so a node that stopped advertising
``router-input-ref-v1`` still reclaims stale reservations and deletes unprotected bytes after a
restart; it never opens the PUT, and it leaves every held row alone.
"""

from __future__ import annotations

import asyncio
import base64
import os
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient
from orm_cache_support import orm_cache_cleared
from prepared_hold_support import CLEANUP_SPAN, admit, db_now
from prepared_input_support import ALICE, SCHEMA, World, body, digest, on_postgres, world
from pydantic import SecretStr
from run_registry_support import postgres_server

from screamingface_engine.adapters.memory import InMemoryCandidateOutcomeStream
from screamingface_engine.config import Settings
from screamingface_engine.runs.wiring import install_runs

__all__ = ["orm_cache_cleared", "postgres_server", "world"]

STALE = b"a question whose PUT never ended"
GONE = b"a question past its own expiry"
HELD = b"a question a hold still protects"


def test_a_local_app_runs_no_input_sweep(tmp_path: Path) -> None:
    app = FastAPI()
    settings = Settings(database_url=f"sqlite://{tmp_path}/engine.sqlite3")
    install_runs(app, settings, InMemoryCandidateOutcomeStream(), local=True)

    with TestClient(app):
        assert app.state.prepared_input_sweep_task is None
    assert app.state.prepared_input_sweep_task is None


async def _seed(world: World) -> UUID:
    """A stale reservation, an unheld generation past its expiry and one a hold protects; the
    id of the held one."""
    store = world.store()
    await store.reserve(ALICE, "question", digest(STALE), len(STALE))
    await world.conn.execute(
        f"UPDATE {SCHEMA}.generations SET staged_at = clock_timestamp() - interval '121 seconds'"
    )
    for data in (GONE, HELD):
        await store.put_question(ALICE, digest(data), len(data), body(data))
    await world.conn.execute(
        f"UPDATE {SCHEMA}.generations SET base_expiry = clock_timestamp() - interval '1 second' "
        "WHERE state = 'committed'"
    )
    held = await world.conn.fetchval(
        f"SELECT id FROM {SCHEMA}.generations WHERE digest = $1", "sha256:" + digest(HELD)
    )
    assert isinstance(held, UUID)
    t0 = await db_now(world.conn) + timedelta(hours=1) - CLEANUP_SPAN["get"]
    await admit(world.conn, ALICE, t0, (held,), kind="get")
    return held


@on_postgres
async def test_a_hosted_postgres_node_that_advertises_nothing_still_sweeps(world: World) -> None:
    held = await _seed(world)
    settings = Settings(
        database_url=world.url,
        run_email_key=SecretStr(base64.b64encode(os.urandom(32)).decode()),
    )
    app = FastAPI()
    install_runs(app, settings, InMemoryCandidateOutcomeStream(), local=False)

    with TestClient(app):
        assert app.state.prepared_inputs is None, "the PUT stays dormant"
        task = app.state.prepared_input_sweep_task
        assert task is not None
        for _ in range(100):
            left = await world.conn.fetchval(f"SELECT count(*) FROM {SCHEMA}.generations")
            if left == 1:
                break
            await asyncio.sleep(0.1)
    assert app.state.prepared_input_sweep_task is None
    assert task.cancelled() or task.done()

    (row,) = await world.generations()
    assert (row["id"], bytes(row["payload"])) == (held, HELD)
    usage = await world.usage()
    assert (usage["staged_objects"], usage["committed_objects"]) == (0, 0)
    assert (usage["held_objects"], usage["held_bytes"]) == (1, len(HELD))


def test_a_hosted_app_with_runs_off_runs_no_input_sweep() -> None:
    app = FastAPI()
    install_runs(app, Settings(), InMemoryCandidateOutcomeStream(), local=False)

    with TestClient(app):
        assert app.state.run_registry is None
        assert app.state.prepared_input_sweep_task is None
