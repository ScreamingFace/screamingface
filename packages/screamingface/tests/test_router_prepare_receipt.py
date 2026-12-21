"""Only a receipt that passes every check becomes a prepared value (C14).

FEATURE: Unit 6 prepared Router inputs. A ``200`` receipt is exactly the five keys ``contract``,
``kind``, ``sha256``, ``size_bytes`` and ``expires_at``, once each, naming the kind and digest
the SDK sent, its exact byte count as a JSON integer and a whole-second UTC instant written
``YYYY-MM-DDTHH:MM:SSZ``. Anything else is ``PlanningError(engine_contract_error)``, permanent,
after the one PUT that got it: no typed value, no resend, no start.
STORY: as a researcher, a malformed answer from the Engine fails my preparation plainly instead of
giving me a value that would refer to something the Engine never stored.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import pytest
from _prepared_input_fixtures import (
    PUT_QUESTION,
    Inputs,
    async_client,
    client,
    hexdigest,
    quiet_retries,
    raw_receipt,
    receipt_body,
)
from _router_capability_fixtures import CAPABILITIES

import screamingface as sf

RAW = b"a"
DIGEST = hexdigest(RAW)
GOOD = '"contract":"router-input-ref-v1","kind":"question"'
_PREFIX = f'{{{GOOD},"sha256":"sha256:{DIGEST}"'


@pytest.fixture(autouse=True)
def _quiet(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    return quiet_retries(monkeypatch)


def _prepared(answer: Any, *, mode: str = "sync") -> tuple[object, Inputs]:
    engine = Inputs(puts=(answer,))

    async def run_async() -> object:
        async with async_client(engine) as session:
            return await session.prepare_router_question("a")

    try:
        if mode == "async":
            return asyncio.run(run_async()), engine
        with client(engine) as session:
            return session.prepare_router_question("a"), engine
    except Exception as raised:  # noqa: BLE001 - the tests read what was raised
        return raised, engine


def _contract_error(value: object, engine: Inputs) -> None:
    assert isinstance(value, sf.PlanningError), value
    assert (value.code, value.permanent) == ("engine_contract_error", True)
    # INVARIANT: one PUT, then nothing: no resend, no mint, no start.
    assert engine.log == [CAPABILITIES, PUT_QUESTION]


def _body(**changes: object) -> str:
    return json.dumps(receipt_body("question", RAW, **changes))


# Receipt body texts; each test builds its own response from one, so none is read twice.
MALFORMED = {
    # V1: an equality-only reader takes all three, since True == 1 == 1.0.
    "size-true": _body(size_bytes=True),
    "size-float": _body(size_bytes=1.0),
    "size-string": _body(size_bytes="1"),
    "size-other-count": _body(size_bytes=2),
    "size-negative": _body(size_bytes=-1),
    # V2: a reader that collapses keys sees five valid keys.
    "repeated-key": (
        f'{_PREFIX},"size_bytes":2,"expires_at":"2026-12-20T18:30:00Z","size_bytes":1}}'
    ),
    # V3: the key set is exactly the five.
    "sixth-key": _body(media_type="text/plain"),
    "missing-expiry": _body(expires_at=None),
    "missing-contract": _body(contract=None),
    "array": f"[{_PREFIX[1:]}]",
    "null": "null",
    "not-json": "stored",
    "empty": "",
    # V4: the whole-second UTC form alone, naming a real instant.
    "offset": _body(expires_at="2026-12-20T18:30:00+00:00"),
    "lower-z": _body(expires_at="2026-12-20T18:30:00z"),
    "space": _body(expires_at="2026-12-20 18:30:00Z"),
    "no-such-day": _body(expires_at="2026-02-30T00:00:00Z"),
    "hour-24": _body(expires_at="2026-12-20T24:00:00Z"),
    "leap-second": _body(expires_at="2026-12-31T23:59:60Z"),
    "trailing-newline": _body(expires_at="2026-12-20T18:30:00Z\n"),
    "fraction": _body(expires_at="2026-12-20T18:30:00.734Z"),
    "date-only": _body(expires_at="2026-12-20"),
    "non-ascii-digit": _body(expires_at="2026-12-2٠T18:30:00Z"),
    "epoch-number": _body(expires_at=1798741800),
    # V5: the kind and digest the SDK asked for, in the receipt's own spelling.
    "other-kind": _body(kind="definition"),
    "bare-hex": _body(sha256=DIGEST),
    "upper-hex": _body(sha256=f"sha256:{DIGEST.upper()}"),
    "other-digest": _body(sha256=f"sha256:{hexdigest(b'b')}"),
    "other-contract": _body(contract="router-input-ref-v2"),
}


@pytest.mark.parametrize("text", MALFORMED.values(), ids=MALFORMED.keys())
def test_a_receipt_that_fails_any_check_is_an_engine_contract_error(text: str) -> None:
    _contract_error(*_prepared(raw_receipt(text)))


@pytest.mark.parametrize("name", ["repeated-key", "size-true", "fraction", "other-kind"])
def test_the_async_reader_applies_the_same_checks(name: str) -> None:
    _contract_error(*_prepared(raw_receipt(MALFORMED[name]), mode="async"))


def test_key_order_and_spacing_are_free_and_a_past_expiry_is_kept() -> None:
    """The SDK never refuses by its own clock; the Engine decides on its DB clock."""

    body = receipt_body("question", RAW, expires_at="2001-01-01T00:00:00Z")
    text = "{ " + ", ".join(f'"{key}" : {value!r}' for key, value in reversed(body.items())) + " }"

    value, engine = _prepared(raw_receipt(text.replace("'", '"')))

    assert isinstance(value, sf.PreparedRouterQuestion)
    assert value.expires_at == datetime(2001, 1, 1, tzinfo=UTC)
    assert engine.log == [CAPABILITIES, PUT_QUESTION]


def test_the_receipt_size_is_bytes_not_characters() -> None:
    """The question ``é`` is two stored bytes."""

    engine = Inputs()
    with client(engine) as session:
        value = session.prepare_router_question("é")

    assert value.size_bytes == 2
    assert engine.sent[0].content == b"\xc3\xa9"
