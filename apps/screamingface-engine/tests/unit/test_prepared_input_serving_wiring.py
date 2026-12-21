"""Where the App runs the server of the workers' prepared input begins and reads (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs, the App's server for begins and reads.
INVARIANT: this release serves none: the store stays closed on every node, so no begin is ever
answered, whatever key is set. A set key too short to sign with still fails a hosted start, and
that failed start releases the registry and every task it took.
"""

from __future__ import annotations

import base64
import logging
import os
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from orm_cache_support import orm_cache_cleared
from prepared_input_support import World, on_postgres, world
from pydantic import SecretStr
from run_registry_support import postgres_server

from screamingface_engine.adapters.memory import InMemoryCandidateOutcomeStream
from screamingface_engine.config import Settings
from screamingface_engine.runs.prepared_input_serving import PreparedInputConfigError
from screamingface_engine.runs.wiring import install_runs

__all__ = ["orm_cache_cleared", "postgres_server", "world"]

KEY = "prepared-input-grant-key-for-tests!!"


def _hosted(world: World, key: str) -> Settings:
    return Settings(
        database_url=world.url,
        runner="queue",
        run_email_key=SecretStr(base64.b64encode(os.urandom(32)).decode()),
        prepared_input_grant_key=SecretStr(key),
    )


def test_a_local_app_serves_no_prepared_input(tmp_path: Path) -> None:
    app = FastAPI()
    settings = Settings(
        database_url=f"sqlite://{tmp_path}/engine.sqlite3",
        runner="queue",
        prepared_input_grant_key=SecretStr(KEY),
    )
    install_runs(app, settings, InMemoryCandidateOutcomeStream(), local=True)

    with TestClient(app):
        assert app.state.prepared_input_serving_task is None
    assert app.state.prepared_input_serving_task is None


def test_a_hosted_app_with_runs_off_serves_no_prepared_input() -> None:
    app = FastAPI()
    settings = Settings(runner="queue", prepared_input_grant_key=SecretStr(KEY))
    install_runs(app, settings, InMemoryCandidateOutcomeStream(), local=False)

    with TestClient(app):
        assert app.state.prepared_input_serving_task is None


@on_postgres
async def test_a_hosted_node_of_this_release_serves_nothing(world: World) -> None:
    app = FastAPI()
    install_runs(app, _hosted(world, KEY), InMemoryCandidateOutcomeStream(), local=False)

    with TestClient(app):
        assert app.state.prepared_inputs is None, "the store stays closed"
        assert app.state.prepared_input_serving_task is None


@on_postgres
async def test_a_short_key_fails_a_hosted_start_and_releases_the_registry(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    app = FastAPI()
    install_runs(app, _hosted(world, "short"), InMemoryCandidateOutcomeStream(), local=False)

    with (
        caplog.at_level(logging.ERROR),
        pytest.raises(PreparedInputConfigError, match="URL4_CLOUD_PREPARED_INPUT_GRANT_KEY"),
        TestClient(app),
    ):
        pytest.fail("the App started with a key too short to sign with")

    # WHY no error at all: the key is checked before any task starts, so the rollback cancels
    # no writer or sweep in the middle of a transaction.
    assert [record.getMessage() for record in caplog.records] == []
    assert app.state.run_registry is None
    assert app.state.outcome_writer_task is None
    assert app.state.run_sweep_task is None
    assert app.state.prepared_input_sweep_task is None
    assert app.state.prepared_input_serving_task is None
