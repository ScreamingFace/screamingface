"""``PUT /v1/router-inputs`` over HTTP: the order of its answers, and what each one reads (C14).

FEATURE: Unit 6 prepared Router inputs, explicit preparation.
INVARIANT: identity (401), then the dormant gate (400), then the path (422), the media type (415)
and a declared length over the kind cap (413). Each answers before any body byte or store call;
only then do the store's answers come (200, 429/503, 413/422/503).
INVARIANT: a body that stalls ends in a code-less 503 that closes the connection, after the store
has released the reservation. Closing it with zero bytes instead is later work.
WHY a stand-in store: these tests pin the route, which only maps what the store answers;
`test_router_inputs_put_postgres.py` drives the same route over the real store.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from router_inputs_support import (
    ALICE,
    HEX,
    JSON,
    QUESTION,
    TEXT,
    Upload,
    assert_closing_503,
    engine,
    head,
    is_private,
    leave_mid_body,
    path,
    put,
)
from starlette.requests import ClientDisconnect

from screamingface_engine.rest import router_inputs
from screamingface_engine.rest.capped_body import BodyTooLarge
from screamingface_engine.runs.prepared_input_quota import CapacityRefused
from screamingface_engine.runs.prepared_inputs import (
    BodyRejected,
    ReservationLost,
    StoredInput,
    StoreUnavailable,
)
from screamingface_engine.runs.records import owner_key

pytestmark = pytest.mark.asyncio

EXPIRES = datetime(2026, 12, 21, 10, 0, 59, 999_999, tzinfo=UTC)


class StandIn:
    """A store that records each PUT and answers ``outcome``, after the body when ``reads``."""

    def __init__(self, outcome: BaseException | None = None, *, reads: bool = True) -> None:
        self.outcome = outcome
        self.reads = reads
        self.calls: list[tuple[str, str, str, int | None]] = []
        self.read_error: BaseException | None = None

    async def put_definition(
        self, owner: str, sha256: str, declared: int | None, read_body: Reader
    ) -> StoredInput:
        return await self._put("definition", owner, sha256, declared, read_body)

    async def put_question(
        self, owner: str, sha256: str, declared: int | None, read_body: Reader
    ) -> StoredInput:
        return await self._put("question", owner, sha256, declared, read_body)

    async def _put(
        self, kind: Any, owner: str, sha256: str, declared: int | None, read_body: Reader
    ) -> StoredInput:
        self.calls.append((kind, owner, sha256, declared))
        data = b""
        if self.reads:
            try:
                data = await read_body()
            except BaseException as exc:
                self.read_error = exc
                raise
        if self.outcome is not None:
            raise self.outcome
        return StoredInput(kind, sha256, len(data), EXPIRES)


Reader = Callable[[], Awaitable[bytes]]


@pytest.mark.parametrize("stored", [False, True], ids=["dormant", "store"])
@pytest.mark.parametrize(
    "identity",
    [{}, {"X-User-Email": ""}, {"X-User-Email": "  "}, {"URL4-Capability": "a.b.c"}],
    ids=["absent", "empty", "blank", "capability-only"],
)
async def test_identity_answers_first_and_reads_no_body(
    stored: bool, identity: dict[str, str]
) -> None:
    # A capability token grants nothing here, and a disabled node still asks who.
    store = StandIn() if stored else None
    upload = Upload(QUESTION)
    headers = {"Content-Type": TEXT, "Expect": "100-continue", **identity}

    response = await put(engine(store), path(), headers, upload)

    assert (response.status_code, response.json()["code"]) == (401, "identity_required")
    assert upload.pulled == 0
    assert store is None or store.calls == []


@pytest.mark.parametrize(
    ("kind", "hexdigest"),
    [("question", HEX), ("questions", HEX), ("question", HEX[:63]), ("definition", HEX.upper())],
    ids=["well-formed", "unknown-kind", "short-hex", "upper-hex"],
)
async def test_a_dormant_node_answers_one_400_before_the_path_and_any_body_byte(
    kind: str, hexdigest: str
) -> None:
    # The gate is a dependency, so it answers before the handler checks the path.
    upload = Upload(QUESTION)

    response = await put(engine(None), path(kind, hexdigest), head("image/png"), upload)

    problem = response.json()
    assert (response.status_code, problem["code"]) == (400, "invalid_request")
    assert problem["detail"] == router_inputs.DORMANT_DETAIL
    assert "retry-after" not in response.headers and is_private(response)
    assert upload.pulled == 0


@pytest.mark.parametrize(
    "target", [f"/v1/router-inputs/question/sha512/{HEX}", path() + "/extra"], ids=str
)
async def test_a_path_outside_the_template_is_not_this_route(target: str) -> None:
    upload = Upload(QUESTION)
    response = await put(engine(StandIn()), target, head(), upload)
    assert (response.status_code, upload.pulled) == (404, 0)


@pytest.mark.parametrize(
    ("kind", "hexdigest"),
    [("questions", HEX), ("question", HEX[:63]), ("question", HEX.upper()), ("question", "g" * 64)],
    ids=["unknown-kind", "short-hex", "upper-hex", "not-hex"],
)
async def test_a_malformed_path_is_422_before_any_body_byte(kind: str, hexdigest: str) -> None:
    store, upload = StandIn(), Upload(QUESTION)

    response = await put(engine(store), path(kind, hexdigest), head(), upload)

    assert (response.status_code, response.json()["code"]) == (422, "invalid_request")
    assert is_private(response) and upload.pulled == 0 and store.calls == []


@pytest.mark.parametrize(
    ("kind", "media"),
    [
        ("question", TEXT),
        ("question", "TEXT/PLAIN;Charset=UTF-8"),
        ("question", 'text/plain; charset="utf-8"'),
        # RFC 9110 s5.6.4: a quoted-pair stands for the character it escapes.
        ("question", 'text/plain; charset="utf\\-8"'),
        ("question", "text/plain ;charset=utf-8"),
        ("definition", JSON),
        ("definition", "application/json; charset=utf-8"),
        ("definition", 'Application/JSON; CHARSET="UTF-8"'),
    ],
)
async def test_an_equivalent_media_type_spelling_is_accepted(kind: str, media: str) -> None:
    # Type, subtype and parameters match case-insensitively; a value may be quoted.
    store = StandIn()
    response = await put(engine(store), path(kind), head(media))
    assert response.status_code == 200 and len(store.calls) == 1


@pytest.mark.parametrize(
    ("kind", "media"),
    [
        ("question", None),
        ("question", "text/plain"),
        ("question", "text/plain; charset=latin-1"),
        ("question", "text/plain; charset=utf-8; format=flowed"),
        ("question", "text/plain; charset=utf-8; charset=utf-8"),
        ("question", "text/plain; charset = utf-8"),
        ("question", "text/plain; charset"),
        # An unterminated quote: dropping its first and last characters would read utf-8.
        ("question", 'text/plain; charset="utf-88'),
        ("question", JSON),
        ("definition", "application/json; charset=latin-1"),
        ("definition", "application/json; profile=x"),
        ("definition", "application/jsonx"),
        ("definition", TEXT),
    ],
)
async def test_any_other_media_type_is_415_before_any_body_byte(
    kind: str, media: str | None
) -> None:
    store, upload = StandIn(), Upload(QUESTION)

    response = await put(engine(store), path(kind), head(media), upload)

    assert (response.status_code, response.json()["code"]) == (415, "invalid_request")
    assert is_private(response) and upload.pulled == 0 and store.calls == []


@pytest.mark.parametrize(("kind", "media"), [("question", TEXT), ("definition", JSON)])
async def test_a_repeated_content_type_is_415_before_any_body_byte(kind: str, media: str) -> None:
    # WHY: Content-Type is a singleton field (RFC 9110 s5.3, s8.3): two field lines name no one
    # media type, even when each alone would be accepted.
    store, upload = StandIn(), Upload(QUESTION)
    headers = [*head(None).items(), ("Content-Type", media), ("Content-Type", media)]

    response = await put(engine(store), path(kind), headers, upload)

    assert (response.status_code, response.json()["code"]) == (415, "invalid_request")
    assert is_private(response) and upload.pulled == 0 and store.calls == []


@pytest.mark.parametrize(
    ("kind", "media", "cap"), [("question", TEXT, 16_384), ("definition", JSON, 65_536)]
)
async def test_a_declared_length_over_the_kind_cap_is_413_before_the_body(
    kind: str, media: str, cap: int
) -> None:
    store, upload = StandIn(), Upload(b"x")
    headers = head(media, **{"Content-Length": str(cap + 1)})

    response = await put(engine(store), path(kind), headers, upload)

    assert (response.status_code, response.json()["code"]) == (413, "request_too_large")
    assert is_private(response) and upload.pulled == 0 and store.calls == []


@pytest.mark.parametrize(
    ("missing", "expected"),
    [
        ("nothing", 401),
        ("identity", 400),
        ("store", 422),
        ("path", 415),
        ("media", 413),
    ],
)
async def test_the_head_refusals_answer_in_order(missing: str, expected: int) -> None:
    # Each row fixes one more fault than the last: the first fault left decides the answer.
    fixed = ["nothing", "identity", "store", "path", "media"]
    fixed = fixed[: fixed.index(missing) + 1]
    headers = {"Content-Length": "99999"}
    headers["Content-Type"] = TEXT if "media" in fixed else "image/png"
    if "identity" in fixed:
        headers["X-User-Email"] = ALICE
    target = path() if "path" in fixed else path("questions")

    response = await put(engine(StandIn() if "store" in fixed else None), target, headers)

    assert response.status_code == expected


async def test_a_stored_input_answers_its_receipt_privately() -> None:
    store = StandIn()

    response = await put(engine(store), path(), head())

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json" and is_private(response)
    # The C14 receipt: five keys in this order; the expiry floored to the whole second, in UTC.
    assert response.content == (
        b'{"contract":"router-input-ref-v1","kind":"question","sha256":"sha256:'
        + HEX.encode()
        + b'","size_bytes":26,"expires_at":"2026-12-21T10:00:59Z"}'
    )
    assert store.calls == [("question", owner_key(ALICE), HEX, 26)]


async def test_a_declared_length_at_the_cap_reaches_the_store() -> None:
    store = StandIn()
    await put(engine(store), path("definition"), head(JSON, **{"Content-Length": "65536"}))
    assert store.calls[0][3] == 65_536


@pytest.mark.parametrize(("principal", "status"), [(True, 429), (False, 503)])
async def test_a_capacity_refusal_is_code_less_with_its_estimate(
    principal: bool, status: int
) -> None:
    # Before any body byte; the narrowest scope names the status.
    upload = Upload(QUESTION)
    refused = CapacityRefused(principal=principal, retry_after=50)

    response = await put(engine(StandIn(refused, reads=False)), path(), head(), upload)

    assert response.status_code == status and "code" not in response.json()
    assert response.headers["retry-after"] == "50" and is_private(response)
    assert upload.pulled == 0


@pytest.mark.parametrize(
    ("failure", "reads"),
    [(StoreUnavailable("down"), False), (ReservationLost(), True)],
    ids=["store-down", "reservation-lost"],
)
async def test_a_store_failure_is_a_code_less_503_retry_in_5(
    failure: BaseException, reads: bool
) -> None:
    # An unknown outcome or a reclaimed reservation: a retry is safe.
    response = await put(engine(StandIn(failure, reads=reads)), path(), head())

    assert response.status_code == 503 and "code" not in response.json()
    assert response.headers["retry-after"] == "5" and is_private(response)


async def test_a_body_that_is_not_its_object_is_422() -> None:
    response = await put(engine(StandIn(BodyRejected("no"))), path(), head())
    assert (response.status_code, response.json()["code"]) == (422, "invalid_request")
    assert is_private(response)


async def test_a_body_streamed_past_the_cap_is_413_at_the_crossing_chunk() -> None:
    # One 20,000-byte chunk and no Content-Length: counted, refused, nothing more pulled.
    store, upload = StandIn(), Upload(b"x" * 20_000, b"never pulled")

    response = await put(engine(store), path(), head(), upload)

    assert (response.status_code, response.json()["code"]) == (413, "request_too_large")
    assert upload.pulled == 1 and isinstance(store.read_error, BodyTooLarge)
    assert store.calls == [("question", owner_key(ALICE), HEX, None)]


async def test_a_body_that_pauses_past_the_idle_bound_ends_in_a_closing_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The idle bound: the store has released the reservation before this answer.
    monkeypatch.setattr(router_inputs, "IDLE_S", 0.2)
    store, upload = StandIn(), Upload(QUESTION[:5], QUESTION[5:], pause=5.0)

    response = await asyncio.wait_for(put(engine(store), path(), head(), upload), 10)

    assert_closing_503(response)
    assert upload.pulled == 1 and isinstance(store.read_error, TimeoutError)


async def test_a_body_that_keeps_arriving_is_read_whole_past_one_idle_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Each body byte moves the idle bound on, so a steady body may outlast one bound.
    monkeypatch.setattr(router_inputs, "IDLE_S", 0.3)
    store = StandIn()
    upload = Upload(*(QUESTION[at : at + 5] for at in range(0, len(QUESTION), 5)), pause=0.1)

    response = await asyncio.wait_for(put(engine(store), path(), head(), upload), 10)

    assert response.status_code == 200 and response.json()["size_bytes"] == len(QUESTION)
    assert upload.pulled == 6 and store.read_error is None


async def test_a_body_that_never_sends_a_byte_ends_in_a_closing_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The idle bound from the reservation: it runs before the first body byte, not only between
    # bytes (an empty ASGI chunk carries no byte, so it moves nothing on).
    monkeypatch.setattr(router_inputs, "IDLE_S", 0.2)
    store, upload = StandIn(), Upload(b"", QUESTION, pause=5.0)

    response = await asyncio.wait_for(put(engine(store), path(), head(), upload), 10)

    assert_closing_503(response)
    assert upload.pulled == 1 and isinstance(store.read_error, TimeoutError)


async def test_a_body_that_trickles_past_the_total_bound_ends_in_a_closing_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The total bound: each byte arrives within the idle bound, the whole body does not.
    monkeypatch.setattr(router_inputs, "IDLE_S", 0.4)
    monkeypatch.setattr(router_inputs, "TOTAL_S", 0.5)
    store, upload = StandIn(), Upload(*(bytes([byte]) for byte in QUESTION), pause=0.1)

    response = await asyncio.wait_for(put(engine(store), path(), head(), upload), 10)

    assert_closing_503(response)
    assert 3 <= upload.pulled < len(QUESTION) and isinstance(store.read_error, TimeoutError)


async def test_a_client_that_leaves_mid_body_ends_with_its_reservation_released() -> None:
    store = StandIn()

    sent, unread = await leave_mid_body(engine(store))

    assert isinstance(store.read_error, ClientDisconnect)
    assert sent[0]["status"] == 503 and unread == []
