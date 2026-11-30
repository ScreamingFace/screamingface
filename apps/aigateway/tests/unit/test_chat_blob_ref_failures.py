"""What a ``blob_unknown`` answer leaves behind, through the real app (OME-1970, PR 5).

FEATURE: Case files by blob reference (review of #2069). ``blob_unknown`` (503) says the gateway
lacks a file for this run, not what a model answered, so the Engine uploads the file again and
repeats the very same call.

INVARIANT under test:
- it is never pinned into a frozen copy and its response carries no ``X-AIGW-Capture`` header,
  wherever it happens (a capture-store outage is the only ``failed``);
- it never reaches the dispatch-failure funnel, so no credential or Connection is marked;
- it is ONE structured WARNING per refusal naming its stage and a 12-character digest prefix,
  never the run token or its hash;
- the scope check (``RunFiles.require``) refuses a lying reference or another run's token at
  admission, before the frozen-copy check.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Awaitable, Callable
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from aigateway.core.media_store import BlobScope, MediaStore, StoredMedia
from aigateway.routes import chat as chat_route
from tests.unit.test_chat_blob_ref_route import (
    PNG,
    PNG_SHA,
    RUN_1,
    RUN_2,
    _blob_unknown,
    _chat,
    _inline_body,
    _reference_body,
    _replay,
    _upload,
)
from tests.unit.test_frozen_copy_support import (
    CAPTURE_HEADER,
    CASE_A,
    COPY_HEADER,
    PATCH_TARGET,
    DispatchCounter,
    account_id_of,
    arrange_provider,
    call_key,
    chat_response,
    seed_copy,
    seed_keyed_copy,
    stored_entries,
)

BLOB_LOGGER = "aigateway.core.blob_refs"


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
def _cache_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # Read at app creation, so a test using it lists it BEFORE the client fixture.
    monkeypatch.setenv("AIGW_REQUEST_CACHE_ENABLED", "true")


@pytest.fixture
def cache_client(_cache_env: None, ref_client: TestClient) -> TestClient:
    return ref_client


def _nothing_held(scope: BlobScope | None, digest: str) -> StoredMedia | None:
    """Stands in for `MediaStore.get` once the store holds nothing."""
    return None


def _drop_files_around_the_cache_lookup(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, *, before: bool
) -> None:
    """Make the store drop every file just before (or just after) the cache lookup."""
    store: MediaStore = cast(Any, client.app).state.media_store
    real_lookup: Callable[..., Awaitable[Any]] = chat_route.look_up_global_cache

    async def lookup_with_drop(*args: Any, **kwargs: Any) -> Any:
        """The cache lookup, with the store emptied on the chosen side of it."""
        if before:
            monkeypatch.setattr(store, "get", _nothing_held)
        outcome = await real_lookup(*args, **kwargs)
        monkeypatch.setattr(store, "get", _nothing_held)
        return outcome

    monkeypatch.setattr(chat_route, "look_up_global_cache", lookup_with_drop)


def _open_copy(client: TestClient) -> dict[str, str]:
    """The headers of a call captured into a fresh open copy."""
    copy_id = seed_copy(client, account_id_of(client), [], seal=False)
    return {COPY_HEADER: copy_id, **call_key(CASE_A)}


def _warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == BLOB_LOGGER and r.levelno == logging.WARNING]


def _one_warning(caplog: pytest.LogCaptureFixture, *, stage: str) -> logging.LogRecord:
    (record,) = _warnings(caplog)
    assert cast(Any, record).stage == stage
    assert cast(Any, record).provider == "anthropic"
    assert cast(Any, record).status == 503
    assert cast(Any, record).classification == "blob_unknown"
    assert cast(Any, record).digest_prefix == PNG_SHA[:12]
    # INVARIANT: the line names the file by its prefix only, and never the run token or its hash.
    for token in (RUN_1, RUN_2):
        assert token not in caplog.text
        assert hashlib.sha256(token.encode("utf-8")).hexdigest()[:16] not in caplog.text
    assert PNG_SHA[12:] not in caplog.text
    return record


# --- never pinned, no capture header -----------------------------------------------------------


def test_a_file_dropped_after_capture_began_is_not_pinned_and_has_no_capture_header(
    ref_client: TestClient, counter: DispatchCounter, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers: dict[str, str] = _open_copy(ref_client)
    _upload(ref_client)
    _drop_files_around_the_cache_lookup(ref_client, monkeypatch, before=False)

    response = _chat(ref_client, _reference_body(), **headers)

    _blob_unknown(response)
    # WHY no header: `failed` means the capture store broke; here it worked and stored nothing.
    assert CAPTURE_HEADER not in response.headers
    assert stored_entries(ref_client, headers[COPY_HEADER]) == [], "a 503 is never replayed"
    assert counter.calls == []


def test_a_file_dropped_before_the_cache_lookup_is_not_pinned_either(
    cache_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers: dict[str, str] = _open_copy(cache_client)
    _upload(cache_client)
    _drop_files_around_the_cache_lookup(cache_client, monkeypatch, before=True)

    response = _chat(cache_client, _reference_body(), **headers)

    _blob_unknown(response)
    assert CAPTURE_HEADER not in response.headers
    assert stored_entries(cache_client, headers[COPY_HEADER]) == []


# --- never the dispatch-failure funnel ---------------------------------------------------------


def test_a_file_dropped_before_the_slot_marks_no_credential_and_logs_no_dispatch_failure(
    ref_client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _upload(ref_client)
    _drop_files_around_the_cache_lookup(ref_client, monkeypatch, before=False)
    funnelled: list[object] = []
    real_funnel: Callable[..., Awaitable[Any]] = chat_route._safe_dispatch_failure_response

    async def counted_funnel(*args: Any, **kwargs: Any) -> Any:
        """The dispatch-failure funnel (credential and Connection marking), recorded."""
        funnelled.append(args[1])
        return await real_funnel(*args, **kwargs)

    monkeypatch.setattr(chat_route, "_safe_dispatch_failure_response", counted_funnel)

    with caplog.at_level(logging.INFO):
        _blob_unknown(_chat(ref_client, _reference_body()))

    # WHY: nothing reached the provider, so no provider failure may be recorded against the
    # caller's credential or Connection for a file the gateway itself lacked.
    assert funnelled == []
    assert "dispatch failed" not in caplog.text


# --- one warning per refusal -------------------------------------------------------------------


def test_blob_unknown_at_admission_is_one_warning(
    ref_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger=BLOB_LOGGER):
        _blob_unknown(_chat(ref_client, _reference_body()))

    _one_warning(caplog, stage="admit")


def test_blob_unknown_at_the_cache_lookup_is_one_warning(
    cache_client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _upload(cache_client)
    _drop_files_around_the_cache_lookup(cache_client, monkeypatch, before=True)

    with caplog.at_level(logging.WARNING, logger=BLOB_LOGGER):
        _blob_unknown(_chat(cache_client, _reference_body()))

    _one_warning(caplog, stage="cache")


def test_blob_unknown_in_the_slot_is_one_warning(
    ref_client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _upload(ref_client)
    _drop_files_around_the_cache_lookup(ref_client, monkeypatch, before=False)

    with caplog.at_level(logging.WARNING, logger=BLOB_LOGGER):
        _blob_unknown(_chat(ref_client, _reference_body()))

    _one_warning(caplog, stage="in_slot")


def test_blob_unknown_on_replay_is_one_warning(
    ref_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    copy_id = seed_keyed_copy(
        ref_client,
        account_id_of(ref_client),
        [(CASE_A, 0, _inline_body(), chat_response("pinned-inline"), 200)],
    )
    _upload(ref_client, token=RUN_1)

    with caplog.at_level(logging.WARNING, logger=BLOB_LOGGER):
        _blob_unknown(_replay(ref_client, copy_id, _reference_body(), RUN_2))

    _one_warning(caplog, stage="replay")


# --- the scope check at admission --------------------------------------------------------------


def test_a_reference_whose_size_lies_is_refused_at_admission(
    ref_client: TestClient, counter: DispatchCounter
) -> None:
    _upload(ref_client)
    body: dict[str, Any] = _reference_body()
    body["messages"][0]["content"][1]["x_size"] = len(PNG) + 1

    response = _chat(ref_client, body)

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["reason"] == "blob_reference_mismatch"
    assert counter.calls == []


def test_another_runs_token_with_a_copy_header_is_refused_before_the_capture(
    ref_client: TestClient, counter: DispatchCounter, caplog: pytest.LogCaptureFixture
) -> None:
    headers: dict[str, str] = _open_copy(ref_client)
    _upload(ref_client, token=RUN_1)

    with caplog.at_level(logging.WARNING, logger=BLOB_LOGGER):
        response = _chat(ref_client, _reference_body(), token=RUN_2, **headers)

    _blob_unknown(response)
    assert CAPTURE_HEADER not in response.headers
    assert stored_entries(ref_client, headers[COPY_HEADER]) == []
    # WHY "admit": refused at the scope check, before the frozen-copy check and any credential.
    _one_warning(caplog, stage="admit")
    assert counter.calls == []
