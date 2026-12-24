"""The begin request a claim holder signs, and the App verifies, before any grant (C14, Unit 6).

FEATURE: Unit 6 prepared Router inputs. The worker that won a topic's claim makes one Ed25519 key
for it, writes the public half into the claim at its confirming revision, and signs its begin
with the private half; the App checks that signature against the claim it reads back.
INVARIANT: the signature covers the topic, worker, revision, claim id and the reply subject, so
a copy of the request sent from another inbox, or with any field changed, verifies false.
INVARIANT: verification and decoding never raise on hostile input; they answer False or None.
INVARIANT: one claim revision names one claim id.
"""

from __future__ import annotations

import base64
import json
from uuid import UUID, uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from screamingface_engine.prepared_begin import (
    BEGIN_REFUSALS,
    MAX_BEGIN_BYTES,
    BeginAnswer,
    BeginKey,
    BeginRequest,
    ClaimProof,
    claim_id_for,
    decode_answer,
    decode_begin,
    encode_answer,
    encode_begin,
    verify_begin,
)

TOPIC = "a" * 64
WORKER = "runner-0:1234"
INBOX = "_INBOX.holder.1"


def _request(
    topic: str = TOPIC, worker: str = WORKER, revision: int = 7, claim_id: UUID | None = None
) -> BeginRequest:
    return BeginRequest(topic, worker, revision, claim_id or claim_id_for(topic, worker, revision))


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def test_a_signed_begin_verifies_under_its_public_key() -> None:
    key = BeginKey()
    request = _request()

    assert verify_begin(key.public, request, INBOX, key.sign(request, INBOX))


@pytest.mark.parametrize(
    "changed",
    [
        _request(topic="b" * 64, claim_id=claim_id_for(TOPIC, WORKER, 7)),
        _request(worker="runner-1:1234", claim_id=claim_id_for(TOPIC, WORKER, 7)),
        _request(revision=8, claim_id=claim_id_for(TOPIC, WORKER, 7)),
        _request(claim_id=uuid4()),
    ],
)
def test_a_changed_field_does_not_verify(changed: BeginRequest) -> None:
    key = BeginKey()
    signature = key.sign(_request(), INBOX)

    assert not verify_begin(key.public, changed, INBOX, signature)


def test_the_same_request_from_another_inbox_does_not_verify() -> None:
    key = BeginKey()
    request = _request()

    assert not verify_begin(key.public, request, "_INBOX.copier.1", key.sign(request, INBOX))


def test_another_claims_key_does_not_verify() -> None:
    request = _request()

    assert not verify_begin(BeginKey().public, request, INBOX, BeginKey().sign(request, INBOX))


@pytest.mark.parametrize(
    ("public", "signature"),
    [
        (None, "x"),
        ("", "x"),
        ("not base64 !", "x"),
        (_b64(b"short"), "x"),
        ("valid", None),
        ("valid", "!!"),
        ("valid", _b64(b"\0" * 64)),
        ("valid", "A" * 5000),
    ],
)
def test_malformed_keys_and_signatures_answer_false(public: object, signature: object) -> None:
    key = BeginKey()
    real_public = key.public if public == "valid" else public

    assert verify_begin(real_public, _request(), INBOX, signature) is False


def test_one_revision_names_one_claim_id() -> None:
    assert claim_id_for(TOPIC, WORKER, 7) == claim_id_for(TOPIC, WORKER, 7)
    ids = {
        claim_id_for(TOPIC, WORKER, 7),
        claim_id_for("b" * 64, WORKER, 7),
        claim_id_for(TOPIC, "runner-1:1234", 7),
        claim_id_for(TOPIC, WORKER, 8),
    }
    assert len(ids) == len(["topic", "other topic", "other worker", "other revision"])


def test_a_proof_signs_the_begin_of_its_own_claim() -> None:
    proof = ClaimProof(TOPIC, WORKER, 7, BeginKey())

    request, signature = proof.begin(INBOX)

    assert request == _request()
    assert verify_begin(proof.key.public, request, INBOX, signature)


def test_no_repr_shows_the_private_key() -> None:
    private = Ed25519PrivateKey.generate()
    key = BeginKey(private)
    secret = private.private_bytes_raw()

    assert secret.hex() not in repr(key)
    assert _b64(secret) not in repr(key)
    assert _b64(secret) not in repr(ClaimProof(TOPIC, WORKER, 7, key))


def test_the_wire_body_round_trips() -> None:
    key = BeginKey()
    request = _request()
    signature = key.sign(request, INBOX)

    assert decode_begin(encode_begin(request, signature)) == (request, signature)


def _body(**changes: object) -> bytes:
    base: dict[str, object] = {
        "topic": TOPIC,
        "worker": WORKER,
        "revision": 7,
        "claim_id": str(claim_id_for(TOPIC, WORKER, 7)),
        "signature": "sig",
    }
    base.update(changes)
    return json.dumps(base).encode()


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"not json",
        b"[]",
        _body(revision=True),
        _body(revision=-1),
        _body(revision="7"),
        _body(claim_id=str(uuid4()).upper()),
        _body(claim_id="not a uuid"),
        _body(topic=""),
        _body(topic="t" * 257),
        _body(worker=""),
        _body(worker="w" * 257),
        _body(signature=7),
        _body(extra="field"),
        json.dumps({"topic": TOPIC}).encode(),
        b" " * (MAX_BEGIN_BYTES + 1),
        b"\xff\xfe",
    ],
)
def test_a_malformed_body_decodes_to_none(body: bytes) -> None:
    assert decode_begin(body) is None


@pytest.mark.parametrize(
    "answer",
    [BeginAnswer(grant="v1.body.mac")]
    + [BeginAnswer(refusal=refusal) for refusal in sorted(BEGIN_REFUSALS)],
)
def test_an_answer_round_trips(answer: BeginAnswer) -> None:
    assert decode_answer(encode_answer(answer)) == answer


def test_the_refusals_a_begin_can_answer() -> None:
    assert BEGIN_REFUSALS == {
        "superseded",
        "terminal",
        "expired",
        "revoked",
        "unavailable",
        "outage",
        "released",
    }


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"{}",
        b'{"grant":"g","refusal":"outage"}',
        b'{"grant":""}',
        b'{"grant":7}',
        b'{"refusal":"maybe"}',
        b'{"refusal":"outage","extra":1}',
        b'{"grant":"' + b"g" * MAX_BEGIN_BYTES + b'"}',
        b"[]",
    ],
)
def test_a_malformed_answer_decodes_to_none(body: bytes) -> None:
    assert decode_answer(body) is None


@pytest.mark.parametrize(
    "fields", [{}, {"grant": "g", "refusal": "outage"}, {"refusal": "maybe"}, {"grant": ""}]
)
def test_an_answer_is_one_grant_or_one_known_refusal(fields: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="one grant or one known refusal"):
        BeginAnswer(**fields)
