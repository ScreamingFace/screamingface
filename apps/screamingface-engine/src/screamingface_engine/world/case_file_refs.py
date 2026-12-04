"""Send a Case's files to the gateway once per run, and by blob reference on every call.

FEATURE (OME-1970, PR 7): a **Case** file (a picture or PDF) rode every model call inline as
base64, so a 5-member Fusion on a 13.76 MB PDF sent six requests of 18.35 MB. Now, with the world's
``blob_refs`` flag on, the Engine uploads each file once per run to the gateway
(``PUT /v1/blobs/sha256/{digest}``, aigateway `routes/blobs.py`) and each call carries a **blob
reference**, ``blob:sha256/<64 hex>``, the SHA-256 of the file's bytes, which the gateway swaps
back for the stored file inside the call's upstream slot (aigateway `core/blob_refs.py`).

Stages of one call, in execution order (`reference_parts`):

1. Find each inline file part: an ``image_url`` or ``file`` part whose value is exactly
   ``data:<type>;base64,<text>``. Anything else (text, a ``data:`` URI with parameters) is left
   as it is.
2. Take its SHA-256 and size, off the event loop, decoding a chunk at a time, so a call never
   holds the whole decoded file just to learn which file it is.
3. Upload it unless this run already did (`RunCaseFiles.stored_type`): one upload per file per
   run, shared by every call that needs it at once, a Fusion's members included. Only that one
   upload decodes the whole file; the calls awaiting it hold no decoded copy.
4. Write the reference part: the inline part with the reference where the ``data:`` URI stood,
   plus ``x_media_type`` and ``x_size`` (the gateway checks both against what it stored).

Worked example: a 13,760,000-byte PDF ``ab12…``, 5 members and a synthesizer. Call 1 uploads it
once under this run's token; calls 1-6 each send ``{"type": "file", "file": {"file_data":
"blob:sha256/ab12…"}, "x_media_type": "application/pdf", "x_size": 13760000}``, a few hundred
bytes where 18,346,668 of base64 stood.

INVARIANT (decision 3): a file is usable only under the caller AND this run's **run token**, a
random value minted here once per run and sent on the upload and on every call. A SHA-256 alone
never reaches another run's file. The token never appears in a repr or a log line.
INVARIANT: the path is chosen once per run. If the first upload finds no upload route (an older
gateway), the whole run sends inline, exactly as before this feature.
INVARIANT: run admission skips the inline cap check in this world, so every call of a run here is
measured before it is sent, text and inline files together, and one over the inline cap is refused
by name instead of meeting the gateway's 413 (`admission_skipped`, `message_bytes`,
`picture_admission.refuse_oversize_call`).
INVARIANT: a request in inline form is never changed here; the swap returns new containers, so
the frozen copy's request digest (`capture_outcomes.request_digest`) keeps hashing the inline form.

FEATURE (OME-1970 PR 8): the gateway answers 503 ``blob_unknown`` when it no longer holds a file
(dropped for room, a restart, another pod). The transport then calls `RunCaseFiles.forget` with
the uploads that call relied on, builds the request again (so `stored_type` uploads each file
anew, once for every call of the run that met the same loss) and repeats the call once; a second
``blob_unknown`` fails it as `BLOB_UNKNOWN`.
AIDEV-NOTE: the Engine never streams a chat call (``stream`` is a Runner-owned field nothing
sets), so no reference reaches the gateway's streaming 422 (``blob_reference_streaming``); the
transport still leaves a streaming body inline.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import re
import secrets
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Protocol

RUN_TOKEN_HEADER = "X-AIGW-Run-Token"
"""The header carrying the run token, the gateway's own name for it (`routes/blobs.py`)."""

BLOB_UPLOAD_PATH = "/v1/blobs/sha256/{digest}"
"""The gateway's upload route; ``digest`` is 64 lowercase hex characters."""

_REFERENCE_PREFIX = "blob:sha256/"
# Where each file part keeps its data: URI (the gateway's `_REFERENCE_VALUE_KEY`).
_VALUE_KEY: Mapping[str, str] = {"image_url": "url", "file": "file_data"}
# WHY no parameters admitted: the gateway writes the stored file back as exactly
# `data:<type>;base64,<text>`, so only a part already spelled that way comes back unchanged.
_PLAIN_DATA_URI = re.compile(r"data:(?P<mime>[\w.+-]+/[\w.+-]+);base64,", re.ASCII)
# WHY 64 Ki characters: a multiple of 4, so every chunk but the last decodes whole; a call
# measuring a 13.76 MB file holds 64 KiB of text and 48 KiB of bytes at a time, not 32 MB.
_HASH_CHUNK_CHARS = 64 * 1024
# WHY 32 bytes: `token_urlsafe(32)` is 43 characters, 256 bits; the gateway admits 32 to 256
# URL-safe characters (`routes/blobs.py` `_RUN_TOKEN`).
_TOKEN_BYTES = 32

BLOB_UNKNOWN = "x.blob_unknown"
"""The Engine's code for a call the gateway answered ``blob_unknown`` again after an upload anew.

Declared in `benchmarks/contract.py` and the SDK's `_report_primitives.py` (decision 5)."""
DIGEST_PREFIX = 12
"""How much of a digest an error names: enough to tell files apart, as the gateway's refusal."""

UploadsUsed = dict[str, asyncio.Future[str | None]]
"""digest → the upload one call relied on, filled by `reference_parts` for `RunCaseFiles.forget`."""

NOT_STORED = ""
"""What an upload answers when the gateway reads the bytes as none of its file types (its 415).

WHY an empty type and not an error: it never equals a part's declared type, so that part stays
inline exactly as a part the gateway reads as another type does (F4), and the run goes on."""


class CaseFileUploader(Protocol):
    """What can put one file on the gateway for this run (the transport implements it)."""

    async def upload(self, digest: str, data: bytes) -> str | None:
        """Upload ``data`` under ``digest``; the type the gateway read, or ``None`` with no route.

        `NOT_STORED` when the gateway reads the bytes as none of its file types.

        Raises:
            ResolutionError: the gateway refused the file or could not be reached.
        """
        ...


def _mint_token() -> str:
    """A fresh random run token."""
    return secrets.token_urlsafe(_TOKEN_BYTES)


@dataclass(eq=False)
class RunCaseFiles:
    """One run's file uploads: its token, the files already on the gateway, and the chosen path.

    One holder per run, bound by `run_case_files`; url4's member tasks copy the context, so every
    call of the run (a Fusion's members included) shares this object.
    """

    token: str = field(default_factory=_mint_token, repr=False)
    inline: bool = False
    # digest → the upload in flight or done; its result is the type the gateway read.
    _uploads: dict[str, asyncio.Future[str | None]] = field(default_factory=dict, repr=False)
    # The decodes still running in a worker thread, so `aclose` can wait for each to finish.
    _decodes: set[asyncio.Future[bytes]] = field(default_factory=set, repr=False)
    _closed: bool = field(default=False, repr=False)

    async def stored_type(
        self,
        digest: str,
        decode: Callable[[], bytes],
        uploader: CaseFileUploader,
        used: UploadsUsed | None = None,
    ) -> str | None:
        """The type the gateway stored ``digest`` as, uploading it first if this run has not.

        In one line: the first caller starts the upload, every concurrent or later caller awaits
        that same upload, and a failed upload is forgotten so the next call tries again.
        ``decode`` gives the file's bytes; only the upload calls it, in a worker thread.
        ``used``, when given, learns which upload this call relied on (for `forget`).
        """
        if self._closed:
            # INVARIANT: no upload starts once the run has ended; a call still running then is
            # work of a cancelled run, so it is cancelled too.
            raise asyncio.CancelledError
        upload: asyncio.Future[str | None] | None = self._uploads.get(digest)
        if upload is None:
            # INVARIANT: registered before this coroutine's first await, so a sibling call
            # scheduled in the same run finds it and never starts a second upload.
            upload = asyncio.ensure_future(self._decoded_upload(digest, decode, uploader))
            self._uploads[digest] = upload
            upload.add_done_callback(lambda done: self._forget_failure(digest, done))
        if used is not None:
            used[digest] = upload
        # WHY shield: one cancelled member must not cancel the upload its siblings await.
        return await asyncio.shield(upload)

    def forget(self, used: UploadsUsed) -> None:
        """Drop the uploads one call relied on, so its next request uploads those files anew.

        INVARIANT: an upload is dropped only while it is still the exact one ``used`` names. When
        5 members meet ``blob_unknown`` for one file, the first to forget drops it and the first
        to rebuild starts the new upload; the other 4 find that new upload, not the stale one,
        so they await it and the run uploads the file once, not 5 times.
        """
        for digest, upload in used.items():
            if self._uploads.get(digest) is upload:
                del self._uploads[digest]

    def _forget_failure(self, digest: str, done: asyncio.Future[str | None]) -> None:
        """Drop a failed or cancelled upload so the next call uploads the file again."""
        if done.cancelled() or done.exception() is not None:
            self._uploads.pop(digest, None)

    def cancel_uploads(self) -> None:
        """Cancel every upload still in flight, so none outlives the run that started it."""
        # WHY: `stored_type` shields each upload from one cancelled caller; the run ending is
        # the one moment no caller is left to await it.
        for upload in list(self._uploads.values()):
            upload.cancel()

    async def aclose(self) -> None:
        """End the run's uploads: cancel each one in flight, then wait until it and its decode stop.

        Stages, in execution order:

        1. Refuse any new upload (`stored_type` raises ``CancelledError`` from here on).
        2. Cancel every upload in flight. One awaiting its decode stops there, so its PUT is
           never sent; one mid-PUT has that request cancelled.
        3. Wait for every upload and every decode thread to finish. WHY the decodes too: a
           cancelled task does not stop its worker thread, which would go on holding a whole
           decoded file after the run.

        INVARIANT (review of #2089): once this returns, no upload task of this run is pending
        and no decode of it runs, so no Gateway upload can start after the run (or after the
        world closes its client). Failures are already the calls' to report; none is raised here.
        """
        # Stage 1 — no new upload.
        self._closed = True
        # Stage 2 — cancel what is in flight.
        self.cancel_uploads()
        # Stage 3 — wait for it, decodes included.
        await asyncio.gather(*self._uploads.values(), *self._decodes, return_exceptions=True)

    async def _decoded_upload(
        self, digest: str, decode: Callable[[], bytes], uploader: CaseFileUploader
    ) -> str | None:
        """Decode the file off the event loop, then upload it: the run's one full copy of its bytes.

        WHY the decode is a task of its own, shielded: cancelling the upload must not orphan its
        worker thread; `aclose` waits on the task, so no decode outlives the run.
        """
        decoding: asyncio.Future[bytes] = asyncio.ensure_future(asyncio.to_thread(decode))
        self._decodes.add(decoding)
        decoding.add_done_callback(self._decodes.discard)
        data: bytes = await asyncio.shield(decoding)
        return await uploader.upload(digest, data)


_RUN_FILES: ContextVar[RunCaseFiles | None] = ContextVar("case_file_refs_run", default=None)


@contextmanager
def run_case_files() -> Iterator[RunCaseFiles]:
    """Bind a fresh holder, and so a fresh run token, for the length of one run.

    The run awaits `RunCaseFiles.aclose` before it leaves (`runner/executor.py` `_drive`); the
    cancel below is the floor for a caller that cannot await.
    """
    holder = RunCaseFiles()
    token = _RUN_FILES.set(holder)
    try:
        yield holder
    finally:
        _RUN_FILES.reset(token)
        # INVARIANT: a run that ends, cancelled or not, leaves no upload of its own running.
        holder.cancel_uploads()


def current_run_files() -> RunCaseFiles | None:
    """This run's holder, or ``None`` outside a run (the sync surface, a bare test)."""
    return _RUN_FILES.get()


# WHY a context value and not a parameter: the flag is the world's (`AigatewayConfig.blob_refs`)
# and the swap is the transport's post, five calls below; the connector marks its own call.
_BY_REFERENCE: ContextVar[bool] = ContextVar("case_file_refs_by_reference", default=False)


@contextmanager
def sent_by_reference(enabled: bool) -> Iterator[None]:
    """Mark the model call in progress as one whose world sends Case files by reference."""
    token = _BY_REFERENCE.set(enabled)
    try:
        yield
    finally:
        _BY_REFERENCE.reset(token)


def reference_run() -> RunCaseFiles | None:
    """The run's holder when this call sends its files by reference, else ``None``.

    ``None`` when the world's flag is off, outside a run, or once the run has turned inline.
    """
    run: RunCaseFiles | None = _RUN_FILES.get()
    if not _BY_REFERENCE.get() or run is None or run.inline:
        return None
    return run


def admission_skipped() -> bool:
    """Whether this call's Cases were served without the inline cap check of run admission.

    True in a run whose world sends Case files by reference (`picture_admission` checks only a
    flag-off world), whether its files go by reference, its run turned inline (no upload route)
    or its body streams; the transport measures such a call before sending it instead.
    """
    return _BY_REFERENCE.get() and _RUN_FILES.get() is not None


def message_bytes(messages: Sequence[Mapping[str, Any]]) -> int:
    """The UTF-8 bytes of every string value in ``messages``: what the call carries of its Case.

    Text, a tool result, a blob reference and an inline ``data:`` URI all count; keys and JSON
    punctuation do not (`picture_admission.INLINE_REQUEST_HEADROOM_BYTES` covers them).
    e.g. ``{"role": "user", "content": "Tallest bar?"}`` → 4 + 12 = 16.
    WHY ``isascii`` first: it reads a flag the string already carries, so a 20 MB base64 URI is
    measured without the copy ``encode`` would make.
    """
    total: int = 0
    pending: list[object] = list(messages)
    while pending:
        value: object = pending.pop()
        if isinstance(value, str):
            total += len(value) if value.isascii() else len(value.encode("utf-8"))
        elif isinstance(value, Mapping):
            pending.extend(value.values())
        elif isinstance(value, list | tuple):
            pending.extend(value)
    return total


def inline_file_bytes(messages: Sequence[Mapping[str, Any]]) -> int:
    """The bytes of every plain inline file part in ``messages``: each ``data:`` URI's length.

    WHY the URI's length: it is ASCII, so its length is the bytes it adds to the request.
    e.g. one 15,000,000-byte PNG → a 20,000,022-character URI → 20,000,022.
    """
    total: int = 0
    for message in messages:
        content: object = message.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            found: tuple[str, str, str, int] | None = _inline_file(part)
            if found is not None:
                total += len(found[2])
    return total


@dataclass(frozen=True, slots=True)
class _InlineFile:
    """One inline file part, measured: what its reference part needs."""

    part_type: str
    mime: str
    sha256: str
    size: int
    # The part's own data: URI and where its base64 starts: a reference, never a copy.
    uri: str = field(repr=False)
    start: int

    def decoded(self) -> bytes:
        """The file's bytes, decoded in full (only the upload calls this; a worker thread)."""
        return base64.b64decode(self.uri[self.start :], validate=True)


def _inline_file(part: object) -> tuple[str, str, str, int] | None:
    """``(part type, MIME, data: URI, where its base64 starts)`` of a plain inline file part.

    ``None`` for any other part. WHY an offset, not the base64 text: slicing would copy a
    15 MB string on every look; `_measured` reads it a chunk at a time, and only the run's one
    upload copies it whole, in a worker thread.
    """
    part_type: object = part.get("type") if isinstance(part, Mapping) else None
    if (
        not isinstance(part, Mapping)
        or not isinstance(part_type, str)
        or part_type not in _VALUE_KEY
    ):
        return None
    inner: object = part.get(part_type)
    value: object = inner.get(_VALUE_KEY[part_type]) if isinstance(inner, Mapping) else None
    match = _PLAIN_DATA_URI.match(value) if isinstance(value, str) else None
    if match is None or not isinstance(value, str):
        return None
    return part_type, match["mime"], value, match.end()


def _measured(part_type: str, mime: str, uri: str, start: int) -> _InlineFile:
    """Take one file's SHA-256 and size, a chunk at a time (stage 2; run in a worker thread)."""
    digest = hashlib.sha256()
    size: int = 0
    end: int = len(uri)
    for at in range(start, end, _HASH_CHUNK_CHARS):
        chunk: str = uri[at : at + _HASH_CHUNK_CHARS]
        # INVARIANT: refuses exactly what one whole `b64decode(..., validate=True)` refuses;
        # a chunk decodes alone, so padding before the last chunk must be refused here.
        if "=" in chunk and at + _HASH_CHUNK_CHARS < end:
            raise binascii.Error("base64 padding before the end of the data")
        data: bytes = base64.b64decode(chunk, validate=True)
        digest.update(data)
        size += len(data)
    return _InlineFile(part_type, mime, digest.hexdigest(), size, uri, start)


def _reference_part(part: Mapping[str, Any], file: _InlineFile) -> dict[str, Any]:
    """The inline ``part`` with the reference where its ``data:`` URI stood (stage 4)."""
    inner: dict[str, Any] = dict(part[file.part_type])
    inner[_VALUE_KEY[file.part_type]] = f"{_REFERENCE_PREFIX}{file.sha256}"
    return {
        "type": file.part_type,
        file.part_type: inner,
        "x_media_type": file.mime,
        "x_size": file.size,
    }


async def reference_parts(
    messages: Sequence[Mapping[str, Any]],
    uploader: CaseFileUploader,
    scope: RunCaseFiles,
    used: UploadsUsed | None = None,
) -> list[dict[str, Any]]:
    """``messages`` with each inline file part as a blob reference, each file uploaded once.

    Stages 1-4 of the module docstring. A message with no file part is passed on as it is. If an
    upload finds no route, ``scope`` turns inline for the rest of the run and ``messages`` come
    back unchanged. A part whose file the gateway read as another type, or as none of its types
    (`NOT_STORED`), stays inline.

    Args:
        messages: the chat messages of one call, inline form; never modified.
        uploader: puts a file on the gateway (`gateway_transport`'s upload route client).
        scope: this run's holder (`current_run_files`).
        used: when given, filled with the upload each file of this call relied on.

    Raises:
        ResolutionError: an upload the gateway refused or could not take (from ``uploader``).
    """
    sent: list[dict[str, Any]] = []
    for message in messages:
        content: object = message.get("content")
        # Stage 1 — only a part list can hold a file.
        if not isinstance(content, list) or not any(_inline_file(part) for part in content):
            sent.append(dict(message))
            continue
        parts: list[Any] = []
        for part in content:
            found: tuple[str, str, str, int] | None = _inline_file(part)
            if found is None:
                parts.append(part)
                continue
            # Stage 2 — measure, off the event loop (a 15 MB file takes tens of milliseconds).
            file: _InlineFile = await asyncio.to_thread(_measured, *found)
            # Stage 3 — once per run.
            stored: str | None = await scope.stored_type(file.sha256, file.decoded, uploader, used)
            if stored is None:
                scope.inline = True
                return [dict(message) for message in messages]
            # Stage 4 — the reference, unless the gateway would send the file back changed.
            parts.append(part if stored != file.mime else _reference_part(part, file))
        sent.append({**message, "content": parts})
    return sent


__all__ = [
    "BLOB_UNKNOWN",
    "BLOB_UPLOAD_PATH",
    "DIGEST_PREFIX",
    "NOT_STORED",
    "RUN_TOKEN_HEADER",
    "CaseFileUploader",
    "RunCaseFiles",
    "UploadsUsed",
    "admission_skipped",
    "current_run_files",
    "inline_file_bytes",
    "message_bytes",
    "reference_parts",
    "reference_run",
    "run_case_files",
    "sent_by_reference",
]
