"""The prepared input read channel's wire: a run's grant asks, the App answers with a status.

FEATURE: Unit 6 prepared Router inputs (C14). A run authorizes its sources, then reads one
generation's bytes, each one request on `url4.runinput.read`.
INVARIANT: a request that is not exactly one known shape decodes to None, and is never guessed.
INVARIANT: an answer's status is one header: ``ok`` or one known refusal.
"""

from __future__ import annotations

import json
from uuid import UUID, uuid4

import pytest

from screamingface_engine import prepared_input_wire as wire

GRANT = "v1.eyJhIjoxfQ.00ff"
REFS = (("question", "question", "a" * 64), ("router_0", "definition", "b" * 64))
GENERATION = UUID("6f1c2f0e-8a8b-4c3d-9e2f-0a1b2c3d4e5f")


def test_an_authorize_request_round_trips() -> None:
    request = wire.decode_request(wire.encode_authorize(GRANT, REFS))

    assert request == wire.ReadRequest("authorize", GRANT, REFS, None)


def test_a_read_request_round_trips() -> None:
    request = wire.decode_request(wire.encode_read(GRANT, GENERATION, REFS))

    assert request == wire.ReadRequest("read", GRANT, REFS, GENERATION)


def test_the_grant_is_not_in_a_requests_repr() -> None:
    request = wire.decode_request(wire.encode_read(GRANT, GENERATION, REFS))

    assert GRANT not in repr(request)


def _body(**fields: object) -> bytes:
    base: dict[str, object] = {"op": "authorize", "grant": GRANT, "refs": [list(r) for r in REFS]}
    base.update(fields)
    return json.dumps({k: v for k, v in base.items() if v is not ...}).encode()


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"not json",
        b"[]",
        _body(op="write"),
        _body(op=...),
        _body(grant=...),
        _body(grant=""),
        _body(grant="x" * 1025),
        _body(grant="a b"),
        _body(refs=[]),
        _body(refs=[["question", "question"]]),
        _body(refs=[["question", "question", 7]]),
        _body(refs=[["q" * 65, "question", "a" * 64]]),
        _body(refs="question"),
        _body(refs=[list(REFS[0])] * 257),
        _body(extra=1),
        _body(generation=str(GENERATION)),
        _body(op="read"),
        _body(op="read", generation="not-a-uuid"),
        _body(op="read", generation=str(GENERATION).upper()),
        b'{"op":"authorize","grant":"' + b"g" * (wire.MAX_REQUEST_BYTES) + b'"}',
    ],
)
def test_a_malformed_request_decodes_to_none(body: bytes) -> None:
    assert wire.decode_request(body) is None


def test_the_limits() -> None:
    assert wire.MAX_SOURCES == 256
    assert wire.MAX_REQUEST_BYTES >= len(wire.encode_authorize(GRANT, (REFS[1],) * 256))


def test_generations_round_trip_in_order() -> None:
    generations = (uuid4(), uuid4(), GENERATION)

    assert wire.decode_generations(wire.encode_generations(generations), 3) == generations


@pytest.mark.parametrize(
    "body",
    [b"", b"{}", b'{"generations":"x"}', b'{"generations":["nope"]}', b'{"generations":[]}'],
)
def test_malformed_generations_decode_to_none(body: bytes) -> None:
    assert wire.decode_generations(body, 1) is None


def test_generations_of_another_count_decode_to_none() -> None:
    assert wire.decode_generations(wire.encode_generations((GENERATION,)), 2) is None


def test_a_status_is_ok_or_one_known_refusal() -> None:
    assert wire.status_of({wire.STATUS_HEADER: "ok"}) == "ok"
    assert wire.status_of({wire.STATUS_HEADER: "revoked"}) == "revoked"
    assert wire.status_of({wire.STATUS_HEADER: "invalid"}) == "invalid"
    assert wire.status_of({wire.STATUS_HEADER: "maybe"}) is None
    assert wire.status_of({}) is None
    assert wire.status_of(None) is None
    assert wire.REFUSALS == {
        "superseded",
        "terminal",
        "expired",
        "revoked",
        "unavailable",
        "outage",
        "released",
        "invalid",
    }
