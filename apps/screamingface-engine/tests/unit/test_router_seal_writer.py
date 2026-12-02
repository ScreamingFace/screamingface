from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from contextvars import copy_context

import httpx
import pytest
from frozen_copy_support import COPY, SEAL, capture_scope

from screamingface_engine.capture_outcomes import CaptureTally
from screamingface_engine.request_scope import request_scope
from screamingface_engine.world import connector
from screamingface_engine.world import router_definition_set as declarations

pytestmark = pytest.mark.asyncio

_ROUTERS = (("router_10", "sha256:" + "a" * 64), ("router_2", "sha256:" + "b" * 64))


def _client(
    monkeypatch: pytest.MonkeyPatch,
    version: str | None,
    reply: Callable[[httpx.Request], httpx.Response] | None = None,
) -> tuple[httpx.AsyncClient, list[httpx.Request]]:
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if reply is None:
            return httpx.Response(200, json={"status": "sealed"})
        return reply(request)

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handle), base_url="http://gateway.test"
    )
    monkeypatch.setattr(connector, "_gateway_client", lambda _: client)
    monkeypatch.setattr(connector, "engine_version", lambda: version)
    return client, calls


async def test_optional_binding_leaves_an_outer_lease_untouched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert declarations.current_declarations() is None
    with declarations.bind_declarations(None, terminal=True):
        assert declarations.current_declarations() is None
        assert declarations.current_manifest() is None
    live = declarations.DefinitionSet({}, _ROUTERS)
    with declarations.bind_declarations(live), declarations.bind_declarations(None):
        assert declarations.current_declarations() is live
        assert declarations.current_manifest() == _ROUTERS
    assert declarations.current_declarations() is None
    monkeypatch.setattr(declarations, "current_declarations", lambda: live)
    assert declarations.current_manifest() == _ROUTERS


@pytest.mark.parametrize("manifest", [(), _ROUTERS], ids=["empty", "routers"])
@pytest.mark.parametrize("version", [None, "2.2.0"])
async def test_seal_body_and_unversioned_manifest_refusal(
    monkeypatch: pytest.MonkeyPatch, manifest: tuple[tuple[str, str], ...], version: str | None
) -> None:
    live = declarations.DefinitionSet({}, manifest)
    client, calls = _client(monkeypatch, version)
    tally = CaptureTally(mode="capture", frozen_copy_id=COPY)
    async with client:
        with request_scope(capture_scope()), declarations.bind_declarations(live):
            tally.sealed = await connector.seal_frozen_copy(object(), COPY, live)
    if manifest and version is None:
        assert calls == []
        assert tally.attributes()["capture.partial.seal"] == 1
        return
    assert tally.status() == "complete"
    (request,) = calls
    assert (request.method, request.url.path) == ("POST", SEAL)
    expected: dict[str, object] = {"engine_version": version}
    if manifest:
        expected["routers"] = [{"binding": k, "revision": v} for k, v in manifest]
    assert (json.loads(request.content) if request.content else None) == (
        {"provenance": expected} if version else None
    )


@pytest.mark.parametrize("version", [None, "2.2.0"])
async def test_legacy_two_argument_seal_outside_a_lease(
    monkeypatch: pytest.MonkeyPatch, version: str | None
) -> None:
    client, calls = _client(monkeypatch, version)
    async with client:
        with request_scope(capture_scope()):
            assert await connector.seal_frozen_copy(object(), COPY)
    (first,) = calls
    assert (json.loads(first.content) if first.content else None) == (
        {"provenance": {"engine_version": version}} if version else None
    )


async def test_seal_refuses_equal_missing_and_revoked_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live = declarations.DefinitionSet({}, _ROUTERS)
    equal = declarations.DefinitionSet({}, _ROUTERS)
    assert live == equal and live is not equal
    client, calls = _client(monkeypatch, "2.2.0")
    async with client:
        with request_scope(capture_scope()):
            with declarations.bind_declarations(live):
                late = copy_context()
                assert not await connector.seal_frozen_copy(object(), COPY, equal)
                assert not await connector.seal_frozen_copy(object(), COPY)
            assert not await connector.seal_frozen_copy(object(), COPY, live)
            task = asyncio.create_task(
                connector.seal_frozen_copy(object(), COPY, live), context=late
            )
            assert not await task
            late_legacy = connector.seal_frozen_copy(object(), COPY)
            assert not await asyncio.create_task(late_legacy, context=late)
    assert calls == []


@pytest.mark.parametrize("ending", ["lost", "expired", "cancelled"])
async def test_uncertain_seal_sends_only_once(monkeypatch: pytest.MonkeyPatch, ending: str) -> None:
    cancelled = asyncio.CancelledError()

    def end(request: httpx.Request) -> httpx.Response:
        if ending == "lost":
            raise httpx.ReadError("reply gone", request=request)
        if ending == "cancelled":
            raise cancelled
        return httpx.Response(410)

    live = declarations.DefinitionSet({}, _ROUTERS)
    client, calls = _client(monkeypatch, "2.2.0", end)
    async with client:
        with request_scope(capture_scope()), declarations.bind_declarations(live):
            if ending == "cancelled":
                with pytest.raises(asyncio.CancelledError) as caught:
                    await connector.seal_frozen_copy(object(), COPY, live)
                assert caught.value is cancelled
            else:
                assert not await connector.seal_frozen_copy(object(), COPY, live)
    assert [request.url.path for request in calls] == [SEAL]
