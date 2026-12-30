"""A hosted App with the fleet switch on must be able to claim root topics, or not start.

FEATURE: Unit 6 prepared Router inputs (C14, one execution kind per root topic).
STORY: as an operator who turns the fleet switch on for an App with no PostgreSQL Runs database,
the deploy fails with the reason; the App never starts ordinary runs it cannot claim.
INVARIANT: a hosted App with the switch on starts only with the PostgreSQL store the ordinary
topic claim reads; refused, it registers and starts nothing, advertised or not.
INVARIANT: a local App and a switch-off App start as before, with no claim and no lookup.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _fakes import RecordingJobRunner
from fastapi import FastAPI
from fastapi.testclient import TestClient
from prepared_input_support import World, on_postgres, world
from run_registry_support import postgres_server
from test_prepared_settlement_wiring import ADVERTISED, FLEET_ENV, SECRET, _hosted

from screamingface_engine.adapters.memory import InMemoryCandidateOutcomeStream
from screamingface_engine.app import create_app
from screamingface_engine.config import Settings
from screamingface_engine.runs import prepared_wiring
from screamingface_engine.runs.prepared_input_serving import PreparedInputConfigError
from screamingface_engine.runs.prepared_wiring import PREPARED_TASKS
from screamingface_engine.runs.topic_owners import TopicOwners
from screamingface_engine.runs.wiring import install_runs
from screamingface_engine.testing import InMemoryEventStream

__all__ = ["postgres_server", "world"]

_RUNS_TASKS = ("outcome_writer_task", "run_sweep_task", "run_driver_task")


def _nothing_runs(app: FastAPI) -> None:
    """No Runs store, prepared part, topic claim or task is left on the App."""
    assert app.state.run_registry is None
    assert app.state.topic_owners is None
    assert app.state.prepared_inputs is None
    assert app.state.prepared_stops is None
    assert all(getattr(app.state, name) is None for name in (*PREPARED_TASKS, *_RUNS_TASKS))


@pytest.mark.parametrize("advertised", [[], ADVERTISED], ids=["unadvertised", "advertised"])
def test_a_hosted_app_with_runs_off_and_the_switch_on_is_refused_before_it_can_start(
    advertised: list[str],
) -> None:
    settings = Settings(
        jwt_secret=SECRET, advertised_capabilities=advertised, prepared_input_fleet_enabled=True
    )
    app = create_app(settings, stream=InMemoryEventStream(), job_runner=RecordingJobRunner())
    hooks = list(app.router.on_startup)

    with pytest.raises(PreparedInputConfigError, match=FLEET_ENV):
        install_runs(app, settings, InMemoryCandidateOutcomeStream(), local=False)

    assert app.router.on_startup == hooks, "no Runs lifecycle was registered to start"
    _nothing_runs(app)


@pytest.mark.parametrize("advertised", [[], ADVERTISED], ids=["unadvertised", "advertised"])
def test_a_hosted_app_with_runs_off_and_the_switch_off_still_starts_with_no_claim(
    advertised: list[str],
) -> None:
    app = FastAPI()
    settings = Settings(jwt_secret=SECRET, advertised_capabilities=advertised)
    install_runs(app, settings, InMemoryCandidateOutcomeStream(), local=False)

    with TestClient(app):
        _nothing_runs(app)


def test_a_local_app_with_the_switch_on_still_starts_with_no_claim(tmp_path: Path) -> None:
    # WHY: a local node never admits a prepared GET (`prepared_input_store`), so it has no
    # cross-kind topic to refuse; the switch is the hosted fleet's.
    app = FastAPI()
    settings = Settings(
        jwt_secret=SECRET,
        database_url=f"sqlite://{tmp_path}/engine.sqlite3",
        prepared_input_fleet_enabled=True,
    )
    install_runs(
        app, settings, InMemoryCandidateOutcomeStream(), local=True, job_runner=RecordingJobRunner()
    )

    with TestClient(app):
        assert app.state.run_registry is not None
        assert app.state.topic_owners is None
        assert app.state.prepared_inputs is None


@on_postgres
async def test_a_hosted_app_whose_runs_database_opens_no_settlement_store_does_not_start(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """WHY a stand-in: a hosted Runs database is PostgreSQL or refused at install, so only a
    database of another dialect opens no settlement store; the refusal is the same either way."""
    monkeypatch.setattr(prepared_wiring, "prepared_settlement_store", lambda *_, **__: None)
    app = FastAPI()
    install_runs(
        app,
        _hosted(world, enabled=True),
        InMemoryCandidateOutcomeStream(),
        local=False,
        job_runner=RecordingJobRunner(),
    )

    with pytest.raises(PreparedInputConfigError, match=FLEET_ENV), TestClient(app):
        pass

    _nothing_runs(app)


@on_postgres
async def test_a_hosted_app_on_postgres_with_the_switch_on_starts_with_the_claim(
    world: World,
) -> None:
    app = FastAPI()
    install_runs(
        app,
        _hosted(world, enabled=True),
        InMemoryCandidateOutcomeStream(),
        local=False,
        job_runner=RecordingJobRunner(),
    )

    with TestClient(app):
        assert isinstance(app.state.topic_owners, TopicOwners)
    assert app.state.topic_owners is None
