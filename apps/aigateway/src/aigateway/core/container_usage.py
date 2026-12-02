"""The guard on the pod's real memory: Case-file calls and uploads wait while it is near the limit.

FEATURE: OME-2004, PR 4. The gateway charges Case-file work against one memory total
(`core/blob_memory.py`) in ESTIMATED bytes, measured once: a resolved call 7.7 x its resolved
size, an upload 2.7 x its size + 65,536. Nothing there looks at the memory the kernel counts, so
a wrong estimate (LiteLLM copying the body once more, the total set for a 2 Gi pod running at
512 Mi, the rest of the gateway growing) admits work the pod cannot hold, and it is OOM-killed.
This module reads the container's real memory from its cgroup v2 files and holds a request back
while that real use, plus what the gateway admitted that cannot show yet, plus the request's own
charge, would pass the **high-water mark** (`HIGH_WATER_FRACTION` of the container's limit).

A call's own charge can be wrong too, and its encode spike lasts milliseconds inside synchronous
code, where no reading of real use can catch it. So the guard also measures each call of 10 MB or
more: this process's peak resident memory (``/proc/self/status`` ``VmHWM``, reset at admission)
above where the call started, per resolved byte. The worst seen becomes the **learned factor**,
and every later call is charged at least that. Calls are admitted one per `RAMP_SECONDS`, so a
call is checked only after the one before it has built its body and been measured. Measured on
2 Dec 2026 with the estimate set to 2 x instead of 7.7 x, the gateway's image at 512 Mi was
OOM-killed without this and was not with it (the ledger).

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
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "CGROUP_ROOT",
    "HIGH_WATER_FRACTION",
    "LEARN_MIN_RESOLVED_BYTES",
    "POLL_SECONDS",
    "PROC_SELF",
    "RAMP_SECONDS",
    "ContainerMemory",
    "RealMemoryGuard",
    "read_container_memory",
]

logger = logging.getLogger(__name__)

#: Where a container sees its own cgroup v2 files (Kubernetes and Docker mount its cgroup here).
CGROUP_ROOT: Path = Path("/sys/fs/cgroup")
#: The smallest call the guard learns a charge from.
#: WHY 10,000,000: a call's peak above where it started also holds whatever else grew in that
#: second (the first call's lazy imports, an inline call's body), which would read as a huge
#: factor on a small call. 10,000,000 bytes resolved at 7.7 x is 73 MiB of real peak, so ~30 MiB of
#: such noise moves the learned factor by about 3, not by hundreds; noise only ever over-charges.
LEARN_MIN_RESOLVED_BYTES: int = 10_000_000
#: This process's own files, for its peak resident memory (Linux ``/proc``).
PROC_SELF: Path = Path("/proc/self")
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
#: WHY 1 s: a call admitted in this loop turn has not built its body yet, so neither real use
#: nor its measured peak shows it; the next call waits that long, then is checked against both.
#: Measured 2 Dec 2026 (same setup): a call at the cap reached its plateau in real use 0.15-0.2 s
#: after it was sent. 1 s is five times that. Cost: reference calls start at most one per second.
RAMP_SECONDS: float = 1.0

# The three cgroup v2 files read, and the memory.stat fields subtracted as reclaimable.
_LIMIT_FILE: str = "memory.max"
_USAGE_FILE: str = "memory.current"
_STAT_FILE: str = "memory.stat"
_RECLAIMABLE_FIELDS: tuple[str, ...] = ("active_file", "inactive_file", "slab_reclaimable")
_NO_LIMIT: str = "max"
# The /proc/self files the peak probe reads: writing 5 to clear_refs resets VmHWM to VmRSS
# (https://docs.kernel.org/filesystems/proc.html, "clear_refs" and "VmHWM").
_CLEAR_REFS_FILE: str = "clear_refs"
_RESET_PEAK: str = "5"
_STATUS_FILE: str = "status"
_RESIDENT_FIELD: str = "VmRSS"
_PEAK_FIELD: str = "VmHWM"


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


class _PeakProbe:
    """This process's peak memory since a reset, from ``/proc/self`` (Linux only).

    ``start()`` resets the peak (writes ``5`` to ``clear_refs``) and returns the resident memory
    now; ``peak()`` returns the most resident memory since that reset (``VmHWM`` in ``status``).
    WHY: a call's encode spike lasts a few milliseconds inside synchronous code, so no poll on the
    event loop can see it; the kernel's per-process high-water mark does.
    """

    def __init__(self, proc: Path) -> None:
        """A probe on ``proc``'s files; off (logged once) when they cannot be read or reset."""
        self._proc: Path = proc
        self.enabled: bool = self.start() is not None
        if not self.enabled:
            logger.info(
                "real-memory guard: no per-process peak under %s; calls are not measured", proc
            )

    def start(self) -> int | None:
        """Reset the peak; the resident bytes now, or ``None`` when the files do not work."""
        try:
            (self._proc / _CLEAR_REFS_FILE).write_text(_RESET_PEAK)
        except OSError:
            return None
        return self._status_bytes(_RESIDENT_FIELD)

    def peak(self) -> int | None:
        """The most resident bytes since the last ``start``, or ``None``."""
        return self._status_bytes(_PEAK_FIELD)

    def _status_bytes(self, field: str) -> int | None:
        """One ``kB`` field of ``status``, in bytes."""
        try:
            for line in (self._proc / _STATUS_FILE).read_text().splitlines():
                name, _, value = line.partition(":")
                if name == field:
                    return int(value.split()[0]) * 1024
        except (OSError, ValueError, IndexError):
            return None
        return None


@dataclass(slots=True)
class _CallSample:
    """One call being measured: its resolved size, resident bytes at admission, and its ramp end."""

    resolved: int
    resident_at_start: int
    ends: float


class RealMemoryGuard:
    """Holds a Case-file call or upload back while real memory plus its charge would pass the mark.

    In one line: ``admits(charge)`` in the same synchronous step as the pool's own check; then
    ``call_admitted`` / ``upload_admitted`` when it is held, and ``call_ended`` /
    ``upload_ended`` on every exit.

    Stages of ``admits``, in execution order:

    1. Read the container's limit and real use (off: admit).
    2. Learn: close the last call's measurement once its ramp is over; its peak above the
       resident memory it started from, per resolved byte, raises the charge of every later call
       when it beats the estimate (the **learned factor**).
    3. A call waits while another call is in its first `RAMP_SECONDS`: one call builds its body
       at a time, so the next is checked against real use that shows it, and against what it
       taught.
    4. Add what is admitted but cannot show yet: the ramping call's charge (for an upload's
       check) and every upload still being read (its body grows as it arrives).
    5. Under the mark with the request's charge: admit.
    6. Over it with nothing in flight: admit with a warning (no deadlock).
    7. Over it otherwise: refuse, and poll so the waiter is re-checked when real use falls.

    Worked example, limit 536,870,912 (512 Mi), mark 456,340,275 (85%), and an estimate gone
    wrong: calls are charged 2 x, not 7.7 x. A first call at the cap (29,333,782 resolved bytes,
    charged 58,667,564) goes from 285,212,672 resident; its encode spike reaches 509,607,936
    (486 MiB). One second later the guard has learned 224,395,264 / 29,333,782 = 7.65 per
    resolved byte. A second call at the cap is now charged 224,395,264, not 58,667,564: real use
    373,293,056 (356 MiB, the first call's body alive) + 224,395,264 passes the mark, so it waits
    until the first call ends. Charged 2 x it would have gone, and the two together pass 512 Mi.

    Args:
        root: the cgroup v2 directory; ``None`` reads `CGROUP_ROOT` (looked up at build time).
        proc: this process's ``/proc`` directory; ``None`` reads `PROC_SELF` (at build time).
        mark_fraction: the share of the limit real use plus a request may reach.
        poll_seconds: how often waiters re-check while any is held back.
        ramp_seconds: how long a call counts as building its body after it is admitted.
    """

    def __init__(
        self,
        *,
        root: Path | None = None,
        proc: Path | None = None,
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
        # and each call still in its ramp as (ramp end, charge given, charge counted).
        self._in_flight: int = 0
        self._uploads_pending: int = 0
        self._ramps: list[tuple[float, int, int]] = []
        self._holding_back: bool = False
        # What calls really cost: the open measurement and the worst bytes per resolved byte seen.
        self._sample: _CallSample | None = None
        self._learned_factor: float = 0.0
        self._last: ContainerMemory | None = read_container_memory(self._root)
        self._enabled: bool = self._last is not None
        if not self._enabled:
            logger.info(
                "real-memory guard off: no cgroup v2 memory limit readable under %s; Case-file "
                "calls and uploads are bounded by the estimate total alone",
                self._root,
            )
        self._probe: _PeakProbe | None = (
            _PeakProbe(proc if proc is not None else PROC_SELF) if self._enabled else None
        )

    @property
    def enabled(self) -> bool:
        """Whether the guard reads a limit; off, it admits everything."""
        return self._enabled

    @property
    def last_reading(self) -> ContainerMemory | None:
        """The most recent reading (at build time, then at every check)."""
        return self._last

    @property
    def learned_factor(self) -> float:
        """The most memory a measured call took above where it started, per resolved byte."""
        return self._learned_factor

    def on_poll(self, waker: Callable[[], None]) -> None:
        """Call ``waker`` every `POLL_SECONDS` while a request is held back by the guard."""
        self._wakers.append(waker)

    def admits(self, charge: int, *, resolved: int | None = None) -> bool:
        """Whether a request charged ``charge`` may go now; ``resolved`` marks it a call.

        Stages in the class docstring.
        """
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
        # Stage 2 — learn from the last call, once its body is built.
        self._settle_sample(final=False)
        mark: int = int(reading.limit_bytes * self._mark_fraction)
        if resolved is not None:
            charge = self._call_charge(charge, resolved)
            # Stage 3 — one call builds its body at a time.
            if self._ramping():
                self._schedule_poll()
                return False
        # Stage 4 — what is admitted and not visible yet.
        pending: int = self._pending()
        projected: int = reading.in_use_bytes + pending + charge
        # Stage 5 — under the mark.
        if projected <= mark:
            self._note_holding_back(False, reading, pending, charge, mark)
            return True
        # Stage 6 — nothing of ours to wait for.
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
        # Stage 7 — wait, re-checked on the next give-back or poll.
        self._note_holding_back(True, reading, pending, charge, mark)
        self._schedule_poll()
        return False

    def call_admitted(self, charge: int, *, resolved: int) -> None:
        """Note a call of ``resolved`` bytes admitted with ``charge``, and start measuring it."""
        self._in_flight += 1
        ends: float = time.monotonic() + self._ramp_seconds
        self._ramps.append((ends, charge, self._call_charge(charge, resolved)))
        if self._probe is None or not self._probe.enabled:
            return
        # WHY settle first: starting resets the peak, which still holds the last call's.
        self._settle_sample(final=True)
        resident: int | None = self._probe.start()
        if resident is not None:
            self._sample = _CallSample(resolved=resolved, resident_at_start=resident, ends=ends)

    def call_ended(self, charge: int) -> None:
        """Note a resolved call charged ``charge`` gone; its ramp, if still counted, goes too."""
        self._in_flight -= 1
        for index, (_, given, _) in enumerate(self._ramps):
            if given == charge:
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

    def _call_charge(self, charge: int, resolved: int) -> int:
        """A call's charge: the estimate, or what the worst measured call cost, if more."""
        return max(charge, math.ceil(self._learned_factor * resolved))

    def _ramping(self) -> bool:
        """Whether a call admitted less than `RAMP_SECONDS` ago is still in flight."""
        now: float = time.monotonic()
        self._ramps = [ramp for ramp in self._ramps if ramp[0] > now]
        return bool(self._ramps)

    def _pending(self) -> int:
        """The charges admitted that real use cannot show yet."""
        self._ramping()
        return self._uploads_pending + sum(counted for _, _, counted in self._ramps)

    def _settle_sample(self, *, final: bool) -> None:
        """Close the open call measurement once its ramp is over (or now, when ``final``).

        The peak since the call started, less the resident bytes it started from, per resolved
        byte. Anything else that peaked in that window counts too, so it can only over-charge.
        """
        sample: _CallSample | None = self._sample
        if sample is None or self._probe is None or (not final and time.monotonic() < sample.ends):
            return
        self._sample = None
        peak: int | None = self._probe.peak()
        if peak is None or sample.resolved < LEARN_MIN_RESOLVED_BYTES:
            return
        observed: float = max(0, peak - sample.resident_at_start) / sample.resolved
        if observed > self._learned_factor:
            self._learned_factor = observed
            logger.info(
                "real-memory guard: a call of %s resolved bytes peaked %s bytes above where it "
                "started (%.2f per resolved byte); calls are charged at least that from now on",
                f"{sample.resolved:,}",
                f"{peak - sample.resident_at_start:,}",
                observed,
                extra={"container_memory_learned_factor": observed},
            )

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
