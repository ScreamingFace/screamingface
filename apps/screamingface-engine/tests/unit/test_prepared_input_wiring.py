"""Where the App opens the prepared Router input store: only where it is advertised (C14).

FEATURE: Unit 6 prepared Router inputs, explicit preparation.
INVARIANT: the store opens only on a hosted node, on PostgreSQL, that advertises
``router-input-ref-v1``. This release recognizes that ID only with ``router-v1`` and keeps the
default ``[]``, so an App left at the default keeps ``app.state.prepared_inputs`` None and its
PUT answers the dormant 400.
"""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from prepared_input_support import World, on_postgres, world
from pydantic import ValidationError
from run_registry_support import postgres_server
from tortoise.context import TortoiseContext

from screamingface_engine.adapters.memory import InMemoryCandidateOutcomeStream
from screamingface_engine.config import Settings
from screamingface_engine.runs import db, wiring
from screamingface_engine.runs.prepared_inputs import (
    PREPARED_INPUT_CAPABILITY_ID,
    PreparedInputStore,
    prepared_input_store,
)
from screamingface_engine.runs.wiring import install_runs

__all__ = ["postgres_server", "world"]

ADVERTISED = [PREPARED_INPUT_CAPABILITY_ID]


def test_the_prepared_input_capability_needs_router_v1_and_is_off_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("URL4_CLOUD_ADVERTISED_CAPABILITIES", raising=False)
    with pytest.raises(ValidationError) as refused:
        Settings(advertised_capabilities=[PREPARED_INPUT_CAPABILITY_ID])
    assert "requires 'router-v1'" in str(refused.value)

    paired = ["router-v1", PREPARED_INPUT_CAPABILITY_ID]
    assert Settings(advertised_capabilities=paired).advertised_capabilities == paired
    assert Settings().advertised_capabilities == []


@pytest.mark.parametrize("local", [False, True])
def test_an_app_without_runs_or_in_local_mode_has_no_store(local: bool, tmp_path: Path) -> None:
    app = FastAPI()
    settings = Settings(database_url=f"sqlite://{tmp_path}/engine.sqlite3") if local else Settings()
    install_runs(app, settings, InMemoryCandidateOutcomeStream(), local=local)
    assert app.state.prepared_inputs is None

    with TestClient(app):
        assert (app.state.run_registry is not None) is local
        assert app.state.prepared_inputs is None
    assert app.state.prepared_inputs is None


def test_the_app_asks_with_the_registry_context_and_drops_the_store_at_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # WHY a stand-in: no node of this release opens the store, so only a stand-in shows what
    # the App asks with, and that a store it was given never outlives the registry's context.
    asked: list[tuple[list[str], bool, bool]] = []
    opened = object()

    def stand_in(
        advertised: Collection[str], context: TortoiseContext | None, *, local: bool
    ) -> object:
        asked.append((list(advertised), context is not None, local))
        return opened

    monkeypatch.setattr(wiring, "prepared_input_store", stand_in)
    app = FastAPI()
    settings = Settings(database_url=f"sqlite://{tmp_path}/engine.sqlite3")
    install_runs(app, settings, InMemoryCandidateOutcomeStream(), local=True)

    with TestClient(app):
        assert app.state.prepared_inputs is opened
        assert app.state.run_registry.context is not None
    assert app.state.prepared_inputs is None
    assert asked == [([], True, True)]


@pytest.mark.asyncio
async def test_a_sqlite_context_never_opens_the_store(tmp_path: Path) -> None:
    url = f"sqlite://{tmp_path}/engine.sqlite3"
    await db.migrate(url)
    context = await db.open_context(url)
    try:
        assert prepared_input_store(ADVERTISED, context, local=False) is None
    finally:
        await context.close_connections()


@pytest.mark.parametrize(
    ("advertised", "local", "opens"),
    [
        pytest.param([], False, False, id="dormant-default"),
        pytest.param(["router-v1"], False, False, id="other-ids-only"),
        pytest.param(ADVERTISED, True, False, id="local"),
        pytest.param(ADVERTISED, False, True, id="hosted-postgres-advertised"),
    ],
)
@on_postgres
async def test_only_a_hosted_postgres_node_advertising_the_id_opens_the_store(
    world: World, advertised: list[str], local: bool, opens: bool
) -> None:
    store = prepared_input_store(advertised, world.context, local=local)
    assert isinstance(store, PreparedInputStore) is opens
    assert prepared_input_store(ADVERTISED, None, local=False) is None
