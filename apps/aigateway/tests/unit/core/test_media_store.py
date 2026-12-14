"""The gateway's in-memory file store: scoped, byte-bounded, least recently used first (OME-1970).

FEATURE: Case files by blob reference (OME-1970, PR 4; decisions 3 and 4).
STORY: as a run, I upload a Case's PDF once and every later model call of mine finds it by its
SHA-256; as any other run, or the Runner pod that executes Benchmark scorer code, I cannot use it
by knowing the SHA-256 alone.
INVARIANT: a file is found only under the exact (caller, run token, digest) it was stored under.
"""

from __future__ import annotations

import base64
import hashlib

import pytest

from aigateway.config import Settings
from aigateway.core.blob_limits import (
    ENTRY_OVERHEAD_BYTES,
    MAX_BLOB_UPLOAD_BYTES,
    SCOPE_OVERHEAD_BYTES,
)
from aigateway.core.media_store import (
    BlobScope,
    MediaStore,
    StoredMedia,
    entry_cost,
)

CALLER_A = "11111111-1111-1111-1111-111111111111"
CALLER_B = "22222222-2222-2222-2222-222222222222"
# Stand-ins for the random per-run token the Engine mints (43 URL-safe characters each).
TOKEN_RUN_1 = "r1" + "a" * 41
TOKEN_RUN_2 = "r2" + "b" * 41
# A 300-byte file is 400 bytes of base64; the store charges it that plus its bookkeeping.
FILE_300_COST = 400 + ENTRY_OVERHEAD_BYTES


def _media(payload: bytes, media_type: str = "image/png") -> tuple[str, StoredMedia]:
    """One stored file and its digest, built the way the upload route builds it."""
    digest: str = hashlib.sha256(payload).hexdigest()
    media = StoredMedia(
        media_type=media_type,
        size_bytes=len(payload),
        data_uri=f"data:{media_type};base64," + base64.b64encode(payload).decode("ascii"),
    )
    return digest, media


class _Clock:
    """A hand-wound monotonic clock, so expiry is asserted without sleeping."""

    def __init__(self) -> None:
        self.now: float = 1000.0

    def __call__(self) -> float:
        return self.now


def _scope(caller: str, token: str | None) -> BlobScope | None:
    return BlobScope.of(caller, token)


def test_a_stored_file_is_found_under_its_own_scope_and_digest() -> None:
    store = MediaStore(max_bytes=10_000, scope_ttl_seconds=60)
    digest, media = _media(b"\x89PNG\r\n\x1a\n" + b"x" * 100)
    scope = _scope(CALLER_A, TOKEN_RUN_1)
    assert scope is not None

    store.put(scope, digest, media)

    assert store.get(_scope(CALLER_A, TOKEN_RUN_1), digest) == media


def test_another_runs_token_gets_nothing() -> None:
    # WHY: decision 3 — the gateway trusts X-User-Email from every pod on port 9105, so the
    # same caller identity can belong to two runs; only the run's token tells them apart.
    store = MediaStore(max_bytes=10_000, scope_ttl_seconds=60)
    digest, media = _media(b"%PDF-1.7 one run's file")
    scope = _scope(CALLER_A, TOKEN_RUN_1)
    assert scope is not None
    store.put(scope, digest, media)

    assert store.get(_scope(CALLER_A, TOKEN_RUN_2), digest) is None


def test_a_digest_with_no_token_gets_nothing() -> None:
    store = MediaStore(max_bytes=10_000, scope_ttl_seconds=60)
    digest, media = _media(b"%PDF-1.7 one run's file")
    scope = _scope(CALLER_A, TOKEN_RUN_1)
    assert scope is not None
    store.put(scope, digest, media)

    assert _scope(CALLER_A, None) is None
    assert store.get(None, digest) is None


@pytest.mark.parametrize("token", ["", "   "])
def test_an_empty_token_names_no_scope(token: str) -> None:
    # INVARIANT: no scope exists without a token, so "no token" can never be a shared scope.
    assert BlobScope.of(CALLER_A, token) is None


def test_another_caller_with_the_same_token_gets_nothing() -> None:
    store = MediaStore(max_bytes=10_000, scope_ttl_seconds=60)
    digest, media = _media(b"%PDF-1.7 one run's file")
    scope = _scope(CALLER_A, TOKEN_RUN_1)
    assert scope is not None
    store.put(scope, digest, media)

    assert store.get(_scope(CALLER_B, TOKEN_RUN_1), digest) is None


def test_the_scope_holds_the_tokens_hash_never_the_token() -> None:
    scope = BlobScope.of(CALLER_A, TOKEN_RUN_1)
    assert scope is not None

    assert TOKEN_RUN_1 not in repr(scope)
    assert scope.token_hash == hashlib.sha256(TOKEN_RUN_1.encode("ascii")).hexdigest()


def test_the_least_recently_used_file_is_dropped_first_to_stay_within_the_budget() -> None:
    # Each file is 300 bytes on disk = 400 bytes of base64; the budget holds one scope and
    # two of them.
    budget: int = SCOPE_OVERHEAD_BYTES + 2 * FILE_300_COST
    store = MediaStore(max_bytes=budget, scope_ttl_seconds=60)
    scope = _scope(CALLER_A, TOKEN_RUN_1)
    assert scope is not None
    first_digest, first = _media(b"1" * 300)
    second_digest, second = _media(b"2" * 300)
    third_digest, third = _media(b"3" * 300)
    store.put(scope, first_digest, first)
    store.put(scope, second_digest, second)
    # Reading the first file makes the second the least recently used.
    assert store.get(scope, first_digest) == first

    store.put(scope, third_digest, third)

    assert store.get(scope, second_digest) is None
    assert store.get(scope, first_digest) == first
    assert store.get(scope, third_digest) == third
    assert store.held_bytes == budget


def test_storing_the_same_file_again_counts_its_bytes_once() -> None:
    store = MediaStore(max_bytes=10_000, scope_ttl_seconds=60)
    scope = _scope(CALLER_A, TOKEN_RUN_1)
    assert scope is not None
    digest, media = _media(b"9" * 300)

    store.put(scope, digest, media)
    store.put(scope, digest, media)

    assert store.held_bytes == SCOPE_OVERHEAD_BYTES + FILE_300_COST


def test_a_file_larger_than_the_whole_budget_is_refused_and_nothing_is_dropped() -> None:
    # Room for one scope and one 300-byte file, with 100 bytes to spare.
    store = MediaStore(max_bytes=SCOPE_OVERHEAD_BYTES + FILE_300_COST + 100, scope_ttl_seconds=60)
    scope = _scope(CALLER_A, TOKEN_RUN_1)
    assert scope is not None
    kept_digest, kept = _media(b"k" * 300)
    store.put(scope, kept_digest, kept)
    big_digest, big = _media(b"b" * 600)

    with pytest.raises(ValueError, match="budget"):
        store.put(scope, big_digest, big)

    assert store.get(scope, kept_digest) == kept
    assert store.held_bytes == SCOPE_OVERHEAD_BYTES + FILE_300_COST


def test_a_scope_expires_after_its_lifetime_from_the_first_upload() -> None:
    # WHY from the first upload, not the last read: a run ends at the Engine's run deadline
    # whatever it is doing, so the scope ends then too.
    clock = _Clock()
    store = MediaStore(max_bytes=10_000, scope_ttl_seconds=60, clock=clock)
    scope = _scope(CALLER_A, TOKEN_RUN_1)
    assert scope is not None
    digest, media = _media(b"%PDF-1.7 file")
    store.put(scope, digest, media)

    clock.now += 59
    assert store.get(scope, digest) == media
    clock.now += 1

    assert store.get(scope, digest) is None
    assert store.held_bytes == 0


def test_an_expired_scope_frees_its_bytes_when_another_file_arrives() -> None:
    clock = _Clock()
    store = MediaStore(max_bytes=10_000, scope_ttl_seconds=60, clock=clock)
    old_scope = _scope(CALLER_A, TOKEN_RUN_1)
    new_scope = _scope(CALLER_A, TOKEN_RUN_2)
    assert old_scope is not None and new_scope is not None
    old_digest, old = _media(b"o" * 300)
    store.put(old_scope, old_digest, old)
    clock.now += 61
    new_digest, new = _media(b"n" * 300)

    store.put(new_scope, new_digest, new)

    assert store.held_bytes == SCOPE_OVERHEAD_BYTES + FILE_300_COST
    assert store.live_scopes == 1


def test_a_new_store_refuses_a_budget_or_lifetime_that_is_not_positive() -> None:
    with pytest.raises(ValueError):
        MediaStore(max_bytes=0, scope_ttl_seconds=60)
    with pytest.raises(ValueError):
        MediaStore(max_bytes=100, scope_ttl_seconds=0)


def test_a_flood_of_tiny_files_stays_within_the_budget_in_files_not_only_in_bytes() -> None:
    # STORY: a pod that can reach port 9105 (the Runner runs Benchmark scorer code) uploads
    # 10,000 distinct 3-byte "JPEGs". Charged only their base64 (4 bytes each), all 10,000 fit a
    # 1,000,000-byte budget while their bookkeeping holds about 4 MB (review of #2067).
    # INVARIANT: every stored file is charged its bookkeeping, so the count is bounded.
    budget: int = 1_000_000
    store = MediaStore(max_bytes=budget, scope_ttl_seconds=60)
    scope = _scope(CALLER_A, TOKEN_RUN_1)
    assert scope is not None

    for number in range(10_000):
        _, media = _media(b"\xff\xd8\xff", "image/jpeg")
        store.put(scope, hashlib.sha256(number.to_bytes(4, "big")).hexdigest(), media)

    most_files: int = (budget - SCOPE_OVERHEAD_BYTES) // (4 + ENTRY_OVERHEAD_BYTES)
    assert store.held_files <= most_files
    assert store.held_bytes <= budget


def test_a_fresh_token_per_upload_leaves_no_uncharged_scope_records_behind() -> None:
    # STORY: the same flood, but with a new run token on every upload, so every upload makes a
    # new scope. A scope whose last file is dropped for room must go with it, or its record
    # piles up for the scope's whole lifetime outside the budget.
    budget: int = 1_000_000
    store = MediaStore(max_bytes=budget, scope_ttl_seconds=60)

    for number in range(10_000):
        scope = _scope(CALLER_A, f"run{number:06d}" + "t" * 37)
        assert scope is not None
        _, media = _media(b"\xff\xd8\xff", "image/jpeg")
        store.put(scope, hashlib.sha256(number.to_bytes(4, "big")).hexdigest(), media)

    most_scopes: int = budget // (SCOPE_OVERHEAD_BYTES + 4 + ENTRY_OVERHEAD_BYTES)
    assert store.live_scopes <= most_scopes
    assert store.live_scopes == store.held_files
    assert store.held_bytes <= budget


def test_a_scope_dropped_for_room_comes_back_with_its_old_deadline_within_one_upload() -> None:
    # WHY: the store never extends a run's lifetime while it stores that run's own file, even
    # when making room drops the run's last earlier file on the way.
    clock = _Clock()
    store = MediaStore(
        max_bytes=SCOPE_OVERHEAD_BYTES + FILE_300_COST, scope_ttl_seconds=60, clock=clock
    )
    scope = _scope(CALLER_A, TOKEN_RUN_1)
    assert scope is not None
    first_digest, first = _media(b"1" * 300)
    store.put(scope, first_digest, first)
    clock.now += 30
    second_digest, second = _media(b"2" * 300)

    store.put(scope, second_digest, second)

    assert store.get(scope, first_digest) is None
    clock.now += 29
    assert store.get(scope, second_digest) == second
    clock.now += 1
    assert store.get(scope, second_digest) is None
    assert store.held_bytes == 0


def test_the_scopes_repr_shows_no_part_of_the_tokens_hash() -> None:
    # WHY: the route promises no log line carries the token or its hash; a scope in a log line or
    # a traceback is a repr, so even a prefix of the hash stays out of it (review of #2067).
    scope = BlobScope.of(CALLER_A, TOKEN_RUN_1)
    assert scope is not None

    text: str = repr(scope)

    assert CALLER_A in text
    assert scope.token_hash[:4] not in text


def test_the_default_store_keeps_two_largest_files_of_one_run() -> None:
    # WHY: the default is sized for two of the largest files; before the fix, two cost
    # 2 × (20,000,000 + 1,024) + 1,024 = 40,003,072 bytes against a 40,000,000 budget, so the
    # second upload of a run silently dropped the first.
    budget: int = Settings.model_fields["blob_store_max_bytes"].default
    store = MediaStore(max_bytes=budget, scope_ttl_seconds=60)
    scope = _scope(CALLER_A, TOKEN_RUN_1)
    assert scope is not None
    first_digest, first = _media(b"%PDF-" + b"1" * (MAX_BLOB_UPLOAD_BYTES - 5), "application/pdf")
    second_digest, second = _media(b"%PDF-" + b"2" * (MAX_BLOB_UPLOAD_BYTES - 5), "application/pdf")

    store.put(scope, first_digest, first)
    store.put(scope, second_digest, second)

    assert store.get(scope, first_digest) is first
    assert store.get(scope, second_digest) is second
    assert store.held_bytes <= budget


# --- a stored file is its whole data: URI (so a model call sends it without copying it) --------


def test_a_stored_file_is_charged_its_base64_length_not_its_uri_length() -> None:
    # WHY: every budget above (the store's 40,100,000, the 262,000,000 total, the validators
    # that size them) was worked out per base64 byte. The URI's prefix (22 characters here) is
    # bookkeeping, inside ENTRY_OVERHEAD_BYTES (1,024 against about 417 measured), so holding
    # the URI must not move any charge by a byte.
    payload: bytes = b"\x89PNG\r\n\x1a\n" + b"p" * 292
    _digest, media = _media(payload)

    assert media.data_uri.startswith("data:image/png;base64,")
    assert media.base64_length == 400
    assert entry_cost(media) == 400 + ENTRY_OVERHEAD_BYTES


@pytest.mark.parametrize(
    "data_uri",
    [
        "iVBORw0KGgo=",  # the bare base64, as the store held it before
        "data:image/jpeg;base64,iVBORw0KGgo=",  # another type's URI
        "data:image/png,iVBORw0KGgo=",  # not marked as base64
    ],
)
def test_a_stored_file_must_carry_the_uri_of_its_own_type(data_uri: str) -> None:
    # WHY: this string goes into the provider request as it is, and the cache key hashes it as
    # it is. A file stored as `image/png` whose text says anything else would be keyed and sent
    # as something the upload never checked.
    with pytest.raises(ValueError, match="must start with its type"):
        StoredMedia(media_type="image/png", size_bytes=8, data_uri=data_uri)


def test_an_expired_scope_starts_a_new_lifetime_when_its_run_uploads_again() -> None:
    # WHY (OME-2130): a Candidate of a detached Run runs up to 7 days, longer than one scope
    # lifetime. At the expiry its call reads as nothing (503 `blob_unknown`) and the Engine
    # uploads the file again under the same token. That upload must start a whole new lifetime,
    # or a long Candidate would lose its files again at the next call.
    clock = _Clock()
    store = MediaStore(max_bytes=10_000, scope_ttl_seconds=60, clock=clock)
    scope = _scope(CALLER_A, TOKEN_RUN_1)
    assert scope is not None
    digest, media = _media(b"%PDF-1.7 file")
    store.put(scope, digest, media)
    clock.now += 60
    assert store.get(scope, digest) is None

    store.put(scope, digest, media)

    clock.now += 59
    assert store.get(scope, digest) == media
    clock.now += 1
    assert store.get(scope, digest) is None
    assert store.live_scopes == 0


def test_an_upload_after_the_expiry_with_no_read_between_starts_a_new_lifetime() -> None:
    # WHY (OME-2130): the upload itself can be the first call after the expiry (a new file of the
    # same run). `put` then drops the expired scope, so the deadline it remembers for a live
    # scope must not be the old one.
    clock = _Clock()
    store = MediaStore(max_bytes=10_000, scope_ttl_seconds=60, clock=clock)
    scope = _scope(CALLER_A, TOKEN_RUN_1)
    assert scope is not None
    old_digest, old = _media(b"o" * 300)
    store.put(scope, old_digest, old)
    clock.now += 61
    new_digest, new = _media(b"n" * 300)

    store.put(scope, new_digest, new)

    assert store.get(scope, old_digest) is None
    clock.now += 59
    assert store.get(scope, new_digest) == new
    clock.now += 1
    assert store.get(scope, new_digest) is None
