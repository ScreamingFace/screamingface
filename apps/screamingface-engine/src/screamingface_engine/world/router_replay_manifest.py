"""Fail a replay whose closed-copy Router manifest differs from its live declaration lease.

FEATURE: E6-B Router replay provenance comparison.
INVARIANT: expected identity comes from the live lease on every call; it is never injected or
cached.
"""

from __future__ import annotations

import logging
import re

from screamingface_engine.capture_outcomes import (
    FROZEN_COPIES_PATH,
    REPLAY_MANIFEST_TEXT,
    REPLAY_MISS,
    REPLAY_UNAVAILABLE,
)
from screamingface_engine.request_scope import current_scope
from screamingface_engine.world import connector, gateway_transport
from screamingface_engine.world.router_definition_set import current_manifest

logger = logging.getLogger(__name__)

_BINDING = re.compile(r"router_[0-9]+")
_REVISION = re.compile(r"sha256:[0-9a-f]{64}")
_TOP_KEYS = frozenset({"engine_version", "routers"})
_ROW_KEYS = frozenset({"binding", "revision"})
_MAX_ROUTERS = 256


async def check_replay_manifest(node: object, copy_id: str | None) -> None:
    """Require one closed-copy provenance record to equal the current live Router manifest."""
    expected = current_manifest()
    if not expected:
        return
    client = connector._gateway_client(node)
    if client is None or copy_id is None:
        raise gateway_transport._replay_unavailable()
    try:
        response = await client.get(
            f"{FROZEN_COPIES_PATH}/{copy_id}/provenance",
            headers=gateway_transport._headers(current_scope()),
        )
        payload = response.json()
    except Exception as exc:
        # WHY type only: response text, copy identity and transport details are not user-safe.
        logger.warning("frozen copy provenance read failed error=%s", type(exc).__name__)
        raise gateway_transport._replay_unavailable() from None
    if response.status_code != 200:
        refusal = gateway_transport._replay_refusal(response)
        if refusal is not None and refusal.code == REPLAY_UNAVAILABLE:
            raise refusal
        raise gateway_transport._replay_unavailable()
    try:
        stored = _decode(payload)
    except ValueError:
        raise gateway_transport._replay_unavailable() from None
    if stored != expected:
        raise gateway_transport.ResolutionError(
            REPLAY_MANIFEST_TEXT, code=REPLAY_MISS, permanent=True
        )


def _decode(payload: object) -> tuple[tuple[str, str], ...]:
    """Strictly decode the Gateway's closed-copy provenance Router list."""
    if not isinstance(payload, dict) or frozenset(payload) != _TOP_KEYS:
        raise ValueError("invalid provenance")
    version, routers = payload["engine_version"], payload["routers"]
    if version is not None and (not isinstance(version, str) or not 1 <= len(version) <= 64):
        raise ValueError("invalid engine version")
    if not isinstance(routers, list) or len(routers) > _MAX_ROUTERS:
        raise ValueError("invalid Router list")
    decoded: list[tuple[str, str]] = []
    for row in routers:
        if not isinstance(row, dict) or frozenset(row) != _ROW_KEYS:
            raise ValueError("invalid Router row")
        binding, revision = row["binding"], row["revision"]
        if not isinstance(binding, str) or _BINDING.fullmatch(binding) is None:
            raise ValueError("invalid Router binding")
        if not isinstance(revision, str) or _REVISION.fullmatch(revision) is None:
            raise ValueError("invalid Router revision")
        decoded.append((binding, revision))
    return tuple(decoded)


__all__ = ["check_replay_manifest"]
