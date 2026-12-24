"""The bounded pool every static scan of a prepared root runs on (Unit 6, C14).

FEATURE: Router Recipe extension, Unit 6 prepared inputs. The root ``GET /?q=`` and ``POST /runs``
read a root before its admission, and a Run's driver reads an ambiguous start again before its
dispatch (`world.gateway_endpoints.prepared_root_sources`). That read is pure CPU and can take
seconds on a long root, so it runs on threads of its own while the event loop serves every other
request.
WHY not `asyncio.to_thread`: the loop's default executor is shared with other App work and queues
without a bound. A scan must neither wait behind that work nor wait at all: a caller that finds
every slot taken is refused at once.
INVARIANT: at most ``slots`` scans run at once. A slot is free again only when its scan has ended,
never when its waiter gave up: a cancelled request does not stop a thread that is scanning.

LAYERING: control plane (`runs`); the HTTP side reaches it through `rest.prepared_scan`.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from concurrent.futures import Executor, Future, ThreadPoolExecutor

# WHY 2: the scan holds the GIL while it runs, so more threads add no throughput and take more of
# the event loop's turns. Two let one long scan run without refusing every other prepared read.
PREPARED_SCAN_SLOTS = 2


class ScanBusy(Exception):
    """Every scan slot is taken, or the pool is closed: the scan did not run."""


class ScanPool:
    """Runs one blocking scan per slot on its own threads, and refuses when every slot is taken.

    ``executor`` defaults to a pool with one thread per slot. A test passes its own to hold a scan
    in the queue before its thread starts.
    """

    def __init__(self, slots: int, *, executor: Executor | None = None) -> None:
        if slots < 1:
            raise ValueError("a scan pool needs at least one slot")
        self._slots = slots
        self._busy = 0
        self._lock = threading.Lock()
        self._executor = executor or ThreadPoolExecutor(
            max_workers=slots, thread_name_prefix="prepared-scan"
        )

    @property
    def busy(self) -> int:
        """How many slots are taken: scans running, or submitted and not yet ended."""
        with self._lock:
            return self._busy

    async def run[T](self, scan: Callable[[], T]) -> T:
        """Run ``scan`` on a free slot and return its value, or raise what it raised.

        Raises:
            ScanBusy: every slot is taken, or the pool is closed; ``scan`` never ran.
        """
        with self._lock:
            if self._busy >= self._slots:
                raise ScanBusy
            self._busy += 1
        try:
            future = self._executor.submit(self._scan, scan)
        except RuntimeError:
            # WHY: a closed pool starts nothing, so the slot this call took is free again.
            self._release()
            raise ScanBusy from None
        # WHY: a scan cancelled before its thread started never reaches `_scan`'s `finally`.
        future.add_done_callback(self._release_unstarted)
        return await asyncio.wrap_future(future)

    def close(self) -> None:
        """Start no new scan and cancel the ones not yet started; a running scan ends on its own."""
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _scan[T](self, scan: Callable[[], T]) -> T:
        try:
            return scan()
        finally:
            self._release()

    def _release_unstarted[T](self, future: Future[T]) -> None:
        # INVARIANT: a future that started cannot be cancelled, so this and `_scan`'s `finally`
        # never both release one slot.
        if future.cancelled():
            self._release()

    def _release(self) -> None:
        with self._lock:
            self._busy -= 1


# WHY one pool for the process: what it protects is the process's CPU and the GIL, which every
# App in the process, and its Runs' drivers, share. Its threads start on the first scan, so a node
# that reads no prepared root starts none.
PREPARED_SCAN = ScanPool(PREPARED_SCAN_SLOTS)


__all__ = ["PREPARED_SCAN", "PREPARED_SCAN_SLOTS", "ScanBusy", "ScanPool"]
