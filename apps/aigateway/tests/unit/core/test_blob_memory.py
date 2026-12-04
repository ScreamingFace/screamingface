"""The one memory total the file store, the uploads and the resolved calls share (OME-1970, PR 6).

FEATURE: Case files by blob reference (OME-1970, PR 6, review of #2164). The file store, the
uploads in flight and the resolved calls each have their own cap; the memory total
(`core/blob_memory.py`) bounds their sum, in estimated memory: the store's charged bytes, an
upload's reservation, 7.7 x a call's resolved size.

STORY: one run's files fill the store for hours; another run uploads its largest PDF while a
third run's call at the resolved-size cap dispatches. Each pool alone was within its cap, and the
three together were past what a 512 Mi pod holds.
INVARIANT under test: the total is never exceeded; a call at the cap runs once nothing else holds
memory, the store dropping old files for it but never the call's own; a call waits for an upload
to finish rather than drop its own files; an upload waits behind a waiting call and is refused
after its bounded wait; a file a call in flight still holds stays charged after it is dropped;
every pool gives its memory back on every exit; the setting is refused below one call at the cap
with its file.
"""

from __future__ import annotations

import asyncio
from collections.abc import Hashable

import pytest
from pydantic import ValidationError

from aigateway.config import Settings
from aigateway.core.blob_limits import (
    DEFAULT_BLOB_MEMORY_MAX_BYTES,
    ENTRY_OVERHEAD_BYTES,
    SCOPE_OVERHEAD_BYTES,
    dispatch_memory_bytes,
)
from aigateway.core.blob_memory import BlobMemoryBudget
from aigateway.core.dispatch_budget import DispatchByteBudget
from aigateway.core.media_store import BlobScope, MediaStore, StoredMedia
from aigateway.core.upload_gate import UploadByteGate, UploadGateBusy

CALLER: str = "11111111-1111-1111-1111-111111111111"
# Stand-ins for the random per-run token the Engine mints (43 URL-safe characters each).
RUN_A: str = "ra" + "a" * 41
RUN_B: str = "rb" + "b" * 41
TOTAL: int = 1_000_000
# A call of 70,000 resolved bytes is charged 539,000 of memory (7.7 x).
CALL_BYTES: int = 70_000
CALL_MEMORY: int = 539_000


class _PeakMemory(BlobMemoryBudget):
    """The real total, noting the most it ever held and how often it woke the pools' waiters."""

    def __init__(self, *, max_bytes: int) -> None:
        """An empty total that records its peak and its wakeups."""
        super().__init__(max_bytes=max_bytes)
        self.peak: int = 0
        self.wakes: int = 0

    def _wake(self) -> None:
        """Wake the waiters as the real total does, counted."""
        self.wakes += 1
        super()._wake()

    def take(self, nbytes: int) -> None:
        """Take as the real total does, then note the new peak."""
        super().take(nbytes)
        self.peak = max(self.peak, self.held_bytes)


def _scope(token: str) -> BlobScope:
    """The scope of one run of the one caller."""
    scope: BlobScope | None = BlobScope.of(CALLER, token)
    assert scope is not None
    return scope


def _file(base64_length: int) -> StoredMedia:
    """A stored PDF whose base64 text is ``base64_length`` characters (the bytes do not matter)."""
    return StoredMedia(
        media_type="application/pdf",
        size_bytes=base64_length * 3 // 4,
        data_uri="data:application/pdf;base64," + "A" * base64_length,
    )


def _pools(
    *, store_max: int = 400_000, upload_wait_s: float = 5.0
) -> tuple[_PeakMemory, MediaStore, UploadByteGate, DispatchByteBudget]:
    """The three pools on one total of 1,000,000, as `main.create_app` wires them."""
    memory = _PeakMemory(max_bytes=TOTAL)
    store = MediaStore(max_bytes=store_max, scope_ttl_seconds=600, memory=memory)
    gate = UploadByteGate(max_bytes=600_000, wait_seconds=upload_wait_s, memory=memory)
    budget = DispatchByteBudget(max_bytes=200_000, memory=memory)
    return memory, store, gate, budget


async def _turns(count: int = 50) -> None:
    """Let the loop run ``count`` turns."""
    for _ in range(count):
        await asyncio.sleep(0)


def test_the_charge_per_resolved_byte_is_the_measured_factor() -> None:
    assert dispatch_memory_bytes(CALL_BYTES) == CALL_MEMORY
    assert dispatch_memory_bytes(18_346_668) == 141_269_344


@pytest.mark.asyncio
async def test_a_full_store_gives_way_to_a_call_and_a_later_upload_is_refused_after_its_wait() -> (
    None
):
    # WHY: the review's combination. The store is full of another run's files beside the call's
    # own, an upload is in flight, and a call arrives: the store drops the other run's oldest
    # file, never the call's own (older still), the call runs, and an upload that does not fit
    # what is left gets the 503 after its bounded wait. The total is never passed.
    memory, store, gate, budget = _pools(upload_wait_s=0.05)
    own: StoredMedia = _file(80_000)
    store.put(_scope(RUN_A), "own", own)
    store.put(_scope(RUN_B), "other-1", _file(88_000))
    store.put(_scope(RUN_B), "other-2", _file(88_000))
    keep: frozenset[Hashable] = frozenset({(_scope(RUN_A), "own")})
    upload_in = asyncio.Event()
    upload_done = asyncio.Event()

    async def upload_in_flight() -> None:
        """An upload being read, holding its 200,000-byte reservation until told to finish."""
        async with gate.reserve(200_000):
            upload_in.set()
            await upload_done.wait()

    uploading = asyncio.create_task(upload_in_flight())
    await upload_in.wait()

    async def call() -> None:
        """The call: in once the store gives way, while a later upload is refused."""
        async with budget.hold(CALL_BYTES, keep=keep):
            assert store.get(_scope(RUN_A), "own") is own, "the call's own file stays"
            assert store.get(_scope(RUN_B), "other-1") is None, "the oldest other file made room"
            assert store.get(_scope(RUN_B), "other-2") is not None, "only as much as needed went"
            with pytest.raises(UploadGateBusy):
                async with gate.reserve(100_000):
                    pytest.fail("an upload past the total was admitted")

    await asyncio.wait_for(call(), timeout=2)

    upload_done.set()
    await uploading
    assert memory.peak <= TOTAL
    assert memory.held_bytes == store.held_bytes


@pytest.mark.asyncio
async def test_a_call_waits_for_an_upload_rather_than_drop_its_own_file_and_goes_before_a_later_upload() -> (  # noqa: E501
    None
):
    # WHY: with only the call's own file in the store, dropping it frees room the call would then
    # miss (`blob_unknown`), so the call waits for the upload in flight. A smaller upload arriving
    # meanwhile would fit, but waits behind the call (FIFO across pools): uploads streaming in
    # must not starve a call at the cap.
    memory, store, gate, budget = _pools()
    store.put(_scope(RUN_A), "own", _file(80_000))
    keep: frozenset[Hashable] = frozenset({(_scope(RUN_A), "own")})
    order: list[str] = []
    first_upload_in = asyncio.Event()
    first_upload_done = asyncio.Event()
    call_may_end = asyncio.Event()
    small_in = asyncio.Event()
    small_done = asyncio.Event()

    async def first_upload() -> None:
        """An upload holding 400,000 until told to finish."""
        async with gate.reserve(400_000):
            first_upload_in.set()
            await first_upload_done.wait()

    async def call() -> None:
        """A call of 539,000 of memory: 482,048 + 400,000 + 539,000 is past the total."""
        async with budget.hold(CALL_BYTES, keep=keep):
            order.append("call")
            await call_may_end.wait()

    async def later_upload() -> None:
        """A 50,000-byte upload, which fits the room left but arrives behind the call.

        Notes whether the call already held its bytes when the upload got in.
        """
        async with gate.reserve(50_000):
            order.append(f"later upload, call held {budget.held_bytes}")

    async def small_upload() -> None:
        """A 10,000-byte upload that ends while the call waits: room back, but not enough."""
        async with gate.reserve(10_000):
            small_in.set()
            await small_done.wait()

    uploading = asyncio.create_task(first_upload())
    await first_upload_in.wait()
    small = asyncio.create_task(small_upload())
    await small_in.wait()
    calling = asyncio.create_task(call())
    await _turns()
    assert memory.call_waiting and order == []
    later = asyncio.create_task(later_upload())
    await _turns()
    assert order == [], "the later upload waits behind the call"
    # WHY: memory given back that is not enough wakes the waiters once, then nothing changes, so
    # nothing may keep waking them every loop turn (each wakeup re-runs the call line).
    small_done.set()
    await small
    await _turns()
    wakes_while_waiting: int = memory.wakes
    await _turns()
    assert memory.wakes == wakes_while_waiting, "no wakeup churn while the call waits"
    assert store.get(_scope(RUN_A), "own") is not None, "the call kept its own file"

    first_upload_done.set()
    await asyncio.wait_for(asyncio.gather(uploading, later), timeout=2)
    call_may_end.set()
    await asyncio.wait_for(calling, timeout=2)

    assert order == ["call", f"later upload, call held {CALL_BYTES}"]
    assert memory.peak <= TOTAL
    assert not memory.call_waiting
    assert memory.held_bytes == store.held_bytes


@pytest.mark.asyncio
async def test_a_call_at_the_cap_runs_at_the_defaults_once_nothing_else_holds_memory() -> None:
    # WHY (no new deadlock): the default total holds one call at the resolved-size cap with its
    # files stored. Measured shape: a 15,000,000-byte and a 7,000,000-byte file (29,333,336 of
    # base64), the call resolving to 29,333,782 bytes; another run's file fills the store. The
    # store drops that file, never the call's own, and the call is admitted at once.
    settings = Settings()
    memory = BlobMemoryBudget(max_bytes=settings.blob_memory_max_bytes)
    store = MediaStore(
        max_bytes=settings.blob_store_max_bytes, scope_ttl_seconds=600, memory=memory
    )
    budget = DispatchByteBudget(max_bytes=settings.blob_dispatch_inflight_max_bytes, memory=memory)
    store.put(_scope(RUN_A), "pdf", _file(20_000_000))
    store.put(_scope(RUN_A), "figure", _file(9_333_336))
    store.put(_scope(RUN_B), "other", _file(10_000_000))
    keep: frozenset[Hashable] = frozenset({(_scope(RUN_A), "pdf"), (_scope(RUN_A), "figure")})

    async def at_the_cap() -> bool:
        """The call at the cap; whether its own files were both still stored when it ran."""
        async with budget.hold(29_333_782, keep=keep):
            return all(store.get(_scope(RUN_A), d) is not None for d in ("pdf", "figure"))

    assert await asyncio.wait_for(at_the_cap(), timeout=1)
    assert store.get(_scope(RUN_B), "other") is None
    assert memory.held_bytes == store.held_bytes <= memory.max_bytes


def test_a_dropped_file_a_call_still_holds_stays_charged_until_the_call_ends() -> None:
    # WHY: the call's request holds the file's text, so dropping it from the store frees no
    # memory until the call ends; giving its charge back early would let the total be passed.
    memory = BlobMemoryBudget(max_bytes=TOTAL)
    store = MediaStore(max_bytes=200_000, scope_ttl_seconds=600, memory=memory)
    held_by_call: StoredMedia = _file(80_000)
    store.put(_scope(RUN_A), "sent", held_by_call)
    store.lease(held_by_call)

    store.put(_scope(RUN_A), "newer", _file(150_000))

    assert store.get(_scope(RUN_A), "sent") is None, "the store's own cap dropped it"
    assert store.retained_bytes == 80_000 + ENTRY_OVERHEAD_BYTES
    assert memory.held_bytes == store.held_bytes + store.retained_bytes
    store.release(held_by_call)
    assert store.retained_bytes == 0
    assert memory.held_bytes == store.held_bytes


def test_the_store_never_drops_a_file_a_call_holds_to_make_room() -> None:
    # WHY: dropping it would free nothing (rule above), and the room it seems to make is not real.
    memory = BlobMemoryBudget(max_bytes=TOTAL)
    store = MediaStore(max_bytes=400_000, scope_ttl_seconds=600, memory=memory)
    held_by_call: StoredMedia = _file(80_000)
    store.put(_scope(RUN_A), "sent", held_by_call)
    store.put(_scope(RUN_B), "idle", _file(80_000))
    store.lease(held_by_call)
    room_needing_both: int = TOTAL - SCOPE_OVERHEAD_BYTES
    room_needing_one: int = TOTAL - memory.held_bytes + 80_000

    assert not store.make_room(room_needing_both, frozenset())
    assert store.held_files == 2, "not enough even with every free file dropped: none dropped"
    assert store.make_room(room_needing_one, frozenset())
    assert store.get(_scope(RUN_A), "sent") is held_by_call
    assert store.get(_scope(RUN_B), "idle") is None


@pytest.mark.asyncio
async def test_every_pool_gives_its_memory_back_on_every_exit() -> None:
    memory, store, gate, budget = _pools(upload_wait_s=0.05)
    store.put(_scope(RUN_A), "own", _file(80_000))
    at_rest: int = memory.held_bytes

    # A call that fails inside its hold.
    async def failing_call() -> None:
        """A call whose provider breaks while it holds its bytes."""
        async with budget.hold(CALL_BYTES):
            raise RuntimeError("the provider broke")

    with pytest.raises(RuntimeError):
        await asyncio.wait_for(failing_call(), timeout=2)
    assert memory.held_bytes == at_rest

    # A call cancelled while it waits for memory (an upload holds the room it needs).
    async with gate.reserve(500_000):
        waiting = asyncio.create_task(budget.hold(CALL_BYTES).__aenter__())
        await _turns()
        assert memory.call_waiting
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        await _turns()
        assert not memory.call_waiting
        assert memory.held_bytes == at_rest + 500_000

    # An upload that fails inside its reservation, and one refused for room.
    with pytest.raises(ValueError):
        async with gate.reserve(100_000):
            raise ValueError("the body did not hash to its digest")

    async def refused_upload() -> None:
        """An upload arriving while a call holds the room it would need."""
        async with budget.hold(CALL_BYTES):
            with pytest.raises(UploadGateBusy):
                async with gate.reserve(500_000):
                    pytest.fail("admitted past the total")

    await asyncio.wait_for(refused_upload(), timeout=2)

    # The store's files, dropped when their run's scope expires.
    store.put(_scope(RUN_B), "expiring", _file(80_000))
    store._drop_scope(_scope(RUN_B))  # noqa: SLF001 - the expiry path, without winding a clock

    assert memory.held_bytes == at_rest == store.held_bytes
    assert memory.peak <= TOTAL


# --- the setting -------------------------------------------------------------------------------


def test_the_total_defaults_to_the_measured_value_and_holds_a_call_at_the_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AIGW_BLOB_MEMORY_MAX_BYTES", raising=False)
    monkeypatch.delenv("AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES", raising=False)

    settings = Settings()

    assert settings.blob_memory_max_bytes == DEFAULT_BLOB_MEMORY_MAX_BYTES == 262_000_000
    cap: int = settings.blob_resolved_request_max_bytes
    assert settings.blob_memory_max_bytes >= dispatch_memory_bytes(cap) + cap + 2048


@pytest.mark.parametrize(("offset", "accepted"), [(0, True), (-1, False)])
def test_a_total_below_one_call_at_the_cap_with_its_file_is_refused(
    offset: int, accepted: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # WHY: a call the route accepts at the cap could then never be admitted; it would only wait
    # out its 1800 s queue budget. 231,000,000 + 30,000,000 + 1,024 + 1,024 = 261,002,048.
    monkeypatch.delenv("AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES", raising=False)
    monkeypatch.setenv("AIGW_BLOB_MEMORY_MAX_BYTES", str(261_002_048 + offset))

    if accepted:
        assert Settings().blob_memory_max_bytes == 261_002_048
    else:
        with pytest.raises(ValidationError, match="AIGW_BLOB_MEMORY_MAX_BYTES"):
            Settings()
