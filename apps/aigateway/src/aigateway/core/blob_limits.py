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
# ~20,000,000 bytes of base64, ~15,000,000 on disk. That is per PDF, not per request: Bedrock
# passed whole requests at 32.0 MB and refused at 32.08 MB (24 Nov), and Vertex's 30,000,000-byte
# request limit (27 Nov) is the request floor. A larger file could not be sent to every host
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
#: (`core/blob_upload.py::prefixed_base64_text`). 2.7 leaves ~1% over that. Before the review
#: fixes the same upload peaked at 4.76 per byte (a `bytes(...)` copy of the buffer, then a
#: whole-file encode beside it).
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
#: budget's (OME-1970 PR 6). The Engine sends references by default: its chart since OME-1970
#: PR 9, its own world config (local runs) since the follow-up to PR 9.
DEFAULT_RESOLVED_REQUEST_MAX_BYTES: int = 30_000_000

#: FEATURE (OME-1970, PR 6): the default size of the dispatch byte budget
#: (`core/dispatch_budget.py`, setting ``AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES``), the most resolved
#: bytes every reference call in flight holds at once.
#: WHY 40,000,000: a ceiling on resolved bytes alone, which keeps one call at the cap from running
#: beside a second (two were OOM-killed in a 512 MiB container); the memory the calls may hold
#: beside the store and the uploads is bounded by the shared total (`DEFAULT_BLOB_MEMORY_MAX_BYTES`
#: below, review of #2164). With this ceiling alone (30 Nov 2026, the gateway's own image with
#: glibc's mmap threshold capped, arm64 Docker, 1 CPU, 512 MiB limit, a stub provider, not prod)
#: the container peaked (cgroup ``memory.peak``) at 470 MiB with calls at the cap one at a time and
#: 501 MiB with two GDP.pdf calls at once; the shared total now admits one GDP.pdf call at a time.
DEFAULT_DISPATCH_INFLIGHT_MAX_BYTES: int = 40_000_000

#: FEATURE (OME-1970, PR 6, review of #2164): the memory one resolved call holds while it
#: dispatches, per resolved byte, on top of its Case files already in the store: the body with its
#: ``data:`` URIs, its JSON encoding and LiteLLM's and httpx's copies of it.
#: WHY 7.7: measured 30 Nov 2026 (the gateway's own image, glibc's mmap threshold capped at 1 MiB,
#: arm64 Docker, 1 CPU, 512 MiB limit, a stub provider, not prod): one call at the cap, 29,333,782
#: resolved bytes, raised the container's memory (cgroup ``memory.peak``) from 265.0 MiB at rest
#: with its two files stored to 478.5 MiB at its worst wave: 213.5 MiB = 223,870,976 bytes, 7.63
#: per resolved byte. Other runs measured 5.5-7.6; 7.7 is the worst, rounded up.
#: WHY it is now generous (2 Dec 2026): a trace of that image showed a call in flight held three
#: copies (its ``data:`` URIs, LiteLLM's JSON string, httpx's bytes of it) and that the rest was
#: finished calls' requests still held by the accounting collector. A call no longer builds a
#: URI (the store holds each file as one, `core/media_store.py::StoredMedia`) and the collector
#: lets a resolved send's request go (`plugins/taxonomy/collector.py`). That leaves two copies
#: only for a provider LiteLLM forwards the URI to unchanged (OpenRouter): for Anthropic, LiteLLM
#: splits the URI into a new string holding the whole base64 (LiteLLM 1.102.1,
#: ``litellm_core_utils/prompt_templates/factory.py``), a third copy. The factor stays 7.7
#: until it is measured again at 512 MiB on arm64 and amd64, with both provider shapes.
DISPATCH_MEMORY_FACTOR: float = 7.7

#: FEATURE (OME-1970, PR 6, review of #2164): the default of ``AIGW_BLOB_MEMORY_MAX_BYTES``, the
#: one memory total the file store, the uploads in flight and the resolved calls draw from
#: (`core/blob_memory.py`), in estimated bytes of memory above the process at rest.
#: WHY 262,000,000: the least that holds one call at the resolved-size cap with its file stored,
#: rounded up: 30,000,000 x 7.7 = 231,000,000 for the call (`dispatch_memory_bytes`), plus
#: 30,000,000 + 1,024 + 1,024 for its file as the store charges it = 261,002,048. That pair is the
#: largest fill the total allows. Measured 1 Dec 2026 (same setup as the factor above, 4 waves
#: each, container peak per wave): calls at the cap peaked at 451.5 MiB, 60.5 MiB under the
#: chart's 512 Mi pod limit; the store full plus the largest upload plus a call at the cap at
#: 433.2 MiB. The amd64 image, run under emulation on the same Mac, peaked at 485.1 MiB, 26.9 MiB
#: left, about 95 MiB of it page cache (the ledger's "Review fixes (2026-12-01, Dmitry)"). A
#: larger total would let a second call or an upload in beside it, which the pod cannot hold (two
#: calls at the cap were OOM-killed). A pod given more memory gets a larger total derived from its
#: own limit when this is not set (`core/container_limits.py`, OME-2004 PR 3): 2 Gi → 1,711,551,462.
DEFAULT_BLOB_MEMORY_MAX_BYTES: int = 262_000_000


def base64_length(size_bytes: int) -> int:
    """How many base64 characters a file of ``size_bytes`` encodes to (4 per started 3 bytes)."""
    return 4 * ((size_bytes + 2) // 3)


def upload_reservation_bytes(size_bytes: int) -> int:
    """The in-flight bytes to reserve before reading an upload that declared ``size_bytes``.

    e.g. the largest file, 15,000,000 bytes → 40,500,000 + 65,536 = 40,565,536 bytes, so the
    default 60,000,000-byte budget runs one largest upload at a time beside smaller ones.
    """
    return math.ceil(size_bytes * UPLOAD_RESERVATION_FACTOR) + UPLOAD_RESERVATION_FLOOR_BYTES


def dispatch_memory_bytes(resolved_bytes: int) -> int:
    """The memory one resolved call is charged in the shared total while it dispatches.

    e.g. GDP.pdf resolved, 18,346,668 bytes → 141,269,344 bytes (7.7 x, rounded up); a call at the
    30,000,000-byte cap → 231,000,000.
    """
    return math.ceil(resolved_bytes * DISPATCH_MEMORY_FACTOR)


def smallest_blob_memory_total(resolved_request_max_bytes: int) -> int:
    """The least memory total that still runs one call at the resolved-size cap with its file.

    The startup check on ``AIGW_BLOB_MEMORY_MAX_BYTES`` (`config.py`) and the total derived from
    the pod's memory limit (`core/container_limits.py`) both refuse anything below it.
    e.g. cap 30,000,000 → 231,000,000 for the call (7.7 x) + 30,000,000 + 1,024 + 1,024 for its
    file as the store charges it = 261,002,048.
    """
    return (
        dispatch_memory_bytes(resolved_request_max_bytes)
        + resolved_request_max_bytes
        + ENTRY_OVERHEAD_BYTES
        + SCOPE_OVERHEAD_BYTES
    )


__all__ = [
    "DEFAULT_BLOB_MEMORY_MAX_BYTES",
    "DEFAULT_DISPATCH_INFLIGHT_MAX_BYTES",
    "DISPATCH_MEMORY_FACTOR",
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
    "dispatch_memory_bytes",
    "smallest_blob_memory_total",
    "upload_reservation_bytes",
]
