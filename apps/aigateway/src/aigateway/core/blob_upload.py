"""Read one uploaded Case file off the wire: capped, hashed and type-checked as it arrives.

FEATURE: Case files by blob reference (OME-1970, PR 4). A **Case** is one Benchmark question;
its pictures and PDFs used to ride every model call inline as base64. Now the Engine uploads each
file once per run (`routes/blobs.py`), and each call carries a **blob reference**, the text
`blob:sha256/<64 hex>`, the SHA-256 of the file's bytes. This module is the read half of that
upload: it turns a request body stream into verified bytes, or a typed refusal.

INVARIANT: the reader holds at most `max_bytes` of the body. The chunk that would cross the cap is
refused and dropped, and nothing after it is pulled off the connection.
INVARIANT: no refusal raised here carries file bytes; a message names sizes, limits and types only.
INVARIANT: the read ends within its deadlines (`core/blob_limits.py`): no chunk for
`UPLOAD_IDLE_TIMEOUT_SECONDS`, or no end of body within `UPLOAD_TOTAL_TIMEOUT_SECONDS`, is a typed
refusal, so a stalled sender cannot keep the upload's memory reservation.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
from collections.abc import AsyncIterator
from dataclasses import dataclass

from .blob_limits import (
    MAX_BLOB_UPLOAD_BYTES,
    UPLOAD_IDLE_TIMEOUT_SECONDS,
    UPLOAD_TOTAL_TIMEOUT_SECONDS,
    base64_length,
)
from .errors import AigwError

# WHY a multiple of 3: base64 turns each 3 bytes into 4 characters, so slices cut on a multiple
# of 3 encode to text that joins into exactly one whole encode's text. WHY 192 KiB: small enough
# that a slice's own encode is noise beside the file, large enough that a 15 MB file is ~80 calls.
_ENCODE_SLICE_BYTES: int = 3 * 64 * 1024

# The longest signature below needs 12 bytes (WebP's form type sits at bytes 8-12).
SIGNATURE_PREFIX_BYTES: int = 12

# FEATURE: only the five types a model call can carry natively are stored, recognised by the
# file's leading bytes, never by a label the caller sends. Each entry: (offset, magic) pairs that
# must all match. The same five and the same signatures as the Engine's run blob store
# (`artifacts/blob_schema.py::MEDIA_TYPE_SIGNATURES`) and its picture import (`picture_input.py`);
# copied, not imported, because apps never import each other.
# WHY `%PDF-` at offset 0 only: a conforming writer always starts there; a looser check widens
# what passes as PDF.
# WHY WebP needs two parts: `RIFF` alone is also AVI and WAV; bytes 8-12 name the form type.
_SIGNATURES: tuple[tuple[str, tuple[tuple[int, bytes], ...]], ...] = (
    ("image/png", ((0, b"\x89PNG\r\n\x1a\n"),)),
    ("image/jpeg", ((0, b"\xff\xd8\xff"),)),
    ("image/gif", ((0, b"GIF87a"),)),
    ("image/gif", ((0, b"GIF89a"),)),
    ("image/webp", ((0, b"RIFF"), (8, b"WEBP"))),
    ("application/pdf", ((0, b"%PDF-"),)),
)


class BlobUploadRefused(AigwError):
    """An upload the gateway will not store; the route maps each kind to its typed answer."""


class BlobTooLarge(BlobUploadRefused):
    """The body is longer than the per-file cap."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        super().__init__(f"the file is over the upload limit of {limit:,} bytes")


class BlobDigestMismatch(BlobUploadRefused):
    """The bytes received do not hash to the SHA-256 the upload was labelled with."""

    def __init__(self) -> None:
        super().__init__("the uploaded bytes do not hash to the SHA-256 in the path")


class BlobUploadTimedOut(BlobUploadRefused):
    """The body stopped arriving, or took longer than the whole-body deadline."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        super().__init__(f"the upload body did not arrive within {seconds:g} s")


class BlobUnsupportedMediaType(BlobUploadRefused):
    """The file's leading bytes are none of png, jpeg, gif, webp or pdf."""

    def __init__(self) -> None:
        super().__init__("the file is not a png, jpeg, gif, webp or pdf by its leading bytes")


@dataclass(frozen=True, slots=True)
class ReceivedFile:
    """One upload, read whole and verified: its bytes, their SHA-256 and the type they name.

    WHY ``data`` is the reader's own ``bytearray``: a ``bytes(...)`` copy of it was a whole extra
    file in memory per upload (review of #2067). The route encodes from it and then clears it.
    """

    data: bytearray
    digest: str
    media_type: str

    def __repr__(self) -> str:
        # INVARIANT: a repr (a traceback, a debug line) never carries the file's bytes.
        size_bytes: int = len(self.data)
        return (
            f"ReceivedFile(digest={self.digest[:12]}…, media_type={self.media_type}, "
            f"size_bytes={size_bytes})"
        )


def prefixed_base64_text(data: bytearray, prefix: str = "") -> str:
    """The file's base64 as text, built so no more than two copies of the base64 are ever alive.

    In one line: encode slice by slice into one buffer of the exact size, empty the read
    buffer, then turn the buffer into text. With ``prefix`` the text starts with it, which is
    how the upload makes a file's ``data:`` URI without a third copy.

    WHY not one ``base64.b64encode(data).decode()``: measured with tracemalloc (30 Nov 2026), one
    whole encode of a 15,000,000-byte file peaked at 46,496,360 bytes, because the encoder keeps a
    working copy beside its output while the read buffer is still alive. Here the peak is the
    base64 bytes plus their text (2 × 20,000,000), after the read buffer is freed: 40,094,410.

    Args:
        data: the read buffer (``ReceivedFile.data``). INVARIANT: it is emptied before the text is
            made, so the caller must not read it afterwards.
        prefix: ASCII text to put before the base64, e.g. ``data:application/pdf;base64,``.

    Returns:
        ``prefix`` then the base64 text, exactly
        ``prefix + base64.b64encode(bytes(data)).decode("ascii")``.
    """
    head: bytes = prefix.encode("ascii")
    encoded: bytearray = bytearray(len(head) + base64_length(len(data)))
    encoded[: len(head)] = head
    written: int = len(head)
    with memoryview(data) as view:
        for start in range(0, len(data), _ENCODE_SLICE_BYTES):
            piece: bytes = base64.b64encode(view[start : start + _ENCODE_SLICE_BYTES])
            encoded[written : written + len(piece)] = piece
            written += len(piece)
    # WHY clear here: the file's bytes are no longer needed, and the text below is a second
    # copy of the base64; freeing the file first keeps the peak at two copies of the base64.
    data.clear()
    return encoded.decode("ascii")


def media_type_of(leading: bytes) -> str | None:
    """The allowed type these leading bytes start, or ``None`` when they start none of the five."""
    for media_type, parts in _SIGNATURES:
        if all(leading[offset : offset + len(magic)] == magic for offset, magic in parts):
            return media_type
    return None


async def receive_upload(
    chunks: AsyncIterator[bytes],
    *,
    digest: str,
    max_bytes: int = MAX_BLOB_UPLOAD_BYTES,
    idle_timeout_seconds: float = UPLOAD_IDLE_TIMEOUT_SECONDS,
    total_timeout_seconds: float = UPLOAD_TOTAL_TIMEOUT_SECONDS,
) -> ReceivedFile:
    """Read an upload body chunk by chunk and hand back the file only if every check passes.

    In one line: each chunk is counted, hashed and (once 12 bytes are in) type-checked as it
    arrives, and the first broken rule stops the read before the chunk that broke it is kept.

    Stages, in the order they run on each chunk:

    0. Wait: the next chunk must come within ``idle_timeout_seconds`` of the last one, and the
       whole body within ``total_timeout_seconds`` of the first wait, else ``BlobUploadTimedOut``
       — e.g. a sender that stops at 14.9 MB is refused 10 s later instead of holding its buffer.
    1. Count: the chunk's length is added to the bytes already held. If the total would pass
       ``max_bytes``, raise ``BlobTooLarge`` *before* keeping the chunk, and pull nothing more —
       e.g. 1,000,000-byte chunks against the 15,000,000 cap: chunks 1-15 are kept, chunk 16 is
       refused, chunk 17 is never read.
    2. Fingerprint: the chunk is fed to a running SHA-256, so the digest is ready at the end
       without a second pass over up to 15 MB.
    3. Type: as soon as 12 bytes are held (the longest signature), the leading bytes must start
       one of the five allowed types, else ``BlobUnsupportedMediaType``. A junk body is refused
       on its first chunk rather than after 15 MB.

    At the end of the stream: a body shorter than 12 bytes gets its type check now, then the
    finished SHA-256 must equal ``digest``, else ``BlobDigestMismatch``.

    Args:
        chunks: the request body as it arrives (Starlette's ``request.stream()``). Each chunk is
            consumed once; the iterator is abandoned, not drained, on a refusal.
        digest: the SHA-256 the uploader labelled the file with, 64 lowercase hex characters
            (the route has already checked the spelling).
        max_bytes: the most file bytes accepted; the route passes the declared length, which it
            has already checked against the per-file cap.
        idle_timeout_seconds: the longest pause allowed between two chunks.
        total_timeout_seconds: the longest the whole body may take.

    Returns:
        The file's bytes (the read buffer itself, not a copy), the SHA-256 they were verified
        to have, and the type their leading bytes name. Nothing is stored here; the caller
        decides where the bytes go.

    Raises:
        BlobUploadTimedOut, BlobTooLarge, BlobUnsupportedMediaType, BlobDigestMismatch: as
            staged above.
    """
    held: bytearray = bytearray()
    hasher = hashlib.sha256()
    media_type: str | None = None
    async for chunk in _within_deadlines(chunks, idle_timeout_seconds, total_timeout_seconds):
        # Stage 1 — count. INVARIANT: the crossing chunk is refused before it is kept.
        if len(held) + len(chunk) > max_bytes:
            raise BlobTooLarge(max_bytes)
        held += chunk
        # Stage 2 — fingerprint.
        hasher.update(chunk)
        # Stage 3 — type, once the longest signature fits.
        if media_type is None and len(held) >= SIGNATURE_PREFIX_BYTES:
            media_type = _required_media_type(bytes(held[:SIGNATURE_PREFIX_BYTES]))
    if media_type is None:
        media_type = _required_media_type(bytes(held))
    if hasher.hexdigest() != digest:
        raise BlobDigestMismatch()
    return ReceivedFile(data=held, digest=digest, media_type=media_type)


async def _within_deadlines(
    chunks: AsyncIterator[bytes], idle_seconds: float, total_seconds: float
) -> AsyncIterator[bytes]:
    """Pass the body's chunks through, refusing once a chunk or the whole body is overdue."""
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    deadline: float = loop.time() + total_seconds
    while True:
        remaining: float = deadline - loop.time()
        wait: float = min(idle_seconds, remaining)
        if wait <= 0:
            raise BlobUploadTimedOut(total_seconds)
        try:
            chunk: bytes = await asyncio.wait_for(anext(chunks), timeout=wait)
        except StopAsyncIteration:
            return
        except TimeoutError:
            # WHY name the deadline that ran out: the log line says which rule refused it.
            raise BlobUploadTimedOut(
                idle_seconds if wait == idle_seconds else total_seconds
            ) from None
        yield chunk


def _required_media_type(leading: bytes) -> str:
    """The allowed type of these leading bytes, or a refusal when there is none."""
    media_type: str | None = media_type_of(leading)
    if media_type is None:
        raise BlobUnsupportedMediaType()
    return media_type


__all__ = [
    "BlobDigestMismatch",
    "BlobTooLarge",
    "BlobUnsupportedMediaType",
    "BlobUploadRefused",
    "BlobUploadTimedOut",
    "ReceivedFile",
    "prefixed_base64_text",
    "media_type_of",
    "receive_upload",
]
