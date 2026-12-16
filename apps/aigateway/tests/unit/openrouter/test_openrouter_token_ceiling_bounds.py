"""OME-2186: the GPT-5 mini token-ceiling reading stays inside the catalog's observation bound.

FEATURE: OpenRouter per-model evidence (OME-629) for ``openrouter/openai/gpt-5-mini``.
INVARIANT: one accepted catalog document generates at most 512 parameter observations. The
``max_tokens`` the reading adds for the evidenced row counts toward that bound like any listed
name. A document whose names plus that ``max_tokens`` exceed it is refused with the same
``parameter_catalog_too_large`` as an oversized row, so the route reports degraded evidence
instead of a fresh over-limit contract. A document with room keeps the reading.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from aigateway.core.discovery_runtime import DiscoveryRuntime
from aigateway.core.parameter_discovery import (
    DiscoveryError,
    DiscoveryHttpClient,
    DiscoveryLimits,
    RawResponse,
)
from aigateway.core.parameter_discovery_cache import CacheLimits, ObservationCache
from aigateway.plugins.openrouter_provider import plugin as openrouter_plugin_module
from aigateway.plugins.openrouter_provider.discovery import (
    MODEL_SOURCE,
    MODELS_URL,
    parse_model_catalog_observations,
)
from aigateway.plugins.openrouter_provider.plugin import OpenRouterProviderPlugin
from aigateway.plugins.openrouter_provider.settings import OpenRouterPluginSettings

_MINI = "openai/gpt-5-mini"
_NEIGHBOUR = "openai/gpt-4o"
_MINI_ROUTE = f"openrouter/{_MINI}"
_CEILING = 512  # the parser's per-document bound on parameter names
_KEY = "sk-or-v1-ome2186-synthetic"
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


def _filler(count: int) -> list[str]:
    return [f"parameter_{index}" for index in range(count)]


# Each shape names its document and how many distinct names the evidenced row's reading
# yields: the listed names across rows, plus max_tokens when no row lists it.
_FITS: dict[str, list[dict[str, Any]]] = {
    # 511 listed names, no max_tokens anywhere: the reading makes it exactly 512.
    "new-only-511-one-row": [
        {"id": _MINI, "supported_parameters": ["max_completion_tokens", *_filler(510)]}
    ],
    # Both spellings listed: 512 names, the reading adds nothing.
    "both-512-one-row": [
        {
            "id": _MINI,
            "supported_parameters": ["max_tokens", "max_completion_tokens", *_filler(510)],
        }
    ],
    # max_tokens already in the vocabulary from another row: 512 names, nothing added.
    "new-only-512-max-tokens-on-another-row": [
        {"id": _MINI, "supported_parameters": ["max_completion_tokens"]},
        {"id": _NEIGHBOUR, "supported_parameters": ["max_tokens", *_filler(510)]},
    ],
}
_OVERFLOWS: dict[str, list[dict[str, Any]]] = {
    # 512 listed names, no max_tokens anywhere: the reading would make 513.
    "new-only-512-one-row": [
        {"id": _MINI, "supported_parameters": ["max_completion_tokens", *_filler(511)]}
    ],
    "new-only-512-across-rows": [
        {"id": _MINI, "supported_parameters": ["max_completion_tokens"]},
        {"id": _NEIGHBOUR, "supported_parameters": _filler(511)},
    ],
}


@pytest.mark.parametrize("shape", list(_FITS))
def test_the_reading_that_fits_the_bound_keeps_max_tokens(shape: str) -> None:
    observed = parse_model_catalog_observations({"data": _FITS[shape]}, upstream_model_id=_MINI)
    verdicts = {o.request_path: (o.support, o.source) for o in observed}
    assert len(verdicts) == _CEILING
    assert verdicts["max_tokens"] == ("supported", MODEL_SOURCE)
    assert verdicts["max_completion_tokens"] == ("supported", MODEL_SOURCE)


@pytest.mark.parametrize("shape", list(_OVERFLOWS))
def test_a_reading_past_the_bound_is_refused_like_an_oversized_catalog(shape: str) -> None:
    with pytest.raises(DiscoveryError) as excinfo:
        parse_model_catalog_observations({"data": _OVERFLOWS[shape]}, upstream_model_id=_MINI)
    assert excinfo.value.reason == "parameter_catalog_too_large"


def test_a_row_without_the_reading_is_still_read_from_the_same_document() -> None:
    # The refusal belongs to the reading that would overflow, not to the document: the
    # neighbour's own 512 names stay within the bound and are read as before.
    observed = parse_model_catalog_observations(
        {"data": _OVERFLOWS["new-only-512-across-rows"]}, upstream_model_id=_NEIGHBOUR
    )
    assert len(observed) == _CEILING
    assert "max_tokens" not in {o.request_path for o in observed}


class _FixtureClient(DiscoveryHttpClient):
    """Serves the catalog and the OpenAPI document in process; no network."""

    def __init__(self, catalog: object) -> None:
        self.catalog = catalog

    async def get(self, url: str, *, timeout_s: float, max_bytes: int) -> RawResponse:
        body = self.catalog if url == MODELS_URL else _OPENAPI
        return RawResponse(status=200, content_type="application/json", body=json.dumps(body))


@pytest.mark.asyncio
async def test_the_fetched_snapshot_refuses_the_overflow_with_the_catalog_reason() -> None:
    client = _FixtureClient({"data": _OVERFLOWS["new-only-512-one-row"]})
    with pytest.raises(DiscoveryError) as excinfo:
        await OpenRouterProviderPlugin().discover_chat_parameter_snapshot(
            model=_MINI_ROUTE, client=client
        )
    assert excinfo.value.reason == "parameter_catalog_too_large"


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


def _contract(client: Any, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The published contract for gpt-5-mini, read through a fresh runtime over ``rows``."""
    client.app.state.discovery_runtime = DiscoveryRuntime(
        client=_FixtureClient({"data": rows}),
        cache=ObservationCache(
            clock=_Clock(), limits=CacheLimits(ttl_s=60.0, stale_ttl_s=120.0, max_entries=8)
        ),
        limits=DiscoveryLimits(),
        now_utc=lambda: datetime(2026, 12, 14, tzinfo=UTC),
    )
    resp = client.get("/v1/model-parameters", params={"model": _MINI_ROUTE})
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


def _model_rows(body: dict[str, Any]) -> dict[str, Any]:
    return {
        path: row
        for path, row in body["parameters"].items()
        if row["provider"]["source"] == MODEL_SOURCE
    }


def test_the_route_publishes_a_reading_that_fits_as_fresh(gateway: Any) -> None:
    body = _contract(gateway, _FITS["new-only-511-one-row"])
    assert body["freshness"]["degraded"] is False
    rows = _model_rows(body)
    assert len(rows) == _CEILING
    assert rows["max_tokens"]["provider"]["support"] == "supported"


def test_the_route_reports_a_reading_past_the_bound_as_degraded(gateway: Any) -> None:
    body = _contract(gateway, _OVERFLOWS["new-only-512-one-row"])
    assert body["freshness"]["degraded"] is True
    assert _model_rows(body) == {}
