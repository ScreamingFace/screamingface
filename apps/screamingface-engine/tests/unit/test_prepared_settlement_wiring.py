"""Prepared work already admitted keeps settling while the fleet may hold it (C14, G6 drain).

FEATURE: Unit 6 prepared Router inputs. STORY: as an operator who withdraws
``router-input-ref-v1`` from a fleet that admitted prepared work (a mixed fleet, or a restart that
stops advertising it), the prepared runs and GETs already admitted still have their outcomes
settled, their stops decided and their inputs served, while an App without the capability admits
no new one. As an operator whose fleet never enabled it, my ordinary stops stay the legacy ones.

INVARIANT: the fleet switch (`prepared_input_fleet_enabled`, off by default) alone decides whether
a hosted node opens the settlement store. On, every hosted node on PostgreSQL settles, advertised
or not. Off, none does: stops, reaps and outcomes take the legacy path with no lookup and no marker
(C14: never enabled, or conclusively drained).
INVARIANT: a hosted node with Runs on that advertises the capability while the switch is off is
refused at install, before anything can start.
INVARIANT: `PreparedParts.inputs`, the App's admission store, stays the advertised one alone; the
stops, their outcome consumer and the input server run on the settlement store.
INVARIANT: an App that admits nothing and has no grant key serves nothing and warns of nothing.
"""

from __future__ import annotations

import base64
import logging
import os
from collections.abc import Collection
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from _fakes import RecordingJobRunner
from fastapi import FastAPI
from fastapi.testclient import TestClient
from prepared_input_support import SCHEMA, World, on_postgres, world
from pydantic import SecretStr
from run_registry_support import postgres_server
from tortoise.context import TortoiseContext

from screamingface_engine.adapters.memory import InMemoryCandidateOutcomeStream
from screamingface_engine.app import create_app
from screamingface_engine.auth import JwtCodec
from screamingface_engine.config import Settings
from screamingface_engine.runs import db, prepared_wiring, wiring
from screamingface_engine.runs.consumer import OutcomeWriter
from screamingface_engine.runs.prepared_input_serving import (
    PreparedInputConfigError,
    PreparedInputServing,
)
from screamingface_engine.runs.prepared_inputs import (
    PREPARED_INPUT_CAPABILITY_ID,
    PreparedInputStore,
    prepared_input_store,
    prepared_settlement_store,
)
from screamingface_engine.runs.prepared_marker_budget import marker_share
from screamingface_engine.runs.prepared_outcomes import PreparedOutcomes
from screamingface_engine.runs.prepared_stops import PreparedStops
from screamingface_engine.runs.prepared_wiring import (
    PREPARED_TASKS,
    check_fleet_switch,
    fleet_settlement_store,
    open_prepared,
)
from screamingface_engine.runs.wiring import install_runs
from screamingface_engine.testing import InMemoryEventStream

__all__ = ["postgres_server", "world"]

SECRET = "prepared-settlement-wiring-secret-32-bytes"
GRANT_KEY = "prepared-settlement-grant-key-of-32-bytes!"
FLEET_ENV = "URL4_CLOUD_PREPARED_INPUT_FLEET_ENABLED"
ADVERTISED = ["router-v1", PREPARED_INPUT_CAPABILITY_ID]
# WHY a port nothing listens on: an install refused for its configuration never connects.
UNREACHED = "postgres://engine@127.0.0.1:1/engine"
TOPIC = "prepared-settlement-unused-topic"


class _Store:
    """A stand-in store that answers only the size of its Runs pool."""

    def __init__(self, pool: int) -> None:
        self._pool = pool

    def pool_size(self) -> int:
        return self._pool


ADMITTING = cast(PreparedInputStore, _Store(5))
SETTLING = cast(PreparedInputStore, _Store(20))


def _email_key() -> SecretStr:
    return SecretStr(base64.b64encode(os.urandom(32)).decode())


def _hosted(world: World, *, enabled: bool, key: str | None = GRANT_KEY) -> Settings:
    """A hosted App's settings on ``world``; WHY the queue runner: only it serves the reads."""
    return Settings(
        jwt_secret=SECRET,
        runner="queue" if key is not None else "none",
        database_url=world.url,
        run_email_key=_email_key(),
        prepared_input_grant_key=None if key is None else SecretStr(key),
        prepared_input_fleet_enabled=enabled,
    )


def _settlement_asked(monkeypatch: pytest.MonkeyPatch) -> list[tuple[bool, bool]]:
    """Stand in for the settlement store's opener; returns each (context given, local) asked."""
    asked: list[tuple[bool, bool]] = []

    def settlement(context: TortoiseContext | None, *, local: bool) -> PreparedInputStore:
        asked.append((context is not None, local))
        return SETTLING

    monkeypatch.setattr(prepared_wiring, "prepared_settlement_store", settlement)
    return asked


def test_the_fleet_switch_is_off_by_default_and_read_from_its_env_var(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(FLEET_ENV, raising=False)
    assert Settings().prepared_input_fleet_enabled is False
    monkeypatch.setenv(FLEET_ENV, "true")
    assert Settings().prepared_input_fleet_enabled is True


@pytest.mark.asyncio
async def test_a_sqlite_or_missing_context_opens_no_settlement_store(tmp_path: Path) -> None:
    url = f"sqlite://{tmp_path}/engine.sqlite3"
    await db.migrate(url)
    context = await db.open_context(url)
    try:
        assert prepared_settlement_store(context, local=False) is None
    finally:
        await context.close_connections()
    assert prepared_settlement_store(None, local=False) is None


@pytest.mark.parametrize(
    ("advertised", "local", "settles"),
    [
        pytest.param([], False, True, id="dormant-default"),
        pytest.param(["router-v1"], False, True, id="other-ids-only"),
        pytest.param([PREPARED_INPUT_CAPABILITY_ID], False, True, id="advertised"),
        pytest.param([PREPARED_INPUT_CAPABILITY_ID], True, False, id="local"),
    ],
)
@on_postgres
async def test_any_hosted_postgres_context_opens_the_settlement_store_and_only_advertising_admits(
    world: World, advertised: list[str], local: bool, settles: bool
) -> None:
    settled = prepared_settlement_store(world.context, local=local)
    admits = prepared_input_store(advertised, world.context, local=local)

    assert isinstance(settled, PreparedInputStore) is settles
    assert isinstance(admits, PreparedInputStore) is (
        PREPARED_INPUT_CAPABILITY_ID in advertised and not local
    )


@pytest.mark.parametrize("local", [False, True])
def test_the_fleet_switch_alone_decides_whether_the_settlement_store_is_asked(
    monkeypatch: pytest.MonkeyPatch, local: bool
) -> None:
    asked = _settlement_asked(monkeypatch)
    context = cast(TortoiseContext, object())
    off = Settings(jwt_secret=SECRET, advertised_capabilities=ADVERTISED)
    on = Settings(jwt_secret=SECRET, prepared_input_fleet_enabled=True)

    assert fleet_settlement_store(off, context, local=local) is None
    assert asked == [], "a fleet that never enabled admission looks nothing up"
    assert fleet_settlement_store(on, context, local=local) is SETTLING
    assert asked == [(True, local)]


@pytest.mark.parametrize(
    ("advertised", "enabled", "hosted"),
    [
        pytest.param([], False, True, id="never-enabled"),
        pytest.param(["router-v1"], False, True, id="other-ids-only"),
        pytest.param([], True, True, id="draining"),
        pytest.param(ADVERTISED, True, True, id="enabled"),
        pytest.param(ADVERTISED, False, False, id="local-or-runs-off"),
    ],
)
def test_a_consistent_fleet_switch_is_accepted(
    advertised: list[str], enabled: bool, hosted: bool
) -> None:
    settings = Settings(
        jwt_secret=SECRET, advertised_capabilities=advertised, prepared_input_fleet_enabled=enabled
    )

    check_fleet_switch(settings, hosted=hosted)


def test_a_hosted_node_that_admits_with_the_fleet_switch_off_is_refused() -> None:
    settings = Settings(jwt_secret=SECRET, advertised_capabilities=ADVERTISED)

    with pytest.raises(PreparedInputConfigError, match=FLEET_ENV):
        check_fleet_switch(settings, hosted=True)


def test_an_inconsistent_hosted_install_is_refused_before_anything_can_start() -> None:
    app = FastAPI()
    settings = Settings(
        jwt_secret=SECRET,
        database_url=UNREACHED,
        run_email_key=_email_key(),
        advertised_capabilities=ADVERTISED,
    )

    with pytest.raises(PreparedInputConfigError, match=FLEET_ENV):
        install_runs(app, settings, InMemoryCandidateOutcomeStream(), local=False)

    assert app.router.on_startup == [], "no lifecycle was registered to start"
    assert app.state.run_registry is None
    assert app.state.prepared_stops is None
    assert all(getattr(app.state, name) is None for name in PREPARED_TASKS)


def test_a_hosted_app_with_runs_off_installs_whatever_it_advertises() -> None:
    app = FastAPI()
    settings = Settings(jwt_secret=SECRET, advertised_capabilities=ADVERTISED)
    install_runs(app, settings, InMemoryCandidateOutcomeStream(), local=False)

    with TestClient(app):
        assert app.state.run_registry is None
        assert app.state.prepared_stops is None


def test_a_local_app_installs_whatever_it_advertises_with_the_fleet_switch_off(
    tmp_path: Path,
) -> None:
    # WHY: a local node never admits (`prepared_input_store`), so the fleet switch is not its own.
    app = FastAPI()
    settings = Settings(
        jwt_secret=SECRET,
        database_url=f"sqlite://{tmp_path}/engine.sqlite3",
        advertised_capabilities=ADVERTISED,
    )
    install_runs(app, settings, InMemoryCandidateOutcomeStream(), local=True)

    with TestClient(app):
        assert app.state.run_registry is not None
        assert app.state.prepared_inputs is None
        assert app.state.prepared_stops is None


def test_a_node_that_admits_nothing_still_decides_stops_and_settles_proposals() -> None:
    settings = Settings(jwt_secret=SECRET)
    context = cast(TortoiseContext, object())

    parts = open_prepared(
        settings, None, context, job_runner=RecordingJobRunner(), settling=SETTLING
    )

    assert parts.inputs is None
    assert parts.signals is None
    assert parts.stops is not None
    # WHY the settlement store's own pool, whole: no listen holds one of its connections.
    assert parts.stops._budget._share == marker_share(20)
    assert isinstance(parts.outcomes, PreparedOutcomes)
    assert parts.outcomes._stops is parts.stops


def test_an_advertising_node_decides_on_its_admission_store() -> None:
    settings = Settings(jwt_secret=SECRET)

    parts = open_prepared(
        settings, ADMITTING, None, job_runner=RecordingJobRunner(), settling=SETTLING
    )

    assert parts.inputs is ADMITTING
    assert parts.stops is not None
    assert parts.stops._budget._share == marker_share(5)


def test_with_no_settlement_store_nothing_settles() -> None:
    settings = Settings(jwt_secret=SECRET)
    context = cast(TortoiseContext, object())

    parts = open_prepared(settings, None, context, job_runner=RecordingJobRunner())

    assert (parts.inputs, parts.served, parts.stops, parts.signals, parts.outcomes) == (None,) * 5


def test_a_keyed_node_that_admits_nothing_serves_the_settlement_store() -> None:
    settings = Settings(jwt_secret=SECRET, runner="queue", prepared_input_grant_key=GRANT_KEY)

    parts = open_prepared(settings, None, None, job_runner=RecordingJobRunner(), settling=SETTLING)

    assert isinstance(parts.served, PreparedInputServing)


@pytest.mark.parametrize("key", [None, ""])
def test_an_unkeyed_node_that_admits_nothing_serves_and_warns_of_nothing(
    caplog: pytest.LogCaptureFixture, key: str | None
) -> None:
    settings = Settings(jwt_secret=SECRET, runner="queue", prepared_input_grant_key=key)

    with caplog.at_level(logging.WARNING):
        parts = open_prepared(
            settings, None, None, job_runner=RecordingJobRunner(), settling=SETTLING
        )

    assert parts.served is None
    assert parts.stops is not None
    assert "not served" not in caplog.text


def test_an_unkeyed_admitting_node_still_warns_its_inputs_are_not_served(
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings = Settings(jwt_secret=SECRET, runner="queue")

    with caplog.at_level(logging.WARNING):
        parts = open_prepared(settings, ADMITTING, None, job_runner=RecordingJobRunner())

    assert parts.served is None
    assert "stored but not served" in caplog.text


@pytest.mark.parametrize(("enabled", "asks"), [(True, [(True, True)]), (False, [])])
def test_the_app_settles_on_the_settlement_store_only_with_the_fleet_switch_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, enabled: bool, asks: list[tuple[bool, bool]]
) -> None:
    """WHY stand-ins: the App asks for both stores; the admission one stays the real gate."""
    handed: list[object] = []

    class _Writer(OutcomeWriter):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            handed.append(kwargs.get("prepared"))
            super().__init__(*args, **kwargs)

    def admission(
        advertised: Collection[str], context: TortoiseContext | None, *, local: bool
    ) -> None:
        assert list(advertised) == []

    asked = _settlement_asked(monkeypatch)
    monkeypatch.setattr(wiring, "prepared_input_store", admission)
    monkeypatch.setattr(wiring, "OutcomeWriter", _Writer)
    monkeypatch.setattr(prepared_wiring, "prepared_input_serving", lambda *_: None)
    app = FastAPI()
    settings = Settings(
        jwt_secret=SECRET,
        database_url=f"sqlite://{tmp_path}/engine.sqlite3",
        prepared_input_fleet_enabled=enabled,
    )
    install_runs(
        app, settings, InMemoryCandidateOutcomeStream(), local=True, job_runner=RecordingJobRunner()
    )

    with TestClient(app):
        (consumer,) = handed
        assert app.state.prepared_inputs is None
        assert app.state.prepared_signals is None
        if enabled:
            assert isinstance(consumer, PreparedOutcomes)
            assert consumer._stops is app.state.prepared_stops
        else:
            assert consumer is None
            assert app.state.prepared_stops is None
    assert asked == asks
    assert app.state.prepared_stops is None


@on_postgres
async def test_a_never_enabled_hosted_node_runs_no_prepared_part_but_the_input_sweep(
    world: World,
) -> None:
    app = FastAPI()
    settings = _hosted(world, enabled=False)
    install_runs(
        app,
        settings,
        InMemoryCandidateOutcomeStream(),
        local=False,
        job_runner=RecordingJobRunner(),
    )

    with TestClient(app):
        assert app.state.prepared_inputs is None
        assert app.state.prepared_stops is None, "ordinary stops keep the legacy path"
        assert app.state.prepared_signals is None
        assert app.state.prepared_input_serving_task is None
        assert app.state.prepared_get_sweep_task is None
        # WHY the sweep stays: stored inputs still expire, and it never accepts a PUT.
        assert app.state.prepared_input_sweep_task is not None


@on_postgres
async def test_a_draining_hosted_node_settles_serves_and_admits_nothing(world: World) -> None:
    app = FastAPI()
    settings = _hosted(world, enabled=True)
    install_runs(
        app,
        settings,
        InMemoryCandidateOutcomeStream(),
        local=False,
        job_runner=RecordingJobRunner(),
    )

    with TestClient(app):
        assert app.state.prepared_inputs is None, "the admission store stays closed"
        assert app.state.prepared_signals is None
        assert isinstance(app.state.prepared_stops, PreparedStops)
        assert app.state.prepared_input_serving_task is not None
        assert app.state.prepared_get_sweep_task is not None
    assert app.state.prepared_stops is None
    assert app.state.prepared_input_serving_task is None


@pytest.mark.parametrize(
    ("enabled", "markers"),
    [pytest.param(False, 0, id="never-enabled"), pytest.param(True, 1, id="draining")],
)
@on_postgres
async def test_an_unused_topic_stop_is_marked_only_where_the_fleet_may_admit(
    world: World, enabled: bool, markers: int
) -> None:
    """WHY a topic nothing runs: a draining node marks it so that no prepared GET a peer admits
    later can start on it (C14), while a never-enabled node must not even look it up."""
    settings = _hosted(world, enabled=enabled, key=None)
    runner = RecordingJobRunner()
    app = create_app(settings, stream=InMemoryEventStream(), job_runner=runner)
    install_runs(app, settings, InMemoryCandidateOutcomeStream(), local=False, job_runner=runner)
    codec = JwtCodec(
        secret=SECRET,
        iat_window_s=settings.iat_window_s,
        capability_lifetime_s=settings.capability_lifetime_s,
    )

    with TestClient(app) as client:
        response = client.delete(
            "/", headers={"URL4-Capability": codec.sign(TOPIC, datetime.now(UTC))}
        )

    assert response.status_code == 204
    assert runner.stopped == [TOPIC], "the ordinary stop still runs"
    recorded = await world.conn.fetchval(
        f"SELECT count(*) FROM {SCHEMA}.admission_decisions WHERE topic = $1", TOPIC
    )
    assert recorded == markers
