"""A reference call keeps its files leased until the chat route has finished reading them.

FEATURE: Case files by blob reference (OME-1970, PR 6), review of #2215 (OME-2102). A call leases
each file it sent, so the store neither drops it for room nor gives a dropped file's memory
charge back while the call holds its text (`MediaStore.lease`).

STORY: the leases used to end when the dispatch ended. The route goes on after that: it writes
the cache entry and the frozen copy, and both read the sent file's URI from the call's
`RunFiles`. For that stretch the text was alive with no lease on it.
INVARIANT under test, through the real app: the file is still leased when the route captures
the answer, on success and on an upstream error, and no lease is left once the response is out.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from aigateway.core.media_store import MediaStore
from aigateway.routes import chat
from tests.unit.test_chat_blob_ref_bounds import _many_refs_body, _upload_big
from tests.unit.test_chat_blob_ref_route import CHAT_PATH, RUN_1
from tests.unit.test_frozen_copy_support import PATCH_TARGET, arrange_provider, chat_response

RUN_TOKEN_HEADER: str = "X-AIGW-Run-Token"


@pytest.fixture
def ref_client(authenticated_client: TestClient, credential_blobs: Any) -> TestClient:
    """The real app with the Anthropic provider arranged and one big PNG uploaded for run 1."""
    arrange_provider(authenticated_client, credential_blobs)
    _upload_big(authenticated_client)
    return authenticated_client


@pytest.fixture
def leased_at_capture(ref_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """How many files were leased each time the route captured an answer or an error.

    The real capture methods run unchanged; each is only preceded by one read of the store.
    """
    store: MediaStore = cast(Any, ref_client.app).state.media_store
    seen: list[int] = []
    finish = chat._Capture.finish
    record_exception = chat._Capture.record_exception

    async def watched_finish(self: Any, *args: Any) -> Any:
        """Note the leases, then capture the answer as the route does."""
        seen.append(store.leased_files)
        return await finish(self, *args)

    async def watched_record_exception(self: Any, *args: Any) -> None:
        """Note the leases, then capture the error as the route does."""
        seen.append(store.leased_files)
        await record_exception(self, *args)

    monkeypatch.setattr(chat._Capture, "finish", watched_finish)
    monkeypatch.setattr(chat._Capture, "record_exception", watched_record_exception)
    return seen


@pytest.mark.parametrize(("provider_fails", "status"), [(False, 200), (True, 502)])
def test_a_reference_calls_file_is_still_leased_while_the_route_captures_the_outcome(
    provider_fails: bool,
    status: int,
    ref_client: TestClient,
    leased_at_capture: list[int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def provider(*_call: Any) -> Any:
        """Stands in for the Anthropic provider call: one answer, or one failure.

        ``*_call`` because it is patched in as a method: it receives the client, then the body.
        """
        if provider_fails:
            raise RuntimeError("the provider broke")
        return SimpleNamespace(model_dump=lambda: chat_response("live-1"))

    monkeypatch.setattr(PATCH_TARGET, provider)
    store: MediaStore = cast(Any, ref_client.app).state.media_store

    response = ref_client.post(
        CHAT_PATH,
        json=_many_refs_body(2),
        headers={RUN_TOKEN_HEADER: RUN_1},
    )

    assert response.status_code == status, response.text[:500]
    assert leased_at_capture == [1], "the sent file was not leased while the route still read it"
    assert store.leased_files == 0
    assert store.retained_bytes == 0
