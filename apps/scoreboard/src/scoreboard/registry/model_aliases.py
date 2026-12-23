"""Reviewed tables that decide model identity and ownership.

FEATURE: E30 (OME-2195) — the model registry. Spec §3.1 and §3.4.

AIDEV-NOTE: kept apart from the code so CODEOWNERS can guard it alone. Every change here changes
fingerprints or ownership: follow it with a backfill recompute (spec §9.3).
"""

from __future__ import annotations

# WHY: a solo model is system-owned only when a canonical provider serves it (Irina, 2026-12-21).
# A single model from any other provider, such as a router someone hosts and we add to the gateway,
# is owned by its first submitter like a fusion (spec §3.4).
# AIDEV-NOTE: reviewed set, extended by PR as the gateway gains providers.
CANONICAL_PROVIDERS: frozenset[str] = frozenset(
    {"openrouter", "huggingface", "openai", "anthropic"}
)

# WHY: says two model IDs are the same model, for example a Bedrock ID and an Anthropic ID for the
# same weights. Empty at launch: an ID that is not here is its own model and is never blocked; a
# missing entry only costs a later merge (spec §3.1).
# AIDEV-NOTE: keys and values are model keys (lowercase `publisher/model`). Adding an entry changes
# fingerprints: follow it with a backfill recompute.
MODEL_ALIASES: dict[str, str] = {}
