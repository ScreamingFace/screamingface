"""Reading one uploaded file off the wire: capped, hashed and type-checked as it arrives (OME-1970).

FEATURE: Case files by blob reference (OME-1970, PR 4; decision 4).
INVARIANT: the reader never holds more than the per-file cap. The chunk that would cross the cap
is refused and dropped, and no chunk after it is pulled off the connection.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import tracemalloc
from collections.abc import AsyncIterator

import pytest

from aigateway.core.blob_limits import MAX_BLOB_UPLOAD_BYTES
from aigateway.core.blob_upload import (
    BlobDigestMismatch,
    BlobTooLarge,
    BlobUnsupportedMediaType,
    BlobUploadTimedOut,
    prefixed_base64_text,
    receive_upload,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"p" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"j" * 64
GIF87 = b"GIF87a" + b"g" * 64
GIF89 = b"GIF89a" + b"g" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"w" * 64
PDF = b"%PDF-1.7\n" + b"d" * 64


class _Wire:
    """An upload body arriving in fixed chunks; counts how many chunks the reader pulled."""

    def __init__(self, chunks: list[bytes] | None = None, *, endless: bytes | None = None) -> None:
        self._chunks: list[bytes] = list(chunks or [])
        self._endless: bytes | None = endless
        self.pulled: int = 0

    async def stream(self) -> AsyncIterator[bytes]:
        """Yield the chunks, or the same chunk forever for an endless body."""
        if self._endless is not None:
            while True:
                self.pulled += 1
                yield self._endless
        for chunk in self._chunks:
            self.pulled += 1
            yield chunk


def _split(payload: bytes, size: int) -> list[bytes]:
    return [payload[i : i + size] for i in range(0, len(payload), size)]


def test_the_cap_is_fifteen_million_bytes_the_pdf_floor() -> None:
    # WHY pinned: decision 4 — Bedrock refuses a PDF over ~20,000,000 bytes of base64, which is
    # ~15,000,000 bytes on disk; a larger upload could never be sent on every host anyway.
    assert MAX_BLOB_UPLOAD_BYTES == 15_000_000


@pytest.mark.parametrize(
    ("payload", "media_type"),
    [
        (PNG, "image/png"),
        (JPEG, "image/jpeg"),
        (GIF87, "image/gif"),
        (GIF89, "image/gif"),
        (WEBP, "image/webp"),
        (PDF, "application/pdf"),
    ],
)
@pytest.mark.asyncio
async def test_each_allowed_type_is_read_with_its_digest_and_type(
    payload: bytes, media_type: str
) -> None:
    wire = _Wire(_split(payload, 7))

    received = await receive_upload(wire.stream(), digest=hashlib.sha256(payload).hexdigest())

    assert received.data == payload
    assert received.media_type == media_type
    assert received.digest == hashlib.sha256(payload).hexdigest()


@pytest.mark.parametrize(
    "payload",
    [
        b"<svg xmlns='http://www.w3.org/2000/svg'/>",
        b"RIFF\x00\x00\x00\x00WAVEfmt ",  # RIFF but not WEBP: a WAV file
        b"PK\x03\x04 a zip file",
        b"%PD",  # too short to be a PDF
        b"",
    ],
)
@pytest.mark.asyncio
async def test_a_file_that_is_none_of_the_five_types_is_refused(payload: bytes) -> None:
    with pytest.raises(BlobUnsupportedMediaType):
        await receive_upload(
            _Wire(_split(payload, 4) or [b""]).stream(),
            digest=hashlib.sha256(payload).hexdigest(),
        )


@pytest.mark.asyncio
async def test_a_wrong_type_is_refused_from_its_leading_bytes_without_reading_the_rest() -> None:
    wire = _Wire(endless=b"MZ" + b"\x00" * 1022)  # a Windows executable, 1 KiB chunks forever

    with pytest.raises(BlobUnsupportedMediaType):
        await receive_upload(wire.stream(), digest="0" * 64)

    assert wire.pulled == 1


@pytest.mark.asyncio
async def test_bytes_that_do_not_hash_to_the_named_digest_are_refused() -> None:
    other_digest: str = hashlib.sha256(b"a different file").hexdigest()

    with pytest.raises(BlobDigestMismatch):
        await receive_upload(_Wire(_split(PDF, 16)).stream(), digest=other_digest)


@pytest.mark.asyncio
async def test_a_file_exactly_at_the_cap_is_read() -> None:
    payload: bytes = PDF + b"x" * (1000 - len(PDF))

    received = await receive_upload(
        _Wire(_split(payload, 100)).stream(),
        digest=hashlib.sha256(payload).hexdigest(),
        max_bytes=1000,
    )

    assert len(received.data) == 1000


@pytest.mark.asyncio
async def test_one_byte_over_the_cap_is_refused() -> None:
    payload: bytes = PDF + b"x" * (1001 - len(PDF))

    with pytest.raises(BlobTooLarge):
        await receive_upload(
            _Wire(_split(payload, 100)).stream(),
            digest=hashlib.sha256(payload).hexdigest(),
            max_bytes=1000,
        )


@pytest.mark.asyncio
async def test_an_oversize_body_is_refused_on_the_crossing_chunk_and_never_read_further() -> None:
    # A PDF arriving in 1,000,000-byte chunks forever, against the real 15,000,000-byte cap:
    # chunks 1-15 fit exactly, chunk 16 crosses. If the reader buffered past the cap it would
    # keep pulling (this body never ends), so `pulled == 16` proves it stopped at the cap.
    chunk: bytes = PDF + b"x" * (1_000_000 - len(PDF))
    wire = _Wire(endless=chunk)

    with pytest.raises(BlobTooLarge):
        await receive_upload(wire.stream(), digest="0" * 64)

    assert wire.pulled == 16


# --- deadlines and copies (review of #2067) ------------------------------------------------------


class _StallingWire:
    """A body that sends its first chunks, then stops sending without ending (a stalled client)."""

    def __init__(self, chunks: list[bytes], *, pause_seconds: float = 3600.0) -> None:
        self._chunks: list[bytes] = chunks
        self._pause_seconds: float = pause_seconds

    async def stream(self) -> AsyncIterator[bytes]:
        """Yield the chunks, then wait far longer than any deadline before the next one."""
        for chunk in self._chunks:
            yield chunk
        await asyncio.sleep(self._pause_seconds)
        yield b"never reached"


class _TricklingWire:
    """A body that keeps sending one small chunk every ``gap_seconds``, forever."""

    def __init__(self, *, gap_seconds: float) -> None:
        self._gap_seconds: float = gap_seconds
        self.pulled: int = 0

    async def stream(self) -> AsyncIterator[bytes]:
        """Yield a PDF header, then one byte per gap, never ending."""
        yield PDF
        while True:
            await asyncio.sleep(self._gap_seconds)
            self.pulled += 1
            yield b"t"


@pytest.mark.asyncio
async def test_a_body_that_stops_sending_is_refused_after_the_idle_deadline() -> None:
    # WHY: a stalled sender must not hold its in-flight reservation (and its buffer) for ever;
    # uvicorn has no read timeout of its own.
    loop = asyncio.get_running_loop()
    started: float = loop.time()

    with pytest.raises(BlobUploadTimedOut):
        await receive_upload(
            _StallingWire([PDF]).stream(),
            digest="0" * 64,
            idle_timeout_seconds=0.05,
            total_timeout_seconds=30,
        )

    assert loop.time() - started < 1.0


@pytest.mark.asyncio
async def test_a_body_that_trickles_under_the_idle_deadline_is_refused_at_the_total_one() -> None:
    # A byte every 10 ms never trips a 1 s idle deadline, so only the total deadline ends it.
    wire = _TricklingWire(gap_seconds=0.01)
    loop = asyncio.get_running_loop()
    started: float = loop.time()

    with pytest.raises(BlobUploadTimedOut):
        await receive_upload(
            wire.stream(), digest="0" * 64, idle_timeout_seconds=1, total_timeout_seconds=0.2
        )

    elapsed: float = loop.time() - started
    assert 0.15 <= elapsed < 1.0
    assert wire.pulled > 3


@pytest.mark.asyncio
async def test_a_body_that_keeps_sending_inside_both_deadlines_is_read() -> None:
    payload: bytes = PDF + b"steady" * 10
    digest: str = hashlib.sha256(payload).hexdigest()

    async def steady() -> AsyncIterator[bytes]:
        for chunk in _split(payload, 8):
            await asyncio.sleep(0.005)
            yield chunk

    received = await receive_upload(
        steady(), digest=digest, idle_timeout_seconds=1, total_timeout_seconds=5
    )

    assert received.data == payload


@pytest.mark.asyncio
async def test_the_reader_holds_one_copy_of_the_file_not_two() -> None:
    # WHY: the review measured one 15 MB upload at 55 MB; a `bytes(...)` copy of the read buffer
    # was one whole extra file. The reader now hands back its buffer itself, so its peak is the
    # buffer (up to 1/8 over-allocated as it grows) plus a chunk, never two files.
    size: int = 3_000_000
    payload: bytes = PDF + b"x" * (size - len(PDF))
    chunks: list[bytes] = _split(payload, 65_536)
    digest: str = hashlib.sha256(payload).hexdigest()

    tracemalloc.start()
    try:
        baseline: int = tracemalloc.get_traced_memory()[0]
        received = await receive_upload(_Wire(chunks).stream(), digest=digest)
        peak: int = tracemalloc.get_traced_memory()[1] - baseline
    finally:
        tracemalloc.stop()

    assert len(received.data) == size
    assert peak < 1.3 * size, f"the reader peaked at {peak:,} bytes for a {size:,}-byte file"


@pytest.mark.parametrize("size", [0, 1, 2, 3, 196_607, 196_608, 196_609, 1_000_001])
def test_base64_text_matches_one_whole_encode_and_empties_the_buffer(size: int) -> None:
    # WHY these sizes: the text is built slice by slice, so each slice edge (196,608 bytes, a
    # multiple of 3) and each base64 padding case must give exactly one whole encode's text.
    payload: bytes = bytes(i % 251 for i in range(size))
    buffer: bytearray = bytearray(payload)

    text: str = prefixed_base64_text(buffer)

    assert text == base64.b64encode(payload).decode("ascii")
    assert len(buffer) == 0


def test_base64_text_peaks_at_two_copies_of_the_base64() -> None:
    # WHY: one whole `b64encode` of a 15 MB buffer peaked at 46,496,360 bytes (its output plus
    # its own working copy, beside the read buffer). Built in slices, with the read buffer
    # emptied before the text is made, the peak is the base64 bytes plus their text, 2 × 4/3.
    size: int = 3_000_000

    tracemalloc.start()
    try:
        # WHY built after `start`: freeing a block tracemalloc never saw is not counted, so the
        # buffer must be traced for its release to show in the peak.
        buffer: bytearray = bytearray(size)
        baseline: int = tracemalloc.get_traced_memory()[0]
        text: str = prefixed_base64_text(buffer)
        peak: int = tracemalloc.get_traced_memory()[1] - baseline
    finally:
        tracemalloc.stop()

    assert len(text) == 4_000_000
    # Over the buffer already held: the base64 bytes (4,000,000) and the text (4,000,000) once
    # the buffer (3,000,000) is freed, plus a slice in hand. A whole encode would add its own
    # 2,000,000-byte working copy beside the buffer, and fail this.
    bound: int = 2 * 4_000_000 - size + 256 * 1024
    assert peak < bound, f"encoding peaked at {peak:,} bytes over the {size:,}-byte buffer"


# --- the upload builds the file's whole data: URI in the same two-copy encode ------------------

_PDF_PREFIX: str = "data:application/pdf;base64,"


@pytest.mark.parametrize("size", [0, 1, 2, 3, 196_607, 196_608, 196_609, 1_000_001])
def test_base64_text_after_a_prefix_is_the_prefix_then_one_whole_encode(size: int) -> None:
    # WHY the same sizes as above: the prefix shifts where every slice lands in the buffer, so
    # each slice edge and each padding case is checked again behind it.
    payload: bytes = bytes(i % 251 for i in range(size))
    buffer: bytearray = bytearray(payload)

    text: str = prefixed_base64_text(buffer, _PDF_PREFIX)

    assert text == _PDF_PREFIX + base64.b64encode(payload).decode("ascii")
    assert len(buffer) == 0


def test_base64_text_after_a_prefix_still_peaks_at_two_copies_of_the_base64() -> None:
    # WHY: the store holds each file as its `data:` URI. Building it as `prefix + text` would
    # add a third 4,000,000-byte copy here, past the 2.7 bytes per file byte an upload reserves
    # (`UPLOAD_RESERVATION_FACTOR`).
    size: int = 3_000_000

    tracemalloc.start()
    try:
        # Built after `start`, for the same reason as in the test without a prefix.
        buffer: bytearray = bytearray(size)
        baseline: int = tracemalloc.get_traced_memory()[0]
        text: str = prefixed_base64_text(buffer, _PDF_PREFIX)
        peak: int = tracemalloc.get_traced_memory()[1] - baseline
    finally:
        tracemalloc.stop()

    assert len(text) == len(_PDF_PREFIX) + 4_000_000
    bound: int = 2 * 4_000_000 - size + 256 * 1024
    assert peak < bound, f"encoding peaked at {peak:,} bytes over the {size:,}-byte buffer"
