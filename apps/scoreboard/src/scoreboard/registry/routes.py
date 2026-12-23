"""Split a model route into the provider that served it and the model that ran.

FEATURE: E30 (OME-2195) — the model registry. Spec: docs/spec/2026-12-22-e30-model-registry.md §3.1.

WHY two fields: a fusion's identity is the models it calls, never who served them. The same model
through OpenRouter or direct is one fusion; the provider is recorded per run (`ran_with_providers`)
and never reaches a fingerprint.

INVARIANT: works on path segments only. No text search over a route.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from scoreboard.registry.model_aliases import CANONICAL_PROVIDERS, MODEL_ALIASES

# WHY: these providers serve other publishers' models, so the segment after them is the publisher.
# AIDEV-NOTE: add a provider here only by a reviewed PR; adding one changes model keys, so follow
# it with a backfill recompute (spec §9.3).
ROUTING_PROVIDERS: frozenset[str] = frozenset({"openrouter"})

# WHY: the Engine spells a gateway selector colon as `~` in url4 (OME-873); decoded the same way as
# `classification/openness.py` so both read one spelling. The selector stays in the model ID
# ("exact model IDs"): `glm-5.3:batch` is its own model unless an alias says otherwise.
_URL4_SELECTOR_ESCAPE = "~"
_GATEWAY_SELECTOR = ":"


@dataclass(frozen=True)
class RouteParts:
    """One model call's route, split."""

    provider: str
    model: str


type AliasProblemKind = Literal["maps to itself", "points at another alias", "not lowercase"]


@dataclass(frozen=True)
class AliasProblem:
    alias: str
    kind: AliasProblemKind


def _segments(route: str) -> list[str]:
    decoded = route.lower().replace(_URL4_SELECTOR_ESCAPE, _GATEWAY_SELECTOR)
    return [segment for segment in decoded.split("/") if segment]


def split_route(route: str) -> RouteParts | None:
    """The provider and the model of `route`, or None when it names no model."""
    segments = _segments(route)
    provider = segments[0] if segments else ""
    # WHY: after a routing provider the rest is `publisher/model`. Otherwise the provider is the
    # publisher and needs a model after it; a lone segment is a provider with no model or a bare
    # name with no publisher, and guessing which is the hole this parsing exists to close.
    if provider in ROUTING_PROVIDERS:
        model = segments[1:]
    else:
        model = segments if len(segments) > 1 else []
    return RouteParts(provider=provider, model="/".join(model)) if model else None


def model_key(route: str, *, aliases: Mapping[str, str] = MODEL_ALIASES) -> str | None:
    """The identity of the model `route` calls: lowercase `publisher/model`, after the aliases."""
    parts = split_route(route)
    if parts is None:
        return None
    return aliases.get(parts.model, parts.model)


def is_canonical_provider(provider: str) -> bool:
    return provider in CANONICAL_PROVIDERS


def alias_problems(aliases: Mapping[str, str]) -> list[AliasProblem]:
    """Structural problems in an alias table. The shipped table must have none."""
    problems: list[AliasProblem] = []
    for alias, target in aliases.items():
        if alias != alias.lower() or target != target.lower():
            problems.append(AliasProblem(alias, "not lowercase"))
        elif alias == target:
            problems.append(AliasProblem(alias, "maps to itself"))
        elif target in aliases:
            # INVARIANT: one lookup resolves an alias; a chain or a cycle would make the key depend
            # on how many lookups a caller does.
            problems.append(AliasProblem(alias, "points at another alias"))
    return problems
