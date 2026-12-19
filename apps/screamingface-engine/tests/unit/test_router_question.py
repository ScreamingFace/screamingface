"""A prepared Router question: its closed reference, its exact bytes and its one handoff (C3).

FEATURE: Router Recipe extension, Unit 6 prepared question. STORY: as the Engine running the sole
standalone prepared-question root, the question bytes the authority releases become the C4 input
document unchanged, or its failure with the C14 code; only the run's own answer takes it, once.

INVARIANT: 1 to 16,384 raw bytes inclusive, their SHA-256 equal to the reference, strict UTF-8;
no trim, BOM stripping or normalization. An empty question is ``router_input_invalid``.
INVARIANT: a refusal or an outage is data (a C4 ``failed`` document), never a run failure.
INVARIANT: the handoff moves empty -> pending -> delivered -> consumed under this run's token
only; revoke is terminal. Equal text is a consistency check, never authority.
INVARIANT: at ADMIT a reserved input code is accepted once, only as this run's seeded document for
its consumer binding, inside the open seeded scope.
"""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
from typing import Any

import pytest
from test_router_input_authority import _Authority

from screamingface_engine.world.router_prepared_input import (
    QUESTION_BINDING,
    BoundSource,
    SourceBinding,
)
from screamingface_engine.world.router_question import (
    MAX_QUESTION_BYTES,
    HandoffToken,
    QuestionHandoff,
    question_digest,
    question_document,
    read_question,
    require_seeded_input,
    seeded_input,
)
from screamingface_engine.world.router_steps import compact_json, failed_document

_CODE = "benchmark_contract_error"


def _hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _ref(**changes: Any) -> str:
    document: dict[str, Any] = {
        "contract": "router-input-ref-v1",
        "kind": "question",
        "sha256": "sha256:" + "ab" * 32,
    }
    document.update(changes)
    return json.dumps(document, separators=(",", ":"))


# --- the closed reference ------------------------------------------------------------------------


def test_the_closed_reference_names_its_bare_digest() -> None:
    assert question_digest(_ref()) == "ab" * 32
    assert question_digest(json.dumps(json.loads(_ref()), indent=1)) == "ab" * 32


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(_ref(size_bytes=1), id="fourth-key"),
        pytest.param(_ref(kind="definition"), id="kind-definition"),
        pytest.param(_ref(contract="router-input-ref-v2"), id="other-contract"),
        pytest.param(_ref(sha256="sha256:" + "AB" * 32), id="uppercase"),
        pytest.param(_ref(sha256="ab" * 32), id="no-prefix"),
        pytest.param(_ref(sha256="sha256:" + "ab" * 31 + "a"), id="63-digits"),
        pytest.param(_ref(sha256=1), id="digest-not-a-string"),
        pytest.param(_ref()[:-1] + ',"kind":"question"}', id="duplicate-key"),
        pytest.param('{"contract":"router-input-ref-v1","kind":"question"}', id="no-digest"),
        pytest.param("[" + _ref() + "]", id="array"),
        pytest.param("not json", id="not-json"),
        pytest.param(" " * 300 + _ref(), id="oversize"),
    ],
)
def test_anything_but_the_closed_reference_names_nothing(text: str) -> None:
    assert question_digest(text) is None


# --- the exact bytes ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("x", id="one-byte"),
        pytest.param(" \n\t ", id="whitespace-only"),
        pytest.param("\ufeffhi\r\n", id="bom-and-crlf-kept"),
        pytest.param("e\u0301", id="not-normalized"),
        pytest.param("\u00e9" * 8191 + "a", id="16383-bytes"),
        pytest.param("\u00e9" * 8192, id="16384-bytes"),
        pytest.param("\U0001f600" * 4096, id="16384-bytes-four-byte"),
    ],
)
def test_verified_bytes_are_the_inline_input_document_unchanged(text: str) -> None:
    data = text.encode("utf-8")
    assert len(data) <= MAX_QUESTION_BYTES == 16_384
    assert question_document(data, _hex(data)) == compact_json({"input": text})


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"", id="empty"),
        pytest.param(("\u00e9" * 8192 + "a").encode(), id="16385-bytes"),
        pytest.param(b"\xff", id="not-utf8"),
        pytest.param(b"\xed\xa0\x80", id="lone-surrogate"),
        pytest.param(b"a\xc3", id="truncated"),
    ],
)
def test_other_bytes_are_invalid(data: bytes) -> None:
    from screamingface_engine.world.router_prepared_input import PreparedInputInvalid

    with pytest.raises(PreparedInputInvalid):
        question_document(data, _hex(data))


def test_bytes_of_another_digest_are_invalid() -> None:
    from screamingface_engine.world.router_prepared_input import PreparedInputInvalid

    with pytest.raises(PreparedInputInvalid):
        question_document(b"hi", _hex(b"ho"))


# --- the authorized read delivers data, success or failure ---------------------------------------


@pytest.mark.asyncio
async def test_the_question_is_authorized_alone_then_read_once() -> None:
    data = b"Which integral solves this?"
    authority = _Authority(rows={_hex(data): data})

    document = await read_question(authority, _hex(data))

    assert document == compact_json({"input": "Which integral solves this?"})
    assert authority.authorized == [(SourceBinding(QUESTION_BINDING, "question", _hex(data)),)]
    assert len(authority.reads) == 1


_UNAVAILABLE, _OUTAGE = ("router_input_unavailable", True), ("router_input_unavailable", False)


@pytest.mark.parametrize(
    ("options", "data", "stored", "expected"),
    [
        pytest.param({}, b"hi", False, _UNAVAILABLE, id="B4-missing"),
        pytest.param({"denied": {QUESTION_BINDING}}, b"hi", True, _UNAVAILABLE, id="B4-denied"),
        pytest.param(
            {"revoke_after_authorize": {QUESTION_BINDING}},
            b"hi",
            True,
            _UNAVAILABLE,
            id="B4-revoked-before-read",
        ),
        pytest.param({}, b"", True, ("router_input_invalid", True), id="B5-empty"),
        pytest.param({}, b"\xff", True, ("router_input_invalid", True), id="B5-not-utf8"),
        pytest.param({}, b"a" * 16_385, True, ("router_input_invalid", True), id="B5-over-cap"),
        pytest.param({"outage": "authorize"}, b"hi", True, _OUTAGE, id="B6-authorize"),
        pytest.param({"outage": "read"}, b"hi", True, _OUTAGE, id="B6-read"),
        pytest.param(
            {"reply": lambda bound: (*bound, *bound)}, b"hi", True, _OUTAGE, id="B6-broken-reply"
        ),
    ],
)
@pytest.mark.asyncio
async def test_a_question_the_run_cannot_use_is_its_failure_document(
    options: dict[str, Any], data: bytes, stored: bool, expected: tuple[str, bool]
) -> None:
    authority = _Authority(rows={_hex(data): data} if stored else {}, **options)

    document = await read_question(authority, _hex(data))

    assert document == failed_document(*expected)


@pytest.mark.asyncio
async def test_cancellation_during_the_read_delivers_nothing() -> None:
    authority = _Authority(gate=asyncio.Event())
    task = asyncio.ensure_future(read_question(authority, "ab" * 32))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert authority.reads == []


# --- the handoff ---------------------------------------------------------------------------------


def _handoff() -> tuple[QuestionHandoff, HandoffToken]:
    token = HandoffToken()
    return QuestionHandoff(token), token


def _refused(action: Any) -> None:
    with pytest.raises(Exception) as caught:
        action()
    assert getattr(caught.value, "code", None) == _CODE


def test_the_delivered_document_is_taken_once_by_its_token() -> None:
    handoff, token = _handoff()
    handoff.reserve(token)
    handoff.deliver(token, "doc")

    assert handoff.consume(token, "doc") == "doc"
    _refused(lambda: handoff.consume(token, "doc"))


def test_a_second_reservation_is_refused() -> None:
    handoff, token = _handoff()
    handoff.reserve(token)
    _refused(lambda: handoff.reserve(token))


def test_equal_text_with_another_runs_token_is_refused() -> None:
    handoff, token = _handoff()
    other = HandoffToken()
    _refused(lambda: handoff.reserve(other))
    handoff.reserve(token)
    handoff.deliver(token, "doc")
    _refused(lambda: handoff.consume(other, "doc"))
    assert handoff.consume(token, "doc") == "doc"


def test_a_context_that_differs_from_the_delivered_document_revokes_the_handoff() -> None:
    handoff, token = _handoff()
    handoff.reserve(token)
    handoff.deliver(token, "doc")
    _refused(lambda: handoff.consume(token, "forged"))
    _refused(lambda: handoff.consume(token, "doc"))
    assert handoff.revoked


def test_an_early_consume_is_refused() -> None:
    handoff, token = _handoff()
    _refused(lambda: handoff.consume(token, "doc"))
    handoff.reserve(token)
    _refused(lambda: handoff.consume(token, "doc"))


@pytest.mark.parametrize("reached", ["empty", "pending", "delivered", "consumed"])
def test_revoke_is_terminal_from_every_state(reached: str) -> None:
    handoff, token = _handoff()
    steps = ["pending", "delivered", "consumed"][
        : ["empty", "pending", "delivered", "consumed"].index(reached)
    ]
    for step in steps:
        {
            "pending": lambda: handoff.reserve(token),
            "delivered": lambda: handoff.deliver(token, "doc"),
            "consumed": lambda: handoff.consume(token, "doc"),
        }[step]()
    handoff.revoke()
    handoff.revoke()

    assert handoff.revoked
    _refused(lambda: handoff.reserve(token))
    _refused(lambda: handoff.deliver(token, "doc"))
    _refused(lambda: handoff.consume(token, "doc"))


def test_a_copied_context_shares_the_revocation() -> None:
    handoff, token = _handoff()
    handoff.reserve(token)
    handoff.deliver(token, "doc")
    copied = contextvars.copy_context()
    handoff.revoke()
    _refused(lambda: copied.run(handoff.consume, token, "doc"))


# --- the ADMIT seed ------------------------------------------------------------------------------


_FAILED = failed_document("router_input_unavailable", True)


def test_a_seeded_failure_is_accepted_once_for_its_consumer() -> None:
    handoff, _token = _handoff()
    with seeded_input(handoff, "router_1", _FAILED):
        require_seeded_input("router_1", _FAILED, "router_input_unavailable")
        _refused(lambda: require_seeded_input("router_1", _FAILED, "router_input_unavailable"))


@pytest.mark.parametrize(
    ("binding", "context", "code"),
    [
        pytest.param("router_2", _FAILED, "router_input_unavailable", id="wrong-consumer"),
        pytest.param(
            "router_1",
            failed_document("router_input_unavailable", False),
            "router_input_unavailable",
            id="forged-permanence",
        ),
        pytest.param(
            "router_1",
            failed_document("router_input_invalid", True),
            "router_input_invalid",
            id="forged-code",
        ),
    ],
)
def test_a_reserved_failure_that_is_not_the_seed_is_refused(
    binding: str, context: str, code: str
) -> None:
    handoff, _token = _handoff()
    with seeded_input(handoff, "router_1", _FAILED):
        _refused(lambda: require_seeded_input(binding, context, code))
        # INVARIANT: a refused claim does not spend the seed of the real consumer.
        require_seeded_input("router_1", _FAILED, "router_input_unavailable")


@pytest.mark.parametrize("code", ["router_input_unavailable", "router_input_invalid"])
def test_an_unseeded_reserved_failure_is_refused(code: str) -> None:
    _refused(lambda: require_seeded_input("router_1", failed_document(code, True), code))


def test_a_non_reserved_carried_failure_needs_no_seed() -> None:
    require_seeded_input(
        "router_1", failed_document("router_input_missing", True), "router_input_missing"
    )


def test_a_late_copy_of_the_seeded_scope_or_a_revoked_handoff_is_refused() -> None:
    handoff, _token = _handoff()
    with seeded_input(handoff, "router_1", _FAILED):
        late = contextvars.copy_context()
    _refused(
        lambda: late.run(require_seeded_input, "router_1", _FAILED, "router_input_unavailable")
    )

    revoked, _ = _handoff()
    with seeded_input(revoked, "router_1", _FAILED):
        revoked.revoke()
        _refused(lambda: require_seeded_input("router_1", _FAILED, "router_input_unavailable"))


def test_bound_source_type_is_reexported_for_adapters() -> None:
    assert BoundSource.__name__ == "BoundSource"
