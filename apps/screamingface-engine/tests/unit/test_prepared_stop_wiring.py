"""How the App wires the stop decisions of prepared GETs (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs.
INVARIANT: no stop decisions while the prepared input store is closed (every node of this
release); the stop entries then take the queue path alone.
INVARIANT: marker work holds no more than the store's own Runs pool less its reserved fifth, under
the global marker cap, and a stop is released by time at the lost threshold.
INVARIANT: the orphan reaper asks Runs about a prepared GET's topic, whatever the runner says.
INVARIANT: the commit signals are heard only while the store is open, and are withdrawn and
cancelled with the other prepared parts.
INVARIANT: the App's outcome writer settles terminal proposals exactly where stops are decided.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from _fakes import RecordingJobRunner
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tortoise.context import TortoiseContext

from screamingface_engine.adapters.memory import InMemoryCandidateOutcomeStream
from screamingface_engine.app import create_app
from screamingface_engine.config import Settings
from screamingface_engine.runs import prepared_wiring, wiring
from screamingface_engine.runs.consumer import OutcomeWriter
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_marker_budget import GLOBAL_MARKERS, marker_share
from screamingface_engine.runs.prepared_outcomes import PreparedOutcomes
from screamingface_engine.runs.prepared_signals import TerminalSignals
from screamingface_engine.runs.prepared_stops import PreparedReapControl
from screamingface_engine.runs.prepared_wiring import (
    PREPARED_TASKS,
    PreparedParts,
    clear_prepared,
    open_prepared,
    prepared_stops,
    publish_prepared,
    start_prepared_tasks,
)
from screamingface_engine.runs.wiring import install_runs
from screamingface_engine.testing import InMemoryEventStream
from url4.streaming.interfaces import JobRunner

SECRET = "prepared-stop-wiring-secret-of-32-bytes"


class _Store:
    """A stand-in store that answers only the size of its Runs pool."""

    def __init__(self, pool: int = 5) -> None:
        self._pool = pool

    def pool_size(self) -> int:
        return self._pool


STORE = cast(PreparedInputStore, _Store())
# A runner that cannot start prepared GETs: not an identity-aware one.
PLAIN_RUNNER = cast(JobRunner, object())


def test_a_closed_store_or_a_runner_without_prepared_starts_decides_no_stop() -> None:
    settings = Settings(jwt_secret=SECRET)

    assert prepared_stops(settings, None, RecordingJobRunner()) is None
    assert prepared_stops(settings, STORE, PLAIN_RUNNER) is None
    assert prepared_stops(settings, STORE, None) is None


@pytest.mark.parametrize(("pool", "share"), [(5, 4), (20, 16)])
def test_marker_work_gets_the_stores_unreserved_pool_and_a_stop_is_released_when_lost(
    pool: int, share: int
) -> None:
    settings = Settings(jwt_secret=SECRET, run_lost_after_s=172_800.0)
    store = cast(PreparedInputStore, _Store(pool))

    stops = prepared_stops(settings, store, RecordingJobRunner())

    assert stops is not None
    assert stops.terminals.lost_after == timedelta(seconds=172_800)
    assert (stops._budget._share, stops._budget.cap) == (share, GLOBAL_MARKERS)


def test_the_app_starts_with_no_stop_decisions_and_its_reaper_asks_runs_first() -> None:
    app = create_app(
        Settings(jwt_secret=SECRET), stream=InMemoryEventStream(), job_runner=RecordingJobRunner()
    )

    # WHY read as the entries read it: an App without Runs never sets it.
    assert getattr(app.state, "prepared_stops", None) is None
    assert isinstance(app.state.reaper._job_runner, PreparedReapControl)


# --- the commit signals pending GETs wake on ----------------------------------------------------


class _Signals(TerminalSignals):
    """Signals whose listen only records that it ran, until cancelled."""

    def __init__(self) -> None:
        super().__init__(cast(TortoiseContext, object()))
        self.listening = asyncio.Event()

    async def run(self) -> None:
        self.listening.set()
        await asyncio.Event().wait()


def test_a_closed_store_hears_no_commit_signal() -> None:
    context = cast(TortoiseContext, object())
    parts = open_prepared(Settings(jwt_secret=SECRET), None, context, job_runner=None)

    assert (parts.inputs, parts.signals) == (None, None)


def test_an_open_store_hears_the_commit_signals_on_its_own_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """WHY a stand-in store: no node of this release opens the real one."""
    context = cast(TortoiseContext, object())
    monkeypatch.setattr(prepared_wiring, "prepared_input_serving", lambda *_: None)

    parts = open_prepared(Settings(jwt_secret=SECRET), STORE, context, job_runner=None)

    assert parts.inputs is STORE
    assert isinstance(parts.signals, TerminalSignals)
    assert parts.signals._context is context


def test_the_app_is_handed_the_signals_with_the_store_and_withdrawn_from_them() -> None:
    state = SimpleNamespace()
    signals = _Signals()

    publish_prepared(state, PreparedParts(STORE, None, None, signals))
    assert (state.prepared_inputs, state.prepared_signals) == (STORE, signals)

    state.prepared_signals_task = object()
    clear_prepared(state)
    assert (state.prepared_inputs, state.prepared_stops, state.prepared_signals) == (None,) * 3
    assert all(getattr(state, name) is None for name in PREPARED_TASKS)
    assert "prepared_signals_task" in PREPARED_TASKS


@pytest.mark.asyncio
async def test_the_signals_listen_starts_with_the_prepared_tasks_and_is_cancelled_with_them() -> (
    None
):
    state = SimpleNamespace()
    signals = _Signals()
    parts = PreparedParts(None, None, None, signals)

    start_prepared_tasks(state, parts, None, local=True, loop=asyncio.get_running_loop())

    task = state.prepared_signals_task
    async with asyncio.timeout(5):
        await signals.listening.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


# --- the outcome writer's consumer of terminal proposals ----------------------------------------


def test_proposals_are_settled_only_where_stops_are_decided() -> None:
    settings, context = Settings(jwt_secret=SECRET), cast(TortoiseContext, object())

    assert open_prepared(settings, None, context, job_runner=RecordingJobRunner()).outcomes is None
    assert open_prepared(settings, STORE, context, job_runner=PLAIN_RUNNER).outcomes is None
    parts = open_prepared(settings, STORE, context, job_runner=RecordingJobRunner())
    assert isinstance(parts.outcomes, PreparedOutcomes)
    assert parts.outcomes._stops is parts.stops


def test_the_apps_outcome_writer_is_handed_the_proposal_consumer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """WHY a stand-in store: no node of this release opens the real one."""
    handed: list[object] = []

    class _Writer(OutcomeWriter):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            handed.append(kwargs.get("prepared"))
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(wiring, "prepared_input_store", lambda *_, **__: STORE)
    monkeypatch.setattr(wiring, "OutcomeWriter", _Writer)
    app = FastAPI()
    settings = Settings(jwt_secret=SECRET, database_url=f"sqlite://{tmp_path}/engine.sqlite3")
    outcomes = InMemoryCandidateOutcomeStream()
    install_runs(app, settings, outcomes, local=True, job_runner=RecordingJobRunner())

    with TestClient(app):
        (consumer,) = handed
        assert isinstance(consumer, PreparedOutcomes)
        assert consumer._stops is app.state.prepared_stops


# --- the connection the signals' listen holds ---------------------------------------------------


@pytest.mark.parametrize(("pool", "share"), [(5, 3), (20, 15)])
def test_marker_work_shares_the_pool_less_the_connection_the_signals_listen_holds(
    monkeypatch: pytest.MonkeyPatch, pool: int, share: int
) -> None:
    """WHY a stand-in store: no node of this release opens the real one."""
    monkeypatch.setattr(prepared_wiring, "prepared_input_serving", lambda *_: None)
    settings, store = Settings(jwt_secret=SECRET), cast(PreparedInputStore, _Store(pool))
    context = cast(TortoiseContext, object())

    listening = open_prepared(settings, store, context, job_runner=RecordingJobRunner())
    silent = open_prepared(settings, store, None, job_runner=RecordingJobRunner())

    assert listening.signals is not None
    assert listening.stops is not None
    assert listening.stops._budget._share == share
    assert silent.signals is None
    assert silent.stops is not None
    assert silent.stops._budget._share == marker_share(pool)
