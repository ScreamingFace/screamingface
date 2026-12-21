"""The driver's own reading of a Candidate start the lexical read cannot settle (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs, a registered Run. The driver starts a Candidate as an
ordinary one only on proof: the lexical read proves its start ordinary, or the run's own scan,
made again here off the event loop, reads all of it and finds no site. Any other start goes
through its admission slot, so a start with no slot is refused there and sent nowhere.
STORY: as an SDK caller, my benchmark Run's Router Candidate starts with the admission my Run
committed, and a start no App ever admitted is refused rather than run without one.
INVARIANT: an absent slot or a store with no prepared inputs (SQLite) never proves a start
ordinary: a start that may read a prepared input and has no slot fails ``router_input_unavailable``
and reserves and sends nothing.
INVARIANT: a start the scan cannot read whole is never ordinary.
INVARIANT: a busy scan sends nothing and settles nothing; the start goes again.
INVARIANT: a proven-ordinary start is never scanned.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

import pytest
import pytest_asyncio
from orm_cache_support import orm_cache_cleared
from prepared_input_support import World, on_postgres, world
from run_driver_support import drivers
from run_registry_support import (
    DATABASES,
    Clock,
    Registry,
    open_registry,
    postgres_server,
    start,
    start_spec,
)
from test_prepared_classify import MISSED, SCANNED_ORDINARY, UNREADABLE
from test_prepared_run_create import _create, _engine, _ready
from test_prepared_run_dispatch import (
    PENDING,
    SCHEDULED,
    _ordinary,
    _registered,
    _Runner,
    _states,
    _topic,
)

from screamingface_engine.runs import prepared_dispatch
from screamingface_engine.runs.records import OwnerKey, owner_key
from screamingface_engine.runs.scan_pool import ScanPool
from screamingface_engine.world import gateway_endpoints
from screamingface_engine.world.router_prepared_input import INPUT_UNAVAILABLE

__all__ = ["orm_cache_cleared", "postgres_server", "world"]

PREPARED = MISSED["medxpert start of a prepared Router"]
ORDINARY = SCANNED_ORDINARY["medxpert start of a model"]
OWNER: OwnerKey = owner_key("alice@example.org")


@pytest_asyncio.fixture(params=DATABASES[:1])
async def sqlite(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Registry]:
    async for opened in open_registry(request, tmp_path):
        yield opened


@pytest.fixture
def scans(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Each start the run's own carrier scan read during the test."""
    read: list[str] = []
    inspect = vars(gateway_endpoints)["inspect_execution_carriers"]

    def counted(expression: str, **options: object) -> object:
        read.append(expression)
        return inspect(expression, **options)

    monkeypatch.setitem(vars(gateway_endpoints), "inspect_execution_carriers", counted)
    return read


async def _sqlite_run(sqlite: Registry, url4: str) -> str:
    """A Run registered with no prepared registration: Candidate 1 starts ``url4``."""
    spec = replace(start_spec("alpha", "beta"), starts=(start("alpha"), start("beta", url4)))
    registered, _ = await sqlite.store.register(OWNER, spec)
    return registered.id


async def _sqlite_states(sqlite: Registry, run: str) -> list[tuple[str, str | None]]:
    record = await sqlite.store.get(OWNER, run)
    assert record is not None
    return [(c.state, c.error_code) for c in record.candidates]


# --- a Run admitted at registration --------------------------------------------------------------


@on_postgres
async def test_a_linked_benchmark_start_starts_with_the_admission_its_run_committed(
    world: World, tmp_path: Path
) -> None:
    candidates = [
        {"name": "alpha", "url4": "gpt(alpha)"},
        {"name": "beta", "url4": PREPARED},
        {"name": "gamma", "url4": ORDINARY},
    ]
    store, run, admission = await _registered(world, tmp_path, candidates=candidates)
    runner = _Runner()

    assert await drivers(store, runner, Clock()).drive_once(run)

    assert await _states(world, run) == [SCHEDULED] * 3
    assert runner.prepared == [await _topic(world, run, 1)]
    assert [sent["admission"] for sent in runner.starts if "admission" in sent] == [admission]
    assert _ordinary(runner) == ["gpt(alpha)", ORDINARY]


@on_postgres
async def test_a_start_an_older_app_registered_with_no_slot_fails_unavailable(
    world: World, tmp_path: Path
) -> None:
    engine = _engine(world, tmp_path)
    await _ready(world, engine)
    resp = await _create(engine, [{"name": n, "url4": f"gpt({n})"} for n in ("alpha", "beta")])
    run = resp.json()["id"]
    # WHY a raw write: an App from before this reading registered the start as an ordinary one.
    await world.conn.execute(
        "UPDATE run_candidates SET start = jsonb_set(start::jsonb, '{url4}', to_jsonb($2::text)) "
        "WHERE run_id = $1 AND index = 1",
        run,
        PREPARED,
    )
    runner = _Runner()

    await drivers(engine.app.state.run_registry, runner, Clock()).drive_once(run)

    assert await _states(world, run) == [SCHEDULED, ("failed", INPUT_UNAVAILABLE)]
    assert runner.reserved == []
    assert _ordinary(runner) == ["gpt(alpha)"]


# --- a store with no prepared inputs proves nothing ----------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url4", [PREPARED, *UNREADABLE.values()], ids=["prepared", *UNREADABLE.keys()]
)
async def test_a_start_that_may_read_a_prepared_input_is_never_run_as_ordinary_off_postgres(
    sqlite: Registry, url4: str
) -> None:
    run = await _sqlite_run(sqlite, url4)
    runner = _Runner()

    await drivers(sqlite.store, runner, sqlite.clock).drive_once(run)

    assert await _sqlite_states(sqlite, run) == [SCHEDULED, ("failed", INPUT_UNAVAILABLE)]
    assert runner.reserved == []
    assert _ordinary(runner) == ["openai/gpt-5?q=Hi"]


@pytest.mark.asyncio
async def test_a_start_whose_scan_finds_no_site_starts_as_an_ordinary_one(
    sqlite: Registry, scans: list[str]
) -> None:
    run = await _sqlite_run(sqlite, ORDINARY)
    runner = _Runner()

    await drivers(sqlite.store, runner, sqlite.clock).drive_once(run)

    assert await _sqlite_states(sqlite, run) == [SCHEDULED] * 2
    assert runner.prepared == []
    assert _ordinary(runner) == ["openai/gpt-5?q=Hi", ORDINARY]
    # WHY only one: the proven-ordinary start is never scanned.
    assert scans == [ORDINARY]


@pytest.mark.asyncio
async def test_a_busy_scan_sends_nothing_and_the_start_goes_again(
    sqlite: Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = await _sqlite_run(sqlite, ORDINARY)
    pool = ScanPool(1)
    monkeypatch.setattr(prepared_dispatch, "PREPARED_SCAN", pool)
    release = threading.Event()
    held = asyncio.ensure_future(pool.run(lambda: release.wait(10)))
    runner = _Runner()
    driver = drivers(sqlite.store, runner, sqlite.clock)
    try:
        await asyncio.sleep(0)
        assert pool.busy == 1
        await driver.drive_once(run)
        assert await _sqlite_states(sqlite, run) == [SCHEDULED, PENDING]
        assert _ordinary(runner) == ["openai/gpt-5?q=Hi"]
    finally:
        release.set()
        await held

    await driver.drive_once(run)

    pool.close()
    assert await _sqlite_states(sqlite, run) == [SCHEDULED] * 2
    assert _ordinary(runner) == ["openai/gpt-5?q=Hi", ORDINARY]
