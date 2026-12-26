"""``POST /runs`` with a Candidate start whose Router declarations break the run's limits (C9, C16).

FEATURE: Router Recipe extension. One start declares at most 256 literal Router sites, and each
binding once. The registration scan counts the same sites the run counts before it schedules.
STORY: as an API caller that builds its own URL4, a start with a repeated Router or one Router too
many is refused by name when I register the Run, not as a start the Engine could not read.
INVARIANT: the refusal comes first, on a node with a prepared input store and on one without: no
Run is registered, no prepared input is read, no Candidate is started and no driver is woken.
INVARIANT: only those two are named. Every other start the scan refuses, a valid prepared start on
a node with no store, and a busy scan keep the answers they had.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from pydantic import SecretStr
from router_limit_support import (
    LIMITED,
    REPEATED,
    admit,
    inline,
    names,
    prepared,
    start,
)
from run_registry_support import Registry, open_registry
from test_runs_create_p2 import _Drivers
from test_runs_routes import ALICE, _Engine
from tortoise.transactions import in_transaction

from screamingface_engine.rest import prepared_runs
from screamingface_engine.rest.router_inputs import DORMANT_DETAIL
from screamingface_engine.runs.db import CONNECTION
from screamingface_engine.runs.prepared_run_admission import RunAdmission
from screamingface_engine.runs.registry import WriteRun
from screamingface_engine.runs.scan_pool import ScanPool
from screamingface_engine.world.gateway_endpoints import PREPARED_ROOT_UNREADABLE
from url4.wire.subrequest import quote_prompt as quote

pytestmark = pytest.mark.asyncio

GRANT = "prepared-input-grant-key-for-tests!!"
LIMITS_DETAIL = "a Candidate start declares one Router binding twice, or more than 256 Routers"
# WHY marked: a claim that names a prepared definition of another binding is still a marker.
BROKEN_CLAIM = start([("router_2", prepared("router_1")[1])])
UNRELATED = {
    "runtime intent": start([], f"late:0.0:{admit('router_1', '$question')}"),
    "raw dollar": start([("router_1", '{"schema":"$question"}')]),
    "broken claim": BROKEN_CLAIM,
}
"""Starts the scan refuses for another reason than the two limits."""


class _UntouchedStore:
    """A configured prepared input store that records any use of it."""

    def __init__(self) -> None:
        self.used: list[str] = []

    def __getattr__(self, name: str) -> object:
        self.used.append(name)
        raise AttributeError(name)


class _Node:
    """An App on a real SQLite Run registry, with a prepared input store unless ``dormant``."""

    def __init__(
        self, registry: Registry, monkeypatch: pytest.MonkeyPatch, *, dormant: bool
    ) -> None:
        self.store = _UntouchedStore()
        self.drivers = _Drivers()
        self.admitted: list[RunAdmission] = []
        self.engine = _Engine(registry)
        state = self.engine.app.state
        state.prepared_inputs = None if dormant else self.store
        state.run_drivers = self.drivers
        state.settings = state.settings.model_copy(
            update={
                "prepared_input_grant_key": SecretStr(GRANT),
                "advertised_capabilities": ["router-v1", "router-placement-v1"],
            }
        )
        monkeypatch.setattr(prepared_runs, "register_admitted", self._admit)

    async def _admit(
        self, _store: object, _key_id: str, admission: RunAdmission, write: WriteRun
    ) -> None:
        # WHY a stand-in: the admission rows need PostgreSQL; the Run itself is written for real.
        self.admitted.append(admission)
        async with in_transaction(CONNECTION) as conn:
            await write(conn)

    async def create(self, *starts: str) -> httpx.Response:
        """Register one Run with one Candidate per start."""
        return await self.engine.create(
            candidates=[{"name": f"c{n}", "url4": url4} for n, url4 in enumerate(starts)]
        )

    async def runs(self) -> int:
        listed = await self.engine.client.get("/runs", headers=ALICE)
        assert listed.status_code == 200
        return len(listed.json()["runs"])

    async def refused(self, resp: httpx.Response, code: str, detail: str) -> None:
        """One definitive answer, and nothing registered, read, started or woken."""
        assert await self.runs() == 0
        assert self.admitted == []
        assert self.store.used == []
        assert self.engine.runner.scheduled == []
        assert self.drivers.woken == 0
        body = resp.json()
        assert (resp.status_code, body.get("code"), body["detail"]) == (422, code, detail)
        assert "retry-after" not in resp.headers
        assert resp.headers["cache-control"] == "private, no-store"

    async def refused_by_name(self, resp: httpx.Response) -> None:
        await self.refused(resp, "router_definition_invalid", LIMITS_DETAIL)

    async def registered(self, resp: httpx.Response) -> dict[int, list[str]]:
        """The bindings admitted with the Run, by Candidate index."""
        assert resp.status_code == 201, resp.text
        assert await self.runs() == 1
        assert self.store.used == []
        slots = [slot for admission in self.admitted for slot in admission.slots]
        return {slot.index: sorted(source.binding for source in slot.sources) for slot in slots}


@pytest_asyncio.fixture
async def node(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[_Node]:
    dormant = request.param == "dormant"
    request.param = "sqlite"
    async for registry in open_registry(request, tmp_path):
        yield _Node(registry, monkeypatch, dormant=dormant)


CONFIGURED = pytest.mark.parametrize("node", ["configured"], indirect=True)
DORMANT = pytest.mark.parametrize("node", ["dormant"], indirect=True)
EITHER = pytest.mark.parametrize("node", ["configured", "dormant"], indirect=True)


# --- refused by name ---------------------------------------------------------------------------


@EITHER
@pytest.mark.parametrize("url4", LIMITED.values(), ids=LIMITED.keys())
async def test_a_start_over_a_router_limit_is_refused_by_name(node: _Node, url4: str) -> None:
    await node.refused_by_name(await node.create(url4))


@EITHER
@pytest.mark.parametrize("beside", ["gpt(alpha)", start([prepared("router_1")]), BROKEN_CLAIM])
async def test_the_limit_is_named_whatever_the_other_candidates_hold(
    node: _Node, beside: str
) -> None:
    await node.refused_by_name(await node.create(beside, REPEATED["prepared"]))


_BROKEN = ("router_2", prepared("router_1")[1])
_TWICE = [prepared("router_1"), prepared("router_1")]
# WHY (C9): a static site whose claim is broken still counts, so where it stands changes nothing.
MIXED = {
    "broken claim last": start([*_TWICE, _BROKEN]),
    "broken claim first": start([_BROKEN, *_TWICE]),
    "broken claim between": start([_TWICE[0], _BROKEN, _TWICE[1]]),
    "broken claim is the repeat": start([_BROKEN, prepared("router_2")]),
    "broken claim among 257": start([_BROKEN, *(prepared(f"router_{n}") for n in range(3, 259))]),
}


@EITHER
@pytest.mark.parametrize("url4", MIXED.values(), ids=MIXED.keys())
async def test_a_limit_is_named_wherever_a_broken_claim_stands(node: _Node, url4: str) -> None:
    await node.refused_by_name(await node.create(url4))


@CONFIGURED
async def test_the_openapi_names_the_limit_refusal(node: _Node) -> None:
    operation = node.engine.app.openapi()["paths"]["/runs"]["post"]

    assert "`router_definition_invalid`" in operation["responses"]["422"]["description"]


# --- what stays as it was ----------------------------------------------------------------------


# WHY (C9): neither site is definition-static, so the set is unreadable before any count.
NOT_STATIC = {
    "runtime intent": start(_TWICE, f"late:0.0:{admit('router_2', '$question')}"),
    "raw dollar": start([*_TWICE, ("router_2", '{"schema":"$question"}')]),
}


@EITHER
@pytest.mark.parametrize("url4", NOT_STATIC.values(), ids=NOT_STATIC.keys())
async def test_a_repeat_beside_a_site_that_is_not_static_is_unreadable(
    node: _Node, request: pytest.FixtureRequest, url4: str
) -> None:
    dormant = "dormant" in request.node.callspec.id
    detail = DORMANT_DETAIL if dormant else PREPARED_ROOT_UNREADABLE
    await node.refused(await node.create(url4), "invalid_request", detail)


@CONFIGURED
@pytest.mark.parametrize("url4", UNRELATED.values(), ids=UNRELATED.keys())
async def test_another_refused_start_keeps_the_unreadable_answer(node: _Node, url4: str) -> None:
    await node.refused(await node.create(url4), "invalid_request", PREPARED_ROOT_UNREADABLE)


@DORMANT
@pytest.mark.parametrize(
    "url4",
    [start([prepared("router_1")]), *UNRELATED.values()],
    ids=["valid", *UNRELATED],
)
async def test_a_node_with_no_store_keeps_its_own_refusal(node: _Node, url4: str) -> None:
    await node.refused(await node.create(url4), "invalid_request", DORMANT_DETAIL)


@EITHER
async def test_a_busy_scan_names_no_limit(node: _Node, request: pytest.FixtureRequest) -> None:
    release, pool = threading.Event(), ScanPool(1)
    node.engine.app.state.prepared_scan = pool
    held = asyncio.ensure_future(pool.run(lambda: release.wait(10)))
    # The held scan takes the one slot before its first await.
    await asyncio.sleep(0)
    try:
        resp = await node.create(REPEATED["prepared"])
    finally:
        release.set()
        await held
        pool.close()

    if "dormant" in request.node.callspec.id:
        await node.refused(resp, "invalid_request", DORMANT_DETAIL)
    else:
        assert (resp.status_code, resp.json().get("code")) == (503, None)
        assert resp.headers["retry-after"] == "5"
        assert await node.runs() == 0


# --- within the limits -------------------------------------------------------------------------


@EITHER
async def test_256_inline_routers_register_with_no_admission(node: _Node) -> None:
    resp = await node.create(start([inline(name) for name in names(256)]))

    assert await node.registered(resp) == {}


@CONFIGURED
async def test_256_prepared_routers_are_admitted_with_every_binding(node: _Node) -> None:
    resp = await node.create(start([prepared(name) for name in names(256)]))

    assert await node.registered(resp) == {0: sorted(names(256))}


@CONFIGURED
async def test_each_candidate_start_has_its_own_limits(node: _Node) -> None:
    # WHY 129 twice: 258 sites in one Run, with every binding in both starts.
    one = start([prepared(name) for name in names(129)])

    resp = await node.create(one, one)

    assert await node.registered(resp) == {0: sorted(names(129)), 1: sorted(names(129))}


@CONFIGURED
async def test_a_site_counts_once_however_often_it_is_read(node: _Node) -> None:
    sites = [prepared(name) for name in names(255)]
    binding, intent = prepared("router_256")
    row = f"(row:0.0:{admit(binding, quote(intent))})!'$row'"
    aliases = [f"alias_{n}:0.0:/v1($site_0)!'again'" for n in range(3)]

    resp = await node.create(
        start(sites, *aliases, "items:0.0:'[1,2,3]'", f"rows:0.0:$items*({row})!'$1'")
    )

    assert await node.registered(resp) == {0: sorted(names(256))}
