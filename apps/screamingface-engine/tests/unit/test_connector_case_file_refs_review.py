"""Case files by blob reference, from the review of PR 7 (OME-1970, 2026-11-30).

FEATURE: with ``[aigateway] blob_refs`` on, the Engine uploads each Case file once per run and
every chat call carries ``blob:sha256/<hex>``. These tests pin what the review found unpinned:
the frozen copy's request digest hashes the inline form, the upload states its size, a file the
gateway stores as no type rides inline, and the flag-off request equals ``upstream/main``'s.

A separate module (append-only gate); the first tests live in ``test_connector_case_file_refs.py``.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from frozen_copy_support import COPY

from screamingface_engine.benchmarks import picture_admission
from screamingface_engine.benchmarks.case_selection import cases_handler
from screamingface_engine.benchmarks.contract import CANDIDATE_INPUT_V2_SCHEMA
from screamingface_engine.capture_outcomes import (
    CaptureOutcome,
    capture_outcomes,
    request_digest,
)
from screamingface_engine.world import gateway_transport
from screamingface_engine.world.case_file_refs import run_case_files, sent_by_reference
from screamingface_engine.world.config import ModelSpec, routes_for
from screamingface_engine.world.connector import (
    AigatewayConfig,
    _ModelEndpoint,
    build_aigateway_world,
)
from url4.core.errors import ResolutionError
from url4.peer.server import Request

pytestmark = pytest.mark.asyncio

_MODEL = "anthropic/claude-haiku-4-5"
_TOKEN_HEADER = "x-aigw-run-token"
_PNG_BYTES: bytes = b"\x89PNG\r\n\x1a\n" + b"a bar chart, tallest bar 42"
_PNG_URI: str = "data:image/png;base64," + base64.b64encode(_PNG_BYTES).decode("ascii")
_PNG_SHA256: str = hashlib.sha256(_PNG_BYTES).hexdigest()
_PICTURE_PART: dict[str, Any] = {"type": "image_url", "image_url": {"url": _PNG_URI}}
_FIXTURES: Path = Path(__file__).parent / "fixtures" / "case_file_refs"


def _picture_case() -> str:
    """One v2 Case, compact like the importer writes it: a question and one PNG."""
    return json.dumps(
        {
            "schema": CANDIDATE_INPUT_V2_SCHEMA,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "What is the height of the tallest bar?"},
                        _PICTURE_PART,
                    ],
                }
            ],
        },
        separators=(",", ":"),
    )


class _FakeGateway:
    """aigateway's upload and chat routes, recording every request.

    ``upload_status``: 201 stores the file and names ``media_type`` (``stored_as``; ``None``
    leaves it out), as the real route does; any other status answers with that status and
    ``upload_code``.
    """

    def __init__(
        self,
        *,
        upload_status: int = 201,
        upload_code: str = "",
        stored_as: str | None = "image/png",
    ) -> None:
        self.upload_status: int = upload_status
        self.upload_code: str = upload_code
        self.stored_as: str | None = stored_as
        self.uploads: list[httpx.Request] = []
        self.calls: list[httpx.Request] = []

    def _handle(self, request: httpx.Request) -> httpx.Response:
        """Answer one request the way the matching aigateway route would."""
        if request.url.path.startswith("/v1/blobs/sha256/"):
            self.uploads.append(request)
            if self.upload_status != 201:
                return httpx.Response(
                    self.upload_status,
                    json={"detail": {"code": self.upload_code, "message": "refused"}},
                )
            stored: dict[str, Any] = {"size_bytes": len(request.content)}
            if self.stored_as is not None:
                stored["media_type"] = self.stored_as
            return httpx.Response(201, json=stored)
        assert request.url.path == "/v1/chat/completions"
        self.calls.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "42"}}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 1, "total_tokens": 12},
            },
        )

    def client(self) -> httpx.AsyncClient:
        """An httpx client whose every request reaches this fake."""
        return httpx.AsyncClient(
            transport=httpx.MockTransport(self._handle), base_url="http://aigateway.test"
        )


def _endpoint(client: httpx.AsyncClient, *, blob_refs: bool | None = None) -> _ModelEndpoint:
    """The handler every declared route runs; ``blob_refs`` left at today's default when None."""
    models: tuple[ModelSpec, ...] = (ModelSpec(id=_MODEL, web_search=False),)
    cfg: AigatewayConfig = (
        AigatewayConfig(models=models, default_model=_MODEL)
        if blob_refs is None
        else AigatewayConfig(models=models, default_model=_MODEL, blob_refs=blob_refs)
    )
    return _ModelEndpoint(
        http_client=client,
        cfg=cfg,
        routes=routes_for(cfg.models),
        tavily_http=None,
        tavily_api_key=None,
    )


async def _call(handler: _ModelEndpoint, context: str) -> str:
    """One model call on the declared route."""
    return await handler(Request(path=f"/{_MODEL}", context=context, intent="", params={}))


async def test_a_capture_run_records_the_digest_of_the_inline_request_it_did_not_send() -> None:
    # INVARIANT (decision 2): a pinned copy recorded before this PR, or with the flag off, must
    # still match. So the capture outcome's digest is taken from the INLINE request, even though
    # the request posted with the flag on carries the reference. The swap therefore has to run
    # after `request_digest` in `_recorded_completion`; moved above it, this test goes red.
    gateway = _FakeGateway()
    async with gateway.client() as client:
        handler: _ModelEndpoint = _endpoint(client, blob_refs=True)
        with run_case_files(), capture_outcomes() as tally:
            tally.mode = "capture"
            tally.frozen_copy_id = COPY
            assert await _call(handler, _picture_case()) == "42"

    (call,) = gateway.calls
    posted: dict[str, Any] = json.loads(call.content)
    reference_part: dict[str, Any] = posted["messages"][0]["content"][1]
    assert reference_part["image_url"]["url"] == f"blob:sha256/{_PNG_SHA256}"
    # The inline twin: the very request, with the Case's own part where the reference stands.
    inline: dict[str, Any] = copy.deepcopy(posted)
    inline["messages"][0]["content"][1] = _PICTURE_PART
    (outcome,) = tally.outcomes
    assert isinstance(outcome, CaptureOutcome)
    assert outcome.digest == request_digest(inline)
    assert outcome.digest != request_digest(posted)


async def test_the_upload_states_its_size_in_content_length() -> None:
    # WHY: the gateway's upload route answers 411 to an upload with no Content-Length and
    # reserves its in-flight memory by that number (PR 4), so a streamed body would be refused.
    gateway = _FakeGateway()
    async with gateway.client() as client:
        with run_case_files():
            await _call(_endpoint(client, blob_refs=True), _picture_case())

    (upload,) = gateway.uploads
    assert upload.headers["content-length"] == str(len(_PNG_BYTES))
    assert upload.content == _PNG_BYTES


async def test_a_file_the_gateway_stores_as_no_type_rides_inline_and_the_run_goes_on() -> None:
    # STORY: as an operator whose Case holds a file the gateway reads as none of its five types
    # (415 blob_unsupported_media_type), my run is not failed for it: that file rides inline,
    # as one the gateway reads as another type does (F4), and is not uploaded again.
    gateway = _FakeGateway(upload_status=415, upload_code="blob_unsupported_media_type")
    async with gateway.client() as client:
        handler: _ModelEndpoint = _endpoint(client, blob_refs=True)
        with run_case_files():
            answers: list[str] = [await _call(handler, _picture_case()) for _ in range(2)]

    assert answers == ["42", "42"]
    assert len(gateway.uploads) == 1
    assert len(gateway.calls) == 2
    for call in gateway.calls:
        sent: str = call.content.decode()
        assert _PNG_URI in sent
        assert "blob:sha256/" not in sent


async def test_flag_off_sends_the_request_upstream_main_sends() -> None:
    # INVARIANT: with the flag off a run's request is the one the Engine sent before this PR.
    # The fixture was recorded by running upstream/main's connector (commit c1bc9e3afa, named
    # in its "source" field) in a throwaway worktree on this Case, the default request scope
    # bound as tests/conftest.py does, against a stand-in gateway like this one.
    fixture: Path = _FIXTURES / "flag_off_request_from_main.json"
    recorded: dict[str, Any] = json.loads(fixture.read_text(encoding="utf-8"))
    gateway = _FakeGateway()
    async with gateway.client() as client:
        with run_case_files():
            assert await _call(_endpoint(client, blob_refs=False), recorded["context"]) == "42"

    (call,) = gateway.calls
    assert gateway.uploads == []
    assert call.method == recorded["method"]
    assert call.url.path == recorded["path"]
    assert call.content.decode("utf-8") == recorded["body"]
    # WHY user-agent aside: it names the installed httpx version, which a lock bump moves.
    headers: dict[str, str] = {k: v for k, v in call.headers.items() if k != "user-agent"}
    expected: dict[str, str] = {k: v for k, v in recorded["headers"].items() if k != "user-agent"}
    assert headers == expected
    assert _TOKEN_HEADER not in call.headers


async def test_an_upload_answer_naming_no_type_fails_the_call_before_any_chat_call() -> None:
    # WHY permanent: a gateway that stores a file but names no type for it answered outside its
    # contract; guessing a type could send the provider a file labelled wrong.
    gateway = _FakeGateway(stored_as=None)
    async with gateway.client() as client:
        with run_case_files(), pytest.raises(ResolutionError) as refused:
            await _call(_endpoint(client, blob_refs=True), _picture_case())

    assert refused.value.code == "aigateway_bad_response"
    assert refused.value.permanent is True
    assert gateway.calls == []


async def test_a_streaming_body_is_sent_inline_with_no_upload() -> None:
    # WHY: the gateway answers a streaming call that carries a reference with a 422
    # (`blob_reference_streaming`), so a streaming body keeps its files inline.
    gateway = _FakeGateway()
    headers: dict[str, str] = {"x-aigw-execution-timeout-s": "60.0"}
    body: dict[str, Any] = json.loads(_picture_case())
    body = {"model": _MODEL, "messages": body["messages"], "stream": True}
    async with gateway.client() as client:
        with run_case_files(), sent_by_reference(True):
            sent: tuple[
                dict[str, str], dict[str, Any]
            ] = await gateway_transport._case_files_by_reference(client, headers, body)

    assert sent == (headers, body)
    assert gateway.uploads == []


def _rows(*sizes: int) -> str:
    """Case rows whose inputs are ``sizes`` bytes long (plain prompts, ids from 1)."""
    return json.dumps([{"id": n, "input": "x" * size} for n, size in enumerate(sizes, start=1)])


async def _serve(rows: str, intent: str) -> str:
    """Serve the Cases route of a flag-off world, as a run's Cases step does."""
    gateway = _FakeGateway()
    async with gateway.client() as client:
        world = await build_aigateway_world(
            AigatewayConfig(models=(ModelSpec(id=_MODEL, web_search=False),), default_model=_MODEL),
            client=client,
        )
        served: object = cases_handler(lambda: rows, node=world.node)(
            Request(path="/benchmarks/demo/cases", context="", intent=intent, params={})
        )
        assert asyncio.iscoroutine(served)
        return await served


async def test_the_inline_cap_reads_only_the_cases_an_id_list_selects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # STORY (decision 8): as an operator who picks Cases 1 and 3 by id, an oversize Case 2 I did
    # not pick cannot refuse my run; picking it does.
    monkeypatch.setattr(picture_admission, "INLINE_CASE_LIMIT_BYTES", 100)
    rows: str = _rows(10, 101, 10)

    # An id list serves only the picked rows (unlike a count, which url4 cuts).
    served: list[dict[str, Any]] = json.loads(await _serve(rows, "[1,3]"))
    assert [row["id"] for row in served] == [1, 3]
    with pytest.raises(ResolutionError, match="Case 2 is 101 bytes"):
        await _serve(rows, "[2,3]")
