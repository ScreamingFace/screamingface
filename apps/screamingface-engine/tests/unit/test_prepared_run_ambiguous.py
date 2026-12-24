"""``POST /runs`` whose Candidate starts the lexical read cannot settle (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. A start the bounded lexical read can neither mark nor prove
ordinary, such as a Router Candidate linked into a benchmark protocol, is read by its run's own
scan, with every other such start, in one job off the event loop, once the ``client_key`` identity
has answered. A start that scan finds an input in holds a slot at its own index; a Run where it
finds none is registered as an ordinary one.
STORY: as an SDK caller, a benchmark Run whose Router reads a definition I prepared is admitted
with that Router's slot, whatever form the linked start takes; a Run with no prepared input is
registered as it always was.
INVARIANT (order): the context, then the ``client_key`` identity (200 replay, 409 conflict), then
the scan; a repeat never waits on a scan.
INVARIANT: a start the scan cannot read whole is never ordinary: ``422 invalid_request`` with the
dormant detail on a node with no prepared input store, and the unreadable one on a node with one.
INVARIANT: a busy scan is the registry's code-less ``503`` with ``Retry-After: 5``, on any node.
INVARIANT: a proven-ordinary start is never scanned.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
import pytest_asyncio
from orm_cache_support import orm_cache_cleared
from prepared_input_support import POSTGRES, SCHEMA, World, world
from run_registry_support import postgres_server
from test_prepared_classify import MISSED, MISSED_REFUSED, SCANNED_ORDINARY, UNREADABLE
from test_prepared_root_get_start import _rows
from test_prepared_run_create import (
    CANDIDATES,
    _create,
    _engine,
    _invalid,
    _nothing,
    _ready,
    _unavailable,
)
from test_runs_routes import _Engine

from screamingface_engine.rest.router_inputs import DORMANT_DETAIL
from screamingface_engine.runs.scan_pool import ScanPool
from screamingface_engine.world import gateway_endpoints
from screamingface_engine.world.gateway_endpoints import PREPARED_ROOT_UNREADABLE

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

ORDINARY_START = "gpt(alpha)"
# WHY these: each names the prepared definition only, which a Candidate start may read.
ADMITTED = {
    name: MISSED[name]
    for name in (
        "bound answer intent",
        "positional intent",
        "interpolated admit route",
        "benchmark start of a prepared Router",
        "medxpert start of a prepared Router",
    )
}
SCANNED = {
    name: SCANNED_ORDINARY[name]
    for name in (
        "medxpert start of a model",
        "medxpert start of an inline Router",
        "medxpert start of a Router behind an answer call",
        "deep answer intents",
    )
}
REFUSED = {**MISSED_REFUSED, **UNREADABLE}


def _run(url4: str) -> list[dict[str, str]]:
    """Three Candidates: an ordinary start on each side of ``url4``."""
    return [
        {"name": "alpha", "url4": ORDINARY_START},
        {"name": "beta", "url4": url4},
        {"name": "gamma", "url4": "gpt(gamma)"},
    ]


async def _slots(world: World, run_id: str) -> list[int]:
    rows = await world.conn.fetch(
        f"SELECT s.slot_index FROM {SCHEMA}.admission_slots s "
        f"JOIN {SCHEMA}.admission_decisions d ON d.admission_id = s.admission_id "
        f"WHERE d.run_id = $1 ORDER BY s.slot_index",
        run_id,
    )
    return [row["slot_index"] for row in rows]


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


@pytest_asyncio.fixture
async def held() -> AsyncIterator[Callable[[_Engine], None]]:
    """Hold the only slot of a one-slot pool on each engine it is given, until the test ends."""
    release = threading.Event()
    pools: list[tuple[ScanPool, asyncio.Future[bool]]] = []

    def hold(engine: _Engine) -> None:
        pool = ScanPool(1)
        engine.app.state.prepared_scan = pool
        pools.append((pool, asyncio.ensure_future(pool.run(lambda: release.wait(10)))))

    yield hold
    release.set()
    for pool, scan in pools:
        await scan
        pool.close()


async def _busy(engine: _Engine, held: Callable[[_Engine], None]) -> None:
    held(engine)
    # The held scan takes the one slot before its first await.
    await asyncio.sleep(0)
    assert engine.app.state.prepared_scan.busy == 1


# --- an admitted Run ---------------------------------------------------------------------------


@pytest.mark.parametrize("url4", ADMITTED.values(), ids=ADMITTED.keys())
async def test_a_start_whose_scan_finds_a_definition_is_admitted_at_its_own_index(
    world: World, tmp_path: Path, url4: str
) -> None:
    engine = _engine(world, tmp_path)
    await _ready(world, engine)

    resp = await _create(engine, _run(url4))

    assert resp.status_code == 201
    assert await _slots(world, resp.json()["id"]) == [1]
    rows = await _rows(world.conn)
    assert (rows["claim_fences"], rows["input_holds"], rows["input_bindings"]) == (1, 1, 1)
    assert engine.app.state.run_drivers.woken == 1


async def test_every_start_that_needs_it_is_read_in_one_scan_of_each(
    world: World, tmp_path: Path, scans: list[str]
) -> None:
    engine = _engine(world, tmp_path)
    await _ready(world, engine)
    prepared, ordinary = (
        ADMITTED["medxpert start of a prepared Router"],
        SCANNED["deep answer intents"],
    )
    candidates = [*_run(prepared)[:2], {"name": "gamma", "url4": ordinary}]

    resp = await _create(engine, candidates)

    assert resp.status_code == 201
    assert await _slots(world, resp.json()["id"]) == [1]
    assert scans == [prepared, ordinary]


# --- an ordinary Run ---------------------------------------------------------------------------


@pytest.mark.parametrize("url4", SCANNED.values(), ids=SCANNED.keys())
async def test_a_run_whose_scan_finds_no_site_is_registered_with_no_admission(
    world: World, tmp_path: Path, url4: str
) -> None:
    # WHY a dormant node with no authority: an ordinary Run meets neither.
    engine = _engine(world, tmp_path, store=False, grant=None)

    resp = await _create(engine, _run(url4))

    assert resp.status_code == 201
    assert set((await _rows(world.conn)).values()) == {0}
    assert engine.app.state.run_drivers.woken == 1


async def test_a_run_of_proven_ordinary_starts_is_never_scanned(
    world: World, tmp_path: Path, scans: list[str], held: Callable[[_Engine], None]
) -> None:
    engine = _engine(world, tmp_path)
    await _busy(engine, held)

    resp = await _create(engine, _run("gpt(beta)"))

    assert resp.status_code == 201
    assert scans == []


# --- refusals ----------------------------------------------------------------------------------


@pytest.mark.parametrize("url4", MISSED.values(), ids=MISSED.keys())
async def test_a_dormant_node_refuses_a_start_whose_scan_finds_a_site(
    world: World, tmp_path: Path, url4: str
) -> None:
    engine = _engine(world, tmp_path, store=False)

    _invalid(await _create(engine, _run(url4)), DORMANT_DETAIL)
    await _nothing(world, engine)


@pytest.mark.parametrize("url4", REFUSED.values(), ids=REFUSED.keys())
async def test_a_dormant_node_refuses_a_start_its_scan_cannot_read(
    world: World, tmp_path: Path, url4: str
) -> None:
    engine = _engine(world, tmp_path, store=False)

    _invalid(await _create(engine, _run(url4)), DORMANT_DETAIL)
    await _nothing(world, engine)


@pytest.mark.parametrize("url4", REFUSED.values(), ids=REFUSED.keys())
async def test_an_enabled_node_refuses_a_start_its_scan_cannot_read(
    world: World, tmp_path: Path, url4: str
) -> None:
    engine = _engine(world, tmp_path)
    await _ready(world, engine)

    _invalid(await _create(engine, _run(url4)), PREPARED_ROOT_UNREADABLE)
    await _nothing(world, engine)


@pytest.mark.parametrize("store", [True, False], ids=["enabled", "dormant"])
async def test_a_busy_scan_is_the_registrys_503_on_any_node(
    world: World, tmp_path: Path, held: Callable[[_Engine], None], store: bool
) -> None:
    engine = _engine(world, tmp_path, store=store)
    await _busy(engine, held)

    _unavailable(await _create(engine, _run(SCANNED["medxpert start of a model"])))
    await _nothing(world, engine)


# --- the client_key identity comes first -------------------------------------------------------


async def test_a_repeat_answers_its_run_before_any_scan(
    world: World, tmp_path: Path, scans: list[str], held: Callable[[_Engine], None]
) -> None:
    engine = _engine(world, tmp_path)
    await _ready(world, engine)
    candidates = _run(ADMITTED["benchmark start of a prepared Router"])
    first = await _create(engine, candidates)
    scans.clear()
    await _busy(engine, held)
    engine.app.state.prepared_inputs = None

    again = await _create(engine, candidates)

    assert (again.status_code, again.json()["id"]) == (200, first.json()["id"])
    assert scans == []


async def test_a_changed_start_is_a_409_before_any_scan(
    world: World, tmp_path: Path, scans: list[str], held: Callable[[_Engine], None]
) -> None:
    engine = _engine(world, tmp_path)
    await _ready(world, engine)
    await _create(engine, CANDIDATES)
    scans.clear()
    await _busy(engine, held)

    resp = await _create(engine, _run(UNREADABLE["a remote route"]))

    assert (resp.status_code, resp.json()["code"]) == (409, "client_key_conflict")
    assert scans == []
