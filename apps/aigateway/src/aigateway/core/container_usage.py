"""The guard on the pod's real memory: Case-file calls and uploads wait while it is near the limit.

FEATURE: OME-2004, PR 4. The gateway charges Case-file work against one memory total
(`core/blob_memory.py`) in ESTIMATED bytes, measured once: a resolved call 7.7 x its resolved
size, an upload 2.7 x its size + 65,536. Nothing there looks at the memory the kernel counts, so
a wrong estimate (LiteLLM copying the body once more, the total set for a 2 Gi pod running at
512 Mi, the rest of the gateway growing) admits work the pod cannot hold, and it is OOM-killed.
This module reads the container's real memory from its cgroup v2 files and holds a request back
while that real use, plus what the gateway admitted that cannot show yet, plus the request's own
charge, would pass the **high-water mark** (`HIGH_WATER_FRACTION` of the container's limit).

Real use is the memory reclaim cannot free: ``memory.current`` less the file-backed page lists
(``active_file``, ``inactive_file``) and the reclaimable slab (``slab_reclaimable``), all from
the cgroup v2 memory interface files
(https://docs.kernel.org/admin-guide/cgroup-v2.html#memory-interface-files). WHY not
``memory.current``: it counts page cache, and "if a cgroup's memory usage reaches this limit and
can't be reduced, the OOM killer is invoked" (the docs, ``memory.max``): page cache and dentries
are reduced first. The amd64 run of #2164 carried ~95 MiB of page cache. What is left is anon
memory (the Python heap, the bodies), shmem (swap-backed; the pod has no swap) and kernel memory
the kernel keeps (page tables, stacks, socket buffers, unreclaimable slab).

INVARIANT: the guard only ever adds a wait. With no readable limit (no cgroup v2, ``max``, a
broken file) it is off, logs that once, and every request is admitted exactly as before.
INVARIANT: it never deadlocks. When nothing it admitted is in flight, waiting cannot free any
memory of ours, so a request over the mark is admitted with a warning.
WHY a poll as well as wakeups: real memory falls with no budget event (a freed body handed back
to the kernel a moment after its call ended), so waiters are re-checked every `POLL_SECONDS`.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "CGROUP_ROOT",
    "HIGH_WATER_FRACTION",
    "POLL_SECONDS",
    "RAMP_SECONDS",
    "ContainerMemory",
    "RealMemoryGuard",
    "read_container_memory",
]

logger = logging.getLogger(__name__)

#: Where a container sees its own cgroup v2 files (Kubernetes and Docker mount its cgroup here).
CGROUP_ROOT: Path = Path("/sys/fs/cgroup")
#: The share of the container's limit that real use plus a new request may reach.
#: WHY 0.85: the 15% left is for what admission cannot see coming: memory beyond a request's
#: charge while it runs (a call's encode spike above its estimate), text-only and inline calls,
#: which are not guarded, and the kernel's own growth. At the chart's 512 Mi that is 77 MiB; at
#: prod's 2 Gi, 307 MiB. Measured 2 Dec 2026 (the gateway's own image, arm64 Docker, 512 Mi, a stub
#: provider, sampled every 50 ms): at rest with a cap call's two files stored, real use reads 272
#: MiB; a call at the 30,000,000-byte cap holds it at 356 MiB while it waits on the provider. Its
#: brief encode peak is what the 7.7 x charge covers (#2164: 265 → 478.5 MiB). So one cap call
#: (272 + 220 = 492 MiB) passes the 435 MiB mark and goes only when nothing else is in flight,
#: which the estimate total already enforces at 512 Mi.
HIGH_WATER_FRACTION: float = 0.85
#: How often a request held back by the guard re-checks real memory.
#: WHY 0.25 s: three small file reads per check; a 10 s upload wait re-checks 40 times, and a
#: waiting call starts within a quarter second of the memory showing up free.
POLL_SECONDS: float = 0.25
#: How long a call's charge counts on top of real use after it is admitted.
#: WHY 1 s: a call admitted in this loop turn has not built its body yet, so real use does not
#: show it; a second call checked in the same turn must count it. Measured 2 Dec 2026 (same
#: setup): a call at the cap reached its plateau in real use 0.15-0.2 s after it was sent. 1 s is
#: five times that; after it the call's plateau is in real use.
RAMP_SECONDS: float = 1.0

# The three cgroup v2 files read, and the memory.stat fields subtracted as reclaimable.
_LIMIT_FILE: str = "memory.max"
_USAGE_FILE: str = "memory.current"
_STAT_FILE: str = "memory.stat"
_RECLAIMABLE_FIELDS: tuple[str, ...] = ("active_file", "inactive_file", "slab_reclaimable")
_NO_LIMIT: str = "max"


@dataclass(frozen=True, slots=True)
class ContainerMemory:
    """One reading of the container's memory: its hard limit and what reclaim cannot free."""

    limit_bytes: int
    in_use_bytes: int


def read_container_memory(root: Path) -> ContainerMemory | None:
    """Read the container's limit and real (non-reclaimable) use from its cgroup v2 files.

    e.g. ``memory.max`` 536870912, ``memory.current`` 362,807,296 of which ``active_file`` +
    ``inactive_file`` 99,614,720 and ``slab_reclaimable`` 1,048,576 → in use 262,144,000.

    Returns ``None`` when there is no limit to guard (``max``) or the files are missing or not
    what cgroup v2 writes (a cgroup v1 host, a mac in development).
    """
    try:
        raw_limit: str = (root / _LIMIT_FILE).read_text().strip()
        if raw_limit == _NO_LIMIT:
            return None
        limit: int = int(raw_limit)
        current: int = int((root / _USAGE_FILE).read_text().strip())
        stat: dict[str, int] = {}
        for line in (root / _STAT_FILE).read_text().splitlines():
            name, _, value = line.partition(" ")
            stat[name] = int(value)
        reclaimable: int = sum(stat[field] for field in _RECLAIMABLE_FIELDS)
    except (OSError, ValueError, KeyError):
        return None
    return ContainerMemory(limit_bytes=limit, in_use_bytes=max(0, current - reclaimable))


class RealMemoryGuard:
    """Holds a Case-file call or upload back while real memory plus its charge would pass the mark.

    In one line: ``admits(charge)`` in the same synchronous step as the pool's own check; then
    ``call_admitted`` / ``upload_admitted`` when it is held, and ``call_ended`` /
    ``upload_ended`` on every exit.

    Stages of ``admits``, in execution order:

    1. Read the container's limit and real use (off: admit).
    2. Add what is admitted but cannot show in real use yet: every call admitted less than
       `RAMP_SECONDS` ago and every upload still being read (its body grows as it arrives).
    3. Under the mark with the request's charge: admit.
    4. Over it with nothing in flight: admit with a warning (no deadlock).
    5. Over it otherwise: refuse, and poll so the waiter is re-checked when real use falls.

    Worked example, limit 536,870,912 (512 Mi), mark 456,340,275 (85%): a call at the cap is in
    flight and its body is alive, real use 373,293,056 (356 MiB). A second call at the cap asks
    for 231,000,000: 604,293,056 is over the mark, so it waits. The first call ends; real use
    falls to 285,212,672 (272 MiB); nothing is in flight, so the second call goes, with a warning
    that 516,212,672 passes the mark.

    Args:
        root: the cgroup v2 directory; ``None`` reads `CGROUP_ROOT` (looked up at build time).
        mark_fraction: the share of the limit real use plus a request may reach.
        poll_seconds: how often waiters re-check while any is held back.
        ramp_seconds: how long an admitted call's charge counts on top of real use.
    """

    def __init__(
        self,
        *,
        root: Path | None = None,
        mark_fraction: float = HIGH_WATER_FRACTION,
        poll_seconds: float = POLL_SECONDS,
        ramp_seconds: float = RAMP_SECONDS,
    ) -> None:
        """A guard on ``root``'s cgroup files; off (logged once) when they hold no limit."""
        if not 0 < mark_fraction <= 1:
            raise ValueError("the high-water mark is a share of the limit, in (0, 1]")
        self._root: Path = root if root is not None else CGROUP_ROOT
        self._mark_fraction: float = mark_fraction
        self._poll_seconds: float = poll_seconds
        self._ramp_seconds: float = ramp_seconds
        self._wakers: list[Callable[[], None]] = []
        self._poll: asyncio.TimerHandle | None = None
        # What is in flight: how many requests the guard admitted, the uploads' reservations,
        # and each recent call's (ramp end, charge).
        self._in_flight: int = 0
        self._uploads_pending: int = 0
        self._ramps: list[tuple[float, int]] = []
        self._holding_back: bool = False
        self._last: ContainerMemory | None = read_container_memory(self._root)
        self._enabled: bool = self._last is not None
        if not self._enabled:
            logger.info(
                "real-memory guard off: no cgroup v2 memory limit readable under %s; Case-file "
                "calls and uploads are bounded by the estimate total alone",
                self._root,
            )

    @property
    def enabled(self) -> bool:
        """Whether the guard reads a limit; off, it admits everything."""
        return self._enabled

    @property
    def last_reading(self) -> ContainerMemory | None:
        """The most recent reading (at build time, then at every check)."""
        return self._last

    def on_poll(self, waker: Callable[[], None]) -> None:
        """Call ``waker`` every `POLL_SECONDS` while a request is held back by the guard."""
        self._wakers.append(waker)

    def admits(self, charge: int) -> bool:
        """Whether a request charged ``charge`` bytes may be admitted now (stages in the class)."""
        # Stage 1 — read.
        if not self._enabled:
            return True
        reading: ContainerMemory | None = read_container_memory(self._root)
        if reading is None:
            self._enabled = False
            logger.warning(
                "real-memory guard off: the cgroup v2 files under %s stopped reading", self._root
            )
            return True
        self._last = reading
        # Stage 2 — what is admitted and not visible yet.
        pending: int = self._pending()
        projected: int = reading.in_use_bytes + pending + charge
        mark: int = int(reading.limit_bytes * self._mark_fraction)
        # Stage 3 — under the mark.
        if projected <= mark:
            self._note_holding_back(False, reading, pending, charge, mark)
            return True
        # Stage 4 — nothing of ours to wait for.
        if self._in_flight == 0:
            self._note_holding_back(False, reading, pending, charge, mark)
            logger.warning(
                "real-memory guard: admitted with nothing in flight although real use %s + "
                "charge %s passes the mark %s of the %s limit",
                f"{reading.in_use_bytes:,}",
                f"{charge:,}",
                f"{mark:,}",
                f"{reading.limit_bytes:,}",
                extra=_fields(reading, pending, charge, mark),
            )
            return True
        # Stage 5 — wait, re-checked on the next give-back or poll.
        self._note_holding_back(True, reading, pending, charge, mark)
        self._schedule_poll()
        return False

    def call_admitted(self, charge: int) -> None:
        """Note a call admitted with ``charge``; it counts on top of real use for a while."""
        self._in_flight += 1
        self._ramps.append((time.monotonic() + self._ramp_seconds, charge))

    def call_ended(self, charge: int) -> None:
        """Note a resolved call charged ``charge`` gone; its ramp, if still counted, goes too."""
        self._in_flight -= 1
        for index, (_, ramp_charge) in enumerate(self._ramps):
            if ramp_charge == charge:
                del self._ramps[index]
                break

    def upload_admitted(self, nbytes: int) -> None:
        """Note an upload reserving ``nbytes``; it counts on top of real use until it ends."""
        self._in_flight += 1
        self._uploads_pending += nbytes

    def upload_ended(self, nbytes: int) -> None:
        """Note an upload reserving ``nbytes`` gone."""
        self._in_flight -= 1
        self._uploads_pending -= nbytes

    def _pending(self) -> int:
        """The charges admitted that real use cannot show yet; drops calls past their ramp."""
        now: float = time.monotonic()
        self._ramps = [(ends, charge) for ends, charge in self._ramps if ends > now]
        return self._uploads_pending + sum(charge for _, charge in self._ramps)

    def _note_holding_back(
        self, holding: bool, reading: ContainerMemory, pending: int, charge: int, mark: int
    ) -> None:
        """Log when the guard starts and stops holding work back, with the numbers on-call needs."""
        if holding == self._holding_back:
            return
        self._holding_back = holding
        logger.info(
            "real-memory guard %s: real use %s + pending %s + charge %s against the mark %s of "
            "the %s limit",
            "holding Case-file work back" if holding else "admitting again",
            f"{reading.in_use_bytes:,}",
            f"{pending:,}",
            f"{charge:,}",
            f"{mark:,}",
            f"{reading.limit_bytes:,}",
            extra=_fields(reading, pending, charge, mark),
        )

    def _schedule_poll(self) -> None:
        """Wake the waiters once after `POLL_SECONDS`; each refusal re-arms it."""
        if self._poll is not None or not self._wakers:
            return
        try:
            loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
        except RuntimeError:
            # WHY: no loop, no waiters (they all await on the loop); a sync caller (a test) only.
            return
        self._poll = loop.call_later(self._poll_seconds, self._wake)

    def _wake(self) -> None:
        """Re-check every pool's waiters against real memory."""
        self._poll = None
        for waker in self._wakers:
            waker()


def _fields(reading: ContainerMemory, pending: int, charge: int, mark: int) -> dict[str, int]:
    """The guard's numbers as structured log fields."""
    return {
        "container_memory_in_use_bytes": reading.in_use_bytes,
        "container_memory_limit_bytes": reading.limit_bytes,
        "container_memory_mark_bytes": mark,
        "container_memory_pending_bytes": pending,
        "container_memory_charge_bytes": charge,
    }
