"""The prepared Router reference for tests: the six-key intent and the inline carrier's bytes.

FEATURE: Router Recipe extension, Unit 6 prepared definition (contract C2).
WHY the oracle re-implements the carrier encoding: ``R`` must equal the inline carrier's intent
byte for byte (SDK ``canonical_json``: sorted, compact, raw UTF-8, ``$`` and DEL escaped), so a
test states those bytes itself instead of trusting the encoder under test.
"""

from __future__ import annotations

import hashlib
import json
from types import MappingProxyType
from typing import Any

from router_support import ROUTER, calls

from screamingface_engine.router_definition import canonical, definition_revision
from screamingface_engine.world.router_definition_set import Declaration, DefinitionSet

REF_SCHEMA = "screamingface.router-spec-ref.v1"


def transport(value: object) -> str:
    """The inline carrier's intent bytes for ``value`` (SDK ``canonical_json``)."""
    text = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return text.replace("$", "\\u0024").replace("\x7f", "\\u007f")


def definition_digest(definition: dict[str, Any]) -> str:
    """``definition_ref.sha256``: the raw SHA-256 of the canonical C3 bytes, not the revision."""
    return "sha256:" + hashlib.sha256(canonical(definition)).hexdigest()


def reference(definition: dict[str, Any], **changes: Any) -> dict[str, Any]:
    """The ``router-spec-ref.v1`` intent of ``router_1`` naming ``definition``, with ``changes``."""
    document: dict[str, Any] = {
        "schema": REF_SCHEMA,
        "router": ROUTER,
        "revision": definition_revision(definition),
        "revision_scheme": "router-definition-v1",
        "calls": calls(definition),
        "definition_ref": {
            "contract": "router-input-ref-v1",
            "kind": "definition",
            "sha256": definition_digest(definition),
        },
    }
    document.update(changes)
    return document


def lease(intent: str, frozen: dict[str, Any] | None, *, prepared: bool = True) -> DefinitionSet:
    """The run's declaration of ``router_1``: its exact intent and, if prepared, its frozen D.

    WHY a declaration is built by hand: the prepared source reader is not wired into a run yet;
    the run's frozen ``D`` reaches ADMIT and the result builder only through this lease.
    """
    revision = None if frozen is None else definition_revision(frozen)
    declaration = Declaration(
        ROUTER,
        intent.encode("utf-8"),
        None if frozen is None else canonical(frozen),
        revision,
        prepared=prepared,
    )
    manifest = () if revision is None else ((ROUTER, revision),)
    return DefinitionSet(MappingProxyType({ROUTER: declaration}), manifest)
