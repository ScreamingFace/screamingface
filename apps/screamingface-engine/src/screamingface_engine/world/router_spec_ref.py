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
# WHY these patterns: over the limit the claim check reads only the root's grammar, in linear
# passes with no recursion (`_root_claims`).
_BLANK = re.compile(r"[ \t\n\r]*")
# WHY the unrolled loop: one JSON string token, its escapes included, with no backtracking blowup.
_STRING = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"', re.DOTALL)
_SCALAR = re.compile(r'[^\s,:{}\[\]"]+')
# WHY a lone quote: an unterminated string ends the skip instead of being read as structure.
_NESTED = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"|[{}\[\]"]', re.DOTALL)
# WHY: a JSON spelling of these names spends at most six characters (``\uXXXX``) on each one.
_KEY_LIMIT = 2 + 6 * len("schema")
_SCHEMA_LIMIT = 2 + 6 * len(ROUTER_SPEC_REF_SCHEMA)
_REF_KEY = "definition_ref"
_REF_KEY_LIMIT = 2 + 6 * len(_REF_KEY)

PREPARED_CLAIM_TEXTS = (_REF_KEY, ROUTER_SPEC_REF_SCHEMA)
"""What a claim `names_prepared_definition` accepts spells plainly or behind a JSON ``\\u``."""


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


def definition_reference(text: str) -> RouterSpecRef | None:
    """The validated reference ``text`` claims, or None when it does not claim the form.

    WHY shared: ADMIT (`inline_router_spec`) and the run's prepared freeze read one closed form
    through this one parser, so a reference either side accepts is the same reference (C2).
    INVARIANT: a claim that strict JSON or the byte limit breaks is still a claim,
    refused here, never read as an inline declaration. ADMIT hands such a text unchanged to the
    inline codec, which refuses it with the same code, so only the run's scan needs this check.

    Raises:
        RouterSpecError: ``router_definition_invalid``: it claims the form but is not the closed
            six-key object with its closed three-key ``definition_ref``, or the claim is over the
            byte limit or not strict JSON.
    """

    parsed = _parsed(text)
    if parsed is None and (broken := _broken_claim(text)) is not None:
        raise RouterSpecError(f"router spec reference {broken}")
    return None if parsed is None else parsed[1]


def _broken_claim(text: str) -> str | None:
    """How a claim that strict JSON or the byte limit breaks is broken; None for any other text.

    WHY: over the limit nothing is decoded whole, so the claim is the root object's own ``schema``
    member (`_root_claims`); within it a loose decode reads past a repeated key or a non-finite
    number.
    """
    if utf8_exceeds(text, MAX_SPEC_BYTES):
        return "exceeds the byte limit" if _root_claims(text) else None
    try:
        strict_json(text)
    except ValueError:
        return "is not strict JSON" if _loosely_claims(text) else None
    return None


def _loosely_claims(text: str) -> bool:
    """Whether ``text``, read as JSON keeping every key, has a top-level reference schema."""
    pairs: object = None
    # WHY pairs: the hook keeps an object's repeated keys as tuples, which no JSON array yields.
    with contextlib.suppress(ValueError, RecursionError):
        pairs = json.loads(text, object_pairs_hook=lambda found: found)
    return isinstance(pairs, list) and ("schema", ROUTER_SPEC_REF_SCHEMA) in pairs


def _root_claims(text: str) -> bool:
    """Whether ``text`` is one JSON object with a ``schema`` member naming the reference form.

    INVARIANT (C2-r2): only the root's own member claims; a prompt, a note, a key or a nested
    object spelling the schema never does, so an over-limit inline envelope scans as before.
    WHY bounded: one linear pass over the root's grammar with no recursion; it decodes a member
    key or a ``schema`` value only up to its longest JSON spelling and skips each nested value by
    bracket depth alone, unchecked, as ADMIT refuses an over-limit text whatever it holds.
    WHY the root must close: within the limit no decode reads a broken root, so it claims
    nothing; over the limit it claims nothing either.
    """
    members = _root_members(text)
    return members is not None and any(
        _decoded(text, *key, _KEY_LIMIT) == "schema"
        and _decoded(text, *value, _SCHEMA_LIMIT) == ROUTER_SPEC_REF_SCHEMA
        for key, value in members
    )


def names_prepared_definition(text: str) -> bool:
    """Whether ``text`` is one JSON object whose own members name a prepared definition.

    The reference ``schema``, or any ``definition_ref`` member, however JSON escapes them, valid
    or not: what a prepared request's marker reads (C14), never what ADMIT accepts.
    WHY the root's members only, read as `_root_claims` reads them: one linear pass with no
    recursion and no whole decode, so no ``q`` nests it deep enough to fail.
    """
    members = _root_members(text)
    return members is not None and any(
        (key := _decoded(text, *key_span, _REF_KEY_LIMIT)) == _REF_KEY
        or (key == "schema" and _decoded(text, *value, _SCHEMA_LIMIT) == ROUTER_SPEC_REF_SCHEMA)
        for key_span, value in members
    )


def selects_one(text: str) -> bool:
    """Whether the ADMIT intent ``text``, inline or prepared, states the C2 ``select="one"``.

    WHY by the synthesizer's call: both forms state it, null for this policy alone, and ADMIT
    refuses a false one before any Model call. A prepared one does not hold its policy.
    """
    try:
        match strict_json(text):
            case {"calls": {"synthesizer": None}}:
                return True
            case _:
                return False
    except ValueError:
        return False


_Span = tuple[int, int]


def _root_members(text: str) -> list[tuple[_Span, _Span]] | None:
    """Each root member's key and value span; None unless ``text`` is one closed JSON object."""
    members: list[tuple[_Span, _Span]] = []
    pos = _blank(text, 0)
    if text.startswith("{", pos):
        pos = _blank(text, pos + 1)
        while (key := _STRING.match(text, pos)) is not None:
            colon = _blank(text, key.end())
            start = _blank(text, colon + 1)
            end = _value_end(text, start) if text.startswith(":", colon) else None
            if end is None:
                break
            members.append((key.span(), (start, end)))
            pos = _blank(text, end)
            if not text.startswith(",", pos):
                closed = text.startswith("}", pos) and _blank(text, pos + 1) == len(text)
                return members if closed else None
            pos = _blank(text, pos + 1)
    return None


def _blank(text: str, pos: int) -> int:
    """The first position at or after ``pos`` that is not a JSON blank."""
    found = _BLANK.match(text, pos)
    return pos if found is None else found.end()


def _value_end(text: str, start: int) -> int | None:
    """Where the JSON value at ``start`` ends; None when it is no value."""
    if text.startswith(("{", "["), start):
        return _nested_end(text, start)
    token = (_STRING if text.startswith('"', start) else _SCALAR).match(text, start)
    return None if token is None else token.end()


def _nested_end(text: str, start: int) -> int | None:
    """Where the object or array at ``start`` closes, by bracket depth alone, strings skipped."""
    depth = 0
    for token in _NESTED.finditer(text, start):
        mark = text[token.start()]
        if mark == '"' and token.end() - token.start() == 1:
            break
        if mark != '"':
            depth += 1 if mark in "{[" else -1
            if depth == 0:
                return token.end()
    return None


def _decoded(text: str, start: int, end: int, limit: int) -> object:
    """The JSON string ``text[start:end]`` decoded; None past ``limit`` or for any other value."""
    if end - start > limit or not text.startswith('"', start):
        return None
    with contextlib.suppress(ValueError):
        return json.loads(text[start:end])
    return None


def _parsed(text: str) -> tuple[dict[str, object], RouterSpecRef] | None:
    """The decoded and the validated reference, or None when ``text`` does not claim the form."""
    raw = _reference(text)
    if raw is None:
        return None
    try:
        return raw, RouterSpecRef.model_validate_json(text)
    except ValidationError as exc:
        raise RouterSpecError(f"router spec reference is invalid at {field_rule(exc)}") from None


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

    parsed = _parsed(text)
    if parsed is None:
        return text
    raw, reference = parsed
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
    "PREPARED_CLAIM_TEXTS",
    "ROUTER_SPEC_REF_SCHEMA",
    "DefinitionRef",
    "RouterSpecRef",
    "definition_reference",
    "inline_router_spec",
    "names_prepared_definition",
    "selects_one",
]
