"""``POST /runs`` with a Candidate that reads a prepared Router definition (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. The real ``/runs`` route, the Run registry and the prepared
input store on one PostgreSQL database; the definition is prepared through the real ``PUT``.
STORY: as an SDK caller, I register a Run whose Router reads a definition I prepared; the Run is
registered with its admission, or not at all, and a repeat of my ``client_key`` answers my Run.

INVARIANT (order): the context first, then the ``client_key`` identity (200 replay, 409 conflict),
then the dormant node, then one scan of every marked start, then the grant key, then one
transaction: the Run, its Candidates and its admission.
INVARIANT: a definitive refusal is ``422 invalid_request`` with no ``Retry-After``; an outage
before the commit is the registry's code-less ``503`` with ``Retry-After: 5``. Neither leaves a
Run, an admission row or a hold, nor wakes the drivers.
INVARIANT: a Run whose starts carry no marker is registered as before, with no admission.
INVARIANT: a slot is the marked Candidate's own index; an unmarked Candidate has none.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import KEY, open_authority, sha
from prepared_input_support import POSTGRES, SCHEMA, World, world
from pydantic import SecretStr
from router_inputs_support import JSON, head, path, put
from router_support import fixed_definition
from run_registry_support import (
    DEADLINE,
    LOST_AFTER,
    ORPHAN_GRACE,
    T0,
    Clock,
    postgres_server,
)
from test_prepared_get_scan import RUN_REFUSED
from test_prepared_root_get_start import _rows
from test_router_prepared_executor import _DEFINITION_REF, _body, _inline, _prepared
from test_runs_create_p2 import _Drivers, _Results
from test_runs_routes import ALICE, BODY, _Engine

from screamingface_engine.rest.prepared_get import PREPARED_INPUT_UNAVAILABLE
from screamingface_engine.rest.router_inputs import DORMANT_DETAIL
from screamingface_engine.router_definition import canonical
from screamingface_engine.runs.prepared_run_admission import run_fingerprint
from screamingface_engine.runs.records import CandidateStart, RunSpec
from screamingface_engine.runs.scan_pool import ScanPool
from screamingface_engine.runs.store import TortoiseRunStore
from screamingface_engine.world.gateway_endpoints import PREPARED_ROOT_UNREADABLE

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

GRANT = "prepared-input-grant-key-for-tests!!"
DEFINITION = canonical(fixed_definition())
MARKED = _inline(_body(_DEFINITION_REF))
CANDIDATES = [
    {"name": "alpha", "url4": "gpt(alpha)"},
    {"name": "beta", "url4": MARKED},
    {"name": "gamma", "url4": "gpt(gamma)"},
]
REGISTRY_DETAIL = "the Run registry could not answer; retry"


def _engine(
    world: World, tmp_path: Path, *, store: bool = True, grant: str | None = GRANT
) -> _Engine:
    engine = _Engine(None)
    state = engine.app.state
    state.run_registry = TortoiseRunStore(
        clock=Clock(),
        lost_after=LOST_AFTER,
        outcomes_survive_restart=True,
        started_at=T0,
        orphan_grace=ORPHAN_GRACE,
        default_deadline=DEADLINE,
        context=world.context,
    )
    state.run_results = _Results(tmp_path / "results")
    state.run_drivers = _Drivers()
    state.prepared_inputs = world.store() if store else None
    key = None if grant is None else SecretStr(grant)
    state.settings = state.settings.model_copy(
        update={
            "prepared_input_grant_key": key,
            "advertised_capabilities": ["router-v1", "router-placement-v1"],
        }
    )
    return engine


async def _ready(world: World, engine: _Engine) -> None:
    """The authority open under the node's key, and the definition prepared by the caller."""
    await open_authority(world.conn, key_id=KEY.key_id)
    target = path("definition", sha(DEFINITION))
    resp = await put(engine.app, target, head(JSON, **ALICE), DEFINITION)
    assert resp.status_code == 200


async def _create(
    engine: _Engine, candidates: list[dict[str, str]] = CANDIDATES, **body: Any
) -> httpx.Response:
    return await engine.create(candidates=candidates, **body)


async def _runs(world: World) -> int:
    return int(await world.conn.fetchval("SELECT count(*) FROM runs") or 0)


async def _nothing(world: World, engine: _Engine) -> None:
    """No Run, no admission row or hold, and no driver woken."""
    assert await _runs(world) == 0
    assert set((await _rows(world.conn)).values()) == {0}
    assert engine.app.state.run_drivers.woken == 0


def _refused(resp: httpx.Response, status: int, code: str | None, detail: str) -> None:
    assert (resp.status_code, resp.json().get("code"), resp.json()["detail"]) == (
        status,
        code,
        detail,
    )
    assert resp.headers["cache-control"] == "private, no-store"


def _invalid(resp: httpx.Response, detail: str) -> None:
    _refused(resp, 422, "invalid_request", detail)
    assert "retry-after" not in resp.headers


def _unavailable(resp: httpx.Response) -> None:
    _refused(resp, 503, None, REGISTRY_DETAIL)
    assert resp.headers["retry-after"] == "5"


# --- an admitted Run ---------------------------------------------------------------------------


async def test_a_marked_candidate_is_admitted_at_its_own_index_with_its_run(
    world: World, tmp_path: Path
) -> None:
    engine = _engine(world, tmp_path)
    await _ready(world, engine)

    resp = await _create(engine)

    assert resp.status_code == 201
    run_id = resp.json()["id"]
    row = await world.conn.fetchrow(
        f"SELECT admission_id, admission_kind, topic, intent_fingerprint FROM "
        f"{SCHEMA}.admission_decisions WHERE run_id = $1",
        run_id,
    )
    assert row is not None
    assert (row["admission_kind"], row["topic"]) == ("run", None)
    read = (await engine.client.get(f"/runs/{run_id}", headers=ALICE)).json()
    stored = RunSpec(
        client_key=BODY["client_key"],
        benchmark=read["benchmark"],
        case_count=read["case_count"],
        candidates=tuple(c["name"] for c in read["candidates"]),
        client_version=BODY["client_version"],
        starts=tuple(CandidateStart(**c["start"]) for c in read["candidates"]),
    )
    assert row["intent_fingerprint"] == run_fingerprint(stored)
    slots = await world.conn.fetch(
        f"SELECT slot_index FROM {SCHEMA}.admission_slots WHERE admission_id = $1",
        row["admission_id"],
    )
    assert [slot["slot_index"] for slot in slots] == [1]
    rows = await _rows(world.conn)
    assert (rows["claim_fences"], rows["input_holds"], rows["input_bindings"]) == (1, 1, 1)
    assert engine.app.state.run_drivers.woken == 1


async def test_a_run_with_no_marked_start_is_registered_with_no_admission(
    world: World, tmp_path: Path
) -> None:
    # WHY a dormant node with no authority: an ordinary Run meets neither.
    engine = _engine(world, tmp_path, store=False, grant=None)

    resp = await _create(engine, [{"name": "alpha", "url4": "gpt(alpha)"}])

    assert resp.status_code == 201
    assert set((await _rows(world.conn)).values()) == {0}


# --- the client_key identity comes first -------------------------------------------------------


async def test_a_repeat_answers_the_original_run_even_once_the_node_is_dormant(
    world: World, tmp_path: Path
) -> None:
    engine = _engine(world, tmp_path)
    await _ready(world, engine)
    first = await _create(engine)
    before = await _rows(world.conn)
    engine.app.state.prepared_inputs = None
    await world.conn.execute(f"UPDATE {SCHEMA}.authority_state SET open = false")

    again = await _create(engine, context="another context")

    assert (again.status_code, again.json()["id"]) == (200, first.json()["id"])
    assert await _rows(world.conn) == before
    assert engine.app.state.run_drivers.woken == 1


async def test_a_changed_start_is_a_409_before_any_prepared_check(
    world: World, tmp_path: Path
) -> None:
    engine = _engine(world, tmp_path)
    await _ready(world, engine)
    await _create(engine)
    engine.app.state.prepared_inputs = None
    changed = [*CANDIDATES[:2], {"name": "gamma", "url4": _prepared(_body())}]

    resp = await _create(engine, changed)

    assert (resp.status_code, resp.json()["code"]) == (409, "client_key_conflict")


# --- definitive refusals -----------------------------------------------------------------------


async def test_a_dormant_node_refuses_a_marked_start_with_a_422(
    world: World, tmp_path: Path
) -> None:
    engine = _engine(world, tmp_path, store=False)

    _invalid(await _create(engine), DORMANT_DETAIL)
    await _nothing(world, engine)


@pytest.mark.parametrize("url4", RUN_REFUSED.values(), ids=RUN_REFUSED.keys())
async def test_a_start_the_scan_refuses_is_a_422_for_the_whole_run(
    world: World, tmp_path: Path, url4: str
) -> None:
    engine = _engine(world, tmp_path)
    await _ready(world, engine)
    # WHY the readable start first: every start is scanned before any input is resolved.
    candidates = [CANDIDATES[1], {"name": "delta", "url4": url4}]

    _invalid(await _create(engine, candidates), PREPARED_ROOT_UNREADABLE)
    await _nothing(world, engine)


async def test_a_definition_the_caller_never_prepared_is_a_422_that_leaves_nothing(
    world: World, tmp_path: Path
) -> None:
    engine = _engine(world, tmp_path)
    await open_authority(world.conn, key_id=KEY.key_id)

    _invalid(await _create(engine), PREPARED_INPUT_UNAVAILABLE)
    await _nothing(world, engine)


# --- outages before the commit -----------------------------------------------------------------


async def test_no_open_authority_is_the_registrys_503_with_nothing_registered(
    world: World, tmp_path: Path
) -> None:
    engine = _engine(world, tmp_path)
    await _ready(world, engine)
    await world.conn.execute(f"UPDATE {SCHEMA}.authority_state SET open = false")

    _unavailable(await _create(engine))
    await _nothing(world, engine)


@pytest.mark.parametrize("grant", [None, "too-short"], ids=["unset", "too short"])
async def test_no_usable_grant_key_is_the_registrys_503(
    world: World, tmp_path: Path, grant: str | None
) -> None:
    engine = _engine(world, tmp_path, grant=grant)

    _unavailable(await _create(engine))
    await _nothing(world, engine)


async def test_a_busy_scan_is_the_registrys_503(world: World, tmp_path: Path) -> None:
    engine = _engine(world, tmp_path)
    pool = ScanPool(1)
    engine.app.state.prepared_scan = pool
    release = threading.Event()
    held = asyncio.ensure_future(pool.run(lambda: release.wait(10)))
    try:
        await asyncio.sleep(0)
        assert pool.busy == 1
        resp = await _create(engine)
    finally:
        release.set()
        await held
        pool.close()

    _unavailable(resp)
    await _nothing(world, engine)


async def test_a_context_store_outage_answers_before_a_dormant_refusal(
    world: World, tmp_path: Path
) -> None:
    engine = _engine(world, tmp_path, store=False)
    engine.app.state.run_results.down = True

    resp = await _create(engine, context="the Client's context")

    _refused(resp, 503, "result_store_unavailable", resp.json()["detail"])
    assert resp.headers["retry-after"] == "5"
    await _nothing(world, engine)
