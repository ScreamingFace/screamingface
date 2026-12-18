"""The prepared Router intent ``screamingface.router-spec-ref.v1`` and its rebuilt ``R`` (C2).

FEATURE: Router Recipe extension, Unit 6 prepared definition. A prepared Router's ADMIT intent
names its definition ``D`` by digest instead of carrying it; ADMIT rebuilds the inline
``router-spec.v1`` envelope ``R`` from the ``D`` the run froze and admits ``R`` as an inline one.

INVARIANT: the intent is a closed six-key object and its ``definition_ref`` a closed three-key
object; anything else is ``router_definition_invalid``.
INVARIANT: ``definition_ref.sha256`` is the raw SHA-256 of the canonical C3 bytes of ``D``, a
digest distinct from the revision.
INVARIANT: ``R`` is the inline carrier's exact text, so ``parse_router_spec`` bounds its UTF-8
bytes, recomputes its revision and refuses an unsupported policy as it does for an inline Router.
WHY a module of its own: ``router_spec`` keeps the inline envelope's surface, which the stored
result reader pins; this form only ever reaches the Engine through ``R``.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, ValidationError

from screamingface_engine.combine.ports import utf8_exceeds
from screamingface_engine.router_definition import field_rule
from screamingface_engine.router_vocabulary import Revision, RouterBinding, StrictModel, strict_json
from screamingface_engine.world.router_spec import (
    MAX_SPEC_BYTES,
    ROUTER_SPEC_SCHEMA,
    Calls,
    RouterSpecError,
)

ROUTER_SPEC_REF_SCHEMA = "screamingface.router-spec-ref.v1"

_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_COPIED = ("router", "revision", "revision_scheme", "calls")


def _digest(value: str) -> str:
    # WHY a closed form and not only the equality below: a reader keys its source by this value.
    if _DIGEST.fullmatch(value) is None:
        raise ValueError("a digest is sha256:<64 lowercase hex>")
    return value


class DefinitionRef(StrictModel):
    """C2 ``DefinitionRef``: the raw canonical C3 SHA-256 of a prepared ``D``, not its revision."""

    contract: Literal["router-input-ref-v1"]
    kind: Literal["definition"]
    sha256: Annotated[str, AfterValidator(_digest)]


class RouterSpecRef(StrictModel):
    """The validated ``router-spec-ref.v1`` intent: a prepared Router's literal ADMIT intent."""

    schema_id: Literal["screamingface.router-spec-ref.v1"] = Field(alias="schema")
    router: RouterBinding
    revision: Revision
    revision_scheme: Literal["router-definition-v1"]
    calls: Calls
    definition_ref: DefinitionRef


def _carrier_json(value: object) -> str:
    # WHY the escapes: the SDK writes every inline intent this way (``canonical_json``) because url4
    # rewrites ``$`` inside an intent and refuses a raw DEL, so ``R`` is byte for byte that text.
    text = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return text.replace("$", "\\u0024").replace("\x7f", "\\u007f")


def _reference(text: str) -> dict[str, object] | None:
    """The decoded intent if ``text`` claims the reference form, else none."""
    raw: object = None
    if not utf8_exceeds(text, MAX_SPEC_BYTES):
        with contextlib.suppress(ValueError):
            raw = strict_json(text)
    if isinstance(raw, dict) and raw.get("schema") == ROUTER_SPEC_REF_SCHEMA:
        return raw
    return None


def inline_router_spec(text: str, frozen: bytes | None) -> str:
    """The ``router-spec.v1`` text ADMIT validates: ``text`` itself, or ``R`` for a reference.

    INVARIANT (C2): ``R`` comes from the frozen canonical ``D`` the run declared for this binding,
    never from a source. ``router``, ``revision``, ``revision_scheme`` and ``calls`` are copied
    unchanged, so the one C2/C3 codec on ``R`` (``parse_router_spec``) bounds its exact UTF-8
    bytes and recomputes the revision from ``D``.
    WHY any other text is returned unchanged: it is read as ``router-spec.v1``, whose codec refuses
    an oversize or non-strict text with the same code, so nothing over 64 KiB is decoded here.

    Raises:
        RouterSpecError: ``router_definition_invalid``: the reference is not the closed form, no
            ``D`` is frozen, or ``D`` does not hash to ``definition_ref.sha256``.
    """

    raw = _reference(text)
    if raw is None:
        return text
    try:
        reference = RouterSpecRef.model_validate_json(text)
    except ValidationError as exc:
        raise RouterSpecError(f"router spec reference is invalid at {field_rule(exc)}") from None
    if frozen is None:
        raise RouterSpecError("no prepared definition is frozen for this Router")
    # INVARIANT (C2): the raw digest of the canonical bytes, distinct from the revision.
    if "sha256:" + hashlib.sha256(frozen).hexdigest() != reference.definition_ref.sha256:
        raise RouterSpecError("the frozen definition does not hash to definition_ref.sha256")
    try:
        definition = strict_json(frozen.decode("utf-8"))
    except ValueError:
        raise RouterSpecError("the frozen definition is not strict JSON") from None
    envelope = {key: raw[key] for key in _COPIED}
    envelope["schema"] = ROUTER_SPEC_SCHEMA
    envelope["definition"] = definition
    return _carrier_json(envelope)


__all__ = [
    "ROUTER_SPEC_REF_SCHEMA",
    "DefinitionRef",
    "RouterSpecRef",
    "inline_router_spec",
]
