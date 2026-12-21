"""The private original-carrier encoder: the literal intent bytes a Router ADMIT carries.

FEATURE: Unit 6, contracts C2, C3, C9 and C16. One encoder writes both C2 forms of
an ADMIT's literal intent: the inline ``screamingface.router-spec.v1`` envelope ``R`` that the
compiler writes, and the ``screamingface.router-spec-ref.v1`` reference to ``R``'s ``D`` that a
stored prepared Router keeps. The compiler and the stored-Recipe reader share it, so the bytes a
reader proves are the bytes a compiler writes.
INVARIANT: C3's transport form (``canonical_json``: sorted compact JSON, ``$`` and DEL escaped,
all other text raw, C9) within C16's 64 KiB of UTF-8 bytes. A reference's sha256 is ``D``'s raw C3
digest, derived here from ``D``: never the revision, never copied from a url4.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from screamingface._evaluation.combine_spec import canonical_json
from screamingface._evaluation.router_definitions import MAX_DEFINITION_BYTES, definition_digest
from screamingface._evaluation.router_ir import (
    REFERENCE_CONTRACT,
    REFERENCE_KIND,
    REFERENCE_SCHEMA,
)
from screamingface.errors import PlanningError

if TYPE_CHECKING:
    from screamingface._surface.prepared import PreparedRouterDefinition

# The envelope members a C2 reference keeps as they are; `schema` and `definition_ref` change.
REFERENCE_MEMBERS = ("router", "revision", "revision_scheme", "calls")


def carrier_text(value: object) -> str:
    """The literal intent text an ADMIT carries for ``value``, within 64 KiB of UTF-8 bytes.

    WHY the bound is on these bytes: the escapes grow the text (``$`` takes six bytes), and the
    Engine reads exactly these bytes, so neither code points nor raw JSON bytes are the measure.
    """

    text = canonical_json(value)
    try:
        encoded = text.encode("utf-8")
    except UnicodeEncodeError:
        # WHY: canonical JSON keeps a lone surrogate, and the Engine's JSON reader refuses it.
        # The Router's own text is refused when authored; a Model's or a classifier's is here.
        raise ValueError(
            "sf.Router definition must be valid UTF-8 text: a prompt, a parameter or a pattern "
            "holds a lone surrogate"
        ) from None
    if len(encoded) > MAX_DEFINITION_BYTES:
        raise ValueError("sf.Router definition is larger than 64 KiB: shorten its text fields")
    return text


def reference_envelope(envelope: Mapping[str, Any]) -> dict[str, Any]:
    """C2's closed six-key reference to the inline ``envelope``'s ``D``.

    The four literal members stay as they are; ``definition_ref`` is the closed three-key
    reference whose sha256 is the digest of ``D``'s canonical C3 bytes.
    """

    members = {key: envelope[key] for key in REFERENCE_MEMBERS}
    reference = {
        "contract": REFERENCE_CONTRACT,
        "kind": REFERENCE_KIND,
        "sha256": definition_digest(envelope["definition"]),
    }
    return {**members, "schema": REFERENCE_SCHEMA, "definition_ref": reference}


def reference_carrier(envelope: Mapping[str, Any]) -> str:
    """The literal intent text a prepared ADMIT carries for the inline ``envelope``."""

    return carrier_text(reference_envelope(envelope))


def admit_carrier(envelope: Mapping[str, Any], prepared: PreparedRouterDefinition | None) -> str:
    """The literal intent an ADMIT carries: ``R`` itself, or its reference for a Router bound to
    the prepared ``D``.

    INVARIANT: ``R`` is measured either way (C16), and a bound Router's reference names only the
    ``D`` this compile derives: a revision or digest the value does not hold is refused, never
    prepared again here.
    """

    text = carrier_text(envelope)
    if prepared is None:
        return text
    digest = definition_digest(envelope["definition"])
    if (prepared.revision, prepared.sha256) != (envelope["revision"], digest):
        raise PlanningError(
            "sf.Router definition is not the one this prepared definition holds: it changed "
            "after it was prepared",
            code="invalid_request",
            permanent=True,
            details={"field": "definition"},
            hint="Prepare this sf.Router again with Client.prepare_router_definition.",
        )
    return reference_carrier(envelope)


__all__ = [
    "REFERENCE_MEMBERS",
    "admit_carrier",
    "carrier_text",
    "reference_carrier",
    "reference_envelope",
]
