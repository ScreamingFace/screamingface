"""E6-B replay comparison against the real exact8 declaration lease."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field

import httpx
import pytest

from screamingface_engine.capture_outcomes import REPLAY_MISS
from screamingface_engine.world import (
    connector,
    gateway_endpoints,
    gateway_transport,
    router_replay_manifest,
)
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.router_definition_set import (
    CallObservation,
    DefinitionSet,
    bind_declarations,
    current_manifest,
    freeze_declarations,
)
from screamingface_engine.world.router_steps import ROUTER_ADMIT_ROUTE

pytestmark = pytest.mark.asyncio


def _intent(definition: object) -> str:
    return json.dumps({"definition": definition}, separators=(",", ":"), ensure_ascii=True)


def _declarations(definition: object, *, binding: str = "router_1") -> DefinitionSet:
    intent = _intent(definition)
    return freeze_declarations(
        (
            CallObservation(
                site=(("dep", binding),),
                path=ROUTER_ADMIT_ROUTE,
                params=(("binding", binding),),
                final_intent=intent,
                raw_intent=intent,
                has_raw_dollar=False,
                dispatch_kind="local_expression",
                dynamic=False,
            ),
        )
    )


def _payload(manifest: tuple[tuple[str, str], ...]) -> dict[str, object]:
    return {
        "engine_version": None,
        "routers": [{"binding": binding, "revision": revision} for binding, revision in manifest],
    }


@dataclass
class _Gateway:
    payloads: dict[str, object]
    parked: asyncio.Event | None = None
    requests: list[str] = field(default_factory=list)

    async def get(self, path: str, *, headers: dict[str, str]) -> httpx.Response:
        assert headers == {"X-Identity": "scope"}
        self.requests.append(path)
        if self.parked is not None:
            await self.parked.wait()
        return httpx.Response(200, json=self.payloads[path])


def _install(monkeypatch: pytest.MonkeyPatch, gateway: _Gateway) -> None:
    monkeypatch.setattr(connector, "_gateway_client", lambda node: gateway)
    monkeypatch.setattr(router_replay_manifest, "current_scope", lambda: "scope")
    monkeypatch.setattr(gateway_transport, "_headers", lambda scope: {"X-Identity": str(scope)})


async def test_run_declarations_keeps_direct_and_non_text_runs_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def inspect(expression: str, *, chat: bool) -> DefinitionSet:
        pytest.fail(f"inspected a run with no declarations: {expression!r}, chat={chat}")

    monkeypatch.setattr(gateway_endpoints, "inspect_router_declarations", inspect)

    assert gateway_endpoints.run_declarations("/model", "direct") is None
    assert gateway_endpoints.run_declarations(object(), "chat") is None


async def test_run_declarations_delegates_the_exact_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    declarations = _declarations({"v": 1})
    seen: list[tuple[str, bool]] = []

    def inspect(expression: str, *, chat: bool) -> DefinitionSet:
        seen.append((expression, chat))
        return declarations

    monkeypatch.setattr(gateway_endpoints, "inspect_router_declarations", inspect)

    assert gateway_endpoints.run_declarations("/recipe", "chat") is declarations
    assert seen == [("/recipe", True)]


async def test_run_declarations_keeps_the_typed_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    refusal = RunnerRequestError("fixed", code="definition_bad", permanent=True)

    def inspect(expression: str, *, chat: bool) -> DefinitionSet:
        raise refusal

    monkeypatch.setattr(gateway_endpoints, "inspect_router_declarations", inspect)

    with pytest.raises(gateway_transport.ResolutionError) as caught:
        gateway_endpoints.run_declarations("/recipe", "benchmark")
    assert (str(caught.value), caught.value.code, caught.value.permanent) == (
        "fixed",
        "definition_bad",
        True,
    )
    assert caught.value.__cause__ is None


async def test_real_lease_supplies_the_current_lexical_manifest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = _declarations({"v": 2}, binding="router_2")
    second = _declarations({"v": 10}, binding="router_10")
    combined = DefinitionSet(
        {**first.by_binding, **second.by_binding},
        tuple(sorted((*first.manifest, *second.manifest))),
    )
    path = "/v1/frozen-copies/copy/provenance"
    gateway = _Gateway({path: _payload(combined.manifest)})
    _install(monkeypatch, gateway)

    with bind_declarations(combined):
        assert current_manifest() == combined.manifest
        await router_replay_manifest.check_replay_manifest(object(), "copy")

    assert [row[0] for row in combined.manifest] == ["router_10", "router_2"]
    assert gateway.requests == [path]
    assert current_manifest() is None


@pytest.mark.parametrize(
    ("captured", "live", "matches"),
    [
        ({"a": 1, "b": 2}, {"b": 2, "a": 1}, True),
        ({"v": [1, 2]}, {"v": [2, 1]}, False),
        ({"v": True}, {"v": 1}, False),
        ({"v": 1}, {"v": 1.0}, False),
        ({"v": 0.0}, {"v": -0.0}, False),
        ({"policy": {"select": "one"}}, {"policy": {"select": "all"}}, False),
    ],
)
async def test_production_c3_bytes_decide_exact_identity(
    monkeypatch: pytest.MonkeyPatch, captured: object, live: object, matches: bool
) -> None:
    captured_set, live_set = _declarations(captured), _declarations(live)
    path = "/v1/frozen-copies/copy/provenance"
    gateway = _Gateway({path: _payload(captured_set.manifest)})
    _install(monkeypatch, gateway)

    with bind_declarations(live_set):
        if matches:
            await router_replay_manifest.check_replay_manifest(object(), "copy")
        else:
            with pytest.raises(gateway_transport.ResolutionError) as caught:
                await router_replay_manifest.check_replay_manifest(object(), "copy")
            assert (caught.value.code, str(caught.value)) == (
                REPLAY_MISS,
                "the frozen copy was captured with different Router definitions",
            )


async def test_concurrent_leases_never_share_expected_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    one, two = _declarations({"v": 1}), _declarations({"v": 2})
    paths: dict[str, object] = {
        "/v1/frozen-copies/one/provenance": _payload(one.manifest),
        "/v1/frozen-copies/two/provenance": _payload(two.manifest),
    }
    gateway = _Gateway(paths)
    _install(monkeypatch, gateway)

    async def check(declarations: DefinitionSet, copy_id: str) -> None:
        with bind_declarations(declarations):
            await router_replay_manifest.check_replay_manifest(object(), copy_id)

    await asyncio.gather(check(one, "one"), check(two, "two"))
    assert sorted(gateway.requests) == sorted(paths)


async def test_cancelled_get_propagates_and_lease_revokes(monkeypatch: pytest.MonkeyPatch) -> None:
    declarations = _declarations({"v": 1})
    parked = asyncio.Event()
    gateway = _Gateway(
        {"/v1/frozen-copies/copy/provenance": _payload(declarations.manifest)}, parked
    )
    _install(monkeypatch, gateway)

    with pytest.raises(asyncio.CancelledError):
        with bind_declarations(declarations):
            task = asyncio.create_task(
                router_replay_manifest.check_replay_manifest(object(), "copy")
            )
            await asyncio.sleep(0)
            task.cancel()
            await task

    assert current_manifest() is None and len(gateway.requests) == 1


async def test_refusal_prevents_every_later_effect(monkeypatch: pytest.MonkeyPatch) -> None:
    live, captured = _declarations({"v": 1}), _declarations({"v": 2})
    path = "/v1/frozen-copies/copy/provenance"
    gateway = _Gateway({path: _payload(captured.manifest)})
    _install(monkeypatch, gateway)
    effects: list[str] = []

    async def integration_seam() -> None:
        await router_replay_manifest.check_replay_manifest(object(), "copy")
        effects.extend(("provider", "file", "c5"))

    with bind_declarations(live), pytest.raises(gateway_transport.ResolutionError):
        await integration_seam()

    assert effects == [] and gateway.requests == [path]


async def test_no_lease_and_intent_only_lease_preserve_legacy_zero_get(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = _Gateway({})
    _install(monkeypatch, gateway)

    await router_replay_manifest.check_replay_manifest(object(), "direct")
    intent_only = _declarations("not a Router definition")
    with bind_declarations(intent_only):
        assert current_manifest() == ()
        await router_replay_manifest.check_replay_manifest(object(), "intent")

    assert gateway.requests == []


async def test_module_keeps_no_reference_after_a_lease() -> None:
    declarations = _declarations({"v": 1})
    with bind_declarations(declarations):
        assert current_manifest() == declarations.manifest
    assert current_manifest() is None
    assert not any(value is declarations for value in vars(router_replay_manifest).values())
