"""A frozen-copy replay sends Case files by blob reference, as a live call does (OME-1970).

FEATURE (OME-1970, review of #2222): a replay's chat post went out inline even in a reference
world, so a Case over the inline cap (EnigmaEval's Case 283, 20,549,694 bytes) captured by
reference could not be replayed under the gateway's 12 MiB body cap. The replay post now takes
the same reference swap and the same one upload anew on ``blob_unknown`` as a live call.

The fake below stands in for aigateway's upload route (`routes/blobs.py`) and its replay route
(`routes/frozen_copies.py`), which reads references (`checked_run_files`) and answers 503
``blob_unknown`` for a file it no longer holds for the run.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from case_file_gateway_support import (
    MODEL,
    PICTURE_PART,
    PNG_BYTES,
    PNG_SHA256,
    PNG_URI,
    TOKEN_HEADER,
    gateway_error,
)

from screamingface_engine.capture_outcomes import (
    CALL_OCCURRENCE_HEADER,
    REPLAY_FIELD,
    capture_outcomes,
    replay_chat_path,
)
from screamingface_engine.world import gateway_transport
from screamingface_engine.world.case_file_refs import run_case_files, sent_by_reference
from url4.core.errors import ResolutionError

pytestmark = pytest.mark.asyncio

_COPY = "6f1c2b0e-4c0a-4d7e-9a53-2f4f0f3a9b11"
_REPLAY = replay_chat_path(_COPY)
_BODY: dict[str, Any] = {
    "model": MODEL,
    "messages": [
        {"role": "user", "content": [{"type": "text", "text": "Tallest bar?"}, PICTURE_PART]}
    ],
}


class _ReplayGateway:
    """The upload route (stores any file as PNG) and the replay route, answering in order."""

    def __init__(self, replay_steps: list[httpx.Response], upload_status: int = 201) -> None:
        self._steps: list[httpx.Response] = replay_steps
        self._upload_status: int = upload_status
        self.uploads: list[httpx.Request] = []
        self.replays: list[httpx.Request] = []

    def _handle(self, request: httpx.Request) -> httpx.Response:
        """Record one request, then answer it as its route does."""
        if request.url.path.startswith("/v1/blobs/sha256/"):
            self.uploads.append(request)
            if self._upload_status != 201:
                return gateway_error(self._upload_status, "upstream_error")
            digest: str = request.url.path.rsplit("/", 1)[1]
            return httpx.Response(
                201, json={"ref": f"blob:sha256/{digest}", "media_type": "image/png"}
            )
        assert request.url.path == _REPLAY
        self.replays.append(request)
        return self._steps.pop(0)

    def client(self) -> httpx.AsyncClient:
        """An httpx client whose every request reaches this fake."""
        return httpx.AsyncClient(
            transport=httpx.MockTransport(self._handle), base_url="http://aigateway.test"
        )


def _served() -> httpx.Response:
    """The copy serving the captured answer."""
    return httpx.Response(
        200,
        headers={REPLAY_FIELD: "hit"},
        json={"choices": [{"message": {"role": "assistant", "content": "42"}}]},
    )


async def _replay(gateway: _ReplayGateway, *, by_reference: bool) -> httpx.Response:
    """One replay chat post of a run, with the run's tally and Case-file holder bound."""
    async with gateway.client() as client:
        with capture_outcomes(), run_case_files(), sent_by_reference(by_reference):
            resp, _outcome = await gateway_transport._fetch_replay(
                client, headers={}, body=_BODY, copy_id=_COPY
            )
    return resp


async def test_a_replay_sends_its_case_file_by_reference_with_the_run_token() -> None:
    # STORY: as someone replaying an EnigmaEval run whose Case 283 is 20,549,694 bytes, my
    # replay sends a reference, so it fits the 12 MiB body cap the inline request never could.
    gateway = _ReplayGateway([_served()])

    resp = await _replay(gateway, by_reference=True)

    assert resp.status_code == 200
    (upload,) = gateway.uploads
    assert upload.content == PNG_BYTES
    (replay,) = gateway.replays
    sent: str = replay.content.decode()
    assert f"blob:sha256/{PNG_SHA256}" in sent
    assert PNG_URI not in sent
    assert TOKEN_HEADER in replay.headers


async def test_a_replay_uploads_again_on_blob_unknown_and_repeats_at_the_same_occurrence() -> None:
    # WHY the same occurrence: the gateway answers blob_unknown before reading the copy, so the
    # repeat must read the entry the first post was meant to read, not the next one (§5.4).
    gateway = _ReplayGateway([gateway_error(503, "blob_unknown"), _served()])

    resp = await _replay(gateway, by_reference=True)

    assert resp.status_code == 200
    assert len(gateway.uploads) == 2
    first, second = gateway.replays
    assert first.headers[CALL_OCCURRENCE_HEADER] == second.headers[CALL_OCCURRENCE_HEADER]
    assert json.loads(first.content) == json.loads(second.content)


async def test_a_second_blob_unknown_on_replay_fails_as_x_blob_unknown() -> None:
    gateway = _ReplayGateway(
        [gateway_error(503, "blob_unknown"), gateway_error(503, "blob_unknown")]
    )

    with pytest.raises(ResolutionError) as failed:
        await _replay(gateway, by_reference=True)

    assert failed.value.code == "x.blob_unknown"
    assert len(gateway.replays) == 2


async def test_a_replay_in_an_inline_world_sends_the_file_inline_as_before() -> None:
    gateway = _ReplayGateway([_served()])

    await _replay(gateway, by_reference=False)

    assert gateway.uploads == []
    (replay,) = gateway.replays
    assert PNG_URI in replay.content.decode()
    assert TOKEN_HEADER not in replay.headers


async def test_a_second_blob_unknown_on_replay_is_permanent() -> None:
    # WHY (review of #2222): the occurrence is already taken, so a retried replay would read the
    # next stored entry, a different answer. The failure keeps its code and is never retried.
    gateway = _ReplayGateway(
        [gateway_error(503, "blob_unknown"), gateway_error(503, "blob_unknown")]
    )

    with pytest.raises(ResolutionError) as failed:
        await _replay(gateway, by_reference=True)

    assert failed.value.code == "x.blob_unknown"
    assert failed.value.permanent is True


async def test_a_failed_upload_on_replay_is_permanent_and_posts_nothing() -> None:
    # A 500 from the upload route is retryable on a live call; on a replay it comes after the
    # occurrence is taken, so it ends the replay for good rather than reading the next entry.
    gateway = _ReplayGateway([_served()], upload_status=500)

    with pytest.raises(ResolutionError) as failed:
        await _replay(gateway, by_reference=True)

    assert failed.value.permanent is True
    assert gateway.replays == []
