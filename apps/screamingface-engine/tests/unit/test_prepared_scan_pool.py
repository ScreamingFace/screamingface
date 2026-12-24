"""The bounded pool the prepared root GET's static scan runs on (C14).

FEATURE: Unit 6 prepared Router inputs. The scan of a marked ``q`` is pure CPU and can take
seconds, so it runs off the event loop, on a pool with a fixed number of slots.
INVARIANT: at most ``slots`` scans run at once; a request that finds every slot taken is refused
at once and its scan never runs.
INVARIANT: a slot is free again only when its scan has ended. A waiter that gives up does not
free it while the scan still runs; a scan that never started frees it at once.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import pytest

from screamingface_engine.runs.scan_pool import ScanBusy, ScanPool

pytestmark = pytest.mark.asyncio

# WHY a bound on every wait for a thread: a regression must fail the test, not hang the suite.
_WAIT_S = 5.0


class _Gate:
    """A scan that blocks its thread until the test opens the gate, and records that it ran."""

    def __init__(self, value: str = "scanned") -> None:
        self.started = threading.Event()
        self.opened = threading.Event()
        self.value = value
        self.thread: int | None = None

    def __call__(self) -> str:
        self.thread = threading.get_ident()
        self.started.set()
        assert self.opened.wait(_WAIT_S), "the test never opened the gate"
        return self.value


async def _until(predicate: Callable[[], bool]) -> None:
    """Wait, on the loop, until ``predicate()`` holds: a thread ends a little after its result."""
    for _ in range(int(_WAIT_S / 0.01)):
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the condition never held")


def _never() -> str:
    raise AssertionError("a refused scan must never run")


async def test_a_scan_runs_off_the_event_loop_and_returns_its_value() -> None:
    pool = ScanPool(1)
    gate = _Gate()
    gate.opened.set()

    assert await pool.run(gate) == "scanned"
    assert gate.thread is not None
    assert gate.thread != threading.get_ident()
    await _until(lambda: pool.busy == 0)
    pool.close()


async def test_every_slot_taken_refuses_at_once_and_never_runs_the_scan() -> None:
    pool = ScanPool(2)
    first, second = _Gate("first"), _Gate("second")
    running = [asyncio.create_task(pool.run(first)), asyncio.create_task(pool.run(second))]
    await asyncio.to_thread(first.started.wait, _WAIT_S)
    await asyncio.to_thread(second.started.wait, _WAIT_S)

    with pytest.raises(ScanBusy):
        await pool.run(_never)
    assert pool.busy == 2

    first.opened.set()
    second.opened.set()
    assert await asyncio.gather(*running) == ["first", "second"]
    pool.close()


async def test_a_slot_is_free_again_once_its_scan_has_ended() -> None:
    pool = ScanPool(1)
    gate = _Gate()
    gate.opened.set()
    await pool.run(gate)
    await _until(lambda: pool.busy == 0)

    again = _Gate("again")
    again.opened.set()
    assert await pool.run(again) == "again"
    pool.close()


async def test_a_scan_that_raises_frees_its_slot_and_the_waiter_gets_the_error() -> None:
    pool = ScanPool(1)

    def refused() -> str:
        raise ValueError("not a prepared root")

    with pytest.raises(ValueError, match="not a prepared root"):
        await pool.run(refused)
    await _until(lambda: pool.busy == 0)
    pool.close()


async def test_a_waiter_that_gives_up_keeps_the_slot_until_the_scan_ends() -> None:
    pool = ScanPool(1)
    gate = _Gate()
    waiter = asyncio.create_task(pool.run(gate))
    await asyncio.to_thread(gate.started.wait, _WAIT_S)

    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    # INVARIANT: the thread still scans, so the slot is still taken and a new scan is refused.
    assert pool.busy == 1
    with pytest.raises(ScanBusy):
        await pool.run(_never)

    gate.opened.set()
    await _until(lambda: pool.busy == 0)
    pool.close()


async def test_a_scan_cancelled_before_its_thread_started_frees_its_slot() -> None:
    # WHY a foreign executor held busy: the pool's own threads always have room for its slots, so
    # only a held executor keeps a scan queued long enough to be cancelled before it starts.
    held = ThreadPoolExecutor(max_workers=1)
    blocker = threading.Event()
    held.submit(blocker.wait, _WAIT_S)
    pool = ScanPool(1, executor=held)
    waiter = asyncio.create_task(pool.run(_never))
    await asyncio.sleep(0)

    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    assert pool.busy == 0

    blocker.set()
    held.shutdown(wait=True)


async def test_a_closed_pool_refuses_and_keeps_no_slot() -> None:
    pool = ScanPool(1)
    pool.close()

    with pytest.raises(ScanBusy):
        await pool.run(_never)
    assert pool.busy == 0


@pytest.mark.parametrize("slots", [0, -1])
async def test_a_pool_needs_at_least_one_slot(slots: int) -> None:
    with pytest.raises(ValueError, match="at least one slot"):
        ScanPool(slots)
