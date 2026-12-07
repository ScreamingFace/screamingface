"""The gateway's in-memory file store for uploaded Case files, scoped to one run (OME-1970).

FEATURE: Case files by blob reference (OME-1970, PR 4). The Engine uploads each Case file (a
picture or PDF of a Benchmark question) once per run (`routes/blobs.py`); each later model call
names the file by a **blob reference**, `blob:sha256/<64 hex>`. The chat route (PR 5) looks the
reference up here, inside the call's upstream slot, and puts the stored base64 into the request
it sends to the provider.

INVARIANT (decision 3): a SHA-256 alone never reaches a file. The gateway believes `X-User-Email`
from every pod that can reach port 9105, and the Runner, which executes Benchmark scorer code, is
one of them; a file's SHA-256 is guessable whenever its content is (a public dataset). So every
file is stored under a **scope**: the caller's account id plus the SHA-256 of a random per-run
token the Engine mints and sends with the upload and with every call. A lookup from another run,
another caller, or with no token finds nothing.
INVARIANT: memory only. Nothing here is ever written to disk; a restart forgets every file, and
the Engine uploads again (PR 8).
FEATURE (OME-1970, PR 6, review of #2164): given the gateway's one memory total
(`core/blob_memory.py`), the store charges every byte it charges itself there too, gives way to a
resolved call that needs the room (`make_room`), and keeps a dropped file's charge while a call
in flight still holds its text (`lease`). Without the total (``memory=None``) it behaves as before.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from .blob_limits import ENTRY_OVERHEAD_BYTES, SCOPE_OVERHEAD_BYTES
from .blob_memory import BlobMemoryBudget
from .errors import AigwError

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class BlobScope:
    """Who may use a stored file: one caller, during one run (named by its token's hash)."""

    caller: str
    token_hash: str

    @classmethod
    def of(cls, caller: object, token: str | None) -> BlobScope | None:
        """The scope of this caller's run, or ``None`` when no token was sent.

        WHY ``None`` and not a scope with an empty token: a missing token must never become one
        scope that every token-less caller shares.
        WHY a hash of the token: the store keeps the scope for the run's whole life, so it keeps
        the hash, not the token itself; a heap dump or a repr then holds nothing a caller could
        present.
        """
        if token is None or not token.strip():
            return None
        token_hash: str = hashlib.sha256(token.encode("utf-8")).hexdigest()
        return cls(caller=str(caller), token_hash=token_hash)

    def __repr__(self) -> str:
        # INVARIANT: no part of the token's hash; a scope reaches log lines and tracebacks as its
        # repr, and the route promises no log line carries the hash (review of #2067).
        return f"BlobScope(caller={self.caller}, token_hash=<hidden>)"


def data_uri_prefix(media_type: str) -> str:
    """What stands before a file's base64 in its ``data:`` URI, e.g. ``data:image/png;base64,``."""
    return f"data:{media_type};base64,"


@dataclass(frozen=True, slots=True)
class StoredMedia:
    """One stored file in the form a provider request carries it: its ``data:`` URI, type, size.

    WHY the whole URI and not the bare base64: a model call puts the URI in its provider
    request. Built per call it was a full copy of the file for as long as the call ran (1.0 x its
    resolved size, measured 2 Dec 2026); held here once, every call shares this one string. That
    holds for a provider LiteLLM forwards the URI to unchanged (OpenRouter); for Anthropic,
    LiteLLM still splits the URI into a new string, one copy per call.

    e.g. a 4,104-byte PNG → ``media_type="image/png"``, ``size_bytes=4104``,
    ``data_uri="data:image/png;base64,iVBORw0K…"`` (22 + 5,472 characters).
    """

    media_type: str
    # The decoded file's size in bytes (what the reference part's `x_size` names), not the
    # base64 length.
    size_bytes: int
    # INVARIANT: starts with `data_uri_prefix(media_type)`; the rest is the file's base64.
    data_uri: str

    def __post_init__(self) -> None:
        """Refuse a URI that does not say the type this file is stored as."""
        if not self.data_uri.startswith(data_uri_prefix(self.media_type)):
            raise ValueError(
                f"a stored file's data URI must start with its type ({self.media_type})"
            )

    @property
    def base64_length(self) -> int:
        """How many base64 characters the file is: the URI's length less its prefix."""
        return len(self.data_uri) - len(data_uri_prefix(self.media_type))

    def __repr__(self) -> str:
        # INVARIANT: a repr (a traceback, a debug line) never carries the file's bytes.
        return f"StoredMedia(media_type={self.media_type}, size_bytes={self.size_bytes})"


class MediaOverBudget(AigwError, ValueError):
    """One file's base64 is larger than the whole store; settings keep this from happening."""


class MediaStoreFull(AigwError):
    """The memory total has no room for a new file even after the store dropped all it could.

    The upload route gives its reservation back before storing, which leaves room for the file,
    so this is a backstop; the route answers it as 503 ``blob_upload_busy``.
    """


class MediaLookup(Protocol):
    """The read side the chat route (PR 5) depends on: a file by scope and digest, or nothing."""

    def get(self, scope: BlobScope | None, digest: str) -> StoredMedia | None:
        """The file stored under exactly this scope and digest, or ``None``."""
        ...


@runtime_checkable
class MediaLeases(Protocol):
    """The store's lease side (PR 6): a call in flight notes the files whose text it holds.

    WHY its own protocol: a lookup that keeps no memory total (a read-only stand-in) has nothing
    to lease, so `RunFiles` leases only when its store offers this.
    """

    def lease(self, media: StoredMedia) -> None:
        """Note that a call in flight holds ``media``'s text; `release` when it ends."""
        ...

    def release(self, media: StoredMedia) -> None:
        """End one `lease` of ``media``."""
        ...


def entry_cost(media: StoredMedia) -> int:
    """The bytes one stored file is charged: its base64 plus its bookkeeping.

    The URI's short prefix (22 characters for a PNG) is part of the bookkeeping:
    ``ENTRY_OVERHEAD_BYTES`` is 1,024 against about 417 bytes measured.
    """
    return media.base64_length + ENTRY_OVERHEAD_BYTES


class MediaStore:
    """Holds each uploaded file's base64 once per scope, in memory, within a byte budget.

    In one line: a map from (scope, digest) to the file's ``data:`` URI, ordered by last use, whose
    charged bytes never pass the budget.

    What a byte of budget pays for: each file is charged its base64 length plus
    ``ENTRY_OVERHEAD_BYTES``, and each live scope ``SCOPE_OVERHEAD_BYTES`` (both in
    `core/blob_limits.py`, with the measurement behind them). INVARIANT: the
    charge covers every object the store keeps, so a flood of tiny files or fresh tokens fills
    the budget and drops older files instead of growing memory past it.

    How it behaves, in the order a run meets it:

    1. ``put`` at upload: a scope met for the first time is charged its overhead and gets an
       expiry of now + ``scope_ttl_seconds``; uploading more files later in the run never extends
       it. Expired scopes are dropped first, then least recently used files until the new one
       fits. A scope whose last file is dropped is forgotten with its charge.
    2. ``get`` per model call: an expired scope is dropped and reads as nothing; a hit becomes
       the most recently used file.

    Worked example, overheads written E (per file) and S (per scope): budget S + 2 × (400 + E),
    three 300-byte files (400 bytes of base64 each) in one scope: put A, put B (held
    S + 2 × (400 + E), full), get A (B is now the least recently used), put C → B is dropped, A
    and C stay, held unchanged.

    Concurrency: every method body runs under one lock and never awaits, so asyncio tasks (and a
    worker thread, should a caller use one) see each ``put``/``get`` as one step. With a memory
    total, call it from the event loop only (the total wakes waiters with ``call_soon``).

    The memory total (OME-1970, PR 6), when given: every charge above is also taken from it, and
    given back when the file goes. Two more rules then hold:

    3. ``make_room`` for a resolved call: drop least recently used files the call does not name
       and no call in flight holds, until the call fits the total; drop none if even that is not
       enough (the call waits instead).
    4. ``lease`` / ``release``: a call in flight holds the text of each file it sent (the chat
       route's `RunFiles.inline`). A leased file dropped for any reason keeps its charge in the
       total until the last lease ends, because its memory lives that long; `make_room` skips it.

    Args:
        max_bytes: the most bytes charged at once, across every scope.
        scope_ttl_seconds: how long a scope lives after its first upload.
        clock: a monotonic clock in seconds; tests wind one by hand.
        memory: the gateway's one memory total for Case files; ``None`` keeps only ``max_bytes``.
    """

    def __init__(
        self,
        *,
        max_bytes: int,
        scope_ttl_seconds: float,
        clock: Callable[[], float] = time.monotonic,
        memory: BlobMemoryBudget | None = None,
    ) -> None:
        """An empty store of ``max_bytes``, drawing from ``memory`` too when given."""
        if max_bytes <= 0:
            raise ValueError("the media store's byte budget must be positive")
        if scope_ttl_seconds <= 0:
            raise ValueError("a media store scope's lifetime must be positive")
        self._max_bytes: int = max_bytes
        self._ttl: float = scope_ttl_seconds
        self._clock: Callable[[], float] = clock
        self._lock: threading.Lock = threading.Lock()
        # Least recently used first; `move_to_end` on every hit.
        self._entries: OrderedDict[tuple[BlobScope, str], StoredMedia] = OrderedDict()
        self._digests: dict[BlobScope, set[str]] = {}
        self._expires_at: dict[BlobScope, float] = {}
        self._held: int = 0
        self._memory: BlobMemoryBudget | None = memory
        # How many calls in flight hold each file's text, by the identity of its `StoredMedia`.
        self._leases: dict[int, int] = {}
        # The charge of each leased file already dropped, kept in the total until its last lease.
        self._retained: dict[int, int] = {}
        if memory is not None:
            memory.bind_give_way(self.make_room)

    @property
    def held_bytes(self) -> int:
        """The bytes charged right now: every file's base64 and overhead, every scope's overhead."""
        return self._held

    @property
    def max_bytes(self) -> int:
        """The byte budget this store was built with."""
        return self._max_bytes

    @property
    def held_files(self) -> int:
        """How many files are stored right now, across every scope."""
        return len(self._entries)

    @property
    def live_scopes(self) -> int:
        """How many runs' scopes are held right now."""
        return len(self._expires_at)

    @property
    def leased_files(self) -> int:
        """How many stored files calls in flight hold right now (PR 6, `lease`)."""
        return len(self._leases)

    @property
    def retained_bytes(self) -> int:
        """The charge of dropped files whose text a call in flight still holds (PR 6)."""
        return sum(self._retained.values())

    def put(self, scope: BlobScope, digest: str, media: StoredMedia) -> None:
        """Store one file under this scope and digest, dropping older files to make room.

        Storing a file the scope already holds replaces it and counts its bytes once.

        Raises:
            MediaOverBudget: the file and a scope record alone are larger than the whole budget.
                Nothing is dropped.
            MediaStoreFull: the memory total has no room for it even after dropping every file
                no call in flight holds (PR 6). Nothing is stored.
        """
        cost: int = entry_cost(media)
        if cost + SCOPE_OVERHEAD_BYTES > self._max_bytes:
            raise MediaOverBudget(
                f"a file of {media.base64_length:,} base64 bytes cannot fit the store's "
                f"budget of {self._max_bytes:,} bytes"
            )
        with self._lock:
            now: float = self._clock()
            self._drop_expired(now)
            # WHY remember the deadline: making room below can drop this scope's last file, and
            # the scope comes back with the deadline it already had, never a later one.
            deadline: float = self._expires_at.get(scope, now + self._ttl)
            key: tuple[BlobScope, str] = (scope, digest)
            if key in self._entries:
                self._forget(key, keep_empty_scope=True)
            while self._held + cost + self._scope_charge(scope) > self._max_bytes and self._entries:
                oldest: tuple[BlobScope, str] = next(iter(self._entries))
                self._forget(oldest)
            self._make_room_in_total(lambda: cost + self._scope_charge(scope))
            if scope not in self._expires_at:
                self._digests[scope] = set()
                self._expires_at[scope] = deadline
                self._held += SCOPE_OVERHEAD_BYTES
                self._charge_total(SCOPE_OVERHEAD_BYTES)
            self._entries[key] = media
            self._digests[scope].add(digest)
            self._held += cost
            self._charge_total(cost)

    def get(self, scope: BlobScope | None, digest: str) -> StoredMedia | None:
        """The file stored under exactly this scope and digest, or ``None``.

        ``None`` for: no scope (no token sent), another run's or caller's scope, an expired
        scope, a file dropped for room, or one never uploaded. The caller cannot tell these
        apart, on purpose: each one means "upload again".
        """
        if scope is None:
            return None
        with self._lock:
            expires_at: float | None = self._expires_at.get(scope)
            if expires_at is None:
                return None
            if self._clock() >= expires_at:
                self._drop_scope(scope)
                return None
            key: tuple[BlobScope, str] = (scope, digest)
            media: StoredMedia | None = self._entries.get(key)
            if media is not None:
                self._entries.move_to_end(key)
            return media

    def lease(self, media: StoredMedia) -> None:
        """Note that a call in flight holds ``media``'s text, until `release` (PR 6, rule 4)."""
        with self._lock:
            self._leases[id(media)] = self._leases.get(id(media), 0) + 1

    def release(self, media: StoredMedia) -> None:
        """End one lease of ``media``; after its last, a dropped file's charge leaves the total."""
        with self._lock:
            remaining: int = self._leases.get(id(media), 0) - 1
            if remaining > 0:
                self._leases[id(media)] = remaining
                return
            self._leases.pop(id(media), None)
            retained: int = self._retained.pop(id(media), 0)
            if retained and self._memory is not None:
                self._memory.give(retained)

    def make_room(self, nbytes: int, keep: frozenset[Hashable]) -> bool:
        """Give way to a resolved call: drop old files until ``nbytes`` fit the memory total.

        Stages, in execution order (PR 6, rule 3):

        1. List the files that may go, least recently used first: not in ``keep`` (the call's own
           files, which it is about to send) and not leased (a call in flight holds their text,
           so dropping them frees nothing).
        2. If dropping all of them still leaves the call short, drop none and say no: the call
           waits, and the files stay for the runs using them.
        3. Else drop them in that order until the call fits, and say yes.

        Example, total 262,000,000 with 39,930,000 held by the store and nothing else: a call
        asking 225,870,122 with its own files (29,330,000) in ``keep`` → room is 222,070,000, the
        other run's 10,600,000-byte file goes (room 232,670,000), yes.
        """
        memory: BlobMemoryBudget | None = self._memory
        if memory is None:
            return False
        with self._lock:
            # Stage 1 — the files that may go, oldest first.
            droppable: list[tuple[BlobScope, str]] = [
                key
                for key, media in self._entries.items()
                if key not in keep and id(media) not in self._leases
            ]
            gain: int = sum(entry_cost(self._entries[key]) for key in droppable)
            # Stage 2 — not enough even then: keep them all.
            if memory.held_bytes - gain + nbytes > memory.max_bytes:
                return False
            # Stage 3 — oldest first, until the call fits.
            dropped: int = 0
            for key in droppable:
                if memory.fits(nbytes):
                    break
                self._forget(key)
                dropped += 1
            logger.info(
                "blob store gave way to a resolved call: dropped %d files (store holds %d of %d "
                "charged bytes)",
                dropped,
                self._held,
                self._max_bytes,
            )
            return memory.fits(nbytes)

    def _make_room_in_total(self, need: Callable[[], int]) -> None:
        """Drop unleased files, oldest first, until ``need()`` fits the memory total. Lock held.

        ``need`` is re-read after each drop: dropping a scope's last file forgets the scope, so
        the new file's scope record must be charged again.

        Raises:
            MediaStoreFull: it still does not fit with every unleased file dropped.
        """
        memory: BlobMemoryBudget | None = self._memory
        if memory is None:
            return
        while not memory.fits(need()):
            oldest: tuple[BlobScope, str] | None = next(
                (key for key, media in self._entries.items() if id(media) not in self._leases),
                None,
            )
            if oldest is None:
                raise MediaStoreFull(
                    f"the blob memory total has no room for a file of {need():,} charged bytes"
                )
            self._forget(oldest)

    def _charge_total(self, nbytes: int) -> None:
        """Take ``nbytes`` from the memory total, when there is one. Lock held."""
        if self._memory is not None:
            self._memory.take(nbytes)

    def _scope_charge(self, scope: BlobScope) -> int:
        """What storing into this scope adds for the scope itself: its overhead if it is new."""
        return 0 if scope in self._expires_at else SCOPE_OVERHEAD_BYTES

    def _drop_expired(self, now: float) -> None:
        """Drop every scope whose run deadline has passed. Caller holds the lock."""
        expired: list[BlobScope] = [s for s, at in self._expires_at.items() if now >= at]
        for scope in expired:
            self._drop_scope(scope)

    def _drop_scope(self, scope: BlobScope) -> None:
        """Forget a scope and every file stored under it. Caller holds the lock."""
        for digest in list(self._digests.get(scope, ())):
            self._forget((scope, digest), keep_empty_scope=True)
        self._release_scope(scope)

    def _forget(self, key: tuple[BlobScope, str], *, keep_empty_scope: bool = False) -> None:
        """Remove one file and give its bytes back; forget its scope too if it was the last one.

        WHY an empty scope is forgotten: its record is memory, and keeping it for the run's whole
        life let fresh-token uploads pile up records the budget never saw (review of #2067). The
        cost: a run whose every file was dropped for room starts a new lifetime when it uploads
        again, which gives it nothing it could not get by sending a new token. Caller holds the
        lock.
        """
        media: StoredMedia = self._entries.pop(key)
        cost: int = entry_cost(media)
        self._held -= cost
        if id(media) in self._leases:
            # Rule 4: a call in flight still holds the text, so its memory stays charged.
            self._retained[id(media)] = self._retained.get(id(media), 0) + cost
        elif self._memory is not None:
            self._memory.give(cost)
        scope, digest = key
        digests: set[str] | None = self._digests.get(scope)
        if digests is not None:
            digests.discard(digest)
            if not digests and not keep_empty_scope:
                self._release_scope(scope)

    def _release_scope(self, scope: BlobScope) -> None:
        """Forget a scope's record and give its overhead back. Caller holds the lock."""
        self._digests.pop(scope, None)
        if self._expires_at.pop(scope, None) is not None:
            self._held -= SCOPE_OVERHEAD_BYTES
            if self._memory is not None:
                self._memory.give(SCOPE_OVERHEAD_BYTES)


__all__ = [
    "BlobScope",
    "MediaLeases",
    "MediaLookup",
    "MediaOverBudget",
    "MediaStore",
    "MediaStoreFull",
    "StoredMedia",
    "data_uri_prefix",
    "entry_cost",
]
