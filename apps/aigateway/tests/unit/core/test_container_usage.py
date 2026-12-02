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
limit the guard is off and nothing changes.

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
from aigateway.core import container_usage
from aigateway.core.blob_limits import dispatch_memory_bytes
from aigateway.core.blob_memory import BlobMemoryBudget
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
    """Hold ``nbytes`` of the dispatch budget until ``release`` is set."""
    async with budget.hold(nbytes):
        await release.wait()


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
    monkeypatch.setattr(container_usage, "CGROUP_ROOT", root)
    monkeypatch.setattr(container_usage, "PROC_SELF", tmp_path / "no-proc")
    app: Any = create_app()
    guard: RealMemoryGuard = app.state.real_memory_guard
    budget: DispatchByteBudget = app.state.blob_dispatch_budget
    gate: UploadByteGate = app.state.blob_upload_gate
    assert guard.enabled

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
