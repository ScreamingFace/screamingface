"""The per-claim grant a run reads its prepared Router inputs with (C14, Unit 6).

FEATURE: Unit 6 prepared Router inputs. At begin the App mints one grant for the claim it has
just bound to the durable claim fence, and the worker hands it to its run over the private launch
pipe only. Every read presents it back and the App checks it, then rechecks the claim fence in the
transaction that copies bytes, so a valid signature alone releases nothing.

INVARIANT: only the App holds the key (`Settings.prepared_input_grant_key`); no worker, run or
broker message carries it. An unset key opens nothing: prepared begin and reads refuse.
INVARIANT: a grant binds admission, slot, claim, worker, epoch, authority incarnation, key id and
read cutoff, in one canonical encoding (`prepared_grant_token`): one grant has exactly one token.
INVARIANT: no repr or str of the key shows a secret byte, and nothing here logs a token.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from datetime import datetime
from typing import Final
from uuid import UUID

from pydantic import SecretStr

from screamingface_engine.prepared_grant_token import (
    MAX_GRANT_CHARS,
    MAX_WORKER_CHARS,
    VERSION,
    ClaimGrant,
    canonical,
    decode_grant,
    grant_payload,
    instant,
    token_parts,
)

# RFC 2104 / RFC 7518 3.2: an HMAC key at least as long as the hash output.
MIN_KEY_BYTES: Final = 32
_KEY_ID_LABEL: Final = b"screamingface-engine prepared input grant key id"


class GrantKey:
    """The App's grant key: signs and verifies grants, and fingerprints a derived capability.

    Raises:
        ValueError: the secret is shorter than `MIN_KEY_BYTES`.
    """

    __slots__ = ("_secret", "key_id")

    def __init__(self, secret: bytes) -> None:
        if len(secret) < MIN_KEY_BYTES:
            raise ValueError(f"the prepared input grant key must be at least {MIN_KEY_BYTES} bytes")
        self._secret = secret
        # WHY derived: one setting, so a key can never be paired with another key's id; the id
        # is a MAC, so it tells nothing about the key.
        self.key_id: str = hmac.new(secret, _KEY_ID_LABEL, hashlib.sha256).hexdigest()[:16]

    def __repr__(self) -> str:
        return f"GrantKey(key_id={self.key_id!r})"

    __str__ = __repr__

    def sign(self, grant: ClaimGrant) -> str:
        """The grant's one token: ``v1.<base64url payload>.<hex HMAC-SHA256>``.

        Raises:
            ValueError: the grant names another key id, or its cutoff is naive.
        """
        if grant.key_id != self.key_id:
            raise ValueError("a grant is signed only under its own key id")
        if grant.cutoff.utcoffset() is None:
            raise ValueError("a grant cutoff must be timezone-aware")
        payload = grant_payload(grant)
        body = base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")
        return f"{VERSION}.{body}.{self._mac(payload)}"

    def verify(self, token: str) -> ClaimGrant | None:
        """The grant ``token`` encodes when this key signed exactly it, else None."""
        payload = self._authentic(token)
        grant = None if payload is None else decode_grant(payload)
        # INVARIANT: one grant, one token: a payload that is not the canonical encoding of the
        # grant it decodes to (re-spaced, re-cased, another offset) is not one this key signed.
        if grant is None or grant.key_id != self.key_id or grant_payload(grant) != payload:
            return None
        return grant

    def capability_fingerprint(
        self,
        admission_id: UUID,
        slot_index: int,
        accepted_ref: str,
        cutoff: datetime,
        incarnation: UUID,
    ) -> str:
        """The identity of an admission capability as begin derives it from the locked rows.

        WHY an identity and not a credential: ``claim_grants.capability_fingerprint`` compares a
        retried begin with the claim it minted; nothing is authorized by presenting it.
        """
        parts = (
            str(admission_id),
            slot_index,
            accepted_ref,
            instant(cutoff),
            str(incarnation),
            self.key_id,
        )
        return hashlib.sha256(canonical(parts)).hexdigest()

    def _mac(self, payload: bytes) -> str:
        return hmac.new(self._secret, payload, hashlib.sha256).hexdigest()

    def _authentic(self, token: object) -> bytes | None:
        """The payload of a well-formed token whose MAC this key made, else None."""
        parts = token_parts(token)
        if parts is None:
            return None
        payload, mac = parts
        return payload if hmac.compare_digest(mac, self._mac(payload)) else None


def grant_key(setting: SecretStr | str | None) -> GrantKey | None:
    """The App's grant key from its setting, or None when it is unset (prepared reads refuse).

    Raises:
        ValueError: a set key shorter than `MIN_KEY_BYTES`; the App must not start with it.
    """
    secret = setting.get_secret_value() if isinstance(setting, SecretStr) else setting
    if not secret:
        return None
    return GrantKey(secret.encode("utf-8"))


def usable_key_id(setting: SecretStr | str | None) -> str | None:
    """The id of the grant key an admission is written under; None when ``setting`` holds no
    usable key, so the admission fails closed."""
    try:
        key = grant_key(setting)
    except ValueError:
        return None
    return None if key is None else key.key_id


__all__ = [
    "MAX_GRANT_CHARS",
    "MAX_WORKER_CHARS",
    "MIN_KEY_BYTES",
    "ClaimGrant",
    "GrantKey",
    "grant_key",
    "usable_key_id",
]
