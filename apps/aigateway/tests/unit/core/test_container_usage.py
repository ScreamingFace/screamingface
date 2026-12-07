"""The real-memory guard: Case-file calls and uploads wait while the pod's real memory is high.

FEATURE: OME-2004, PR 4. The gateway charges Case-file work against one memory total in
ESTIMATED bytes (`core/blob_memory.py`: a resolved call 7.7 x its resolved size). Before a
resolved call or an upload is admitted, the guard (`core/container_usage.py`) also reads the
container's REAL memory from cgroup v2 files and holds the request back while real use plus the
request's charge would pass the high-water mark (85% of the container's limit).

STORY: an operator sets the memory total for a 2 Gi pod while the pod still runs at 512 Mi, or a
LiteLLM upgrade copies the body once more than when the 7.7 was measured. The estimate admits a
second call at the cap beside the first, and the pod is OOM-killed. The guard reads what the
kernel reads.

INVARIANT under test: real use is non-reclaimable memory (page cache does not count); under the
mark a request is admitted as today; over it, a call waits in the same FIFO line and an upload
at its gate, and each is re-checked when memory is given back and on a short poll; a request
admitted in this loop turn counts until its memory can show; the caller's deadline still fires;
with nothing in flight the request is admitted with a warning (no deadlock); with no readable
limit the guard is off and nothing changes. Review of #2231: a call counts until it has its
slot plus the ramp; only calls of 10 MB or more are ramped, and their ramp never holds uploads; a
call's peak is read when its ramp ends or it ends, never later.

The fake cgroup files live in a temp dir that each test writes and rewrites, as the kernel would.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import HTTPException, Request

from aigateway.config import Settings
from aigateway.core import container_limits, container_usage
from aigateway.core.admission import _admitted
from aigateway.core.blob_limits import dispatch_memory_bytes
from aigateway.core.blob_memory import BlobMemoryBudget
from aigateway.core.concurrency import provider_slot
from aigateway.core.container_usage import ContainerMemory, RealMemoryGuard, read_container_memory
from aigateway.core.dispatch_budget import DispatchByteBudget, DispatchHold
from aigateway.core.upload_gate import UploadByteGate, UploadGateBusy
from aigateway.routes.chat_dispatch import _dispatch_with_backpressure

MIB: int = 1024 * 1024
# The chart's pod limit, 512 Mi; the mark is 85% of it: 456,340,275 bytes (435.2 MiB).
LIMIT: int = 512 * MIB
MARK: int = 456_340_275
# A call of 10,000,000 resolved bytes is charged 77,000,000 (7.7 x).
CALL: int = 10_000_000
CALL_CHARGE: int = 77_000_000
# Real use at rest (the gateway with its files stored): 205 MiB; plus a call: 282.4 MiB, under.
AT_REST: int = 205 * MIB
# Real use with a call's body alive: 400 MiB; plus another call's charge: 492.4 MiB, over.
BUSY: int = 400 * MIB
POLL_S: float = 0.01
PROVIDER: str = "openrouter"
BODY: dict[str, Any] = {"model": "openrouter/anthropic/claude-haiku-4.5", "messages": []}


def _cgroup(
    root: Path,
    *,
    in_use: int,
    page_cache: int = 0,
    reclaimable_slab: int = 0,
    limit: int | str = LIMIT,
) -> Path:
    """Write the three cgroup v2 files the guard reads, as the kernel lays them out.

    ``page_cache`` is split over the active and inactive file lists; ``memory.current`` is
    ``in_use`` plus the page cache plus the reclaimable slab, as the kernel counts it.
    """
    root.mkdir(parents=True, exist_ok=True)
    (root / "memory.max").write_text(f"{limit}\n")
    current: int = in_use + page_cache + reclaimable_slab
    (root / "memory.current").write_text(f"{current}\n")
    stat: str = "\n".join(
        [
            f"anon {in_use}",
            f"file {page_cache}",
            "kernel 4194304",
            "shmem 0",
            "sock 0",
            f"slab_reclaimable {reclaimable_slab}",
            "slab_unreclaimable 1048576",
            f"inactive_anon {in_use}",
            "active_anon 0",
            f"inactive_file {page_cache // 2}",
            f"active_file {page_cache - page_cache // 2}",
            "unevictable 0",
        ]
    )
    (root / "memory.stat").write_text(stat + "\n")
    return root


def _guard(root: Path, *, ramp_seconds: float = 0.0, proc: Path | None = None) -> RealMemoryGuard:
    """A guard on the fake files, polling every 10 ms; no peak probe unless ``proc`` is given.

    WHY no probe by default: the real ``/proc/self`` of the test process would teach the guard
    from pytest's own memory on Linux CI.
    """
    return RealMemoryGuard(
        root=root,
        proc=proc if proc is not None else root / "no-proc",
        poll_seconds=POLL_S,
        ramp_seconds=ramp_seconds,
    )


def _proc(root: Path, *, resident: int, peak: int) -> Path:
    """Write this process's fake ``status`` (VmRSS, VmHWM in kB) and an empty ``clear_refs``."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "status").write_text(
        f"Name:\tpython\nVmHWM:\t{peak // 1024} kB\nVmRSS:\t{resident // 1024} kB\n"
    )
    if not (root / "clear_refs").exists():
        (root / "clear_refs").write_text("")
    return root


async def _until(condition: Callable[[], bool]) -> None:
    """Let the loop run (up to 1 s) until ``condition`` holds."""
    for _ in range(1_000):
        if condition():
            return
        await asyncio.sleep(0.001)
    raise AssertionError("condition never held")


async def _held(budget: DispatchByteBudget, nbytes: int, release: asyncio.Event) -> None:
    """Hold ``nbytes`` of the dispatch budget until ``release`` is set; its slot is free at once."""
    async with budget.hold(nbytes) as building:
        building()  # the call has its provider slot and builds its body now
        await release.wait()


def _app(budget: DispatchByteBudget) -> Any:
    """The app state `_admitted` reads: the byte budget (provider slots are added on first use)."""
    return SimpleNamespace(state=SimpleNamespace(blob_dispatch_budget=budget))


async def _slot_held(app: Any, free: asyncio.Event) -> None:
    """Hold the provider's only slot until ``free`` is set (a text-only call in flight)."""
    async with provider_slot(app, PROVIDER, 1):
        await free.wait()


async def _reference_call(app: Any, resolved: int, done: asyncio.Event) -> None:
    """One reference call through admission (bytes, then the slot), running until ``done``."""
    async with _admitted(app, PROVIDER, 1, queue_s=5.0, hold=DispatchHold(resolved)):
        await done.wait()


def test_real_use_is_what_reclaim_cannot_free_so_page_cache_does_not_count(
    tmp_path: Path,
) -> None:
    # WHY: the amd64 run of #2164 carried ~95 MiB of page cache in memory.current. The kernel
    # drops page cache and reclaimable slab before it OOM-kills, so they are not real use.
    root: Path = _cgroup(tmp_path, in_use=250 * MIB, page_cache=95 * MIB, reclaimable_slab=MIB)

    reading: ContainerMemory | None = read_container_memory(root)

    assert reading == ContainerMemory(limit_bytes=LIMIT, in_use_bytes=250 * MIB)


def test_no_limit_or_no_cgroup_v2_files_means_no_reading(tmp_path: Path) -> None:
    assert (
        read_container_memory(_cgroup(tmp_path / "unlimited", in_use=AT_REST, limit="max")) is None
    )
    assert read_container_memory(tmp_path / "cgroup-v1-host") is None
    # WHY (review of #2231): the same rules as the startup sizing (`container_limits`): a limit
    # of 0 or below is no limit, not a mark at 0 that holds every request back.
    assert read_container_memory(_cgroup(tmp_path / "zero", in_use=AT_REST, limit=0)) is None
    assert read_container_memory(_cgroup(tmp_path / "negative", in_use=AT_REST, limit=-1)) is None
    broken: Path = _cgroup(tmp_path / "broken", in_use=AT_REST)
    (broken / "memory.stat").write_text("anon 1\n")
    assert read_container_memory(broken) is None, "a stat file without the file lists"


@pytest.mark.asyncio
async def test_under_the_mark_a_second_call_is_admitted_as_today(tmp_path: Path) -> None:
    guard: RealMemoryGuard = _guard(_cgroup(tmp_path, in_use=AT_REST))
    budget = DispatchByteBudget(max_bytes=4 * CALL, guard=guard)
    release = asyncio.Event()
    first = asyncio.create_task(_held(budget, CALL, release))
    await _until(lambda: budget.held_bytes == CALL)

    async with asyncio.timeout(1):
        async with budget.hold(CALL):
            assert budget.held_bytes == 2 * CALL

    release.set()
    await first
    assert budget.held_bytes == 0


@pytest.mark.asyncio
async def test_page_cache_does_not_hold_a_call_back(tmp_path: Path) -> None:
    # WHY: memory.current reads 400 MiB, over the mark with a call's charge; 150 MiB of it is
    # page cache, so real use is 250 MiB + 77,000,000 = 339.4 MiB, under. Counting the cache
    # would hold back a call the pod has room for.
    root: Path = _cgroup(tmp_path, in_use=250 * MIB, page_cache=150 * MIB)
    budget = DispatchByteBudget(max_bytes=4 * CALL, guard=_guard(root))
    release = asyncio.Event()
    first = asyncio.create_task(_held(budget, CALL, release))
    await _until(lambda: budget.held_bytes == CALL)

    async with asyncio.timeout(1):
        async with budget.hold(CALL):
            pass

    release.set()
    await first


@pytest.mark.asyncio
async def test_over_the_mark_a_call_waits_until_real_use_drops_with_no_give(
    tmp_path: Path,
) -> None:
    # WHY the poll: real memory can fall with no budget event (a freed body handed back to the
    # kernel, a collected cycle); a waiter woken only by give() would sit out its deadline.
    root: Path = _cgroup(tmp_path, in_use=AT_REST)
    budget = DispatchByteBudget(max_bytes=4 * CALL, guard=_guard(root))
    release = asyncio.Event()
    first = asyncio.create_task(_held(budget, CALL, release))
    await _until(lambda: budget.held_bytes == CALL)
    _cgroup(root, in_use=BUSY)  # the first call's body is alive: 400 MiB + 77,000,000 > mark

    second = asyncio.create_task(_held(budget, CALL, asyncio.Event()))
    await _until(lambda: budget.waiting == 1)
    await asyncio.sleep(10 * POLL_S)
    assert not second.done() and budget.held_bytes == CALL, "it waits while real use is high"

    _cgroup(root, in_use=AT_REST)  # the kernel got memory back; nothing was given back here
    await _until(lambda: budget.held_bytes == 2 * CALL)
    assert budget.waiting == 0

    second.cancel()
    release.set()
    await first
    await asyncio.gather(second, return_exceptions=True)
    assert budget.held_bytes == 0


@pytest.mark.asyncio
async def test_when_the_call_in_flight_ends_the_waiter_goes_even_over_the_mark(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # WHY (no deadlock): once nothing the guard admitted is in flight, waiting frees nothing of
    # ours; the memory over the mark is the rest of the gateway's. The call goes, with a warning.
    root: Path = _cgroup(tmp_path, in_use=AT_REST)
    budget = DispatchByteBudget(max_bytes=4 * CALL, guard=_guard(root))
    release = asyncio.Event()
    first = asyncio.create_task(_held(budget, CALL, release))
    await _until(lambda: budget.held_bytes == CALL)
    _cgroup(root, in_use=BUSY)
    second_release = asyncio.Event()
    second = asyncio.create_task(_held(budget, CALL, second_release))
    await _until(lambda: budget.waiting == 1)

    with caplog.at_level(logging.WARNING, logger=container_usage.__name__):
        release.set()  # give() wakes the line; real use stays at 400 MiB
        await first
        await _until(lambda: budget.held_bytes == CALL and budget.waiting == 0)

    assert any("nothing in flight" in r.getMessage() for r in caplog.records)
    second_release.set()
    await second
    assert budget.held_bytes == 0


@pytest.mark.asyncio
async def test_nothing_held_and_over_the_mark_is_admitted_with_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    guard: RealMemoryGuard = _guard(_cgroup(tmp_path, in_use=BUSY))
    budget = DispatchByteBudget(max_bytes=4 * CALL, guard=guard)

    with caplog.at_level(logging.WARNING, logger=container_usage.__name__):
        async with asyncio.timeout(1):
            async with budget.hold(CALL):
                assert budget.held_bytes == CALL

    warning: str = next(r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)
    assert "419,430,400" in warning and "456,340,275" in warning, "use and mark, for on-call"


@pytest.mark.asyncio
async def test_two_calls_in_one_loop_turn_count_the_first_until_its_memory_can_show(
    tmp_path: Path,
) -> None:
    # WHY: both arrive before either has built its body, so real use still reads 300 MiB for
    # the second. Each alone fits (300 MiB + 77,000,000 = 387.4 MiB); together they do not
    # (461.8 MiB > 435.2 MiB). The second waits out the first's ramp, then is checked again.
    root: Path = _cgroup(tmp_path, in_use=300 * MIB)
    budget = DispatchByteBudget(max_bytes=4 * CALL, guard=_guard(root, ramp_seconds=0.1))
    releases: list[asyncio.Event] = [asyncio.Event(), asyncio.Event()]
    first = asyncio.create_task(_held(budget, CALL, releases[0]))
    second = asyncio.create_task(_held(budget, CALL, releases[1]))

    await _until(lambda: budget.held_bytes == CALL and budget.waiting == 1)
    # The ramp ends; the fake use never rose (the first call's memory did not show up), so
    # the poll admits the second.
    await _until(lambda: budget.held_bytes == 2 * CALL)

    for release in releases:
        release.set()
    await asyncio.gather(first, second)
    assert budget.held_bytes == 0


@pytest.mark.asyncio
async def test_a_call_that_peaks_above_its_charge_raises_the_charge_of_the_next(
    tmp_path: Path,
) -> None:
    # WHY: the estimate can be wrong, and a call's encode spike is too brief for real use to
    # show. Real use 250 MiB; a call is charged 77,000,000, so two would fit (416.1 MiB < 435.2).
    # The first call really peaks 200,000,000 above where it started (20 per resolved byte):
    # once measured, the second is charged that, 462.1 MiB passes the mark, and it waits.
    root: Path = _cgroup(tmp_path / "cgroup", in_use=250 * MIB)
    proc: Path = _proc(tmp_path / "proc", resident=250 * MIB, peak=250 * MIB)
    guard: RealMemoryGuard = _guard(root, ramp_seconds=0.05, proc=proc)
    budget = DispatchByteBudget(max_bytes=4 * CALL, guard=guard)
    release = asyncio.Event()
    first = asyncio.create_task(_held(budget, CALL, release))
    await _until(lambda: budget.held_bytes == CALL)
    assert (proc / "clear_refs").read_text() == "5", "the peak is reset when the call starts"
    _proc(proc, resident=250 * MIB, peak=250 * MIB + 200_000_000)  # its encode spike

    second = asyncio.create_task(_held(budget, CALL, asyncio.Event()))
    await _until(lambda: budget.waiting == 1)
    await asyncio.sleep(0.2)  # well past the first call's ramp

    assert guard.learned_factor == pytest.approx(20.0, rel=1e-4)  # status counts in kB
    assert not second.done() and budget.held_bytes == CALL, "charged what the first call cost"
    release.set()
    await first
    await _until(lambda: budget.held_bytes == CALL)  # alone now
    second.cancel()
    await asyncio.gather(second, return_exceptions=True)


@pytest.mark.asyncio
async def test_a_small_call_teaches_the_guard_nothing(tmp_path: Path) -> None:
    # WHY: a 1,000,000-byte call's window also holds whatever else grew (lazy imports, an inline
    # call); 30 MiB of that would read as 31 per resolved byte and slow every later call.
    root: Path = _cgroup(tmp_path / "cgroup", in_use=AT_REST)
    proc: Path = _proc(tmp_path / "proc", resident=AT_REST, peak=AT_REST)
    guard: RealMemoryGuard = _guard(root, proc=proc)
    budget = DispatchByteBudget(max_bytes=4 * CALL, guard=guard)

    async with budget.hold(1_000_000):
        _proc(proc, resident=AT_REST, peak=AT_REST + 30 * MIB)
    async with budget.hold(1_000_000):
        pass

    assert guard.learned_factor == 0.0


@pytest.mark.asyncio
async def test_a_waiting_call_still_times_out_at_its_queue_deadline(tmp_path: Path) -> None:
    root: Path = _cgroup(tmp_path, in_use=AT_REST)
    budget = DispatchByteBudget(max_bytes=4 * CALL, guard=_guard(root))
    settings = Settings(provider_max_concurrency=4, provider_queue_timeout_s=0.2)
    app = SimpleNamespace(state=SimpleNamespace(settings=settings, blob_dispatch_budget=budget))

    async def receive() -> dict[str, Any]:
        """The caller stays connected."""
        await asyncio.Event().wait()
        return {"type": "http.disconnect"}

    request = Request({"type": "http", "app": app, "headers": []}, receive)
    sent: list[dict[str, Any]] = []

    async def provider(body: dict[str, Any]) -> str:
        sent.append(body)
        return "answer"

    release = asyncio.Event()
    first = asyncio.create_task(_held(budget, CALL, release))
    await _until(lambda: budget.held_bytes == CALL)
    _cgroup(root, in_use=BUSY)  # and it never drops

    with pytest.raises(HTTPException) as refused:
        await _dispatch_with_backpressure(
            request,
            SimpleNamespace(chat_completion=provider),
            PROVIDER,
            dict(BODY),
            hold=DispatchHold(CALL),
        )

    assert refused.value.status_code == 503
    detail: dict[str, str] = cast(dict[str, str], refused.value.detail)
    assert detail["code"] == "provider_queue_timeout"
    assert sent == [], "nothing went upstream"
    assert budget.held_bytes == CALL and budget.waiting == 0
    release.set()
    await first


@pytest.mark.asyncio
async def test_an_upload_waits_over_the_mark_and_is_refused_after_its_bounded_wait(
    tmp_path: Path,
) -> None:
    root: Path = _cgroup(tmp_path, in_use=AT_REST)
    guard: RealMemoryGuard = _guard(root)
    gate = UploadByteGate(max_bytes=60_000_000, wait_seconds=0.1, guard=guard)
    budget = DispatchByteBudget(max_bytes=4 * CALL, guard=guard)
    release = asyncio.Event()
    call = asyncio.create_task(_held(budget, CALL, release))
    await _until(lambda: budget.held_bytes == CALL)
    _cgroup(root, in_use=BUSY)  # 400 MiB + a 40,565,536-byte reservation > mark

    with pytest.raises(UploadGateBusy):
        async with gate.reserve(40_565_536):
            pass
    assert gate.held_bytes == 0

    _cgroup(root, in_use=AT_REST)
    async with gate.reserve(40_565_536):
        assert gate.held_bytes == 40_565_536
    release.set()
    await call


@pytest.mark.asyncio
async def test_a_call_waits_while_an_upload_is_read_and_counts_its_reservation(
    tmp_path: Path,
) -> None:
    # WHY: an upload's memory grows as its body arrives, so real use does not show it yet; its
    # reservation counts as pending until it ends: 320 MiB + 60,000,000 + 77,000,000 = 450.6 MiB,
    # over the mark; without the upload, 393.4 MiB, under.
    root: Path = _cgroup(tmp_path, in_use=320 * MIB)
    guard: RealMemoryGuard = _guard(root)
    gate = UploadByteGate(max_bytes=60_000_000, wait_seconds=1, guard=guard)
    budget = DispatchByteBudget(max_bytes=4 * CALL, guard=guard)

    async with gate.reserve(60_000_000):
        call = asyncio.create_task(_held(budget, CALL, asyncio.Event()))
        await _until(lambda: budget.waiting == 1)
    await _until(lambda: budget.held_bytes == CALL)

    call.cancel()
    await asyncio.gather(call, return_exceptions=True)
    assert budget.held_bytes == 0


@pytest.mark.asyncio
async def test_an_upload_counts_a_call_that_has_not_built_its_body_yet(tmp_path: Path) -> None:
    # WHY: the call was admitted this instant, so real use (320 MiB) does not show it yet.
    # 320 MiB + its 77,000,000 + a 60,000,000-byte reservation = 450.6 MiB passes the mark;
    # counted without the call, the upload (393.4 MiB) would go and land on the call's spike.
    root: Path = _cgroup(tmp_path, in_use=320 * MIB)
    guard: RealMemoryGuard = _guard(root, ramp_seconds=5.0)
    gate = UploadByteGate(max_bytes=60_000_000, wait_seconds=0.05, guard=guard)
    budget = DispatchByteBudget(max_bytes=4 * CALL, guard=guard)

    async with budget.hold(CALL):
        with pytest.raises(UploadGateBusy):
            async with gate.reserve(60_000_000):
                pass
    assert gate.held_bytes == 0


@pytest.mark.asyncio
async def test_a_call_cancelled_while_waiting_on_real_memory_leaves_nothing_held(
    tmp_path: Path,
) -> None:
    root: Path = _cgroup(tmp_path, in_use=AT_REST)
    memory = BlobMemoryBudget(max_bytes=10 * CALL_CHARGE)
    guard: RealMemoryGuard = _guard(root)
    budget = DispatchByteBudget(max_bytes=4 * CALL, memory=memory, guard=guard)
    release = asyncio.Event()
    first = asyncio.create_task(_held(budget, CALL, release))
    await _until(lambda: budget.held_bytes == CALL)
    _cgroup(root, in_use=BUSY)
    second = asyncio.create_task(_held(budget, CALL, asyncio.Event()))
    await _until(lambda: budget.waiting == 1)
    assert memory.call_waiting, "uploads wait behind a call short of real memory"

    second.cancel()
    await asyncio.gather(second, return_exceptions=True)

    assert budget.waiting == 0 and budget.held_bytes == CALL
    assert memory.held_bytes == dispatch_memory_bytes(CALL)
    assert not memory.call_waiting
    release.set()
    await first
    assert memory.held_bytes == 0


@pytest.mark.asyncio
async def test_the_guard_is_off_with_no_readable_limit_and_logs_it_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger=container_usage.__name__):
        guard: RealMemoryGuard = _guard(tmp_path / "no-cgroup")
        budget = DispatchByteBudget(max_bytes=4 * CALL, guard=guard)
        async with asyncio.timeout(1):
            async with budget.hold(CALL), budget.hold(CALL):
                assert budget.held_bytes == 2 * CALL

    assert not guard.enabled
    off: list[str] = [r.getMessage() for r in caplog.records if "guard off" in r.getMessage()]
    assert len(off) == 1


@pytest.mark.asyncio
async def test_files_that_stop_reading_turn_the_guard_off_once_and_admit(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # WHY: a guard that cannot read must fail open to today's behaviour, and say so once, not
    # on every check of every waiter (four times a second per pool while anything waits).
    root: Path = _cgroup(tmp_path, in_use=AT_REST)
    guard: RealMemoryGuard = _guard(root)
    budget = DispatchByteBudget(max_bytes=4 * CALL, guard=guard)
    (root / "memory.stat").unlink()

    with caplog.at_level(logging.WARNING, logger=container_usage.__name__):
        async with asyncio.timeout(1):
            async with budget.hold(CALL), budget.hold(CALL), budget.hold(CALL):
                assert budget.held_bytes == 3 * CALL

    assert not guard.enabled
    stopped: list[str] = [
        r.getMessage() for r in caplog.records if "stopped reading" in r.getMessage()
    ]
    assert len(stopped) == 1


@pytest.mark.asyncio
async def test_create_app_gives_both_pools_one_guard_on_the_containers_cgroup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aigateway.main import create_app

    root: Path = _cgroup(tmp_path, in_use=AT_REST)
    # WHY one knob: the guard reads the directory of the path the startup sizing reads (PR 3).
    monkeypatch.setattr(container_limits, "CGROUP_V2_MEMORY_MAX_PATH", root / "memory.max")
    monkeypatch.setattr(container_usage, "PROC_SELF", tmp_path / "no-proc")
    # The gateway's own entry; an embedder's app gets the guard off (the test after this one).
    app: Any = create_app(read_container_limit=True)
    guard: RealMemoryGuard = app.state.real_memory_guard
    budget: DispatchByteBudget = app.state.blob_dispatch_budget
    gate: UploadByteGate = app.state.blob_upload_gate
    assert guard.enabled
    # WHY one guard (review of #2231): with none on the gate uploads go unguarded; with one each,
    # "nothing in flight" is judged per pool and calls stop counting uploads as pending.
    assert gate._guard is guard and budget._guard is guard  # noqa: SLF001 - the wiring itself

    release = asyncio.Event()
    first = asyncio.create_task(_held(budget, CALL, release))
    await _until(lambda: budget.held_bytes == CALL)
    _cgroup(root, in_use=BUSY)
    second = asyncio.create_task(_held(budget, CALL, asyncio.Event()))
    await _until(lambda: budget.waiting == 1)
    assert gate.held_bytes == 0
    release.set()
    await first
    await _until(lambda: budget.held_bytes == CALL)  # alone now: admitted with a warning
    second.cancel()
    await asyncio.gather(second, return_exceptions=True)


def test_an_embedded_app_builds_the_guard_off_and_never_reads_the_container(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # WHY (review of #2223): an embedder such as the Client SDK's local runtime shares its
    # container with the Engine and the scoreboard, so that container's memory is not the
    # gateway's to guard, as PR 3 does not size from it either.
    from aigateway.main import create_app

    root: Path = _cgroup(tmp_path, in_use=BUSY)
    monkeypatch.setattr(container_limits, "CGROUP_V2_MEMORY_MAX_PATH", root / "memory.max")
    with caplog.at_level(logging.INFO, logger=container_usage.__name__):
        app: Any = create_app()

    guard: RealMemoryGuard = app.state.real_memory_guard
    assert not guard.enabled
    assert guard.last_reading is None, "nothing was read from the shared container"
    assert any("embedded gateway" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_a_limit_above_physical_memory_warns_once_not_on_every_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # WHY (review of #2223): the guard reads the limit on every check, and the clamp warning
    # (`container_limits.read_memory_limit_bytes`) would print one line per call. It warns at
    # build time and still clamps, silently, on every check after.
    monkeypatch.setattr(container_limits, "physical_memory_bytes", lambda: 400 * MIB)
    root: Path = _cgroup(tmp_path, in_use=AT_REST)

    with caplog.at_level(logging.WARNING):
        guard: RealMemoryGuard = _guard(root)
        budget = DispatchByteBudget(max_bytes=4 * CALL, guard=guard)
        async with asyncio.timeout(1):
            for _call in range(3):
                async with budget.hold(CALL):
                    pass

    reading: ContainerMemory | None = guard.last_reading
    assert reading is not None and reading.limit_bytes == 400 * MIB, "still clamped"
    clamps: list[str] = [
        r.getMessage() for r in caplog.records if "above the machine's physical" in r.getMessage()
    ]
    assert len(clamps) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("resolved", "in_use"),
    [
        # The review's recipe: one 10 MB call fits (387.4 MiB), two do not (461.8 MiB > 435.2).
        (CALL, 300 * MIB),
        # Under the ramp's size, so only its pending charge can hold the next one back:
        # 320 MiB + 69,300,000 fits (404.8 MB), two do not (474.1 MB > 456.3 MB).
        (9_000_000, 320 * MIB),
    ],
)
async def test_a_call_waiting_for_its_slot_still_counts_so_the_next_gets_no_bytes(
    tmp_path: Path, resolved: int, in_use: int
) -> None:
    # WHY (review of #2231): a call builds its body only once it has its provider slot. When its
    # charge stopped counting a ramp after its BYTES, a busy slot let every later call be checked
    # against real use that showed none of the earlier ones, and all built at once when slots
    # freed. Here the provider's only slot is taken: the first call gets its bytes and waits for
    # it; the next two must get no bytes however long that lasts (six ramps here).
    root: Path = _cgroup(tmp_path, in_use=in_use)
    budget = DispatchByteBudget(max_bytes=4 * CALL, guard=_guard(root, ramp_seconds=0.05))
    app: Any = _app(budget)
    slot_free = asyncio.Event()
    holder = asyncio.create_task(_slot_held(app, slot_free))
    await asyncio.sleep(0)
    done = asyncio.Event()
    calls: list[asyncio.Task[None]] = [
        asyncio.create_task(_reference_call(app, resolved, done)) for _ in range(3)
    ]

    await _until(lambda: budget.held_bytes == resolved and budget.waiting == 2)
    await asyncio.sleep(0.3)
    assert budget.held_bytes == resolved and budget.waiting == 2, "no bytes while it has no slot"

    slot_free.set()  # the first call builds its body; its ramp ends; real use never rose
    await _until(lambda: budget.held_bytes == 2 * resolved)
    done.set()
    await asyncio.gather(holder, *calls)
    assert budget.held_bytes == 0 and budget.waiting == 0


@pytest.mark.asyncio
async def test_a_calls_peak_is_reset_when_it_gets_its_slot_not_its_bytes(tmp_path: Path) -> None:
    # WHY: the body is built in the slot. A peak reset at admission measured the wait for a slot,
    # and the call's own spike could land after its sample had closed.
    root: Path = _cgroup(tmp_path / "cgroup", in_use=AT_REST)
    proc: Path = _proc(tmp_path / "proc", resident=AT_REST, peak=AT_REST)
    budget = DispatchByteBudget(max_bytes=4 * CALL, guard=_guard(root, ramp_seconds=5.0, proc=proc))
    (proc / "clear_refs").write_text("")  # the guard's own check at build time wrote it
    app: Any = _app(budget)
    slot_free = asyncio.Event()
    holder = asyncio.create_task(_slot_held(app, slot_free))
    await asyncio.sleep(0)
    done = asyncio.Event()
    call = asyncio.create_task(_reference_call(app, CALL, done))

    await _until(lambda: budget.held_bytes == CALL)
    await asyncio.sleep(0.05)
    assert (proc / "clear_refs").read_text() == "", "no reset while it waits for its slot"
    slot_free.set()
    await _until(lambda: (proc / "clear_refs").read_text() == "5")

    done.set()
    await asyncio.gather(holder, call)
    assert budget.held_bytes == 0


@pytest.mark.asyncio
async def test_a_peak_after_the_call_ended_is_not_learned_from_it(tmp_path: Path) -> None:
    # WHY (review of #2231): the sample stayed open until the next guarded request, so a 300 MB
    # rise a second after a 10 MB call ended (an inline call, a cache load) taught a factor of
    # 33, charging every later 30 MB call ~1 GB until a restart. The call's own peak: +30 MB,
    # 3.0 per resolved byte.
    root: Path = _cgroup(tmp_path / "cgroup", in_use=AT_REST)
    proc: Path = _proc(tmp_path / "proc", resident=AT_REST, peak=AT_REST)
    guard: RealMemoryGuard = _guard(root, ramp_seconds=0.05, proc=proc)
    budget = DispatchByteBudget(max_bytes=4 * CALL, guard=guard)

    async with budget.hold(CALL) as building:
        building()
        _proc(proc, resident=AT_REST, peak=AT_REST + 30_000_000)
    await asyncio.sleep(0.06)
    _proc(proc, resident=AT_REST, peak=AT_REST + 330_000_000)  # something else, later
    await asyncio.sleep(0.06)
    async with budget.hold(1_000_000) as building:  # the next guarded request
        building()

    assert guard.learned_factor == pytest.approx(3.0, rel=1e-3)  # status counts in kB


@pytest.mark.asyncio
async def test_small_calls_are_not_ramped_and_an_upload_beside_them_goes(tmp_path: Path) -> None:
    # WHY (review of #2231): the one-per-second ramp held every reference call, at any size and
    # any memory level, and its wait read as "short of memory", so uploads waited behind it: 14
    # calls of 1 MB took 13 s to start, and an upload sent meanwhile got a 503. With the
    # production ramp (1 s) on a 2 Gi pod at 300 MiB, all 14 start at once and the upload goes.
    root: Path = _cgroup(tmp_path, in_use=300 * MIB, limit=2048 * MIB)
    guard = RealMemoryGuard(root=root, proc=tmp_path / "no-proc", poll_seconds=POLL_S)
    memory = BlobMemoryBudget(max_bytes=1_000_000_000)
    budget = DispatchByteBudget(max_bytes=40_000_000, memory=memory, guard=guard)
    gate = UploadByteGate(max_bytes=60_000_000, wait_seconds=0.5, memory=memory, guard=guard)
    release = asyncio.Event()
    calls: list[asyncio.Task[None]] = [
        asyncio.create_task(_held(budget, 1_000_000, release)) for _ in range(14)
    ]
    await _until(lambda: budget.held_bytes >= 1_000_000)

    async with asyncio.timeout(0.4):
        async with gate.reserve(276_536):  # a 100,000-byte file's reservation
            pass
    await asyncio.sleep(0.05)
    assert budget.held_bytes == 14_000_000 and budget.waiting == 0, "not spaced a second apart"

    release.set()
    await asyncio.gather(*calls)
    assert budget.held_bytes == 0


@pytest.mark.asyncio
async def test_a_large_call_still_waits_its_turn_but_uploads_do_not_wait_behind_it(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # WHY: a 10 MB call must be checked after the one before it has been measured, so the second
    # waits out the first's ramp, though both fit. That wait is not "short of memory": an upload
    # passes, and on-call can see the wait in the log.
    root: Path = _cgroup(tmp_path, in_use=AT_REST, limit=2048 * MIB)
    guard: RealMemoryGuard = _guard(root, ramp_seconds=0.2)
    memory = BlobMemoryBudget(max_bytes=1_000_000_000)
    budget = DispatchByteBudget(max_bytes=4 * CALL, memory=memory, guard=guard)
    gate = UploadByteGate(max_bytes=60_000_000, wait_seconds=0.1, memory=memory, guard=guard)
    releases: list[asyncio.Event] = [asyncio.Event(), asyncio.Event()]

    with caplog.at_level(logging.INFO, logger=container_usage.__name__):
        first = asyncio.create_task(_held(budget, CALL, releases[0]))
        await _until(lambda: budget.held_bytes == CALL)
        second = asyncio.create_task(_held(budget, CALL, releases[1]))
        await _until(lambda: budget.waiting == 1)
        assert not memory.call_waiting, "waiting its turn is not waiting for memory"
        async with gate.reserve(2_765_536):
            assert gate.held_bytes == 2_765_536
        await _until(lambda: budget.held_bytes == 2 * CALL)  # the ramp's timer let it in

    assert any("ramp" in r.getMessage() for r in caplog.records), "the ramp wait is logged"
    for release in releases:
        release.set()
    await asyncio.gather(first, second)
    assert budget.held_bytes == 0


@pytest.mark.asyncio
async def test_the_over_the_mark_warning_waits_until_the_call_is_really_admitted(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # WHY (review of #2231): the guard passes a request over the mark with nothing in flight,
    # but the memory total checks after it and can still refuse; the warning then claimed an
    # admission that never happened, every time the waiter was re-checked.
    root: Path = _cgroup(tmp_path, in_use=BUSY)
    memory = BlobMemoryBudget(max_bytes=10 * CALL_CHARGE)
    taken: int = 9 * CALL_CHARGE + 1  # room for less than one call
    memory.take(taken)
    budget = DispatchByteBudget(max_bytes=4 * CALL, memory=memory, guard=_guard(root))
    release = asyncio.Event()

    with caplog.at_level(logging.WARNING, logger=container_usage.__name__):
        call = asyncio.create_task(_held(budget, CALL, release))
        await _until(lambda: budget.waiting == 1)
        await asyncio.sleep(5 * POLL_S)
        assert not [r for r in caplog.records if "nothing in flight" in r.getMessage()]
        memory.give(taken)
        await _until(lambda: budget.held_bytes == CALL)

    warned: list[str] = [
        r.getMessage() for r in caplog.records if "nothing in flight" in r.getMessage()
    ]
    assert len(warned) == 1
    release.set()
    await call


@pytest.mark.asyncio
async def test_an_upload_held_back_beside_admitted_calls_logs_one_line_not_a_flip(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # WHY (review of #2231): one holding-back state for both pools flipped on every check: the
    # upload held back ("holding"), a small call admitted ("admitting again"), the poll re-checked
    # the upload ("holding"), several INFO lines a second. 400 MiB + 40,565,536 passes the mark;
    # 400 MiB + a 1 MB call's 7,700,000 does not.
    root: Path = _cgroup(tmp_path, in_use=BUSY)
    guard: RealMemoryGuard = _guard(root)
    gate = UploadByteGate(max_bytes=60_000_000, wait_seconds=0.3, guard=guard)
    budget = DispatchByteBudget(max_bytes=4 * CALL, guard=guard)
    release = asyncio.Event()
    in_flight = asyncio.create_task(_held(budget, 1_000_000, release))
    await _until(lambda: budget.held_bytes == 1_000_000)

    async def upload() -> None:
        """The largest upload, held back for its whole bounded wait."""
        async with gate.reserve(40_565_536):
            pass

    with caplog.at_level(logging.INFO, logger=container_usage.__name__):
        waiting = asyncio.create_task(upload())
        for _ in range(5):
            async with budget.hold(1_000_000) as building:
                building()
                await asyncio.sleep(3 * POLL_S)
        with pytest.raises(UploadGateBusy):
            await waiting

    states: list[str] = [
        r.getMessage()
        for r in caplog.records
        if r.getMessage().startswith(("real-memory guard holding", "real-memory guard admitting"))
    ]
    assert len(states) == 1 and states[0].startswith("real-memory guard holding uploads back")
    release.set()
    await in_flight
