"""The token of a per-claim prepared input grant: its one encoding, and a read without its key.

FEATURE: Unit 6 prepared Router inputs (C14). The App signs and verifies grants with its own key
(`runs.prepared_grant.GrantKey`). A worker that began a prepared root GET holds its child's grant
and names that grant's claim and epoch in the run's end report; it reads them here, with no key.

INVARIANT: one grant has exactly one encoding, read the same way on both sides.
INVARIANT: `read_grant` checks no MAC, so what it returns is a claim, never proof: the App checks
an end report's pair against its own granted rows, and a read presents the token back to be
verified. Nothing here logs a token.

LAYERING: a shared leaf: the App and the worker both import it.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final
from uuid import UUID

# The longest token a grant may be; a grant encodes to about 330 characters.
MAX_GRANT_CHARS: Final = 1024
# The longest worker id a grant names (a pod name and a suffix).
MAX_WORKER_CHARS: Final = 256
VERSION: Final = "v1"
_BODY: Final = re.compile(r"[A-Za-z0-9_-]+")
_MAC: Final = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True, slots=True)
class ClaimGrant:
    """One claim's read grant, as minted at begin and recorded in ``claim_grants``."""

    admission_id: UUID
    slot_index: int
    claim_id: UUID
    worker: str
    epoch: int
    incarnation: UUID
    key_id: str
    cutoff: datetime


def canonical(parts: tuple[object, ...]) -> bytes:
    """The one byte encoding of ``parts`` that a MAC or a fingerprint is taken over."""
    return json.dumps(parts, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def instant(moment: datetime) -> str:
    """``moment`` as the text a grant or a fingerprint names it by."""
    return moment.astimezone(UTC).isoformat()


def grant_payload(grant: ClaimGrant) -> bytes:
    """The payload a token of ``grant`` carries."""
    return canonical(
        (
            str(grant.admission_id),
            grant.slot_index,
            str(grant.claim_id),
            grant.worker,
            grant.epoch,
            str(grant.incarnation),
            grant.key_id,
            instant(grant.cutoff),
        )
    )


def token_parts(token: object) -> tuple[bytes, str] | None:
    """The payload and MAC of a token of the right version, alphabet and length, else None."""
    if not isinstance(token, str) or len(token) > MAX_GRANT_CHARS or not token.isascii():
        return None
    pieces = token.split(".")
    well_formed = (
        len(pieces) == len(("version", "body", "mac"))
        and pieces[0] == VERSION
        and _BODY.fullmatch(pieces[1]) is not None
        and _MAC.fullmatch(pieces[2]) is not None
    )
    if not well_formed:
        return None
    payload = _unpadded(pieces[1])
    return None if payload is None else (payload, pieces[2])


def decode_grant(payload: bytes) -> ClaimGrant | None:
    """The grant a payload names when every part is in its domain, else None."""
    return _grant(_decoded(payload))


def read_grant(token: object) -> ClaimGrant | None:
    """The grant ``token`` names, read without its MAC; None when it is not a grant's token."""
    parts = token_parts(token)
    return None if parts is None else decode_grant(parts[0])


def _decoded(payload: bytes) -> object:
    try:
        return json.loads(payload)
    except ValueError:
        return None


def _grant(parts: object) -> ClaimGrant | None:
    if not isinstance(parts, list) or len(parts) != len(ClaimGrant.__dataclass_fields__):
        return None
    admission, slot, claim, worker, epoch, incarnation, key_id, cutoff = parts
    ids = [_uuid(admission), _uuid(claim), _uuid(incarnation)]
    when = _aware(cutoff)
    if (
        None in ids
        or when is None
        or not _count(slot, minimum=0)
        or not _count(epoch, minimum=1)
        or not isinstance(worker, str)
        or not 0 < len(worker) <= MAX_WORKER_CHARS
        or not isinstance(key_id, str)
    ):
        return None
    admission_id, claim_id, incarnation_id = ids
    assert admission_id is not None and claim_id is not None and incarnation_id is not None
    assert isinstance(slot, int) and isinstance(epoch, int)
    return ClaimGrant(admission_id, slot, claim_id, worker, epoch, incarnation_id, key_id, when)


def _unpadded(body: str) -> bytes | None:
    try:
        return base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
    except (binascii.Error, ValueError):
        return None


def _uuid(value: object) -> UUID | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = UUID(value)
    except ValueError:
        return None
    # WHY: only the canonical lowercase hyphenated text is a signed id; `canonical` rechecks it.
    return parsed if str(parsed) == value else None


def _aware(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.utcoffset() is not None else None


def _count(value: object, *, minimum: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


__all__ = [
    "MAX_GRANT_CHARS",
    "MAX_WORKER_CHARS",
    "VERSION",
    "ClaimGrant",
    "canonical",
    "decode_grant",
    "grant_payload",
    "instant",
    "read_grant",
    "token_parts",
]
