"""Case files by blob reference, from the review of PR 7 (OME-1970, 2026-11-30).

FEATURE: with ``[aigateway] blob_refs`` on, the Engine uploads each Case file once per run and
every chat call carries ``blob:sha256/<hex>``. These tests pin what the review found unpinned:
the frozen copy's request digest hashes the inline form, the upload states its size, a file the
gateway stores as no type rides inline, and the flag-off request equals ``upstream/main``'s.

A separate module (append-only gate); the first tests live in ``test_connector_case_file_refs.py``.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from case_file_gateway_support import (
    MODEL,
    PICTURE_PART,
    PNG_BYTES,
    PNG_SHA256,
    PNG_URI,
    TOKEN_HEADER,
    FakeGateway,
    call_model,
    case_rows,
    endpoint,
    gateway_config,
    picture_case,
    serve_cases,
)
from frozen_copy_support import COPY

from screamingface_engine.benchmarks import picture_admission
from screamingface_engine.capture_outcomes import (
    CaptureOutcome,
    capture_outcomes,
    request_digest,
)
from screamingface_engine.world import gateway_transport
from screamingface_engine.world.case_file_refs import run_case_files, sent_by_reference
from screamingface_engine.world.connector import _ModelEndpoint
from url4.core.errors import ResolutionError

pytestmark = pytest.mark.asyncio

_FIXTURES: Path = Path(__file__).parent / "fixtures" / "case_file_refs"


async def test_a_capture_run_records_the_digest_of_the_inline_request_it_did_not_send() -> None:
    # INVARIANT (decision 2): a pinned copy recorded before this PR, or with the flag off, must
    # still match. So the capture outcome's digest is taken from the INLINE request, even though
    # the request posted with the flag on carries the reference. The swap therefore has to run
    # after `request_digest` in `_recorded_completion`; moved above it, this test goes red.
    gateway = FakeGateway()
    async with gateway.client() as client:
        handler: _ModelEndpoint = endpoint(client, blob_refs=True)
        with run_case_files(), capture_outcomes() as tally:
            tally.mode = "capture"
            tally.frozen_copy_id = COPY
            assert await call_model(handler, picture_case()) == "42"

    (call,) = gateway.calls
    posted: dict[str, Any] = json.loads(call.content)
    reference_part: dict[str, Any] = posted["messages"][0]["content"][1]
    assert reference_part["image_url"]["url"] == f"blob:sha256/{PNG_SHA256}"
    # The inline twin: the very request, with the Case's own part where the reference stands.
    inline: dict[str, Any] = copy.deepcopy(posted)
    inline["messages"][0]["content"][1] = PICTURE_PART
    (outcome,) = tally.outcomes
    assert isinstance(outcome, CaptureOutcome)
    assert outcome.digest == request_digest(inline)
    assert outcome.digest != request_digest(posted)


async def test_the_upload_states_its_size_in_content_length() -> None:
    # WHY: the gateway's upload route answers 411 to an upload with no Content-Length and
    # reserves its in-flight memory by that number (PR 4), so a streamed body would be refused.
    gateway = FakeGateway()
    async with gateway.client() as client:
        with run_case_files():
            await call_model(endpoint(client, blob_refs=True), picture_case())

    (upload,) = gateway.uploads
    assert upload.headers["content-length"] == str(len(PNG_BYTES))
    assert upload.content == PNG_BYTES


async def test_a_file_the_gateway_stores_as_no_type_rides_inline_and_the_run_goes_on() -> None:
    # STORY: as an operator whose Case holds a file the gateway reads as none of its five types
    # (415 blob_unsupported_media_type), my run is not failed for it: that file rides inline,
    # as one the gateway reads as another type does (F4), and is not uploaded again.
    gateway = FakeGateway(upload_status=415, upload_code="blob_unsupported_media_type")
    async with gateway.client() as client:
        handler: _ModelEndpoint = endpoint(client, blob_refs=True)
        with run_case_files():
            answers: list[str] = [await call_model(handler, picture_case()) for _ in range(2)]

    assert answers == ["42", "42"]
    assert len(gateway.uploads) == 1
    assert len(gateway.calls) == 2
    for call in gateway.calls:
        sent: str = call.content.decode()
        assert PNG_URI in sent
        assert "blob:sha256/" not in sent


async def test_flag_off_sends_the_request_upstream_main_sends() -> None:
    # INVARIANT: with the flag off a run's request is the one the Engine sent before this PR.
    # The fixture was recorded by running upstream/main's connector (commit c1bc9e3afa, named
    # in its "source" field) in a throwaway worktree on this Case, the default request scope
    # bound as tests/conftest.py does, against a stand-in gateway like this one.
    fixture: Path = _FIXTURES / "flag_off_request_from_main.json"
    recorded: dict[str, Any] = json.loads(fixture.read_text(encoding="utf-8"))
    gateway = FakeGateway()
    async with gateway.client() as client:
        with run_case_files():
            assert await call_model(endpoint(client, blob_refs=False), recorded["context"]) == "42"

    (call,) = gateway.calls
    assert gateway.uploads == []
    assert call.method == recorded["method"]
    assert call.url.path == recorded["path"]
    assert call.content.decode("utf-8") == recorded["body"]
    # WHY user-agent aside: it names the installed httpx version, which a lock bump moves.
    headers: dict[str, str] = {k: v for k, v in call.headers.items() if k != "user-agent"}
    expected: dict[str, str] = {k: v for k, v in recorded["headers"].items() if k != "user-agent"}
    assert headers == expected
    assert TOKEN_HEADER not in call.headers


async def test_an_upload_answer_naming_no_type_fails_the_call_before_any_chat_call() -> None:
    # WHY permanent: a gateway that stores a file but names no type for it answered outside its
    # contract; guessing a type could send the provider a file labelled wrong.
    gateway = FakeGateway(stored_as=None)
    async with gateway.client() as client:
        with run_case_files(), pytest.raises(ResolutionError) as refused:
            await call_model(endpoint(client, blob_refs=True), picture_case())

    assert refused.value.code == "aigateway_bad_response"
    assert refused.value.permanent is True
    assert gateway.calls == []


async def test_a_streaming_body_is_sent_inline_with_no_upload() -> None:
    # WHY: the gateway answers a streaming call that carries a reference with a 422
    # (`blob_reference_streaming`), so a streaming body keeps its files inline.
    gateway = FakeGateway()
    headers: dict[str, str] = {"x-aigw-execution-timeout-s": "60.0"}
    body: dict[str, Any] = json.loads(picture_case())
    body = {"model": MODEL, "messages": body["messages"], "stream": True}
    async with gateway.client() as client:
        with run_case_files(), sent_by_reference(True):
            sent: tuple[
                dict[str, str], dict[str, Any]
            ] = await gateway_transport._case_files_by_reference(client, headers, body)

    assert sent == (headers, body)
    assert gateway.uploads == []


async def test_the_inline_cap_reads_only_the_cases_an_id_list_selects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # STORY (decision 8): as an operator who picks Cases 1 and 3 by id, an oversize Case 2 I did
    # not pick cannot refuse my run; picking it does.
    monkeypatch.setattr(picture_admission, "INLINE_CASE_LIMIT_BYTES", 100)
    rows: str = case_rows(10, 101, 10)

    # An id list serves only the picked rows (unlike a count, which url4 cuts).
    served: list[dict[str, Any]] = json.loads(await serve_cases(gateway_config(), rows, "[1,3]"))
    assert [row["id"] for row in served] == [1, 3]
    with pytest.raises(ResolutionError, match="Case 2 is 101 bytes"):
        await serve_cases(gateway_config(), rows, "[2,3]")
