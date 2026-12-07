"""A dropped file stays charged for as long as its call still holds its text (OME-2102).

FEATURE: Case files by blob reference (OME-1970, PR 6), review of #2215. A call that sent a file
leases it in the store, so a file dropped mid-call keeps its charge in the memory total until
the lease ends (`MediaStore.lease`). The call's `RunFiles` also keeps the sent ``data:`` URI, for
the cache write and the frozen-copy capture that run after the provider answered.

STORY: the lease used to end when the dispatch ended, while `RunFiles` still held the URI for the
capture. For a dropped file the memory total then read zero with the text still in memory.
INVARIANT under test: the charge and the text go together. While the call can still read the
URI, the dropped file is charged; once the call lets go, the charge is back AND nothing refers to
the text. Both are asserted, so a counter reaching zero is not taken for memory being freed.
"""

from __future__ import annotations

import weakref
from typing import Any

from aigateway.core.blob_limits import ENTRY_OVERHEAD_BYTES
from aigateway.core.blob_memory import BlobMemoryBudget
from aigateway.core.blob_refs import RunFiles
from aigateway.core.media_store import BlobScope, MediaStore, StoredMedia

CALLER: str = "11111111-1111-1111-1111-111111111111"
# Stand-in for the random per-run token the Engine mints (43 URL-safe characters).
RUN: str = "ra" + "a" * 41
# Stand-in for a file's SHA-256: the swap only needs 64 hex characters to find the file by.
SENT_DIGEST: str = "ab" * 32
PDF_PREFIX: str = "data:application/pdf;base64,"
SENT_BASE64_LENGTH: int = 80_000


class _TrackedUri(str):
    """A ``data:`` URI a test can hold a weak reference to; a plain ``str`` allows none."""


def _stored(uri: str) -> StoredMedia:
    """A stored PDF holding exactly ``uri`` (its decoded size does not matter here)."""
    return StoredMedia(media_type="application/pdf", size_bytes=1, data_uri=uri)


def _reference_body() -> dict[str, Any]:
    """A chat body naming the sent file by blob reference, as the Engine sends it."""
    part: dict[str, Any] = {
        "type": "file",
        "file": {"file_data": f"blob:sha256/{SENT_DIGEST}", "filename": "case.pdf"},
        "x_media_type": "application/pdf",
        "x_size": 1,
    }
    return {"messages": [{"role": "user", "content": [part]}]}


def test_a_dropped_file_stays_charged_until_its_call_lets_go_of_the_text() -> None:
    memory = BlobMemoryBudget(max_bytes=1_000_000)
    store = MediaStore(max_bytes=200_000, scope_ttl_seconds=600, memory=memory)
    scope: BlobScope | None = BlobScope.of(CALLER, RUN)
    assert scope is not None
    uri = _TrackedUri(PDF_PREFIX + "A" * SENT_BASE64_LENGTH)
    text: weakref.ref[_TrackedUri] = weakref.ref(uri)
    store.put(scope, SENT_DIGEST, _stored(uri))
    del uri
    files = RunFiles(store, scope)

    # The call: the swap puts the stored URI into the provider request, the provider answers,
    # and the request is gone. Meanwhile the store's own cap drops the file for a newer one.
    provider_request: dict[str, Any] = files.inline(_reference_body())
    del provider_request
    store.put(scope, "newer", _stored(PDF_PREFIX + "A" * 150_000))
    assert store.get(scope, SENT_DIGEST) is None, "the store's own cap dropped the sent file"

    # After the dispatch, before the call is over: the capture can still read the sent file, so
    # its text is alive and must still be charged.
    assert files.lookup(SENT_DIGEST) is not None
    assert text() is not None
    assert store.retained_bytes == SENT_BASE64_LENGTH + ENTRY_OVERHEAD_BYTES
    assert memory.held_bytes == store.held_bytes + store.retained_bytes

    files.release_leases()

    # The charge is back, and so is the memory it stood for.
    assert text() is None, "the call still holds a file's text after giving its charge back"
    assert store.retained_bytes == 0
    assert store.leased_files == 0
    assert memory.held_bytes == store.held_bytes
    assert files.lookup(SENT_DIGEST) is None
