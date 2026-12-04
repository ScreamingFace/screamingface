"""A call of a reference run is measured as it will be sent, text included (OME-1970, #2222).

FEATURE (review of #2222): run admission checks the inline cap (12,320,768 bytes) only in a
world with references off, so a reference world serves Cases up to the sealed cap unchecked. The
gateway's 12 MiB body cap still applies to what each call sends: its text always, and its files
too once the run turned inline (no upload route). Each call is now measured before it is sent,
and one over the cap is refused by name instead of meeting the gateway's 413 on every try.

Each test lowers the cap with ``monkeypatch`` so a few bytes stand in for megabytes; the
``FakeGateway`` stands in for aigateway's upload and chat routes.
"""

from __future__ import annotations

import base64
import json

import pytest
from case_file_gateway_support import (
    PICTURE_PART,
    PNG_URI,
    FakeGateway,
    call_model,
    endpoint,
)

from screamingface_engine.benchmarks import picture_admission
from screamingface_engine.benchmarks.contract import CANDIDATE_INPUT_V2_SCHEMA
from screamingface_engine.world.case_file_refs import run_case_files
from screamingface_engine.world.connector import _ModelEndpoint
from url4.core.errors import ResolutionError

pytestmark = pytest.mark.asyncio

# The bytes every call's messages carry besides the question and the picture: the strings
# "user" (role), "text" and "image_url" (part types).
_FIXED_STRINGS: int = len("user") + len("text") + len("image_url")


# A 30,000-byte PNG: big enough that its 40,022-character data: URI dwarfs a reference part.
_BIG_PNG_URI: str = "data:image/png;base64," + base64.b64encode(
    b"\x89PNG\r\n\x1a\n" + b"b" * 29_992
).decode("ascii")
_BIG_PICTURE_PART: dict[str, object] = {"type": "image_url", "image_url": {"url": _BIG_PNG_URI}}


def _case(question: str, picture: dict[str, object] = PICTURE_PART) -> str:
    """One v2 Case: ``question`` and a PNG (the 70-byte test one by default)."""
    content: list[object] = [{"type": "text", "text": question}, picture]
    return json.dumps(
        {"schema": CANDIDATE_INPUT_V2_SCHEMA, "messages": [{"role": "user", "content": content}]},
        separators=(",", ":"),
    )


async def _refused(gateway: FakeGateway, case: str) -> ResolutionError:
    """The refusal one call of a reference run meets, asserting nothing reached the model."""
    async with gateway.client() as client:
        handler: _ModelEndpoint = endpoint(client, blob_refs=True)
        with run_case_files(), pytest.raises(ResolutionError) as refused:
            await call_model(handler, case)
    assert gateway.calls == []
    assert refused.value.code == "intent_error"
    assert refused.value.permanent is True
    return refused.value


async def test_a_reference_call_whose_text_is_over_the_inline_cap_is_refused_before_sending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # STORY: a text-heavy Case in a reference world skipped run admission; its files go by
    # reference, but its text alone is over the cap, so it would meet a 413 on every try.
    monkeypatch.setattr(picture_admission, "INLINE_CASE_LIMIT_BYTES", 1_000)
    gateway = FakeGateway()

    refused: ResolutionError = await _refused(gateway, _case("x" * 2_000))

    assert len(gateway.uploads) == 1
    assert "Case files are 0 bytes inline" in str(refused)


async def test_a_reference_call_is_sent_when_only_its_inline_form_is_over_the_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY: the check measures what travels. The picture alone is over the cap inline, but by
    # reference the call is a few hundred bytes, so it must still be sent.
    monkeypatch.setattr(picture_admission, "INLINE_CASE_LIMIT_BYTES", 1_000)
    gateway = FakeGateway()
    async with gateway.client() as client:
        handler: _ModelEndpoint = endpoint(client, blob_refs=True)
        with run_case_files():
            await call_model(handler, _case("Tallest bar?", _BIG_PICTURE_PART))

    assert len(gateway.calls) == 1
    assert _BIG_PNG_URI not in gateway.calls[0].content.decode()


async def test_a_turned_inline_call_counts_its_text_with_its_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # STORY (reviewer's mixed Case): with no upload route the run turns inline. The picture fits
    # the cap on its own, but picture plus text does not, so the call is refused by name.
    question: str = "y" * 200
    other: int = len(question) + _FIXED_STRINGS
    monkeypatch.setattr(picture_admission, "INLINE_CASE_LIMIT_BYTES", len(PNG_URI) + 100)
    gateway = FakeGateway(upload_status=404)

    refused: ResolutionError = await _refused(gateway, _case(question))

    assert f"Case files are {len(PNG_URI):,} bytes inline" in str(refused)
    assert f"the rest of its messages {other:,} bytes" in str(refused)


async def test_a_turned_inline_call_exactly_at_the_cap_is_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Boundary: picture plus text exactly at the cap fits, as at run admission (`>` refuses).
    question: str = "y" * 200
    at_cap: int = len(PNG_URI) + len(question) + _FIXED_STRINGS
    monkeypatch.setattr(picture_admission, "INLINE_CASE_LIMIT_BYTES", at_cap)
    gateway = FakeGateway(upload_status=404)
    async with gateway.client() as client:
        handler: _ModelEndpoint = endpoint(client, blob_refs=True)
        with run_case_files():
            await call_model(handler, _case(question))

    assert len(gateway.calls) == 1
    assert PNG_URI in gateway.calls[0].content.decode()


async def test_a_flag_off_call_is_left_to_run_admission(monkeypatch: pytest.MonkeyPatch) -> None:
    # WHY: a world with references off is checked once, at run admission
    # (`refuse_oversize_inline_cases`); the transport adds no second check there.
    monkeypatch.setattr(picture_admission, "INLINE_CASE_LIMIT_BYTES", 10)
    gateway = FakeGateway()
    async with gateway.client() as client:
        handler: _ModelEndpoint = endpoint(client, blob_refs=False)
        with run_case_files():
            await call_model(handler, _case("Tallest bar?"))

    assert len(gateway.calls) == 1
