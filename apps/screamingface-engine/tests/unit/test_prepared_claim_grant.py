"""The per-claim grant a run reads its prepared Router inputs with (C14, Unit 6).

FEATURE: Unit 6 prepared Router inputs. STORY: as the Engine App, I mint one grant per claim at
begin and accept back only a grant I minted, unchanged, under my own key.

INVARIANT: a grant verifies only under the App key that signed it, byte for byte; any other token
verifies to None, never to a guess.
INVARIANT: no repr or str of the key, or of anything built from it, shows the secret.
INVARIANT: an unset key opens nothing; a key shorter than the hash output refuses to start.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr

from screamingface_engine.runs.prepared_grant import (
    MAX_GRANT_CHARS,
    ClaimGrant,
    GrantKey,
    grant_key,
)

SECRET = "k" * 32
OTHER = "o" * 32


def _grant(key: GrantKey, **changes: Any) -> ClaimGrant:
    base = ClaimGrant(
        admission_id=UUID("00000000-0000-4000-8000-000000000001"),
        slot_index=2,
        claim_id=UUID("00000000-0000-4000-8000-000000000002"),
        worker="worker-a",
        epoch=3,
        incarnation=UUID("00000000-0000-4000-8000-000000000003"),
        key_id=key.key_id,
        cutoff=datetime(2026, 12, 20, 12, 0, 0, 123456, tzinfo=UTC),
    )
    return replace(base, **changes)


def _forged(parts: object, secret: str = SECRET, version: str = "v1") -> str:
    """A token over arbitrary parts, signed with ``secret`` exactly as the App signs."""
    payload = json.dumps(parts, separators=(",", ":")).encode()
    body = base64.urlsafe_b64encode(payload).rstrip(b"=").decode()
    mac = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    return f"{version}.{body}.{mac}"


def _parts(key: GrantKey) -> list[object]:
    grant = _grant(key)
    return [
        str(grant.admission_id),
        grant.slot_index,
        str(grant.claim_id),
        grant.worker,
        grant.epoch,
        str(grant.incarnation),
        grant.key_id,
        grant.cutoff.isoformat(),
    ]


def test_a_signed_grant_verifies_back_to_itself() -> None:
    key = GrantKey(SECRET.encode())
    grant = _grant(key)

    token = key.sign(grant)

    assert key.verify(token) == grant
    assert token.isascii() and len(token) <= MAX_GRANT_CHARS


def test_the_forged_helper_matches_the_app_signature() -> None:
    # WHY: every malformed-content case below relies on this helper signing as the App does.
    key = GrantKey(SECRET.encode())

    assert key.verify(_forged(_parts(key))) == _grant(key)


@pytest.mark.parametrize(
    "change",
    [
        {"admission_id": uuid4()},
        {"slot_index": 3},
        {"claim_id": uuid4()},
        {"worker": "worker-b"},
        {"epoch": 4},
        {"incarnation": uuid4()},
        {"cutoff": datetime(2026, 12, 20, 12, 0, 1, tzinfo=UTC)},
    ],
)
def test_a_grant_with_any_field_changed_after_signing_verifies_to_none(
    change: dict[str, object],
) -> None:
    key = GrantKey(SECRET.encode())
    token = key.sign(_grant(key))
    version, body, mac = token.split(".")
    padded = body + "=" * (-len(body) % 4)
    parts = json.loads(base64.urlsafe_b64decode(padded))
    changed = key.sign(_grant(key, **change)).split(".")[1]

    assert key.verify(f"{version}.{changed}.{mac}") is None
    assert parts == _parts(key)


def test_a_grant_another_key_signed_verifies_to_none() -> None:
    mine, theirs = GrantKey(SECRET.encode()), GrantKey(OTHER.encode())

    assert mine.key_id != theirs.key_id
    assert mine.verify(theirs.sign(_grant(theirs))) is None
    # WHY: the other key's signature over my own key id still fails the MAC.
    assert mine.verify(_forged(_parts(mine), secret=OTHER)) is None


def test_a_flipped_signature_character_verifies_to_none() -> None:
    key = GrantKey(SECRET.encode())
    token = key.sign(_grant(key))
    flipped = token[:-1] + ("0" if token[-1] != "0" else "1")

    assert key.verify(flipped) is None


@pytest.mark.parametrize(
    "token",
    [
        "",
        "v1",
        "v1..",
        "v1.a.b.c",
        "v2.e30.00",
        "v1.!!!.00",
        "v1.e30.zz",
        "v1.\u00e9.00",
        "x" * (MAX_GRANT_CHARS + 1),
    ],
)
def test_a_malformed_token_verifies_to_none(token: str) -> None:
    assert GrantKey(SECRET.encode()).verify(token) is None


def test_a_non_string_token_verifies_to_none() -> None:
    key = GrantKey(SECRET.encode())

    assert key.verify(cast(str, b"v1.e30.00")) is None
    assert key.verify(cast(str, None)) is None


def test_another_version_signed_with_the_key_verifies_to_none() -> None:
    key = GrantKey(SECRET.encode())

    assert key.verify(_forged(_parts(key), version="v2")) is None


@pytest.mark.parametrize(
    ("index", "value"),
    [
        (0, "not-a-uuid"),
        (0, "00000000-0000-4000-8000-00000000000A"),
        (1, -1),
        (1, True),
        (1, "2"),
        (2, 7),
        (3, ""),
        (3, "w" * 257),
        (4, 0),
        (4, False),
        (4, 3.0),
        (5, "00000000000040008000000000000003"),
        (6, "another-key"),
        (7, "2026-12-20T12:00:00.123456"),
        (7, "yesterday"),
    ],
)
def test_signed_parts_out_of_their_domain_verify_to_none(index: int, value: object) -> None:
    key = GrantKey(SECRET.encode())
    parts = _parts(key)
    parts[index] = value

    assert key.verify(_forged(parts)) is None


def test_a_signed_payload_of_another_arity_or_shape_verifies_to_none() -> None:
    key = GrantKey(SECRET.encode())
    parts = _parts(key)

    assert key.verify(_forged([*parts, "extra"])) is None
    assert key.verify(_forged(parts[:-1])) is None
    assert key.verify(_forged({"parts": parts})) is None


def test_a_non_canonical_encoding_of_valid_parts_verifies_to_none() -> None:
    # INVARIANT: one grant has one token; a re-spaced payload is not the App's own.
    key = GrantKey(SECRET.encode())
    payload = json.dumps(_parts(key)).encode()  # default separators add spaces
    body = base64.urlsafe_b64encode(payload).rstrip(b"=").decode()
    mac = hmac.new(SECRET.encode(), payload, hashlib.sha256).hexdigest()

    assert key.verify(f"v1.{body}.{mac}") is None


def test_a_cutoff_in_another_offset_is_signed_as_utc() -> None:
    key = GrantKey(SECRET.encode())
    local = datetime(2026, 12, 20, 15, 0, tzinfo=timezone(timedelta(hours=3)))

    verified = key.verify(key.sign(_grant(key, cutoff=local)))

    assert verified is not None
    assert verified.cutoff == local
    assert verified.cutoff.utcoffset() == timedelta(0)


def test_a_naive_cutoff_cannot_be_signed() -> None:
    key = GrantKey(SECRET.encode())

    with pytest.raises(ValueError, match="aware"):
        key.sign(_grant(key, cutoff=datetime(2026, 12, 20, 12, 0)))


def test_a_grant_under_another_key_id_cannot_be_signed() -> None:
    key = GrantKey(SECRET.encode())

    with pytest.raises(ValueError, match="key id"):
        key.sign(_grant(key, key_id="another"))


def test_the_key_id_is_stable_and_names_no_secret_byte() -> None:
    first, again = GrantKey(SECRET.encode()), GrantKey(SECRET.encode())

    assert first.key_id == again.key_id
    assert len(first.key_id) == 16 and SECRET not in first.key_id


def test_no_repr_or_str_shows_the_secret() -> None:
    key = GrantKey(SECRET.encode())

    for text in (repr(key), str(key), repr(_grant(key))):
        assert SECRET not in text and "k" * 8 not in text


def test_the_capability_fingerprint_names_each_identity_field() -> None:
    key = GrantKey(SECRET.encode())
    when = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    admission, incarnation = uuid4(), uuid4()
    base = (admission, 0, "intent", when, incarnation)

    first = key.capability_fingerprint(*base)
    variants = [
        key.capability_fingerprint(uuid4(), 0, "intent", when, incarnation),
        key.capability_fingerprint(admission, 1, "intent", when, incarnation),
        key.capability_fingerprint(admission, 0, "other", when, incarnation),
        key.capability_fingerprint(admission, 0, "intent", when + timedelta(1), incarnation),
        key.capability_fingerprint(admission, 0, "intent", when, uuid4()),
        GrantKey(OTHER.encode()).capability_fingerprint(*base),
    ]

    assert first == key.capability_fingerprint(*base)
    assert len(set(variants)) == len(variants) and first not in variants


@pytest.mark.parametrize("unset", ["", SecretStr(""), None])
def test_an_unset_key_opens_nothing(unset: str | SecretStr | None) -> None:
    assert grant_key(unset) is None


def test_a_set_key_opens_its_grant_key() -> None:
    key = grant_key(SecretStr(SECRET))

    assert key is not None and key.key_id == GrantKey(SECRET.encode()).key_id


@pytest.mark.parametrize("short", ["x", "k" * 31, SecretStr("k" * 31)])
def test_a_key_shorter_than_the_hash_output_refuses_to_start(short: str | SecretStr) -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        grant_key(short)
