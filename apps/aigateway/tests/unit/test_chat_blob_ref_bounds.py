"""The resolved-size bound on the chat and replay routes, through the real app (OME-1970, PR 5).

FEATURE: Case files by blob reference (review of #2069). A reference part names an uploaded file
in about 170 bytes, so one upload plus a 7 KB request with 40 references became a 53 MB provider
request, while the same request sent inline was refused 413 by the body cap.

INVARIANT under test: both routes refuse a request whose **resolved size** (its own bytes plus
each reference's data URI) is over the reference path's own cap,
``AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES`` (30,000,000 by default, never below the inline body
cap), with the 413 ``request_too_large``, before any provider call, cache key or frozen-copy
digest is computed; a Case over the inline body cap but under that cap (an 18.35 MB PDF) still
reaches the provider; and a streaming replay with a reference is the same 422 as a streaming chat
call, before the store is read or anything is hashed.
"""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from aigateway.config import Settings
from aigateway.core.blob_limits import DEFAULT_RESOLVED_REQUEST_MAX_BYTES
from aigateway.core.frozen_copy import store as frozen_copy_store
from aigateway.core.media_store import BlobScope, MediaStore, StoredMedia
from tests.unit.test_chat_blob_ref_route import (
    CHAT_PATH,
    PNG_SHA,
    RUN_1,
    _chat,
    _inline_body,
    _reference_body,
    _replay,
    _upload,
)
from tests.unit.test_frozen_copy_support import (
    CASE_A,
    PATCH_TARGET,
    DispatchCounter,
    account_id_of,
    arrange_provider,
    chat_response,
    seed_keyed_copy,
)

# The review's file: a PNG signature and a million zero bytes, 1,000,008 bytes, 1,333,344 base64.
BIG_PNG = b"\x89PNG\r\n\x1a\n" + bytes(1_000_000)
BIG_SHA = hashlib.sha256(BIG_PNG).hexdigest()
BIG_DATA_URI = "data:image/png;base64," + base64.b64encode(BIG_PNG).decode("ascii")
# The chat route's inline body cap (`AIGW_MAX_REQUEST_BYTES`, default 12 MiB).
BODY_CAP = 12 * 1024 * 1024
# The reference path's cap (`AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES`): Vertex's request limit.
RESOLVED_CAP = 30_000_000
RUN_TOKEN_HEADER = "X-AIGW-Run-Token"
# A stand-in for GDP.pdf: a PDF signature padded to 13,760,000 bytes, 18,346,668 in base64.
GDP_PDF = b"%PDF-1.7\n" + bytes(13_760_000 - 9)
GDP_SHA = hashlib.sha256(GDP_PDF).hexdigest()


def _big_ref() -> dict[str, Any]:
    return {
        "type": "image_url",
        "image_url": {"url": f"blob:sha256/{BIG_SHA}"},
        "x_media_type": "image/png",
        "x_size": len(BIG_PNG),
    }


def _many_refs_body(count: int) -> dict[str, Any]:
    """One user message naming the big PNG ``count`` times, as a hostile caller could."""
    content: list[dict[str, Any]] = [{"type": "text", "text": "Compare the figures."}]
    content.extend(_big_ref() for _ in range(count))
    return {
        "model": "anthropic/claude-haiku-4-5",
        "messages": [{"role": "user", "content": content}],
    }


def _upload_big(client: TestClient) -> None:
    response = client.put(
        f"/v1/blobs/sha256/{BIG_SHA}", content=BIG_PNG, headers={RUN_TOKEN_HEADER: RUN_1}
    )
    assert response.status_code == 201, response.text


def _too_large(response: Any) -> dict[str, Any]:
    assert response.status_code == 413, response.text[:500]
    detail = cast("dict[str, Any]", response.json()["detail"])
    assert detail["code"] == "request_too_large"
    return detail


class DigestSpy:
    """Stands in for the frozen-copy request digest; records each request it would hash."""

    def __init__(self) -> None:
        self.calls: int = 0
        self._real = frozen_copy_store.request_digest

    def __call__(self, *args: Any, **kwargs: Any) -> str:
        """Count, then hash as the store would."""
        self.calls += 1
        return self._real(*args, **kwargs)


@pytest.fixture
def counter(monkeypatch: pytest.MonkeyPatch) -> DispatchCounter:
    """Stands in for the Anthropic provider call; records every body it is handed."""
    stub = DispatchCounter()
    monkeypatch.setattr(PATCH_TARGET, stub)
    return stub


@pytest.fixture
def ref_client(
    authenticated_client: TestClient, credential_blobs: Any, counter: DispatchCounter
) -> TestClient:
    arrange_provider(authenticated_client, credential_blobs)
    return authenticated_client


@pytest.fixture
def digests(monkeypatch: pytest.MonkeyPatch) -> DigestSpy:
    spy = DigestSpy()
    monkeypatch.setattr(frozen_copy_store, "request_digest", spy)
    return spy


# --- chat --------------------------------------------------------------------------------------


def test_forty_references_to_one_megabyte_file_are_refused_413_before_any_provider_call(
    ref_client: TestClient, counter: DispatchCounter
) -> None:
    # The review's repro: a ~7 KB request that resolved to 53,336,662 bytes upstream, with 200.
    _upload_big(ref_client)
    body: dict[str, Any] = _many_refs_body(40)

    by_reference = _chat(ref_client, body)

    detail = _too_large(by_reference)
    assert detail["limit_bytes"] == RESOLVED_CAP, "the reference path's own cap"
    assert detail["resolved_bytes"] > RESOLVED_CAP
    assert counter.calls == [], "nothing was sent upstream"
    # The inline twin is refused too, by the inline body cap, with the same code.
    twin_detail = _too_large(_chat(ref_client, _inline_twin(40), token=None))
    assert twin_detail["limit_bytes"] == BODY_CAP


def _inline_twin(count: int) -> dict[str, Any]:
    """`_many_refs_body` with each reference as today's inline part."""
    uri = "data:image/png;base64," + base64.b64encode(BIG_PNG).decode("ascii")
    body = _many_refs_body(count)
    body["messages"][0]["content"][1:] = [
        {"type": "image_url", "image_url": {"url": uri}} for _ in range(count)
    ]
    return body


def test_a_pdf_over_the_inline_body_cap_reaches_the_provider_by_reference(
    ref_client: TestClient, counter: DispatchCounter
) -> None:
    # WHY: the reference path exists to carry Cases the inline one cannot (the cap follows the
    # path, owner 2026-11-11). GDP.pdf's 18,346,668 bytes of base64 are over the 12,582,912-byte
    # body cap inline, but under the reference path's 30,000,000.
    uploaded = ref_client.put(
        f"/v1/blobs/sha256/{GDP_SHA}", content=GDP_PDF, headers={RUN_TOKEN_HEADER: RUN_1}
    )
    assert uploaded.status_code == 201, uploaded.text
    pdf_ref: dict[str, Any] = {
        "type": "file",
        "file": {"file_data": f"blob:sha256/{GDP_SHA}", "filename": "GDP.pdf"},
        "x_media_type": "application/pdf",
        "x_size": len(GDP_PDF),
    }
    body: dict[str, Any] = {
        "model": "anthropic/claude-haiku-4-5",
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "Summarise."}, pdf_ref]}
        ],
    }

    response = _chat(ref_client, body)

    assert response.status_code == 200, response.text[:500]
    (sent,) = counter.calls
    file_data: str = sent["messages"][0]["content"][1]["file"]["file_data"]
    assert file_data == "data:application/pdf;base64," + base64.b64encode(GDP_PDF).decode()
    assert len(file_data) > BODY_CAP, "the provider got more than an inline body may carry"


# --- the cap is its own setting, read from config ------------------------------------------------

# Ten references to the big PNG, sent as these exact bytes: about 13,335,000 bytes once
# resolved, over the inline body cap and under the default reference cap.
TEN_REFS: bytes = json.dumps(_many_refs_body(10)).encode("utf-8")
TEN_REFS_RESOLVED: int = len(TEN_REFS) + 10 * (len(BIG_DATA_URI) - len(f"blob:sha256/{BIG_SHA}"))


@pytest.fixture
def resolved_cap(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> int:
    """Set ``AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES`` before the app reads its settings."""
    cap: int = request.param
    monkeypatch.setenv("AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES", str(cap))
    return cap


@pytest.mark.parametrize(
    ("resolved_cap", "status"),
    [(TEN_REFS_RESOLVED, 200), (TEN_REFS_RESOLVED - 1, 413)],
    indirect=["resolved_cap"],
)
def test_the_cap_is_inclusive_and_read_from_the_setting(
    resolved_cap: int, ref_client: TestClient, counter: DispatchCounter, status: int
) -> None:
    # The default (30,000,000) would pass this ~13.3 MB request; the configured cap moves the
    # refusal to exactly one byte over it.
    assert BODY_CAP < TEN_REFS_RESOLVED < DEFAULT_RESOLVED_REQUEST_MAX_BYTES
    _upload_big(ref_client)

    response = ref_client.post(
        CHAT_PATH,
        content=TEN_REFS,
        headers={"Content-Type": "application/json", RUN_TOKEN_HEADER: RUN_1},
    )

    assert response.status_code == status, response.text[:500]
    if status == 413:
        detail = _too_large(response)
        assert detail["limit_bytes"] == resolved_cap
        assert detail["resolved_bytes"] == TEN_REFS_RESOLVED
        assert counter.calls == []
    else:
        assert len(counter.calls) == 1


def test_the_reference_cap_defaults_to_vertexs_request_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES", raising=False)

    assert Settings().blob_resolved_request_max_bytes == RESOLVED_CAP == 30_000_000


def test_a_reference_cap_below_the_inline_body_cap_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY: a reference request must be able to carry at least what an inline one can.
    monkeypatch.delenv("AIGW_MAX_REQUEST_BYTES", raising=False)
    monkeypatch.setenv("AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES", str(BODY_CAP - 1))

    with pytest.raises(ValidationError, match="AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES"):
        Settings()


def test_raising_the_body_cap_over_the_reference_cap_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES", raising=False)
    monkeypatch.setenv("AIGW_MAX_REQUEST_BYTES", str(RESOLVED_CAP + 1))

    with pytest.raises(ValidationError, match="AIGW_MAX_REQUEST_BYTES"):
        Settings()


def test_a_reference_cap_equal_to_the_inline_body_cap_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AIGW_MAX_REQUEST_BYTES", raising=False)
    monkeypatch.setenv("AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES", str(BODY_CAP))

    assert Settings().blob_resolved_request_max_bytes == BODY_CAP


def test_an_oversize_reference_request_is_refused_before_the_cache_key_is_computed(
    ref_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # WHY: hashing every resolved file for the key is itself the cost the bound prevents.
    from aigateway.routes import chat as chat_route

    looked_up: list[object] = []

    async def no_lookup(*args: Any, **kwargs: Any) -> Any:
        """Stands in for the global cache stage; records that it was reached."""
        looked_up.append(object())
        raise AssertionError("the cache stage must not be reached")

    monkeypatch.setattr(chat_route, "look_up_global_cache", no_lookup)
    _upload_big(ref_client)

    _too_large(_chat(ref_client, _many_refs_body(40)))
    assert looked_up == []


# --- the replay route --------------------------------------------------------------------------


def _sealed_copy(client: TestClient) -> str:
    return seed_keyed_copy(
        client,
        account_id_of(client),
        [(CASE_A, 0, _inline_body(), chat_response("pinned-inline"), 200)],
    )


def test_a_replay_with_150_references_is_refused_before_anything_is_hashed(
    ref_client: TestClient, digests: DigestSpy
) -> None:
    # The second review's repro: a 26 KB replay request hashed about 210 MB before its miss.
    copy_id = _sealed_copy(ref_client)
    digests.calls = 0  # seeding the copy hashed its pinned request; count from here
    _upload_big(ref_client)

    detail = _too_large(_replay(ref_client, copy_id, _many_refs_body(150), RUN_1))

    assert detail["limit_bytes"] == RESOLVED_CAP
    assert digests.calls == 0, "no frozen-copy digest was computed"


def test_a_streaming_replay_with_a_reference_is_the_typed_422_before_the_store_is_read(
    ref_client: TestClient, digests: DigestSpy, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy_id = _sealed_copy(ref_client)
    digests.calls = 0  # seeding the copy hashed its pinned request; count from here
    _upload(ref_client)
    store: MediaStore = cast(Any, ref_client.app).state.media_store
    reads: list[str] = []
    real_get = store.get

    def counted_get(scope: BlobScope | None, digest: str) -> StoredMedia | None:
        """`MediaStore.get`, counted."""
        reads.append(digest)
        return real_get(scope, digest)

    monkeypatch.setattr(store, "get", counted_get)

    response = _replay(ref_client, copy_id, _reference_body(stream=True), RUN_1)

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["reason"] == "blob_reference_streaming"
    assert reads == [], "the store is not read for a request refused on its shape"
    assert digests.calls == 0
    assert PNG_SHA not in response.text
