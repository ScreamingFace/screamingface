"""Splitting a model route into the provider that served it and the model that ran.

FEATURE: E30 (OME-2195) — the model registry. Spec: docs/spec/2026-12-22-e30-model-registry.md §3.1.
STORY: as a researcher who runs a fusion through OpenRouter and another who runs it direct, our
runs count as the same fusion, while a fine-tune that reuses a model's short name does not.
"""

import pytest

from scoreboard.registry.model_aliases import CANONICAL_PROVIDERS, MODEL_ALIASES
from scoreboard.registry.routes import (
    ROUTING_PROVIDERS,
    RouteParts,
    alias_problems,
    is_canonical_provider,
    model_key,
    split_route,
)


@pytest.mark.parametrize(
    ("route", "provider", "model"),
    [
        # A routing provider serves other publishers' models: it is dropped from the model.
        ("openrouter/anthropic/claude-opus-5.5", "openrouter", "anthropic/claude-opus-5.5"),
        # Direct to the publisher: the publisher is the provider.
        ("anthropic/claude-opus-5.5", "anthropic", "anthropic/claude-opus-5.5"),
        # A fine-tune that reuses a short name keeps its own publisher.
        ("openrouter/acme/gpt-6-astra", "openrouter", "acme/gpt-6-astra"),
        # A router someone hosts and we add to the gateway (Irina, 2026-12-21).
        (
            "third-party-provider/their-router",
            "third-party-provider",
            "third-party-provider/their-router",
        ),
        # A provider with its own ID format stays its own model unless an alias maps it.
        ("bedrock/anthropic.claude-opus-5-5-v1", "bedrock", "bedrock/anthropic.claude-opus-5-5-v1"),
        # Leading and doubled slashes are path noise.
        ("/openrouter//openai/gpt-6-astra", "openrouter", "openai/gpt-6-astra"),
    ],
)
def test_a_route_splits_into_provider_and_model(route: str, provider: str, model: str) -> None:
    assert split_route(route) == RouteParts(provider=provider, model=model)


def test_the_selector_escape_is_decoded_and_kept_in_the_model() -> None:
    # WHY: the Engine spells a gateway selector `:` as `~` in url4 (OME-873), the same decoding
    # `classification/openness.py` applies. "Exact model IDs" keeps the selector.
    assert split_route("openrouter/z-ai/glm-5.3~batch") == RouteParts(
        "openrouter", "z-ai/glm-5.3:batch"
    )


@pytest.mark.parametrize("route", ["", "/", "openrouter", "openrouter/"])
def test_a_route_without_a_model_has_no_parts(route: str) -> None:
    assert split_route(route) is None


def test_the_same_model_through_any_provider_has_one_key() -> None:
    assert model_key("openrouter/anthropic/claude-opus-5.5") == model_key(
        "anthropic/claude-opus-5.5"
    )


def test_a_fine_tune_with_a_reused_short_name_has_its_own_key() -> None:
    assert model_key("openrouter/acme/gpt-6-astra") != model_key("openrouter/openai/gpt-6-astra")


def test_the_key_is_lowercase() -> None:
    assert model_key("OpenRouter/Anthropic/Claude-Opus-5.5") == "anthropic/claude-opus-5.5"


def test_an_alias_maps_one_model_id_onto_another() -> None:
    aliases = {"bedrock/anthropic.claude-opus-5-5-v1": "anthropic/claude-opus-5.5"}
    assert (
        model_key("bedrock/anthropic.claude-opus-5-5-v1", aliases=aliases)
        == "anthropic/claude-opus-5.5"
    )


def test_a_route_without_a_model_has_no_key() -> None:
    assert model_key("openrouter") is None


def test_the_routing_provider_set_holds_openrouter() -> None:
    assert "openrouter" in ROUTING_PROVIDERS


@pytest.mark.parametrize("provider", ["openrouter", "huggingface", "openai", "anthropic"])
def test_canonical_providers_are_system_owned(provider: str) -> None:
    assert provider in CANONICAL_PROVIDERS
    assert is_canonical_provider(provider)


def test_a_hosted_router_is_not_a_canonical_provider() -> None:
    assert not is_canonical_provider("third-party-provider")


# INVARIANT: the reviewed alias table is well formed. These run on the real table.
def test_the_shipped_alias_table_is_well_formed() -> None:
    assert alias_problems(MODEL_ALIASES) == []


def test_the_shipped_alias_table_is_empty_at_launch() -> None:
    assert MODEL_ALIASES == {}


@pytest.mark.parametrize(
    ("aliases", "problem"),
    [
        ({"a/x": "a/x"}, "maps to itself"),
        ({"a/x": "a/y", "a/y": "a/z"}, "points at another alias"),
        ({"a/x": "a/y", "a/y": "a/x"}, "points at another alias"),
        ({"A/X": "a/y"}, "not lowercase"),
        ({"a/x": "A/Y"}, "not lowercase"),
    ],
)
def test_a_malformed_alias_table_is_reported(aliases: dict[str, str], problem: str) -> None:
    problems = alias_problems(aliases)
    assert problems
    assert all(found.kind == problem for found in problems)
