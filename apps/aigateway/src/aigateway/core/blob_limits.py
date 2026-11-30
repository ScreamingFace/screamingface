"""The sizes and deadlines of the Case file upload, in one leaf both settings and core read.

FEATURE: Case files by blob reference (OME-1970, PR 4). The upload route
(`routes/blobs.py`), its reader (`core/blob_upload.py`), its byte gate (`core/upload_gate.py`),
the file store (`core/media_store.py`) and the settings that size them (`config.py`) all share
these numbers; PR 5 adds the default bound on a reference request's resolved size.

INVARIANT: this module imports nothing from the app, so `config.py` can read it without
importing a core module that itself imports `config` (review of #2067).
"""

from __future__ import annotations

import math

# WHY 15,000,000 (OME-1970 decision 4): the PDF floor. Probed on 24 and 26 Nov 2026 through
# OpenRouter pinned to Bedrock, a one-PDF request passed at 14.8 MB on disk (19.73 MB of base64)
# and was refused at 15.3 MB (20.40 MB of base64, "malformed JSON"), so Bedrock's per-PDF limit is
# ~20,000,000 bytes of base64, ~15,000,000 on disk. A larger file could not be sent to every host
# OpenRouter may pick, so the gateway does not hold one. Pictures have a lower floor (5 MiB of
# base64), which the importer checks at seal time; this cap is per file of any allowed type.
MAX_BLOB_UPLOAD_BYTES: int = 15_000_000

#: The bytes charged for each stored file on top of its base64 text: its entry, its 64-character
#: digest, its key and its place in the least-recently-used order. WHY: a review of #2067
#: (27 Nov 2026) measured about 417 bytes of Python objects per stored file (tracemalloc,
#: 200,000 seven-byte files); charging only the base64 let 4-byte uploads hold about 35 times
#: the budget in real memory. 1024 leaves room over that measurement.
ENTRY_OVERHEAD_BYTES: int = 1024
#: The bytes charged for each live scope (one run's record: its key, its expiry and its set of
#: digests), released when the scope's last file goes. WHY: a caller can send a fresh token on
#: every upload, so an uncharged scope record is memory the budget never sees.
SCOPE_OVERHEAD_BYTES: int = 1024

#: How many bytes one upload holds at its peak, per byte of file. WHY 2.7: measured with
#: tracemalloc on 30 Nov 2026 (macOS, CPython 3.12), one 15,000,000-byte upload through the
#: route (64 KiB chunks) peaks at 40,122,888 bytes, 2.675 per file byte: while the base64 becomes
#: text, the base64 bytes and the text are both alive (2 × 4/3), after the read buffer was freed
#: (`core/blob_upload.py::base64_text`). 2.7 leaves ~1% over that. Before the review fixes the
#: same upload peaked at 4.76 per byte (a `bytes(...)` copy of the buffer, then a whole-file
#: encode beside it).
UPLOAD_RESERVATION_FACTOR: float = 2.7
#: Added to every reservation for what does not grow with the file: the body chunk in hand
#: (Starlette hands uvicorn's buffer over in pieces of up to 64 KiB) and the small objects of one
#: request. WHY: a 4,000-byte file measured 2.70 bytes per byte, so the factor alone undercounts
#: a small file.
UPLOAD_RESERVATION_FLOOR_BYTES: int = 64 * 1024

#: How long an upload may wait for room in the in-flight budget before it is answered 503.
#: WHY 10 s: one largest upload holds its reservation for well under a second in-cluster (read
#: 15 MB, encode, store), so 10 s lets several queued ones finish ahead, while a full budget
#: still answers fast enough for the Engine to retry instead of hanging.
UPLOAD_GATE_WAIT_SECONDS: float = 10.0
#: The longest pause allowed between two body chunks. WHY 10 s: an in-cluster sender that is
#: still sending never pauses this long, and a stalled one must not keep its reservation.
UPLOAD_IDLE_TIMEOUT_SECONDS: float = 10.0
#: The longest a whole body may take to arrive. WHY 60 s: 15,000,000 bytes in 60 s is 250 KB/s,
#: far below any in-cluster link, so only a trickling sender reaches it, and it bounds how long
#: one upload can hold room the others wait for.
UPLOAD_TOTAL_TIMEOUT_SECONDS: float = 60.0

#: FEATURE (OME-1970, PR 5): the default bound on a reference request's **resolved size**, its own
#: bytes plus what every reference adds once swapped for its ``data:`` URI
#: (`core/blob_refs.py::checked_run_files`, setting ``AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES``).
#: WHY 30,000,000: Vertex refuses a request over 30,000,000 bytes (measured 27 Nov 2026 through
#: OpenRouter: 29,998,330 passed, 30,040,330 refused), the smallest request limit of any host
#: OpenRouter can pick, so nothing bigger could be answered anyway. It is above the inline body
#: cap on purpose: the reference path exists to carry Cases the inline one cannot (an
#: 18,346,668-byte PDF in base64). It stops one small request from resolving to ~1 GB (40
#: references to one 20,000,000-byte file). Memory across concurrent resolved calls is the byte
#: budget's (OME-1970 PR 6); the Engine's ``blob_refs`` flag stays off until then.
DEFAULT_RESOLVED_REQUEST_MAX_BYTES: int = 30_000_000

#: FEATURE (OME-1970, PR 6): the default size of the dispatch byte budget
#: (`core/dispatch_budget.py`, setting ``AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES``), the most resolved
#: bytes every reference call in flight holds at once.
#: WHY 40,000,000: the largest round value whose worst mix was measured under the 512 Mi pod limit
#: with margin. Measured 30 Nov 2026 on the full gateway server in its own image (glibc's mmap
#: threshold capped at 1 MiB, OME-2004 PR 2; arm64 Docker on a Mac, 1 CPU, 512 MiB limit,
#: OpenRouter's LiteLLM path against a stub, not prod), 4 waves each, peak = process VmHWM:
#: - one call at the cap (29,333,782 resolved bytes; two never fit): peak 475 MiB, 37 MiB left;
#: - two GDP.pdf calls (2 x 18,346,668 = 36,693,336): peak 492 MiB, 20 MiB left.
#: Arithmetic: ~265 MiB after start-up and one upload, plus ~210 MiB for the bytes in flight
#: (about 5.5-6.9 bytes of memory per resolved byte at the peak, LiteLLM's copies included).
#: WHY not 50,000,000 or more: it lets a cap call run beside a PDF call (47,680,450), about
#: 265 + 190 + 105 = 560 MiB; 60,000,000 lets two cap calls run and was OOM-killed.
DEFAULT_DISPATCH_INFLIGHT_MAX_BYTES: int = 40_000_000


def base64_length(size_bytes: int) -> int:
    """How many base64 characters a file of ``size_bytes`` encodes to (4 per started 3 bytes)."""
    return 4 * ((size_bytes + 2) // 3)


def upload_reservation_bytes(size_bytes: int) -> int:
    """The in-flight bytes to reserve before reading an upload that declared ``size_bytes``.

    e.g. the largest file, 15,000,000 bytes → 40,500,000 + 65,536 = 40,565,536 bytes, so the
    default 60,000,000-byte budget runs one largest upload at a time beside smaller ones.
    """
    return math.ceil(size_bytes * UPLOAD_RESERVATION_FACTOR) + UPLOAD_RESERVATION_FLOOR_BYTES


__all__ = [
    "DEFAULT_DISPATCH_INFLIGHT_MAX_BYTES",
    "DEFAULT_RESOLVED_REQUEST_MAX_BYTES",
    "ENTRY_OVERHEAD_BYTES",
    "MAX_BLOB_UPLOAD_BYTES",
    "SCOPE_OVERHEAD_BYTES",
    "UPLOAD_GATE_WAIT_SECONDS",
    "UPLOAD_IDLE_TIMEOUT_SECONDS",
    "UPLOAD_RESERVATION_FACTOR",
    "UPLOAD_RESERVATION_FLOOR_BYTES",
    "UPLOAD_TOTAL_TIMEOUT_SECONDS",
    "base64_length",
    "upload_reservation_bytes",
]
