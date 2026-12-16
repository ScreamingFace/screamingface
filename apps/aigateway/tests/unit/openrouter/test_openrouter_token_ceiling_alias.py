"""OME-2186: the GPT-5 mini catalog row names its token ceiling ``max_completion_tokens``.

FEATURE: OpenRouter per-model evidence (OME-629) for ``openrouter/openai/gpt-5-mini``.
STORY: as an SDK user who sets ``max_tokens`` on ``openrouter/openai/gpt-5-mini``, my run is
not refused before it starts just because the catalog row spells the same ceiling
``max_completion_tokens``.

INVARIANT: the reading is limited to the one upstream id whose OpenRouter endpoint was seen to
accept ``max_tokens`` under strict routing. Another row that lists only the new spelling keeps
its closed-world ``unsupported`` verdict; nothing is inferred from a provider label or an id
prefix.
INVARIANT: evidence only. Rules, gateway status, dispatch, the ``max_tokens`` wire spelling,
strict routing and the global cache key are the same under every catalog shape; the public
``max_completion_tokens`` row stays disabled with its own verdict.
"""

from __future__ import annotations

import inspect
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from aigateway.core.cache_ports import CacheBypass
from aigateway.core.chat_parameters import ProviderDiscoverySnapshot
from aigateway.core.discovery_runtime import DiscoveryRuntime
from aigateway.core.model_parameter_contract import build_model_parameter_document
from aigateway.core.parameter_discovery import (
    DiscoveryHttpClient,
    DiscoveryLimits,
    RawResponse,
)
from aigateway.core.parameter_discovery_cache import CacheLimits, ObservationCache
from aigateway.core.request_cache.global_keys import build_global_cache_key
from aigateway.plugins.openrouter_provider import plugin as openrouter_plugin_module
from aigateway.plugins.openrouter_provider.discovery import (
    MODEL_SOURCE,
    MODELS_URL,
    OPENAPI_URL,
    SNAPSHOT_SOURCE_REVISION,
    parse_model_catalog_observations,
)
from aigateway.plugins.openrouter_provider.plugin import OpenRouterProviderPlugin
from aigateway.plugins.openrouter_provider.settings import OpenRouterPluginSettings

_MINI = "openai/gpt-5-mini"
_GPT55 = "openai/gpt-5.5"
_NEIGHBOUR = "openai/gpt-4o"
_MINI_ROUTE = f"openrouter/{_MINI}"
# The reading this change replaces, spelled out so the move stays visible here.
_PREVIOUS_REVISION = "openrouter:models+openapi:bounded-source-pair-2026-07"
_COMMON = ["seed", "tools", "tool_choice", "response_format"]
_TOKEN_SETS: dict[str, list[str]] = {
    "old_only": ["max_tokens"],
    "new_only": ["max_completion_tokens"],
    "both": ["max_tokens", "max_completion_tokens"],
    "neither": [],
}
# Keeps both spellings and temperature in the document's vocabulary, so an omission in
# another row is a closed-world verdict rather than silence.
_NEIGHBOUR_ROW: dict[str, Any] = {
    "id": _NEIGHBOUR,
    "supported_parameters": ["max_tokens", "max_completion_tokens", "temperature", *_COMMON],
}
_OPENAPI: dict[str, Any] = {
    "components": {
        "schemas": {
            "ChatRequest": {
                "properties": {
                    "max_tokens": {"type": ["integer", "null"]},
                    "max_completion_tokens": {"type": "integer"},
                    "temperature": {"type": "number"},
                }
            }
        }
    }
}
_KEY = "sk-or-v1-ome2186-synthetic"
_STRICT = {"require_parameters": True}
_MESSAGES: list[Any] = [{"role": "user", "content": "hi"}]


def _catalog(variant: str) -> dict[str, Any]:
    """gpt-5-mini carries ``variant``'s spellings; gpt-5.5 lists only the new one."""
    return {
        "data": [
            {"id": _MINI, "supported_parameters": [*_TOKEN_SETS[variant], *_COMMON]},
            {"id": _GPT55, "supported_parameters": ["max_completion_tokens", *_COMMON]},
            _NEIGHBOUR_ROW,
        ]
    }


def _verdicts(document: object, upstream: str) -> dict[str, tuple[str, str]]:
    observed = parse_model_catalog_observations(document, upstream_model_id=upstream)
    return {o.request_path: (o.support, o.source) for o in observed}


class _FixtureClient(DiscoveryHttpClient):
    """Serves the two fixed public documents in process; records every URL asked for."""

    def __init__(self, catalog: object) -> None:
        self.catalog = catalog
        self.calls: list[str] = []

    async def get(self, url: str, *, timeout_s: float, max_bytes: int) -> RawResponse:
        self.calls.append(url)
        body = self.catalog if url == MODELS_URL else _OPENAPI
        return RawResponse(status=200, content_type="application/json", body=json.dumps(body))


# --- the catalog reading ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("variant", "max_tokens", "max_completion_tokens"),
    [
        pytest.param("new_only", "supported", "supported", id="new-only"),
        pytest.param("old_only", "supported", "unsupported", id="old-only"),
        pytest.param("both", "supported", "supported", id="both"),
        pytest.param("neither", "unsupported", "unsupported", id="neither"),
    ],
)
def test_the_gpt5_mini_row_reads_each_token_spelling_shape(
    variant: str, max_tokens: str, max_completion_tokens: str
) -> None:
    verdicts = _verdicts(_catalog(variant), _MINI)
    assert verdicts["max_tokens"] == (max_tokens, MODEL_SOURCE)
    # INVARIANT: one direction only; a row naming max_tokens never vouches for the new name.
    assert verdicts["max_completion_tokens"] == (max_completion_tokens, MODEL_SOURCE)


@pytest.mark.parametrize(
    "upstream",
    [
        _GPT55,
        "openai/gpt-5-mini-2025-08-07",
        "openai/gpt-5-nano",
        "openai/gpt-5-mini:free",
        "OpenAI/GPT-5-Mini",
        "azure/gpt-5-mini",
    ],
)
def test_a_model_without_its_own_proof_keeps_its_max_tokens_verdict(upstream: str) -> None:
    document = {
        "data": [
            {"id": upstream, "supported_parameters": ["max_completion_tokens", *_COMMON]},
            _NEIGHBOUR_ROW,
        ]
    }
    verdicts = _verdicts(document, upstream)
    assert verdicts["max_tokens"] == ("unsupported", MODEL_SOURCE)
    assert verdicts["max_completion_tokens"] == ("supported", MODEL_SOURCE)


@pytest.mark.parametrize(
    "document",
    [
        pytest.param({"data": [_NEIGHBOUR_ROW]}, id="absent-row"),
        pytest.param(
            {"data": [{"id": _MINI, "supported_parameters": "max_completion_tokens"}]},
            id="malformed-array",
        ),
        pytest.param({"data": [{"id": _MINI}]}, id="row-without-array"),
        pytest.param({"data": "unreadable"}, id="unreadable-data"),
        pytest.param(["not", "a", "catalog"], id="unreadable-document"),
    ],
)
def test_an_absent_malformed_or_unreadable_source_stays_silent(document: object) -> None:
    assert parse_model_catalog_observations(document, upstream_model_id=_MINI) == ()


def test_the_reading_names_max_tokens_when_no_other_row_lists_it() -> None:
    # The row itself vouches for the ceiling, so the verdict does not depend on another
    # row happening to put max_tokens into the document's vocabulary.
    document = {"data": [{"id": _MINI, "supported_parameters": ["max_completion_tokens", "seed"]}]}
    assert _verdicts(document, _MINI) == {
        "max_completion_tokens": ("supported", MODEL_SOURCE),
        "max_tokens": ("supported", MODEL_SOURCE),
        "seed": ("supported", MODEL_SOURCE),
    }


# --- the declared source revision ---------------------------------------------------------


def test_the_changed_reading_is_declared_under_a_new_source_revision() -> None:
    # WHY: the evidence cache keys entries by (source, model, revision). Without a move,
    # an entry read the old way would keep serving "unsupported" until its window closed.
    assert SNAPSHOT_SOURCE_REVISION != _PREVIOUS_REVISION
    ref = OpenRouterProviderPlugin().chat_discovery_source(model=_MINI_ROUTE)
    assert ref is not None
    assert (ref.source, ref.revision) == (MODEL_SOURCE, SNAPSHOT_SOURCE_REVISION)


@pytest.mark.asyncio
async def test_the_fetched_snapshot_carries_the_reading_and_its_revision() -> None:
    client = _FixtureClient(_catalog("new_only"))
    snapshot = await OpenRouterProviderPlugin().discover_chat_parameter_snapshot(
        model=_MINI_ROUTE, client=client
    )
    assert snapshot is not None
    assert snapshot.source_revision == SNAPSHOT_SOURCE_REVISION
    verdicts = {o.request_path: o.support for o in snapshot.model_observations}
    assert verdicts["max_tokens"] == "supported"
    assert client.calls == [MODELS_URL, OPENAPI_URL]


# --- the published contract ---------------------------------------------------------------


def _document(upstream: str, variant: str) -> dict[str, Any]:
    """Compose the contract the way the model-parameters route does, for one catalog."""
    plugin = OpenRouterProviderPlugin()
    model = f"openrouter/{upstream}"
    snapshot = ProviderDiscoverySnapshot(
        source_revision=SNAPSHOT_SOURCE_REVISION,
        model_observations=parse_model_catalog_observations(
            _catalog(variant), upstream_model_id=upstream
        ),
    )
    return build_model_parameter_document(
        canonical_id=model,
        gateway_provider="openrouter",
        auth_mode="api_key",
        scope="account_connection",
        context_identity="acct:test|prof:1",
        rules=plugin.chat_parameter_rules(model=model, auth_type="api_key"),
        observations=plugin.overlay_discovered_observations(
            plugin.chat_parameter_observations(model=model, auth_type="api_key"),
            snapshot,
            stale=False,
        ),
        tools=plugin.chat_parameter_tools(model=model, auth_type="api_key"),
        transport=plugin.chat_transport_capabilities(model=model, auth_type="api_key"),
        freshness={"stale": False, "degraded": False},
    )


def test_a_new_only_gpt5_mini_row_publishes_the_contract_of_a_row_with_both_spellings() -> None:
    new_only = _document(_MINI, "new_only")
    assert new_only == _document(_MINI, "both")
    max_tokens = new_only["parameters"]["max_tokens"]
    assert max_tokens["gateway"]["status"] == "enabled"
    assert (max_tokens["provider"]["support"], max_tokens["provider"]["source"]) == (
        "supported",
        MODEL_SOURCE,
    )
    # The public new spelling is still not dispatchable: its own row is unchanged.
    gateway = new_only["parameters"]["max_completion_tokens"]["gateway"]
    assert (gateway["status"], gateway["reason"]) == ("disabled", "projection_not_implemented")


@pytest.mark.parametrize("variant", list(_TOKEN_SETS))
def test_gpt55_keeps_its_max_tokens_and_temperature_verdicts(variant: str) -> None:
    parameters = _document(_GPT55, variant)["parameters"]
    for path in ("max_tokens", "temperature"):
        assert parameters[path]["provider"]["support"] == "unsupported", path
        assert parameters[path]["gateway"]["status"] == "enabled", path


@pytest.mark.parametrize("upstream", [_MINI, _GPT55, _NEIGHBOUR])
def test_no_catalog_shape_moves_a_gateway_decision(upstream: str) -> None:
    gateways = [
        {path: row["gateway"] for path, row in _document(upstream, v)["parameters"].items()}
        for v in _TOKEN_SETS
    ]
    assert all(g == gateways[0] for g in gateways)


# --- dispatch, wire and cache key ---------------------------------------------------------


@pytest.fixture(autouse=True)
def _api_key_validation_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    # Explicit test double: key readiness is not what this module exercises.
    from aigateway.core.api_key_validation import (
        ApiKeyValidationResult,
        ApiKeyValidationStage,
        ApiKeyValidationState,
    )
    from aigateway.core.api_key_validation_service import ApiKeyValidationService

    async def _valid(_self: Any, _plugin: Any, _provider: Any, _api_key: Any) -> Any:
        return ApiKeyValidationResult(
            state=ApiKeyValidationState.VALID, stage=ApiKeyValidationStage.READINESS
        )

    monkeypatch.setattr(ApiKeyValidationService, "validate", _valid)


@pytest.fixture()
def gateway(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Any:
    """The real app with OpenRouter on and one api-key connection (synthetic key)."""
    monkeypatch.setattr(
        openrouter_plugin_module.PLUGIN, "settings", OpenRouterPluginSettings(enabled=True)
    )
    request.getfixturevalue("credential_blobs")
    client = request.getfixturevalue("authenticated_client")
    resp = client.post(
        "/v1/oauth/connections/api-key",
        json={"provider": "openrouter", "label": "ome-2186", "api_key": _KEY},
    )
    assert resp.status_code == 201, resp.text
    return client


class _Clock:
    def now(self) -> float:
        return 0.0


def _serve_catalog(client: Any, variant: str) -> None:
    client.app.state.discovery_runtime = DiscoveryRuntime(
        client=_FixtureClient(_catalog(variant)),
        cache=ObservationCache(
            clock=_Clock(), limits=CacheLimits(ttl_s=60.0, stale_ttl_s=120.0, max_entries=8)
        ),
        limits=DiscoveryLimits(),
        now_utc=lambda: datetime(2026, 12, 14, tzinfo=UTC),
    )


def _post_chat(client: Any, variant: str, body: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
    captured: dict[str, Any] = {}

    async def fake_acompletion(**kwargs: Any) -> Any:
        captured.update(kwargs)
        return SimpleNamespace(
            model_dump=lambda: {"id": "or-1", "choices": [{"message": {"content": "ok"}}]}
        )

    _serve_catalog(client, variant)
    payload = {"model": _MINI_ROUTE, "messages": list(_MESSAGES), **body}
    with patch("litellm.acompletion", fake_acompletion):
        resp = client.post("/v1/chat/completions", json=payload)
    return resp, captured


def _wire_json(dispatch: dict[str, Any]) -> dict[str, Any]:
    """The final OpenRouter request JSON the installed litellm builds from dispatch kwargs."""
    from litellm.llms.openrouter.chat.transformation import OpenrouterConfig
    from litellm.utils import get_optional_params

    passthrough = {
        key: value
        for key, value in dispatch.items()
        if key not in {"model", "messages", "api_base", "extra_headers", "api_key"}
    }
    optional = get_optional_params(model=_MINI, custom_llm_provider="openrouter", **passthrough)
    return OpenrouterConfig().transform_request(
        model=_MINI,
        messages=list(_MESSAGES),
        optional_params=dict(optional),
        litellm_params={},
        headers={},
    )


def test_the_same_max_tokens_request_reaches_the_wire_unchanged_under_both_shapes(
    gateway: Any,
) -> None:
    wires = []
    for variant in ("old_only", "new_only"):
        resp, captured = _post_chat(gateway, variant, {"max_tokens": 128})
        assert resp.status_code == 200, resp.text
        assert (captured["max_tokens"], captured["provider"]) == (128, _STRICT)
        wires.append(_wire_json(captured))
    assert wires[0] == wires[1]
    assert wires[1]["max_tokens"] == 128
    assert wires[1]["provider"] == _STRICT
    assert "max_completion_tokens" not in wires[1]


@pytest.mark.parametrize(
    ("body", "rejected"),
    [
        pytest.param(
            {"max_completion_tokens": 128}, {"max_completion_tokens": "unknown"}, id="new-name"
        ),
        pytest.param(
            {"max_tokens": 64, "max_completion_tokens": 128},
            {"max_completion_tokens": "unknown"},
            id="conflicting",
        ),
        pytest.param(
            {"max_tokens": 128, "max_completion_tokens": 128},
            {"max_completion_tokens": "unknown"},
            id="equal-dual",
        ),
        pytest.param({"max_tokens": 0}, {"max_tokens": "malformed"}, id="zero"),
    ],
)
def test_a_new_only_catalog_never_turns_a_refused_limit_into_a_dispatch(
    gateway: Any, body: dict[str, Any], rejected: dict[str, str]
) -> None:
    resp, captured = _post_chat(gateway, "new_only", body)
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"]["rejected"] == rejected
    assert captured == {}


def _cache_key(extra: dict[str, Any]) -> str:
    plugin = OpenRouterProviderPlugin()
    built = build_global_cache_key(
        provider="openrouter",
        body={"model": _MINI_ROUTE, "messages": list(_MESSAGES), **extra},
        rules=plugin.chat_parameter_rules(model=_MINI_ROUTE, auth_type=None),
        projection=plugin.global_cache_projection,
        provider_auth_modes=plugin.available_auth_modes(),
    )
    return f"bypass:{built.reason}" if isinstance(built, CacheBypass) else built.key_hash


def test_the_global_cache_key_takes_no_catalog_input_and_keeps_limits_apart() -> None:
    # INVARIANT: no discovery input reaches a request key, so a catalog reading cannot make
    # two different requests share an answer or split one request into two keys.
    assert set(inspect.signature(build_global_cache_key).parameters) == {
        "provider",
        "body",
        "rules",
        "projection",
        "provider_auth_modes",
        "parameter_contract_revision",
    }
    keys = {_cache_key({"max_tokens": 128}), _cache_key({"max_tokens": 64}), _cache_key({})}
    assert len(keys) == 3
    assert _cache_key({"max_tokens": 128}) == _cache_key({"max_tokens": 128})
    assert _cache_key({"max_completion_tokens": 128}) == "bypass:unknown_parameter"
