"""The prepared input read channel's wire (C14, Unit 6): what a run asks the App, and the answer.

FEATURE: Unit 6 prepared Router inputs. A run holds one grant, the App's for its worker's claim
(`child_protocol.RunSpec.grant`). It first authorizes its sources, then reads each generation's
bytes, one request each on `subjects.PREPARED_INPUT_READ_SUBJECT`:

    authorize: {"op": "authorize", "grant": G, "refs": [[binding, kind, sha256], ...]}
               ok -> {"generations": ["<uuid>", ...]}, one per ref, in order
    read:      {"op": "read", "grant": G, "generation": "<uuid>", "refs": [...]}
               ok -> the generation's bytes, whole

Every answer names its status in the `STATUS_HEADER` header: ``ok``, or a refusal from
`REFUSALS` with an empty body. ``invalid`` refuses a read whose own held bytes are not whole
(size, digest or codec); the run presents it as ``router_input_invalid``. An ``ok`` read also
names its budget in `BUDGET_HEADER`: the whole milliseconds its bytes may still be handed on for,
measured by the App right before it sends them. A run counts it from before it asked, so transit
and its own scheduling spend it.

LAYERING: a shared leaf, stdlib only. The App's read service and the run's client both import it;
neither the world's types nor the App's store are named here.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Literal
from uuid import UUID

STATUS_HEADER: Final = "Url4-Input"
BUDGET_HEADER: Final = "Url4-Input-Budget-Ms"
_BUDGET_DIGITS: Final = 10
MAX_BUDGET_MS: Final = 10**_BUDGET_DIGITS - 1
OK: Final = "ok"
REFUSALS: Final = frozenset(
    {
        "superseded",
        "terminal",
        "expired",
        "revoked",
        "unavailable",
        "outage",
        "released",
        "invalid",
    }
)
MAX_SOURCES: Final = 256
MAX_GRANT_CHARS: Final = 1024
MAX_NAME_CHARS: Final = 64
# WHY 64 KiB: 256 refs of about 100 bytes each and a grant, with room to spare.
MAX_REQUEST_BYTES: Final = 64 * 1024

Op = Literal["authorize", "read"]
Ref = tuple[str, str, str]
# Each op's exact field set: a request with any other set is not one of them.
_SHAPES: Final = {
    "authorize": frozenset({"op", "grant", "refs"}),
    "read": frozenset({"op", "grant", "refs", "generation"}),
}


@dataclass(frozen=True, slots=True)
class ReadRequest:
    """One request: its op, the run's grant, its refs, and for a read the generation."""

    op: Op
    grant: str = field(repr=False)
    refs: tuple[Ref, ...]
    generation: UUID | None


def encode_authorize(grant: str, refs: Sequence[Ref]) -> bytes:
    return _encode({"op": "authorize", "grant": grant, "refs": [list(ref) for ref in refs]})


def encode_read(grant: str, generation: UUID, refs: Sequence[Ref]) -> bytes:
    return _encode(
        {
            "op": "read",
            "grant": grant,
            "generation": str(generation),
            "refs": [list(ref) for ref in refs],
        }
    )


def decode_request(body: bytes) -> ReadRequest | None:
    """The request ``body`` encodes, or None for anything but exactly one known shape."""
    fields = _object(body) or {}
    op = fields.get("op")
    if not isinstance(op, str) or _SHAPES.get(op) != fields.keys():
        return None
    grant, refs = fields.get("grant"), _refs(fields.get("refs"))
    generation = _uuid(fields["generation"]) if op == "read" else None
    unread = op == "read" and generation is None
    if refs is None or not isinstance(grant, str) or not _grant(grant) or unread:
        return None
    return ReadRequest("read" if op == "read" else "authorize", grant, refs, generation)


def encode_generations(generations: Sequence[UUID]) -> bytes:
    return _encode({"generations": [str(generation) for generation in generations]})


def decode_generations(body: bytes, count: int) -> tuple[UUID, ...] | None:
    """The ``count`` generations of an authorize answer, or None."""
    fields = _object(body)
    listed = None if fields is None else fields.get("generations")
    if not isinstance(listed, list) or not 0 < len(listed) == count:
        return None
    parsed = tuple(generation for item in listed if (generation := _uuid(item)) is not None)
    return parsed if len(parsed) == count else None


def status_of(headers: Mapping[str, str] | None) -> str | None:
    """An answer's status: ``ok`` or one of `REFUSALS`, else None."""
    status = None if headers is None else headers.get(STATUS_HEADER)
    return status if status == OK or status in REFUSALS else None


def budget_ms(remaining_s: float) -> int | None:
    """The whole milliseconds of ``remaining_s``, at most `MAX_BUDGET_MS`; None below one."""
    whole = math.floor(remaining_s * 1000)
    return min(whole, MAX_BUDGET_MS) if whole >= 1 else None


def budget_of(headers: Mapping[str, str] | None) -> int | None:
    """An ``ok`` read answer's budget in milliseconds: canonical ASCII digits, at least 1, else
    None."""
    value = None if headers is None else headers.get(BUDGET_HEADER)
    if value is None or not 0 < len(value) <= _BUDGET_DIGITS:
        return None
    if not (value.isascii() and value.isdigit()) or value.startswith("0"):
        return None
    return int(value)


def _encode(fields: Mapping[str, object]) -> bytes:
    return json.dumps(fields, separators=(",", ":")).encode()


def _object(body: bytes) -> dict[str, object] | None:
    if len(body) > MAX_REQUEST_BYTES:
        return None
    try:
        fields = json.loads(body)
    except ValueError:
        return None
    return fields if isinstance(fields, dict) else None


def _refs(value: object) -> tuple[Ref, ...] | None:
    if not isinstance(value, list) or not 0 < len(value) <= MAX_SOURCES:
        return None
    refs: list[Ref] = []
    for item in value:
        if not isinstance(item, list) or len(item) != 3 or not all(map(_name, item)):
            return None
        refs.append((item[0], item[1], item[2]))
    return tuple(refs)


def _name(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= MAX_NAME_CHARS and value.isascii()


def _grant(value: object) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= MAX_GRANT_CHARS
        and all("!" <= char <= "~" for char in value)
    )


def _uuid(value: object) -> UUID | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = UUID(value)
    except ValueError:
        return None
    return parsed if str(parsed) == value else None


__all__ = [
    "BUDGET_HEADER",
    "MAX_BUDGET_MS",
    "MAX_GRANT_CHARS",
    "MAX_NAME_CHARS",
    "MAX_REQUEST_BYTES",
    "MAX_SOURCES",
    "OK",
    "REFUSALS",
    "STATUS_HEADER",
    "ReadRequest",
    "budget_ms",
    "budget_of",
    "decode_generations",
    "decode_request",
    "encode_authorize",
    "encode_generations",
    "encode_read",
    "status_of",
]
