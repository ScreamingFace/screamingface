"""The SyftHub route in each gateway world (plan U1 SR-6, SR-24, PD14).

FEATURE: the `/syfthub` route is installed in every gateway world, also when no Space origin is
configured, so a call explains itself (`syfthub_unconfigured`). The world builds its SyftHub HTTP
client only when the Space origin is set, and it closes that client in `aclose`.
INVARIANT defended: the route is never a direct mount, a declared model at the route fails the
world build, and the world closes its SyftHub client.
"""

from __future__ import annotations

import tomllib
from collections.abc import Callable
from dataclasses import replace

import httpx
import pytest
from syfthub.testing import FakeHub

from screamingface_engine import job_env
from screamingface_engine.request_scope import RequestScope, request_scope
from screamingface_engine.source_credentials import SYFTHUB_ROUTE
from screamingface_engine.world.config import (
    ModelSpec,
    SyftHubSettings,
    WorldConfig,
    WorldConfigError,
    parse_config,
)
from screamingface_engine.world.connector import AigatewayConfig, build_aigateway_world
from screamingface_engine.world.factory import build_world, direct_mount_paths
from screamingface_engine.world.models.registry import EMPTY_MODEL_WORLD
from url4.peer.server import Url4Node

TOKEN = "syfthub-pat-SECRET-7f3a"
SPACE = "https://alice.space.test"
_AIGATEWAY = '[aigateway]\ndefault_route = "/m"\nmodels = ["m"]\n'


def _config(env: dict[str, str], toml: str = _AIGATEWAY) -> WorldConfig:
    return parse_config(tomllib.loads(toml), env, registry=EMPTY_MODEL_WORLD)


def _gateway() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(500)),
        base_url="http://aigateway.test",
    )


class _ClosingTransport(httpx.MockTransport):
    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        super().__init__(handler)
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
@pytest.mark.parametrize("env", [{}, {job_env.SYFTHUB_SPACE_URL: SPACE}])
async def test_the_route_is_installed_and_is_not_a_direct_mount(env: dict[str, str]) -> None:
    """SR-6: the route is installed with or without a Space origin, and it is not a direct mount."""
    async with _gateway() as client:
        node, aclose = await build_world(env={}, config=_config(env), client=client)
        assert aclose is not None
        try:
            assert isinstance(node, Url4Node)
            assert SYFTHUB_ROUTE in node.processor_routes()
            assert SYFTHUB_ROUTE not in direct_mount_paths(node)
        finally:
            await aclose()


@pytest.mark.asyncio
async def test_a_declared_model_at_the_syfthub_route_fails_the_world_build() -> None:
    """SR-6: a declared model at the route fails the world build."""
    config = _config({}, '[aigateway]\ndefault_route = "/m"\nmodels = ["m", "syfthub"]\n')
    async with _gateway() as client:
        with pytest.raises(WorldConfigError):
            await build_world(env={}, config=config, client=client)


@pytest.mark.asyncio
async def test_the_world_builds_the_client_only_when_the_space_is_set() -> None:
    """PD14: the world builds the SyftHub client only when the Space origin is set."""
    cfg = AigatewayConfig(models=(ModelSpec(id="m"),), default_model="m")
    async with _gateway() as gateway:
        world = await build_aigateway_world(cfg, client=gateway)
        assert world.syfthub_client is None
        await world.aclose()

        spaced = replace(cfg, syfthub=SyftHubSettings(hub_url="https://hub.test", space_url=SPACE))
        world = await build_aigateway_world(spaced, client=gateway)
        assert world.syfthub_client is not None
        await world.aclose()


@pytest.mark.asyncio
async def test_the_world_closes_its_syfthub_client() -> None:
    """SR-24: the world closes its SyftHub client in aclose."""
    cfg = AigatewayConfig(
        models=(ModelSpec(id="m"),),
        default_model="m",
        syfthub=SyftHubSettings(hub_url="https://hub.test", space_url=SPACE),
    )
    transport = _ClosingTransport(lambda _r: httpx.Response(200))
    async with _gateway() as gateway:
        world = await build_aigateway_world(cfg, client=gateway, syfthub_transport=transport)
        client = world.syfthub_client
        assert client is not None
        await world.aclose()
        assert client.is_closed
        assert transport.closed


@pytest.mark.asyncio
async def test_a_route_call_through_the_world_returns_the_documents() -> None:
    """SR-6: a route call through the built world returns the Space documents."""
    fake = FakeHub()
    fake.add_source("alice", "notes")
    fake.space("alice").reply(
        "notes",
        documents=[{"content": "High text", "score": 0.9, "metadata": {"title": "High"}}],
    )
    config = _config({job_env.SYFTHUB_URL: fake.url, job_env.SYFTHUB_SPACE_URL: SPACE})
    async with _gateway() as client:
        node, aclose = await build_world(
            env={},
            config=config,
            client=client,
            syfthub_transport=httpx.MockTransport(fake.handle),
        )
        assert aclose is not None
        try:
            assert isinstance(node, Url4Node)
            scope = RequestScope(origin="run", source_credentials={"hub.test": TOKEN})
            with request_scope(scope):
                result = await node.evaluate("/syfthub(alice/notes)!'what happened';limit=2")
            assert result.text == "[1] (alice/notes) High\nHigh text"
            bodies = [c.json_body for c in fake.calls if c.path.endswith("/query")]
            assert bodies
            assert bodies[0]["limit"] == 2
            assert bodies[0]["messages"] == "what happened"
        finally:
            await aclose()


@pytest.mark.asyncio
async def test_the_world_closes_its_syfthub_client_when_an_earlier_close_fails() -> None:
    """Review round of 2026-12-15: a failed close of the gateway client (a cancel at shutdown,
    for example) must not leave the SyftHub client open."""

    class _FailingClose(httpx.AsyncClient):
        async def aclose(self) -> None:
            raise RuntimeError("the gateway close failed")

    cfg = AigatewayConfig(
        models=(ModelSpec(id="m"),),
        default_model="m",
        syfthub=SyftHubSettings(hub_url="https://hub.test", space_url=SPACE),
    )
    transport = _ClosingTransport(lambda _r: httpx.Response(200))
    gateway = _FailingClose(base_url="http://aigateway.test")
    built = await build_aigateway_world(cfg, client=gateway, syfthub_transport=transport)
    world = replace(built, _owns_client=True)  # the world closes a gateway client that it owns

    with pytest.raises(RuntimeError, match="the gateway close failed"):
        await world.aclose()

    assert world.syfthub_client is not None
    assert world.syfthub_client.is_closed
    assert transport.closed
