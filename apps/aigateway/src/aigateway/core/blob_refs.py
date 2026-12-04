"""A chat request's Case files by blob reference: scope check, key form and swap (OME-1970).

FEATURE: Case files by blob reference (OME-1970, PR 5). The Engine uploads each Case file (a
picture or PDF of a Benchmark question) to the gateway once per run (`routes/blobs.py`), then
sends each model call with a **reference part**: the inline part with ``blob:sha256/<64 hex>``,
the SHA-256 of the file's bytes, where the ``data:`` URI stood (shape: `content_parts`). This
module turns such a request into what the rest of the gateway already handles:

- the **scope check** (`RunFiles.require`), before the cache lookup: every referenced file must be
  in the store under this caller and this run's token (decision 3);
- the **key form** (`key_form`): the inline request with a `BlobReference` where each ``data:``
  URI would be, which PR 3's key builders hash as the stored file, so the key is today's inline
  key (decision 2);
- the **resolved-size bound** (`checked_run_files`), with the scope check: the request's own bytes
  plus what each reference adds once swapped stay within the reference path's own cap,
  ``AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES`` (30,000,000 by default, review of #2069);
- the **swap** (`RunFiles.inline`), inside the upstream slot: the inline request itself, built
  from the store just before the provider call, so a waiting request holds only its small JSON.

STORY: as the Engine running a 5-member Fusion on an 18.35 MB PDF, I upload the PDF once and
send six calls of a few KB; the provider still receives exactly today's inline request.
INVARIANT: a file outside this run's scope, or one the store has dropped, is `BlobUnknown`
(503 ``blob_unknown``, not permanent) before any upstream spend. No error carries the token, its
hash or the file's bytes.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Hashable, Iterable, Mapping
from typing import Any, Final, Literal, cast

from fastapi import HTTPException

from .content_parts import (
    BlobRefPart,
    UnsupportedContentPart,
    parse_blob_reference,
    reference_digest_of,
)
from .dispatch_budget import DispatchByteBudget
from .media_store import BlobScope, MediaLeases, MediaLookup, StoredMedia
from .request_cache.reference_digest import BlobReference, ReferencedFile

__all__ = [
    "BLOB_UNKNOWN_CODE",
    "BLOB_UNKNOWN_STATUS",
    "BlobUnknown",
    "BlobUnknownStage",
    "ResolvedRequestTooLarge",
    "RunFiles",
    "checked_run_files",
    "key_form",
    "logged_blob_unknown",
    "references_in",
    "refuse_over_dispatch_budget",
]

logger = logging.getLogger(__name__)

#: Where a request was found to name a file its run does not hold: the scope check on the chat
#: route (``admit``), the cache key (``cache``), the swap inside the upstream slot (``in_slot``),
#: or the frozen-copy replay route (``replay``, its scope check or its digest).
BlobUnknownStage = Literal["admit", "cache", "in_slot", "replay"]

BLOB_UNKNOWN_CODE: Final = "blob_unknown"
# WHY 503: "not permanent". The Engine treats a 429 or 5xx as retryable and anything else as
# permanent; an unknown file is fixed by uploading it again and repeating the call (PR 8).
BLOB_UNKNOWN_STATUS: Final = 503
# How much of a digest a refusal names: enough to tell files apart, never the file itself.
_DIGEST_PREFIX: Final = 12
# The inner key holding the file, per part type (the reference sits exactly there).
_VALUE_KEY: Final[Mapping[str, str]] = {"image_url": "url", "file": "file_data"}
# The length of one reference value, ``blob:sha256/`` and 64 hex digits.
_REFERENCE_LENGTH: Final = len("blob:sha256/") + 64
_MIB: Final = 1024 * 1024


class BlobUnknown(HTTPException):
    """The gateway holds no such file for this caller's run: upload it again, then repeat.

    One answer for every cause on purpose (another run's token, no token, never uploaded,
    dropped for room, a restart, another gateway pod): telling them apart would tell a caller
    which digests another run holds.
    """

    def __init__(self, sha256: str) -> None:
        """Name the file by a digest prefix only."""
        self.sha256: str = sha256
        super().__init__(
            status_code=BLOB_UNKNOWN_STATUS,
            detail={
                "code": "blob_unknown",
                "message": (
                    f"The gateway holds no file sha256/{sha256[:_DIGEST_PREFIX]}… for this run; "
                    "upload it again and repeat the call."
                ),
            },
        )


def logged_blob_unknown(sha256: str, *, stage: BlobUnknownStage, provider: str) -> BlobUnknown:
    """The ``blob_unknown`` refusal for ``sha256``, with its ONE warning line written.

    FEATURE (review of #2069): under eviction pressure every repeated call re-uploads, and without
    a line per refusal on-call cannot see that happening, nor where (``stage``).
    INVARIANT: the line carries the 12-character digest prefix only, never the run token, its
    hash or the file. Each refusal is built by this function once, at the place it is raised.
    """
    prefix: str = sha256[:_DIGEST_PREFIX]
    logger.warning(
        "blob unknown stage=%s provider=%s status=%d classification=%s digest=%s…",
        stage,
        provider,
        BLOB_UNKNOWN_STATUS,
        BLOB_UNKNOWN_CODE,
        prefix,
        extra={
            "stage": stage,
            "provider": provider,
            "status": BLOB_UNKNOWN_STATUS,
            "classification": BLOB_UNKNOWN_CODE,
            "digest_prefix": prefix,
        },
    )
    return BlobUnknown(sha256)


class ResolvedRequestTooLarge(HTTPException):
    """The request with its files resolved is over the reference path's cap: 413.

    WHY the body cap's code (``request_too_large``) with its own limit
    (``AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES``, never below ``AIGW_MAX_REQUEST_BYTES``): the caller
    handles one "too big" refusal, while the cap follows the path, since the reference path
    exists to carry Cases over the inline cap.
    """

    def __init__(self, *, limit: int, resolved: int) -> None:
        """Name the limit and the resolved size; never a file."""
        super().__init__(
            status_code=413,
            detail={
                "code": "request_too_large",
                "limit_bytes": limit,
                "resolved_bytes": resolved,
                "message": (
                    f"Request body with its Case files resolved is {resolved} bytes, over the "
                    f"gateway limit of {limit} bytes ({limit / _MIB:g} MiB)."
                ),
            },
        )


def references_in(messages: Iterable[Any], *, provider: str) -> list[BlobRefPart]:
    """Every reference part in ``messages``, in order; a malformed one is the typed 422."""
    found: list[BlobRefPart] = []
    for message in messages:
        content = message.get("content") if isinstance(message, Mapping) else None
        if not isinstance(content, list):
            continue
        for item in cast("list[object]", content):
            if not isinstance(item, Mapping):
                continue
            reference = parse_blob_reference(cast("Mapping[str, Any]", item), provider=provider)
            if reference is not None:
                found.append(reference)
    return found


def _rewritten(body: Mapping[str, Any], value_for: Callable[[str], Any]) -> dict[str, Any]:
    """``body`` with each reference part as its inline shape, the file's value from ``value_for``.

    The inline shape is the reference part minus ``x_media_type`` and ``x_size``, with
    ``value_for(sha256)`` in the slot the reference held. Containers on the way are copied, so
    ``body`` is never modified; parts that are not references are shared, not copied.
    """
    messages = body.get("messages")
    if not isinstance(messages, list):
        return dict(body)
    rewritten: list[Any] = []
    for message in cast("list[Any]", messages):
        content = message.get("content") if isinstance(message, Mapping) else None
        if not isinstance(content, list) or not any(map(reference_digest_of, content)):
            rewritten.append(message)
            continue
        parts: list[Any] = []
        for item in cast("list[Any]", content):
            digest: str | None = reference_digest_of(item)
            if digest is None:
                parts.append(item)
                continue
            part_type: str = item["type"]
            inner: dict[str, Any] = dict(item[part_type])
            inner[_VALUE_KEY[part_type]] = value_for(digest)
            parts.append({"type": part_type, part_type: inner})
        rewritten.append({**message, "content": parts})
    return {**body, "messages": rewritten}


def key_form(body: Mapping[str, Any]) -> dict[str, Any]:
    """The request as PR 3's key builders take it: inline shape, a `BlobReference` per file.

    Example: ``{"type": "image_url", "image_url": {"url": "blob:sha256/ab…"},
    "x_media_type": "image/png", "x_size": 4096}`` becomes ``{"type": "image_url",
    "image_url": {"url": BlobReference("ab…")}}``, which hashes as the inline part with
    ``data:image/png;base64,…`` in that slot. WHY no ``x_`` keys: the inline part has none,
    and any key left on the part would change the digest away from the inline request's.
    """
    return _rewritten(body, BlobReference)


class RunFiles:
    """One request's view of its run's uploaded files: the store, read under one scope.

    Args:
        store: the gateway's `MediaStore` (its read side).
        scope: this caller's run (`BlobScope.of(caller, X-AIGW-Run-Token)`); ``None`` when the
            request carried no token, which finds nothing.
        provider: the request's provider, for the ``blob_unknown`` warning line.
        stage: the stage the scope check's refusal is logged under (``admit``, or ``replay``).

    Thread safety (PR 3's open question c): `lookup` also runs in a worker thread, inside the
    key builders. `MediaStore.get` takes the store's lock; ``_sent`` is written only on the
    event loop, by `inline`, before any later digest thread is started, and only read there.
    """

    def __init__(
        self,
        store: MediaLookup,
        scope: BlobScope | None,
        *,
        provider: str = "unresolved",
        stage: BlobUnknownStage = "admit",
    ) -> None:
        """Bind the store to this request's scope."""
        self._store: MediaLookup = store
        self._scope: BlobScope | None = scope
        self._provider: str = provider
        self._stage: BlobUnknownStage = stage
        # The files `inline` put into the provider request, by digest (see `lookup`).
        self._sent: dict[str, ReferencedFile] = {}
        #: The request's resolved size, set by `checked_run_files` once the scope check passed:
        #: what the call holds in the dispatch byte budget (OME-1970, PR 6).
        self.resolved_bytes: int = 0
        # The digests `require` checked: the files the dispatch asks the store to keep (PR 6).
        self._digests: set[str] = set()
        # The stored files `inline` read, each leased in the store until `release_leases` (PR 6);
        # a store with no lease side (a read-only stand-in) is not leased from.
        self._leases: MediaLeases | None = store if isinstance(store, MediaLeases) else None
        self._leased: list[StoredMedia] = []

    def _stored(self, digest: str) -> StoredMedia | None:
        """The file under this scope and digest, as the store holds it now."""
        return self._store.get(self._scope, digest)

    def require(self, references: Iterable[BlobRefPart], *, provider: str) -> int:
        """The scope check: every referenced file is this run's, and is what the part says.

        Runs before the cache lookup (decision 3), because the key is computed from the files
        (decision 2): a call whose files are not this run's must never reach a cached answer,
        even one an inline call stored for the same bytes.

        Stages, in execution order, per reference:

        1. Look the digest up under this request's scope only. Nothing found (another run's
           token, no token, another caller, never uploaded, dropped) → `BlobUnknown`.
        2. Compare the stored file with what the part declares: ``x_media_type`` with the type
           the upload read from the file's leading bytes, ``x_size`` with its decoded size.
           A difference → 422 ``unsupported_content_part`` (``blob_reference_mismatch``): the
           key and the provider request use the stored type, so the call would be keyed and
           sent as something it did not say.

        3. Add what this occurrence grows the request by once swapped: its ``data:`` URI's
           length less the reference's own, from the stored URI's length (nothing is built).

        Returns the total growth, over EVERY occurrence: 40 references to one file grow the
        request 40 times, because the provider receives 40 copies.

        Example: run 1 uploaded a 4,104-byte PNG ``ab…``. Run 1's call naming ``ab…`` as
        ``image/png``, 4,104 bytes passes and grows the request by 22 + 5,472 - 76 = 5,418
        bytes; run 2's call naming it gets ``blob_unknown``; run 1's call naming it
        ``image/jpeg`` gets the 422.
        """
        growth: int = 0
        for reference in references:
            # Stage 1 — this run's file, or nothing.
            media: StoredMedia | None = self._stored(reference.sha256)
            if media is None:
                raise logged_blob_unknown(reference.sha256, stage=self._stage, provider=provider)
            # Stage 2 — the part says what the file is.
            if media.media_type != reference.mime or media.size_bytes != reference.size_bytes:
                raise UnsupportedContentPart(
                    provider=provider,
                    part_type="image_url" if reference.kind == "image" else "file",
                    reason="blob_reference_mismatch",
                )
            self._digests.add(reference.sha256)
            # Stage 3 — what the swap will add for this occurrence.
            growth += len(media.data_uri) - _REFERENCE_LENGTH
        return growth

    def stored_keys(self) -> frozenset[Hashable]:
        """This call's files as the store keys them: what the store must not drop for its room.

        e.g. run 1's call naming ``ab…`` twice and ``cd…`` once → ``{(run 1, "ab…"), (run 1,
        "cd…")}``; empty before `require` ran or with no scope.
        """
        if self._scope is None:
            return frozenset()
        return frozenset((self._scope, digest) for digest in self._digests)

    def release_leases(self) -> None:
        """Let go of every file `inline` read: forget its URI, then end its lease (PR 6).

        The chat route calls it once, after the last reader of a sent file (the cache write and
        the frozen-copy capture, which read through `lookup`). A second call does nothing.

        Stages, in execution order:

        1. Forget the sent URIs (``_sent``). After this, `lookup` finds only what the store
           still holds.
        2. End each lease, which gives a dropped file's memory charge back (`MediaStore.release`).

        WHY this order, in one call (review of #2215): a leased file the store dropped stays
        charged because this object still holds its text. Ending the lease while ``_sent`` kept
        the URI put the charge at zero with the text still in memory. Example: an 80,000-character
        file dropped mid-call stays charged 81,024 bytes through the capture; after this call the
        charge is 0 and nothing here refers to the text.
        """
        # Stage 1 — nothing here reads the sent text any more.
        self._sent = {}
        # Stage 2 — so its charge can go.
        leased: list[StoredMedia] = self._leased
        self._leased = []
        if self._leases is not None:
            for media in leased:
                self._leases.release(media)

    def lookup(self, digest: str) -> ReferencedFile | None:
        """PR 3's file lookup: the stored file now, else the one this call already sent.

        Before the swap ``_sent`` is empty, so the cache key reads the store live and a dropped
        file is `UnknownBlobReference` there. After the swap, the frozen-copy capture keys the
        file the provider actually received, even if the store dropped it during the call.
        """
        media: StoredMedia | None = self._stored(digest)
        if media is not None:
            return ReferencedFile(media.data_uri)
        return self._sent.get(digest)

    def inline(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """The swap: ``body`` as today's inline request, each file read from the store now.

        In one line: inside the upstream slot, just before the first attempt, each reference
        part becomes exactly the inline part the Engine would have sent, so the provider (and
        every adapter) sees today's request and nothing else.

        Stages, in execution order, per reference part:

        1. Read the file under this scope now, not at the scope check: the call may have waited
           minutes for its slot, and the store may have dropped the file meanwhile (for room,
           or a restart) → `BlobUnknown`, before any upstream spend.
        2. Write the inline part: the reference part minus ``x_media_type`` and ``x_size``,
           with ``data:<stored type>;base64,<stored base64>`` where the reference stood.
        3. Remember the file in ``_sent`` for the frozen-copy capture after the call (`lookup`).

        Nothing is built: every occurrence, in this call and in every other, shares the one
        ``data:`` string the store holds (the string is immutable, so sharing is safe). A file
        named several times is read ONCE per call (review of #2069).

        Example: ``{"type": "image_url", "image_url": {"url": "blob:sha256/ab…", "detail":
        "high"}, "x_media_type": "image/png", "x_size": 4104}`` →
        ``{"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0K…",
        "detail": "high"}}``.

        Raises:
            BlobUnknown: a referenced file is no longer held for this run.
        """

        built: dict[str, str] = {}

        def data_uri(digest: str) -> str:
            """Stages 1 and 3 for one file; stage 2 is `_rewritten`'s."""
            if digest in built:
                return built[digest]
            # Stage 1 — read the file now.
            media: StoredMedia | None = self._stored(digest)
            if media is None:
                raise logged_blob_unknown(digest, stage="in_slot", provider=self._provider)
            # Stage 3 — remember what was sent, and lease it: this call now holds its text, so a
            # drop keeps its memory charged until the call ends (PR 6, `MediaStore.lease`).
            if self._leases is not None:
                self._leases.lease(media)
                self._leased.append(media)
            self._sent[digest] = ReferencedFile(media.data_uri)
            # INVARIANT: the stored string itself, never a copy. The store keeps each file as
            # its whole URI so that a call adds no copy of the file here.
            built[digest] = media.data_uri
            return built[digest]

        # Stage 2 — the inline shape around each file.
        return _rewritten(body, data_uri)


def checked_run_files(
    messages: Iterable[Any],
    *,
    store: MediaLookup,
    caller: object,
    token: str | None,
    provider: str,
    streaming: bool,
    request_bytes: int,
    max_bytes: int,
    stage: BlobUnknownStage,
) -> RunFiles | None:
    """The route's reference stage: ``None`` for an inline request, else this run's checked files.

    A request with no reference part is untouched (``None``). One with references is refused on a
    stream with the typed 422 (``blob_reference_streaming``: a stream commits its 200 before
    dispatch, and has no key or capture to share), else scope-checked (`RunFiles.require`), else
    bounded by its **resolved size**: ``request_bytes`` (the body as it arrived) plus what every
    reference occurrence adds once swapped, against ``max_bytes``, the reference path's cap
    (``AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES``). Over it is `ResolvedRequestTooLarge` (413), before
    any cache key, capture or frozen-copy digest.

    Example (review of #2069): a 7,035-byte request naming one 1,000,008-byte PNG 40 times
    resolves to 7,035 + 40 x (22 + 1,333,344 - 76) = 53,338,635 bytes, over 30,000,000: 413.
    One 13,760,000-byte PDF named once resolves to about 18,350,000 bytes: under it, answered,
    though its inline twin is over the 12,582,912-byte body cap. WHY counting the ``x_`` keys
    too: the total is then never below the inline twin's size (about 50 bytes over per
    reference), so the bound never lets through a request of a size it means to refuse.
    """
    references: list[BlobRefPart] = references_in(messages, provider=provider)
    if not references:
        return None
    if streaming:
        raise UnsupportedContentPart(
            provider=provider,
            part_type="image_url" if references[0].kind == "image" else "file",
            reason="blob_reference_streaming",
        )
    files = RunFiles(store, BlobScope.of(caller, token), provider=provider, stage=stage)
    resolved: int = request_bytes + files.require(references, provider=provider)
    if resolved > max_bytes:
        raise ResolvedRequestTooLarge(limit=max_bytes, resolved=resolved)
    files.resolved_bytes = resolved
    return files


def refuse_over_dispatch_budget(files: RunFiles, budget: DispatchByteBudget) -> None:
    """Refuse, 413 ``request_too_large``, a reference call too large for the whole byte budget.

    FEATURE (OME-1970, PR 6): such a call could never be granted its bytes, so it would only wait
    out its queue budget (1800 s in prod) and then fail. Settings keep the budget, and the memory
    total over 7.7 x, at or above ``AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES``, so a call that passed
    `checked_run_files` fits; this is the backstop for a budget built smaller, with the
    resolved-size cap's own permanent answer, before any cache key, capture or upstream call.

    Example: budget 2,670,000 and a call resolving to 2,671,064 bytes → 413 naming
    ``limit_bytes=2670000``, ``resolved_bytes=2671064``.
    """
    largest: int = budget.largest_hold
    if files.resolved_bytes > largest:
        raise ResolvedRequestTooLarge(limit=largest, resolved=files.resolved_bytes)
