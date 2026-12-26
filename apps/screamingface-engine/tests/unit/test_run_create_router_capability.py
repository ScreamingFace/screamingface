"""``POST /runs`` with a Router the Engine does not advertise (C12).

FEATURE: Router placement. The Client asks the Engine what it supports before it sends a Run; a
caller that writes its own URL4 does not. So the Engine refuses the start itself.
STORY: as an operator, I withdraw a Router capability and no new Run can start one, from any
caller, while every Run already accepted finishes and every ordinary Run is accepted as before.
INVARIANT: the refusal is the last one, after the `client_key` lookup and every answer a start gets
for its own fault, and it is given for the whole Run before anything is written.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Sequence
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from router_admission_support import BASE, MARKED_FUSION, NEITHER, ORDINARY, PLACED, UNREADABLE
from router_limit_support import REPEATED, inline, prepared, start
from run_registry_support import open_registry
from test_run_create_router_limits import _Node

from screamingface_engine.rest.router_capability import CAPABILITY_MISSING_DETAIL
from screamingface_engine.rest.router_inputs import DORMANT_DETAIL
from screamingface_engine.runs import prepared_dispatch
from screamingface_engine.runs.scan_pool import ScanPool
from screamingface_engine.world.prepared_marker import Marking, classify_root
from screamingface_engine.world.router_admission import ROUTER_START_UNREADABLE
from screamingface_engine.world.router_steps import ROUTER_ADMIT_ROUTE

pytestmark = pytest.mark.asyncio

ROOT_ONLY = ("router-v1",)
PLACEMENT = ("router-v1", "router-placement-v1")
MISSING = "engine_capability_missing"
# WHY no `$`: the lexical read proves this start ordinary, so only the capability check scans it.
SITE = f"{ROUTER_ADMIT_ROUTE}?binding=router_1&q=('hi')!'{{}}'"
LEXICAL = {
    "one site": f"(a:1.0:{SITE})!'go'",
    "a mark": MARKED_FUSION,
}
LEXICAL_REPEAT = f"(a:1.0:{SITE}, b:1.0:{SITE})!'go'"


@pytest_asyncio.fixture
async def node(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[_Node]:
    dormant = getattr(request, "param", "dormant") == "dormant"
    request.param = "sqlite"
    async for registry in open_registry(request, tmp_path):
        node = _Node(registry, monkeypatch, dormant=dormant)
        _advertise(node, ())
        yield node


CONFIGURED = pytest.mark.parametrize("node", ["configured"], indirect=True)


def _advertise(node: _Node, ids: Sequence[str]) -> None:
    state = node.engine.app.state
    state.settings = state.settings.model_copy(update={"advertised_capabilities": list(ids)})


async def _create_as(node: _Node, client_key: str, url4: str) -> httpx.Response:
    candidates = [{"name": "c0", "url4": url4}]
    return await node.engine.create(client_key=client_key, candidates=candidates)


async def _refused(node: _Node, resp: httpx.Response) -> None:
    await node.refused(resp, MISSING, CAPABILITY_MISSING_DETAIL)


# --- what each start needs ----------------------------------------------------------------------


@pytest.mark.parametrize("url4", BASE.values(), ids=BASE.keys())
async def test_a_root_router_needs_router_v1(node: _Node, url4: str) -> None:
    await _refused(node, await node.create(url4))

    _advertise(node, ROOT_ONLY)

    assert await node.registered(await node.create(url4)) == {}


@pytest.mark.parametrize("url4", PLACED.values(), ids=PLACED.keys())
async def test_a_placed_router_or_a_mark_needs_placement_too(node: _Node, url4: str) -> None:
    await _refused(node, await node.create(url4))
    _advertise(node, ROOT_ONLY)
    await _refused(node, await node.create(url4))

    _advertise(node, PLACEMENT)

    assert await node.registered(await node.create(url4)) == {}


@pytest.mark.parametrize("url4", NEITHER.values(), ids=NEITHER.keys())
async def test_a_start_that_only_quotes_a_router_needs_nothing(node: _Node, url4: str) -> None:
    assert await node.registered(await node.create(url4)) == {}


@pytest.mark.parametrize("url4", LEXICAL.values(), ids=LEXICAL.keys())
async def test_a_start_the_lexical_read_calls_ordinary_is_checked_too(
    node: _Node, url4: str
) -> None:
    assert classify_root(url4) is Marking.ORDINARY

    await _refused(node, await node.create(url4))


async def test_one_refused_candidate_refuses_the_whole_run(node: _Node) -> None:
    _advertise(node, ROOT_ONLY)

    await _refused(node, await node.create(ORDINARY, PLACED["Fusion member"], BASE["root"]))
    await _refused(node, await node.create(BASE["root"], ORDINARY, PLACED["Fusion member"]))


# --- the order of the refusals ------------------------------------------------------------------


@pytest.mark.parametrize("url4", [*REPEATED.values(), LEXICAL_REPEAT], ids=[*REPEATED, "lexical"])
async def test_a_router_limit_is_named_before_the_capability(node: _Node, url4: str) -> None:
    await node.refused_by_name(await node.create(url4))


async def test_the_limit_is_named_beside_a_start_that_lacks_the_capability(node: _Node) -> None:
    await node.refused_by_name(await node.create(BASE["root"], LEXICAL_REPEAT))


async def test_a_dormant_node_names_its_missing_inputs_first(node: _Node) -> None:
    url4 = start([prepared("router_1")])

    await node.refused(await node.create(BASE["root"], url4), "invalid_request", DORMANT_DETAIL)


@pytest.mark.parametrize("ids", [(), PLACEMENT], ids=["none", "placement"])
@pytest.mark.parametrize("url4", UNREADABLE.values(), ids=UNREADABLE.keys())
async def test_an_unreadable_router_start_is_invalid_whatever_is_advertised(
    node: _Node, url4: str, ids: tuple[str, ...]
) -> None:
    _advertise(node, ids)

    resp = await node.create(url4)

    assert (resp.status_code, resp.json()["code"]) == (422, "invalid_request")
    assert await node.runs() == 0


async def test_an_unreadable_start_the_lexical_read_calls_ordinary_names_no_prepared_input(
    node: _Node,
) -> None:
    url4 = f"{ROUTER_ADMIT_ROUTE}?binding=router_1&x=1&q=('hi')!'{{}}'"
    assert classify_root(url4) is Marking.ORDINARY

    await node.refused(await node.create(url4), "invalid_request", ROUTER_START_UNREADABLE)


@CONFIGURED
async def test_a_prepared_start_is_refused_before_any_input_is_read(node: _Node) -> None:
    await _refused(node, await node.create(start([prepared("router_1")])))


@CONFIGURED
async def test_a_prepared_start_is_admitted_with_its_capability(node: _Node) -> None:
    _advertise(node, PLACEMENT)

    resp = await node.create(start([prepared("router_1")]), ORDINARY)

    assert await node.registered(resp) == {0: ["router_1"]}


@pytest.mark.parametrize("url4", LEXICAL.values(), ids=LEXICAL.keys())
async def test_a_busy_scan_is_an_outage_never_a_start_with_no_router(
    node: _Node, url4: str
) -> None:
    release, pool = threading.Event(), ScanPool(1)
    node.engine.app.state.prepared_scan = pool
    held = asyncio.ensure_future(pool.run(lambda: release.wait(10)))
    await asyncio.sleep(0)
    try:
        resp = await node.create(url4)
        ordinary = await _create_as(node, "ordinary-key", ORDINARY)
    finally:
        release.set()
        await held
        pool.close()

    assert (resp.status_code, resp.json().get("code")) == (503, None)
    assert resp.headers["retry-after"] == "5"
    assert ordinary.status_code == 201


# --- withdrawal ---------------------------------------------------------------------------------


@pytest.mark.parametrize("url4", [BASE["root"], PLACED["Fusion member"], MARKED_FUSION])
async def test_an_accepted_run_survives_the_withdrawal(node: _Node, url4: str) -> None:
    _advertise(node, PLACEMENT)
    first = await node.create(url4)
    assert first.status_code == 201

    _advertise(node, ())
    again = await node.create(url4)
    changed = await node.create(PLACED["two Routers"])
    fresh = await _create_as(node, "another-key", url4)
    ordinary = await _create_as(node, "ordinary-key", ORDINARY)

    assert (again.status_code, again.json()["id"]) == (200, first.json()["id"])
    assert (changed.status_code, changed.json()["code"]) == (409, "client_key_conflict")
    assert (fresh.status_code, fresh.json()["code"]) == (422, MISSING)
    assert ordinary.status_code == 201


async def test_a_driver_starts_an_accepted_candidate_with_no_capability_check() -> None:
    # INVARIANT: a Run accepted before a withdrawal drains, so its driver reads no capability.
    assert await prepared_dispatch.prepared_start(PLACED["Fusion member"]) is False
    assert await prepared_dispatch.prepared_start(start([inline("router_1")])) is False


async def test_withdrawing_placement_keeps_the_root_router(node: _Node) -> None:
    _advertise(node, ROOT_ONLY)

    await _refused(node, await node.create(PLACED["two Routers"]))
    assert await node.registered(await node.create(BASE["root"])) == {}


async def test_the_openapi_names_the_capability_refusal(node: _Node) -> None:
    operation = node.engine.app.openapi()["paths"]["/runs"]["post"]

    assert f"`{MISSING}`" in operation["responses"]["422"]["description"]
