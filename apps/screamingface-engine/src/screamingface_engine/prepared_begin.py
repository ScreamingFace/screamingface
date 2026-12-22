"""The begin a claim holder signs before its run may read prepared Router inputs (C14, Unit 6).

FEATURE: Unit 6 prepared Router inputs. The worker that wins a topic's claim makes one Ed25519 key
for that claim and writes the public half into the claim at the claim's confirming revision
(`worker.topic_claim.ClaimGate`). It signs its begin with the private half; the App reads the
claim back, checks holder, revision and signature, and only then binds the claim to the durable
claim fence. A role credential on the broker says which pool sent a request, never which pod.

INVARIANT: the signature covers the topic, worker, revision, claim id and the reply subject the
App answers on, so a copy sent from another inbox, or with any field changed, verifies false.
INVARIANT: the private key never leaves the worker that made it: not the claim record, not the
run, not a log. No repr shows it.
INVARIANT: one claim revision names one claim id (`claim_id_for`), so a holder cannot mint two
grants for one confirmed claim.
INVARIANT: decoding and verification never raise on hostile input: they answer None or False.

LAYERING: a shared leaf. The worker signs with it; the App's begin service verifies with it.
"""

from __future__ import annotations

import base64
import binascii
import json
from dataclasses import dataclass, field
from typing import Final
from uuid import UUID, uuid5

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

# The largest begin body the App reads (a begin encodes to well under 1 KiB).
MAX_BEGIN_BYTES: Final = 2048
# The longest topic and worker id a begin names.
MAX_NAME_CHARS: Final = 256
_FIELDS: Final = frozenset({"topic", "worker", "revision", "claim_id", "signature"})
_DOMAIN: Final = "screamingface-engine prepared input begin v1"
# WHY a fixed namespace: a claim id is a name for (topic, worker, revision), never a secret.
_CLAIM_NAMESPACE: Final = UUID("0b6f5f6e-3f35-5d0e-9d1c-6c2a8e4f1a70")
_SIGNATURE_BYTES: Final = 64
_PUBLIC_BYTES: Final = 32
# Why a begin got no grant (`BeginAnswer`).
BEGIN_REFUSALS: Final = frozenset(
    {"superseded", "terminal", "expired", "revoked", "unavailable", "outage", "released"}
)


@dataclass(frozen=True, slots=True)
class BeginRequest:
    """What a claim holder asks the App to bind: its claim of ``topic`` at ``revision``."""

    topic: str
    worker: str
    revision: int
    claim_id: UUID


def claim_id_for(topic: str, worker: str, revision: int) -> UUID:
    """The one claim id of a claim revision."""
    return uuid5(_CLAIM_NAMESPACE, json.dumps([topic, worker, revision], separators=(",", ":")))


class BeginKey:
    """One claim's Ed25519 key: made by the worker that won the claim, kept by it alone."""

    __slots__ = ("_private", "public")

    def __init__(self, private: Ed25519PrivateKey | None = None) -> None:
        self._private = private or Ed25519PrivateKey.generate()
        # The public half, as the claim record carries it: unpadded base64url of 32 raw bytes.
        self.public: str = _b64(self._private.public_key().public_bytes_raw())

    def __repr__(self) -> str:
        return f"BeginKey(public={self.public!r})"

    __str__ = __repr__

    def sign(self, request: BeginRequest, reply: str) -> str:
        """The signature of ``request`` answered on ``reply``, as unpadded base64url."""
        return _b64(self._private.sign(_signed(request, reply)))


@dataclass(frozen=True, slots=True)
class ClaimProof:
    """A won claim's confirmed revision and its key: what the worker signs its begin with."""

    topic: str
    worker: str
    revision: int
    key: BeginKey = field(repr=False)

    def begin(self, reply: str) -> tuple[BeginRequest, str]:
        """This claim's begin request, and its signature for an answer on ``reply``."""
        request = BeginRequest(
            self.topic,
            self.worker,
            self.revision,
            claim_id_for(self.topic, self.worker, self.revision),
        )
        return request, self.key.sign(request, reply)


def verify_begin(public: object, request: BeginRequest, reply: object, signature: object) -> bool:
    """Whether ``signature`` is claim key ``public``'s, over ``request`` answered on ``reply``."""
    key_bytes = _unb64(public, _PUBLIC_BYTES)
    signed = _unb64(signature, _SIGNATURE_BYTES)
    if key_bytes is None or signed is None or not isinstance(reply, str) or not reply:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(key_bytes).verify(signed, _signed(request, reply))
    except (InvalidSignature, ValueError):
        return False
    return True


def encode_begin(request: BeginRequest, signature: str) -> bytes:
    """A begin's wire body; the reply subject is the message's own."""
    body = {
        "topic": request.topic,
        "worker": request.worker,
        "revision": request.revision,
        "claim_id": str(request.claim_id),
        "signature": signature,
    }
    return json.dumps(body, separators=(",", ":")).encode("ascii")


def decode_begin(body: bytes) -> tuple[BeginRequest, str] | None:
    """The request and signature a begin body carries, else None."""
    data = _object(body)
    if data is None or set(data) != _FIELDS:
        return None
    topic, worker, revision = data["topic"], data["worker"], data["revision"]
    claim_id, signature = _uuid(data["claim_id"]), data["signature"]
    if (
        not _name(topic)
        or not _name(worker)
        or not isinstance(revision, int)
        or isinstance(revision, bool)
        or revision < 1
        or claim_id is None
        or not isinstance(signature, str)
    ):
        return None
    assert isinstance(topic, str) and isinstance(worker, str)
    return BeginRequest(topic, worker, revision, claim_id), signature


@dataclass(frozen=True, slots=True)
class BeginAnswer:
    """The App's answer to a begin: the claim's grant, or why there is none.

    ``superseded`` and ``terminal``: another claim has the run, or the run is over; the worker
    steps aside. ``released`` and ``expired``: the worker proposes the run failed and spawns
    nothing. ``outage``: the claims bucket or the store could not answer. It and every other
    refusal (``revoked``, ``unavailable``) release the claim with no spawn, no proposal and no
    ack, so the message is delivered again until the queue's delivery limit ends the run
    ``failed(max_deliveries)`` (`worker.prepared_start.pre_spawn`).

    Raises:
        ValueError: not exactly one grant or one of `BEGIN_REFUSALS`.
    """

    grant: str | None = None
    refusal: str | None = None

    def __post_init__(self) -> None:
        granted = isinstance(self.grant, str) and bool(self.grant) and self.refusal is None
        refused = self.grant is None and self.refusal in BEGIN_REFUSALS
        if not (granted or refused):
            raise ValueError("a begin answer is one grant or one known refusal")


def encode_answer(answer: BeginAnswer) -> bytes:
    """An answer's wire body."""
    body = {"grant": answer.grant} if answer.grant is not None else {"refusal": answer.refusal}
    return json.dumps(body, separators=(",", ":")).encode("ascii")


def decode_answer(body: bytes) -> BeginAnswer | None:
    """The answer a body carries, else None."""
    data = _object(body)
    if data is None or len(data) != 1:
        return None
    try:
        return BeginAnswer(
            grant=_text(data.get("grant")) if "grant" in data else None,
            refusal=_text(data.get("refusal")) if "refusal" in data else None,
        )
    except ValueError:
        return None


def _text(value: object) -> str | None:
    """``value`` when it is ASCII text; a non-text value decodes as an empty, invalid one."""
    return value if isinstance(value, str) and value.isascii() else ""


def _signed(request: BeginRequest, reply: str) -> bytes:
    parts = [_DOMAIN, request.topic, request.worker, request.revision, str(request.claim_id), reply]
    return json.dumps(parts, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: object, size: int) -> bytes | None:
    """The ``size`` bytes unpadded base64url ``text`` encodes, else None."""
    if not isinstance(text, str) or len(text) != len(_b64(bytes(size))):
        return None
    try:
        data = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError):
        return None
    return data if len(data) == size and _b64(data) == text else None


def _object(body: bytes) -> dict[str, object] | None:
    if len(body) > MAX_BEGIN_BYTES:
        return None
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _name(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= MAX_NAME_CHARS and value.isascii()


def _uuid(value: object) -> UUID | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = UUID(value)
    except ValueError:
        return None
    return parsed if str(parsed) == value else None


__all__ = [
    "BEGIN_REFUSALS",
    "MAX_BEGIN_BYTES",
    "MAX_NAME_CHARS",
    "BeginAnswer",
    "BeginKey",
    "BeginRequest",
    "ClaimProof",
    "claim_id_for",
    "decode_answer",
    "decode_begin",
    "encode_answer",
    "encode_begin",
    "verify_begin",
]
