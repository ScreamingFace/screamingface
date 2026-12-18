"""The worker's read of prepared Router inputs: a framework-free port and the definition resolver.

FEATURE: Router Recipe extension, C14 prepared definitions. A ``router-spec-ref.v1`` ADMIT intent
names its ``D`` by ``definition_ref.sha256``, the SHA-256 of the raw canonical C3 bytes of ``D``
(C2). Before ``url4_run`` the executor reads each unique reference once through
:class:`PreparedInputReader`, verifies the bytes and freezes ``D`` by binding (C14).

INVARIANT: the world stays framework-free. The port's adapter belongs to the Run registry, the one
package that may import the database stack (``.claude/scripts/check_layering.py``).
INVARIANT: missing, denied or expired bytes are ``router_input_unavailable``; corrupt bytes, a
wrong codec or a digest mismatch are ``router_input_invalid``. Both are permanent. A store or
authority outage keeps ``router_input_unavailable`` but is not permanent, and it propagates as its
own type.
INVARIANT: a refusal carries a fixed message: never a digest, a binding or a stored byte.
INVARIANT: neither input code joins ``ENGINE_ERROR_CODES`` (C11).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Literal, Protocol

from screamingface_engine.router_definition import (
    MAX_DEFINITION_BYTES,
    canonical,
    definition_revision,
)
from screamingface_engine.router_vocabulary import strict_json

INPUT_UNAVAILABLE: Final = "router_input_unavailable"
INPUT_INVALID: Final = "router_input_invalid"
DEFINITION_KIND: Final = "definition"

InputKind = Literal["definition", "question"]

# C2: a ``definition_ref.sha256`` is ``sha256:`` and 64 lowercase hexadecimal digits.
_REFERENCE = re.compile(r"sha256:([0-9a-f]{64})")

_UNAVAILABLE_TEXT = "a prepared Router definition is not available"
_INVALID_TEXT = "a prepared Router definition is not the canonical C3 bytes of its digest"


class PreparedInputReader(Protocol):
    """The worker's read of one committed prepared input (C14), implemented outside the world."""

    async def read(self, kind: InputKind, sha256: str) -> bytes | None:
        """The committed bytes under ``sha256`` (64 lowercase hex digits), else None.

        None means missing, denied or expired: the run cannot use the input, and asking again
        does not change that.

        Raises:
            PreparedInputOutage: the store or its authority could not answer.
        """
        ...


class PreparedInputError(Exception):
    """A prepared input the run cannot use: its C11 code, its permanence and a fixed message.

    WHY no url4 error type: a world Router module is not on the url4 import allowlist
    (``tests/unit/test_url4_executor.py``); the caller presents the code and the permanence.
    """

    code: str
    permanent: bool


class PreparedInputOutage(PreparedInputError):
    """The input store or its authority could not answer; not permanent (C14).

    WHY the unavailable code and its message: a caller sees one name for an input it cannot have
    now; the permanence alone tells an outage from a revocation, as the chat input pair does.
    """

    code = INPUT_UNAVAILABLE
    permanent = False

    def __init__(self) -> None:
        super().__init__(_UNAVAILABLE_TEXT)


class PreparedInputRefusal(PreparedInputError):
    """A prepared input the run can never use; permanent (C11)."""

    permanent = True


class PreparedInputUnavailable(PreparedInputRefusal):
    """The input is missing, denied or expired."""

    code = INPUT_UNAVAILABLE

    def __init__(self) -> None:
        super().__init__(_UNAVAILABLE_TEXT)


class PreparedInputInvalid(PreparedInputRefusal):
    """The bytes are corrupt, in a wrong codec, or not the bytes their digest names."""

    code = INPUT_INVALID

    def __init__(self) -> None:
        super().__init__(_INVALID_TEXT)


@dataclass(frozen=True, slots=True)
class PreparedDefinition:
    """One binding's frozen ``D``: its verified canonical C3 bytes and their recomputed revision."""

    binding: str
    sha256: str
    canonical: bytes
    revision: str


async def resolve_prepared_definitions(
    reader: PreparedInputReader, references: Mapping[str, str]
) -> Mapping[str, PreparedDefinition]:
    """Read, verify and freeze the prepared ``D`` of each binding (C14).

    ``references`` maps each binding to its ``definition_ref.sha256``. Each unique digest is read
    and verified once; each binding gets its own frozen entry, sorted by binding.

    Raises:
        ValueError: a reference is not ``sha256:`` and 64 lowercase hex digits; nothing is read.
        PreparedInputUnavailable: the reader has no bytes for a reference.
        PreparedInputInvalid: a reference's bytes fail verification.
        PreparedInputOutage: raised by the reader, propagated unchanged.
    """

    # INVARIANT: the caller's mapping is read once, before the first await. A change to it while a
    # read waits can never pair one reference with the bytes and revision of another.
    pinned = dict(references)
    digests = {binding: _digest(reference) for binding, reference in pinned.items()}
    verified: dict[str, tuple[bytes, str]] = {}
    frozen: dict[str, PreparedDefinition] = {}
    for binding in sorted(digests):
        digest = digests[binding]
        if digest not in verified:
            verified[digest] = await _read(reader, digest)
        data, revision = verified[digest]
        # INVARIANT: freeze by binding, not by digest: two bindings of one D stay two entries.
        frozen[binding] = PreparedDefinition(
            binding=binding, sha256=pinned[binding], canonical=data, revision=revision
        )
    return MappingProxyType(frozen)


def _digest(reference: str) -> str:
    match = _REFERENCE.fullmatch(reference)
    if match is None:
        raise ValueError("a definition reference is sha256: and 64 lowercase hex digits")
    return match.group(1)


async def _read(reader: PreparedInputReader, digest: str) -> tuple[bytes, str]:
    stored = await reader.read(DEFINITION_KIND, digest)
    if stored is None:
        raise PreparedInputUnavailable()
    # WHY a copy: an adapter may hand back a buffer it reuses, and a frozen D never changes.
    data = bytes(stored)
    return data, _revision(data, digest)


def _revision(data: bytes, digest: str) -> str:
    """The C3 revision of ``data`` once it is proven the canonical bytes its digest names.

    Raises:
        PreparedInputInvalid: over 64 KiB, a digest mismatch, not strict UTF-8 JSON, a root
            that is not a JSON object, or not the canonical C3 encoding of its own strict decode.
    """

    if len(data) > MAX_DEFINITION_BYTES or hashlib.sha256(data).hexdigest() != digest:
        raise PreparedInputInvalid()
    try:
        definition = strict_json(data.decode("utf-8"))
    except ValueError:
        raise PreparedInputInvalid() from None
    # INVARIANT (C2): `D` is the C2 definition, so its root is a JSON object; any other is corrupt.
    if not isinstance(definition, dict):
        raise PreparedInputInvalid()
    try:
        encoded = canonical(definition)
        revision = definition_revision(definition)
    # WHY RecursionError: the decoder's and the encoder's depth bounds are separate (a bare list
    # nested about 10,000 deep decodes but does not re-encode); such content is corrupt, not a
    # failed read.
    except (ValueError, RecursionError):
        raise PreparedInputInvalid() from None
    if encoded != data:
        raise PreparedInputInvalid()
    return revision


__all__ = [
    "DEFINITION_KIND",
    "INPUT_INVALID",
    "INPUT_UNAVAILABLE",
    "InputKind",
    "PreparedDefinition",
    "PreparedInputError",
    "PreparedInputInvalid",
    "PreparedInputOutage",
    "PreparedInputReader",
    "PreparedInputRefusal",
    "PreparedInputUnavailable",
    "resolve_prepared_definitions",
]
