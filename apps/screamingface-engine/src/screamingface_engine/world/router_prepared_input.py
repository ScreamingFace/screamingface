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
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Literal, Protocol, cast

from screamingface_engine.router_definition import (
    MAX_DEFINITION_BYTES,
    canonical,
    definition_revision,
)
from screamingface_engine.router_vocabulary import ROUTER_BINDING, strict_json

INPUT_UNAVAILABLE: Final = "router_input_unavailable"
INPUT_INVALID: Final = "router_input_invalid"
DEFINITION_KIND: Final = "definition"
QUESTION_KIND: Final = "question"
# WHY a fixed binding: a run has at most one prepared question, the sole standalone root's; a
# Router binding is ``router_N``, so the two never collide.
QUESTION_BINDING: Final = "question"

InputKind = Literal["definition", "question"]

# C2: a ``definition_ref.sha256`` is ``sha256:`` and 64 lowercase hexadecimal digits.
_REFERENCE = re.compile(r"sha256:([0-9a-f]{64})")
_HEX = re.compile(r"[0-9a-f]{64}")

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


@dataclass(frozen=True, slots=True)
class SourceBinding:
    """One prepared input a run asks for: the binding that names it, its kind, its bare digest (C2).

    INVARIANT: a validated value. A definition's binding is ``router_N``; the run's one question
    has `QUESTION_BINDING`; ``sha256`` is 64 lowercase hex digits without ``sha256:``. The slot,
    principal, admission, claim and worker are the trusted adapter's, never fields here.

    Raises:
        ValueError: any other kind, binding or digest.
    """

    binding: str
    kind: InputKind
    sha256: str

    def __post_init__(self) -> None:
        if self.kind == DEFINITION_KIND:
            named = ROUTER_BINDING.fullmatch(self.binding) is not None
        else:
            named = self.kind == QUESTION_KIND and self.binding == QUESTION_BINDING
        if not named or _HEX.fullmatch(self.sha256) is None:
            raise ValueError("a source binding is a binding, its kind and 64 lowercase hex digits")


@dataclass(frozen=True, slots=True)
class BoundSource:
    """The authority's grant for one `SourceBinding`: its generation and its scope-bound proof.

    WHY opaque: only the authority that issued ``proof`` can check it, and it rechecks every one
    at the read; the run only passes back exactly what it was given.
    """

    source: SourceBinding
    generation: str
    proof: object


class PreparedInputAuthority(Protocol):
    """The point-in-time authority over a run's prepared inputs (C2), implemented outside the world.

    WHY two steps: every binding is authorized before any byte is read, and the read rechecks the
    whole group against current authority, so a revocation between them releases nothing.
    """

    async def authorize(self, refs: tuple[SourceBinding, ...]) -> tuple[BoundSource, ...]:
        """One grant for each of ``refs``, in order.

        Raises:
            PreparedInputUnavailable: a binding is denied, missing or expired.
            PreparedInputInvalid: the authority found held bytes that are not whole.
            PreparedInputOutage: the authority could not answer.
        """
        ...

    async def read_verified(self, group: tuple[BoundSource, ...]) -> bytes | None:
        """The bytes of one generation, kind and digest, for every grant in ``group``, else None.

        Raises:
            PreparedInputInvalid: the group's own held bytes are not whole (size, digest or
                codec); decided only once every other check has passed.
            PreparedInputOutage: the authority or its store could not answer.
        """
        ...


PreparedInputContext = Callable[[], AbstractAsyncContextManager[PreparedInputAuthority]]
"""Opens one run's authority; entered only by a run that names a prepared input."""


async def resolve_authorized_definitions(
    authority: PreparedInputAuthority, references: Mapping[str, str]
) -> Mapping[str, PreparedDefinition]:
    """Authorize, read, verify and freeze the prepared ``D`` of each binding (C2, C14).

    ``references`` maps each binding to its ``definition_ref.sha256``. All of them are authorized
    in one call, sorted by binding, before any read; each generation, kind and digest is then read
    once with every grant it covers, and each binding gets its own frozen entry.

    Raises:
        ValueError: a reference is not ``sha256:`` and 64 lowercase hex digits; nothing is asked.
        PreparedInputUnavailable: a binding is denied, its bytes are not released, or one digest
            was granted under two generations.
        PreparedInputInvalid: a definition's bytes fail #2420's verification, or the authority
            found its held bytes not whole; raised by the authority, propagated unchanged.
        PreparedInputOutage: the authority could not answer, or its reply is not the request.
    """

    # INVARIANT: the caller's mapping is read once, before the first await (as #2420's reader).
    pinned = dict(references)
    refs = tuple(
        SourceBinding(binding, DEFINITION_KIND, _digest(pinned[binding]))
        for binding in sorted(pinned)
    )
    if not refs:
        return MappingProxyType({})
    granted = _granted(refs, await authority.authorize(refs))
    verified: dict[str, tuple[bytes, str]] = {}
    for digest, group in _groups(granted).items():
        stored = await authority.read_verified(group)
        if stored is None:
            raise PreparedInputUnavailable()
        # WHY a copy: an adapter may hand back a buffer it reuses, and a frozen D never changes.
        data = bytes(stored)
        verified[digest] = (data, _revision(data, digest))
    return MappingProxyType(
        {
            ref.binding: PreparedDefinition(ref.binding, pinned[ref.binding], *verified[ref.sha256])
            for ref in refs
        }
    )


async def read_authorized(authority: PreparedInputAuthority, source: SourceBinding) -> bytes:
    """The released bytes of one source, authorized alone and then read once (C2, C3).

    Raises:
        PreparedInputUnavailable: the source is denied, or its bytes are not released.
        PreparedInputInvalid: the authority found its held bytes not whole; propagated unchanged.
        PreparedInputOutage: the authority could not answer, or its reply is not the request.
    """

    refs = (source,)
    stored = await authority.read_verified(_granted(refs, await authority.authorize(refs)))
    if stored is None:
        raise PreparedInputUnavailable()
    # WHY a copy: as for a definition, the bytes the run verifies are the bytes it keeps.
    return bytes(stored)


def _granted(refs: tuple[SourceBinding, ...], reply: object) -> tuple[BoundSource, ...]:
    """The authority's grants when they are exactly ``refs``, in order, and nothing else."""
    # WHY an outage: a reply that is not the request is the authority failing to answer it; no
    # grant in it is trusted, and no byte is read.
    if not isinstance(reply, tuple) or len(reply) != len(refs):
        raise PreparedInputOutage()
    granted = cast("tuple[object, ...]", reply)
    for source, ref in zip(granted, refs, strict=True):
        if not isinstance(source, BoundSource) or source.source != ref:
            raise PreparedInputOutage()
    return cast("tuple[BoundSource, ...]", granted)


def _groups(granted: tuple[BoundSource, ...]) -> dict[str, tuple[BoundSource, ...]]:
    """The grants of each digest, which must share one generation (C2)."""
    groups: dict[str, list[BoundSource]] = {}
    for source in granted:
        groups.setdefault(source.source.sha256, []).append(source)
    for group in groups.values():
        # INVARIANT (C2): one digest under two generations fails closed; the first generation is
        # never read for the others.
        if len({source.generation for source in group}) != 1:
            raise PreparedInputUnavailable()
    return {digest: tuple(group) for digest, group in groups.items()}


def verified_revision(data: bytes, reference: str) -> str:
    """The C3 revision of ``data`` once it is proven the canonical ``D`` ``reference`` names.

    WHY public: the run's prepared freeze rechecks each `PreparedDefinition` it is handed with the
    reader's own rule, so a row built anywhere else cannot pass as verified.

    Raises:
        ValueError: ``reference`` is not ``sha256:`` and 64 lowercase hex digits.
        PreparedInputInvalid: as `resolve_prepared_definitions`.
    """

    return _revision(data, _digest(reference))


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
    "QUESTION_BINDING",
    "QUESTION_KIND",
    "BoundSource",
    "InputKind",
    "PreparedDefinition",
    "PreparedInputAuthority",
    "PreparedInputContext",
    "PreparedInputError",
    "PreparedInputInvalid",
    "PreparedInputOutage",
    "PreparedInputReader",
    "PreparedInputRefusal",
    "PreparedInputUnavailable",
    "SourceBinding",
    "resolve_authorized_definitions",
    "resolve_prepared_definitions",
    "verified_revision",
]
