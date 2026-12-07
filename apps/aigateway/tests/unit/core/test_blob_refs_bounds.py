"""The reference stage's bounds: resolved size, one data URI per file, the swap in the slot.

FEATURE: Case files by blob reference (OME-1970, PR 5; review of #2069). A reference part is a
few dozen bytes on the wire, but the swap turns each one into the file's whole ``data:`` URI, so
a small request can name one uploaded file many times and become a very large provider request.

INVARIANT under test:
- the **resolved size**, the request's own bytes plus what every reference occurrence adds when
  it becomes its ``data:`` URI, is bounded by the reference path's cap before the cache lookup,
  and is never below the inline twin's size, so the cap is never undercounted;
- the swap builds one ``data:`` URI per file per call, however many times the file is named;
- the swap reads the store only once the provider slot is taken, never while the call waits.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import HTTPException, Request

from aigateway.config import Settings
from aigateway.core.blob_refs import RunFiles, checked_run_files
from aigateway.core.concurrency import provider_slot
from aigateway.core.media_store import BlobScope, MediaStore, StoredMedia
from aigateway.routes.chat_dispatch import _dispatch_with_backpressure

PNG = b"\x89PNG\r\n\x1a\n" + b"pixels" * 40
PNG_SHA = hashlib.sha256(PNG).hexdigest()
PNG_B64 = base64.b64encode(PNG).decode("ascii")
CALLER = "11111111-1111-1111-1111-111111111111"
# A stand-in for one run's random token (the Engine mints `secrets.token_urlsafe(32)`).
RUN_1 = "run1-" + "A" * 38
DATA_URI = f"data:image/png;base64,{PNG_B64}"
# What one reference occurrence adds once swapped: its data URI, less the reference it replaces.
GROWTH = len(DATA_URI) - len(f"blob:sha256/{PNG_SHA}")


class ReadCountingStore:
    """A real `MediaStore` that records every digest the gateway reads from it."""

    def __init__(self) -> None:
        """Hold the PNG under RUN_1's scope."""
        self.store: MediaStore = MediaStore(max_bytes=10_000_000, scope_ttl_seconds=600)
        scope: BlobScope | None = BlobScope.of(CALLER, RUN_1)
        assert scope is not None
        media = StoredMedia(
            media_type="image/png",
            size_bytes=len(PNG),
            data_uri=f"data:image/png;base64,{PNG_B64}",
        )
        self.store.put(scope, PNG_SHA, media)
        self.reads: list[str] = []

    def get(self, scope: BlobScope | None, digest: str) -> StoredMedia | None:
        """`MediaStore.get`, counted."""
        self.reads.append(digest)
        return self.store.get(scope, digest)


def _ref() -> dict[str, Any]:
    return {
        "type": "image_url",
        "image_url": {"url": f"blob:sha256/{PNG_SHA}"},
        "x_media_type": "image/png",
        "x_size": len(PNG),
    }


def _inline() -> dict[str, Any]:
    return {"type": "image_url", "image_url": {"url": DATA_URI}}


def _body(*parts: dict[str, Any]) -> dict[str, Any]:
    return {"model": "fake/model", "messages": [{"role": "user", "content": list(parts)}]}


def _check(store: ReadCountingStore, body: dict[str, Any], *, max_bytes: int) -> RunFiles | None:
    """`checked_run_files` as the chat route calls it, the request's bytes from its JSON."""
    return checked_run_files(
        body["messages"],
        store=store,
        caller=CALLER,
        token=RUN_1,
        provider="fake",
        streaming=False,
        request_bytes=len(json.dumps(body).encode("utf-8")),
        max_bytes=max_bytes,
        stage="admit",
    )


# --- the resolved size -------------------------------------------------------------------------


def test_the_resolved_size_counts_every_occurrence_and_the_cap_is_inclusive() -> None:
    # e.g. 3 references to one 248-byte PNG: each adds its 354-byte data URI less its 76-byte
    # reference, so the resolved size is the request's own bytes + 3 x 278.
    body = _body(_ref(), _ref(), _ref())
    resolved: int = len(json.dumps(body).encode("utf-8")) + 3 * GROWTH
    store = ReadCountingStore()

    assert _check(store, body, max_bytes=resolved) is not None, "a request AT the cap passes"
    with pytest.raises(HTTPException) as refused:
        _check(store, body, max_bytes=resolved - 1)

    assert refused.value.status_code == 413
    detail = cast("dict[str, Any]", refused.value.detail)
    assert detail["code"] == "request_too_large"
    assert detail["limit_bytes"] == resolved - 1
    assert PNG_B64[:40] not in str(detail), "the refusal never carries the file"


def test_the_resolved_size_is_never_below_the_inline_twins_size() -> None:
    # WHY: a cap of N bytes must refuse a reference request whenever the same request sent
    # inline is over N bytes; counting the `x_` keys too only errs towards refusing.
    body = _body(_ref(), _ref())
    inline_twin: int = len(json.dumps(_body(_inline(), _inline())).encode("utf-8"))

    with pytest.raises(HTTPException) as refused:
        _check(ReadCountingStore(), body, max_bytes=inline_twin - 1)

    assert refused.value.status_code == 413


def test_the_size_check_reads_only_the_stores_metadata_once_per_occurrence() -> None:
    store = ReadCountingStore()

    with pytest.raises(HTTPException):
        _check(store, _body(_ref(), _ref()), max_bytes=1)

    assert store.reads == [PNG_SHA, PNG_SHA], "the scope check's own reads, nothing more"


# --- one data URI per file per call ------------------------------------------------------------


def test_three_references_to_one_file_read_the_store_once_and_share_one_data_uri() -> None:
    store = ReadCountingStore()
    files = RunFiles(store, BlobScope.of(CALLER, RUN_1))

    sent = files.inline(_body(_ref(), _ref(), _ref()))

    assert store.reads == [PNG_SHA], "one store read for the one file"
    assert sent == _body(_inline(), _inline(), _inline()), "the provider body is unchanged"
    uris: list[str] = [part["image_url"]["url"] for part in sent["messages"][0]["content"]]
    assert uris[0] is uris[1] is uris[2], "one string, not three multi-MB copies"


# --- the swap waits for the slot ---------------------------------------------------------------


def _slot_request() -> Request:
    """A request whose provider has ONE concurrent slot, never disconnecting."""
    settings: Settings = Settings(provider_max_concurrency=1)
    app = SimpleNamespace(state=SimpleNamespace(settings=settings))

    async def receive() -> dict[str, Any]:
        """A caller that stays connected."""
        await asyncio.Event().wait()
        return {"type": "http.disconnect"}

    return Request({"type": "http", "app": app, "headers": []}, receive)


@pytest.mark.asyncio
async def test_the_swap_reads_the_store_only_after_the_provider_slot_is_free() -> None:
    # WHY: a call waiting for its slot must hold only its small JSON (a waiting 18 MB PDF call
    # holding its data URI is what references exist to avoid), and a file dropped while it waits
    # must be found missing at the swap, not before.
    request: Request = _slot_request()
    store = ReadCountingStore()
    files = RunFiles(store, BlobScope.of(CALLER, RUN_1))
    received: list[dict[str, Any]] = []

    async def provider(body: dict[str, Any]) -> str:
        """Stands in for the plugin's provider call."""
        received.append(body)
        return "answer"

    plugin = SimpleNamespace(chat_completion=provider)
    async with provider_slot(request.app, "fake", 1):
        call = asyncio.create_task(
            _dispatch_with_backpressure(
                request, plugin, "fake", _body(_ref()), in_slot=files.inline
            )
        )
        await asyncio.sleep(0.05)
        assert not call.done(), "the call is waiting for the held slot"
        assert store.reads == [], "nothing is read for the swap while the call waits"

    assert await call == "answer"
    assert store.reads == [PNG_SHA]
    assert received == [_body(_inline())]
