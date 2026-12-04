"""The guard on the pod's real memory: Case-file calls and uploads wait while it is near the limit.

FEATURE: OME-2004, PR 4. The gateway charges Case-file work against one memory total
(`core/blob_memory.py`) in ESTIMATED bytes, measured once: a resolved call 7.7 x its resolved
size, an upload 2.7 x its size + 65,536. Nothing there looks at the memory the kernel counts, so
a wrong estimate (LiteLLM copying the body once more, the total set for a 2 Gi pod running at
512 Mi, the rest of the gateway growing) admits work the pod cannot hold, and it is OOM-killed.
This module reads the container's real memory from its cgroup v2 files and holds a request back
while that real use, plus what the gateway admitted that cannot show yet, plus the request's own
charge, would pass the **high-water mark** (`HIGH_WATER_FRACTION` of the container's limit).

A call cannot show in real use until it has its provider slot and has built its body, so its
charge counts on top of real use from its admission until `RAMP_SECONDS` after its slot.
A call's own charge can be wrong too, and its encode spike lasts milliseconds inside synchronous
code, where no reading of real use can catch it. So the guard also measures each call of 10 MB or
more: this process's peak resident memory (``/proc/self/status`` ``VmHWM``, reset when the call
gets its slot) above where the call started, per resolved byte, read when its ramp is over or it
ends. The worst seen becomes the **learned factor**, and every later call is charged at least
that. Calls of 10 MB or more are admitted one at a time: the next waits until the one before has
had its slot for `RAMP_SECONDS` (or has ended), so it is checked against real use that shows that
call and against what it taught. Smaller calls are never held for this. Measured on 2 Dec 2026
with the estimate set to 2 x instead of 7.7 x (arm64 Docker, a stub provider), the gateway's image
at 512 Mi was OOM-killed without this and was not with it (the ledger).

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
AIDEV-NOTE: the limit is read with `container_limits.read_memory_limit_bytes`, from the directory
of `container_limits.CGROUP_V2_MEMORY_MAX_PATH`, so one parser and one path (one test knob)
serve both the startup sizing (PR 3) and this guard, which reads it again on every check.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import container_limits

__all__ = [
    "HIGH_WATER_FRACTION",
    "LEARN_MIN_RESOLVED_BYTES",
    "POLL_SECONDS",
    "PROC_SELF",
    "RAMP_SECONDS",
    "ContainerMemory",
    "GuardedCall",
    "RealMemoryGuard",
    "read_container_memory",
]

logger = logging.getLogger(__name__)

#: The smallest call the guard learns a charge from, and the smallest it admits one at a time.
#: WHY 10,000,000: a call's peak above where it started also holds whatever else grew in that
#: second (the first call's lazy imports, an inline call's body), which would read as a huge
#: factor on a small call. 10,000,000 bytes resolved at 7.7 x is 73 MiB of real peak, so ~30 MiB of
#: such noise moves the learned factor by about 3, not by hundreds; noise only ever over-charges.
#: WHY the same size for the ramp: the ramp exists so the next call meets what the last one
#: taught; a smaller call teaches nothing, and its charge (under 77,000,000) is small against the
#: 15% margin, so holding it back would only cost throughput (review of #2231).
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
#: How long a call's charge still counts on top of real use after it gets its provider slot.
#: WHY 1 s: the call builds its body once it has its slot, so neither real use nor its measured
#: peak shows it before then; the next call of 10 MB or more waits that long, then is checked
#: against both. Measured 2 Dec 2026 (same setup): a call at the cap reached its plateau in real
#: use 0.15-0.2 s after it was sent. 1 s is five times that. Cost: calls of 10 MB or more start at
#: most one per second; at ~20 s per call that still allows ~20 in flight, more than the 7 calls
#: at the cap the 2 Gi pod's byte budget holds.
RAMP_SECONDS: float = 1.0

# The cgroup v2 files read besides memory.max, and the memory.stat fields subtracted as reclaimable.
_USAGE_FILE: str = "memory.current"
_STAT_FILE: str = "memory.stat"
_RECLAIMABLE_FIELDS: tuple[str, ...] = ("active_file", "inactive_file", "slab_reclaimable")
# The /proc/self files the peak probe reads: writing 5 to clear_refs resets VmHWM to VmRSS
# (https://docs.kernel.org/filesystems/proc.html, "clear_refs" and "VmHWM").
_CLEAR_REFS_FILE: str = "clear_refs"
_RESET_PEAK: str = "5"
_STATUS_FILE: str = "status"
_RESIDENT_FIELD: str = "VmRSS"
_PEAK_FIELD: str = "VmHWM"
# The two pools the guard checks, as its holding-back log lines name them.
_CALLS: str = "Case-file calls"
_UPLOADS: str = "uploads"


@dataclass(frozen=True, slots=True)
class ContainerMemory:
    """One reading of the container's memory: its hard limit and what reclaim cannot free."""

    limit_bytes: int
    in_use_bytes: int


def read_container_memory(root: Path, *, warn_on_clamp: bool = True) -> ContainerMemory | None:
    """Read the container's limit and real (non-reclaimable) use from its cgroup v2 files.

    e.g. ``memory.max`` 536870912, ``memory.current`` 362,807,296 of which ``active_file`` +
    ``inactive_file`` 99,614,720 and ``slab_reclaimable`` 1,048,576 → in use 262,144,000.

    Returns ``None`` when there is no limit to guard (``max``, ``0``, anything but a positive
    whole number: the same rules as the startup sizing) or the files are missing or not what
    cgroup v2 writes (a cgroup v1 host, a mac in development).
    ``warn_on_clamp`` is passed to `container_limits.read_memory_limit_bytes`.
    """
    limit: int | None = container_limits.read_memory_limit_bytes(
        root / container_limits.CGROUP_V2_MEMORY_MAX_PATH.name, warn_on_clamp=warn_on_clamp
    )
    if limit is None:
        return None
    try:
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
    """One call being measured: its resolved size and the resident bytes when it got its slot."""

    resolved: int
    resident_at_start: int


@dataclass(eq=False, slots=True)
class GuardedCall:
    """One resolved call as the guard sees it, from its admission to its end.

    ``charge``: its estimate (7.7 x ``resolved``). ``counted``: what it counts on top of real use
    while it cannot show there, the estimate or the learned factor if more, set at admission.
    ``shows_at``: when its body shows in real use (its slot + `RAMP_SECONDS`, monotonic time);
    ``None`` until it has its slot. WHY ``eq=False``: two calls of one size are still two calls,
    so the guard finds and drops each by identity.
    """

    resolved: int
    charge: int
    counted: int = 0
    shows_at: float | None = None


class RealMemoryGuard:
    """Holds a Case-file call or upload back while real memory plus its charge would pass the mark.

    In one line, for a call: ``call_waits_for_ramp`` then ``admits`` in the same synchronous step
    as the pool's own check, ``call_admitted`` when it is held, ``call_building`` once it has its
    provider slot, ``call_ended`` on every exit. For an upload: ``admits``, ``upload_admitted``,
    ``upload_ended``.

    Stages for a call, in execution order:

    1. Ramp (`call_waits_for_ramp`): a call of 10 MB or more waits while the last such call is
       still being measured (admitted, and not yet `RAMP_SECONDS` past its slot or ended). The
       wait is not "short of memory", so uploads do not wait behind it; the ramp's timer wakes it.
    2. Read the container's limit and real use (off: admit).
    3. Its charge: the estimate, or the learned factor x its resolved size if more.
    4. Add what is admitted but cannot show yet: every call from admission until `RAMP_SECONDS`
       after its slot, and every upload still being read (its body grows as it arrives).
    5. Under the mark with the request's charge: admit.
    6. Over it with nothing in flight: admit, and warn once the pool has really held it
       (no deadlock).
    7. Over it otherwise: refuse, and poll so the waiter is re-checked when real use falls.
    8. Once it has its slot (`call_building`): start its ramp; a call of 10 MB or more also
       resets this process's peak. When the ramp's timer fires, or the call ends first, its peak
       above the resident memory it started from, per resolved byte, raises the charge of every
       later call when it beats the estimate (the **learned factor**), and stage 1 lets the next
       call go.

    Worked example, limit 536,870,912 (512 Mi), mark 456,340,275 (85%), and an estimate gone
    wrong: calls are charged 2 x, not 7.7 x. A first call at the cap (29,333,782 resolved bytes,
    charged 58,667,564) gets its slot at 285,212,672 resident; its encode spike reaches
    99,734,859 above that. One second later the guard has learned 99,734,859 / 29,333,782 = 3.40
    per resolved byte (the 2 Dec Docker runs measured 2.92-3.65). A second call at the cap is now
    charged 99,734,859, not 58,667,564: real use 373,293,056 (356 MiB, the first call's body
    alive) + 99,734,859 = 473,027,915 passes the mark, so it waits until the first call ends.
    Charged 2 x (431,960,620) it would have gone beside the first, as in the ledger's case B,
    where that OOM-killed the 512 Mi image. At the default 7.7 x, learning never raises a charge.

    Args:
        root: the cgroup v2 directory; ``None`` reads the directory of
            `container_limits.CGROUP_V2_MEMORY_MAX_PATH` (looked up at build time).
        proc: this process's ``/proc`` directory; ``None`` reads `PROC_SELF` (at build time).
        mark_fraction: the share of the limit real use plus a request may reach.
        poll_seconds: how often waiters re-check while any is held back.
        ramp_seconds: how long a call counts as building its body after it gets its slot.
        read_container: ``False`` builds the guard off without reading anything: an embedded
            gateway (the Client SDK's local runtime) shares its container with other services,
            so the container's memory is not the gateway's to guard (`main.create_app`).
    """

    def __init__(
        self,
        *,
        root: Path | None = None,
        proc: Path | None = None,
        mark_fraction: float = HIGH_WATER_FRACTION,
        poll_seconds: float = POLL_SECONDS,
        ramp_seconds: float = RAMP_SECONDS,
        read_container: bool = True,
    ) -> None:
        """A guard on ``root``'s cgroup files; off (logged once) when they hold no limit."""
        if not 0 < mark_fraction <= 1:
            raise ValueError("the high-water mark is a share of the limit, in (0, 1]")
        self._root: Path = (
            root if root is not None else container_limits.CGROUP_V2_MEMORY_MAX_PATH.parent
        )
        self._mark_fraction: float = mark_fraction
        self._poll_seconds: float = poll_seconds
        self._ramp_seconds: float = ramp_seconds
        self._wakers: list[Callable[[], None]] = []
        self._poll: asyncio.TimerHandle | None = None
        # What is in flight: how many requests the guard admitted, the uploads' reservations, and
        # every call admitted and not yet ended.
        self._in_flight: int = 0
        self._uploads_pending: int = 0
        self._calls: list[GuardedCall] = []
        # Whether each pool is being held back right now, for its start/stop log lines.
        self._holding_back: dict[str, bool] = {_CALLS: False, _UPLOADS: False}
        # A request admitted over the mark with nothing in flight: its warning's numbers, logged
        # only once its pool has really held it (the pool's own check runs after this one).
        self._over_mark: dict[str, int] | None = None
        # The ramp: the call of 10 MB or more being measured, the timer that ends its ramp, and
        # whether a call waiting for it has been logged.
        self._measuring: GuardedCall | None = None
        self._ramp_timer: asyncio.TimerHandle | None = None
        self._ramp_wait_logged: bool = False
        # What calls really cost: the open measurement and the worst bytes per resolved byte seen.
        self._sample: _CallSample | None = None
        self._learned_factor: float = 0.0
        self._last: ContainerMemory | None = (
            read_container_memory(self._root) if read_container else None
        )
        self._enabled: bool = self._last is not None
        if not read_container:
            logger.info(
                "real-memory guard off: an embedded gateway does not read its shared container's "
                "memory; Case-file calls and uploads are bounded by the estimate total alone"
            )
        elif not self._enabled:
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
        """Call ``waker`` on every poll while a request is held back, and when a ramp ends."""
        self._wakers.append(waker)

    def call_waits_for_ramp(self, resolved: int) -> bool:
        """Whether a call of ``resolved`` bytes must wait for the last large call's ramp (stage 1).

        Only a call of `LEARN_MIN_RESOLVED_BYTES` or more waits, and only while the guard is on.
        No poll: the ramp's timer, or the measured call's end, wakes it.
        """
        if not self._enabled or resolved < LEARN_MIN_RESOLVED_BYTES:
            return False
        measuring: GuardedCall | None = self._measuring
        if measuring is None:
            return False
        if not self._ramp_wait_logged:
            self._ramp_wait_logged = True
            logger.info(
                "real-memory guard: a call of %s resolved bytes waits for the call of %s before "
                "it (%s) to finish its %.1f s ramp",
                f"{resolved:,}",
                f"{measuring.resolved:,}",
                "building its body" if measuring.shows_at is not None else "waiting for its slot",
                self._ramp_seconds,
                extra={
                    "container_memory_ramp_waiting_resolved_bytes": resolved,
                    "container_memory_ramp_measuring_resolved_bytes": measuring.resolved,
                },
            )
        return True

    def admits(self, charge: int, *, resolved: int | None = None) -> bool:
        """Whether a request charged ``charge`` fits real memory now; ``resolved`` marks a call.

        Stages 2-7 in the class docstring.
        """
        self._over_mark = None
        # Stage 2 — read.
        if not self._enabled:
            return True
        # WHY no clamp warning: this runs on every check; the build-time read above warned once.
        reading: ContainerMemory | None = read_container_memory(self._root, warn_on_clamp=False)
        if reading is None:
            self._enabled = False
            logger.warning(
                "real-memory guard off: the cgroup v2 files under %s stopped reading", self._root
            )
            return True
        self._last = reading
        mark: int = int(reading.limit_bytes * self._mark_fraction)
        pool: str = _UPLOADS
        if resolved is not None:
            pool = _CALLS
            # Stage 3 — what the call really costs, if a measured call taught more.
            charge = self._call_charge(charge, resolved)
        # Stage 4 — what is admitted and not visible yet.
        pending: int = self._pending()
        projected: int = reading.in_use_bytes + pending + charge
        # Stage 5 — under the mark.
        if projected <= mark:
            self._note_holding_back(pool, False, reading, pending, charge, mark)
            return True
        # Stage 6 — nothing of ours to wait for; warned in `_admitted_over_mark` once held.
        if self._in_flight == 0:
            self._note_holding_back(pool, False, reading, pending, charge, mark)
            self._over_mark = _fields(reading, pending, charge, mark)
            return True
        # Stage 7 — wait, re-checked on the next give-back or poll.
        self._note_holding_back(pool, True, reading, pending, charge, mark)
        self._schedule_poll()
        return False

    def call_admitted(self, call: GuardedCall) -> None:
        """Note ``call`` admitted: it counts on top of real use until it shows; ramp a large one."""
        self._admitted_over_mark()
        self._in_flight += 1
        call.counted = self._call_charge(call.charge, call.resolved)
        self._calls.append(call)
        if self._enabled and call.resolved >= LEARN_MIN_RESOLVED_BYTES:
            # INVARIANT: at most one: stage 1 holds every other large call until this one is done.
            self._measuring = call
            self._ramp_wait_logged = False

    def call_building(self, call: GuardedCall) -> None:
        """Note ``call`` has its provider slot and builds its body now: start its ramp (stage 8).

        The call still counts on top of real use for `RAMP_SECONDS`. A call being measured also
        resets this process's peak here, and a timer ends its ramp: it reads the peak and wakes
        the next large call. A second note for the same call does nothing.
        """
        if call.shows_at is not None:
            return
        call.shows_at = time.monotonic() + self._ramp_seconds
        if call is not self._measuring:
            return
        probe: _PeakProbe | None = self._probe
        if probe is not None and probe.enabled:
            # WHY settle first: starting resets the peak, which may still hold an earlier call's.
            self._settle_sample()
            resident: int | None = probe.start()
            if resident is not None:
                self._sample = _CallSample(resolved=call.resolved, resident_at_start=resident)
        try:
            loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
        except RuntimeError:
            # WHY: no loop, no waiters (they all await on the loop); the call's end closes it.
            return
        if self._ramp_timer is not None:
            self._ramp_timer.cancel()
        self._ramp_timer = loop.call_later(self._ramp_seconds, self._ramp_over)

    def call_ended(self, call: GuardedCall) -> None:
        """Note ``call`` gone; if it was being measured, read its peak now and end its ramp."""
        self._in_flight -= 1
        if call in self._calls:
            self._calls.remove(call)
        if call is self._measuring:
            # WHY no wake: the pool that ends a call re-checks its own line right after this.
            self._end_measuring()

    def upload_admitted(self, nbytes: int) -> None:
        """Note an upload reserving ``nbytes``; it counts on top of real use until it ends."""
        self._admitted_over_mark()
        self._in_flight += 1
        self._uploads_pending += nbytes

    def upload_ended(self, nbytes: int) -> None:
        """Note an upload reserving ``nbytes`` gone."""
        self._in_flight -= 1
        self._uploads_pending -= nbytes

    def _call_charge(self, charge: int, resolved: int) -> int:
        """A call's charge: the estimate, or what the worst measured call cost, if more."""
        return max(charge, math.ceil(self._learned_factor * resolved))

    def _pending(self) -> int:
        """The charges admitted that real use cannot show yet (stage 4)."""
        now: float = time.monotonic()
        calls: int = sum(
            call.counted for call in self._calls if call.shows_at is None or call.shows_at > now
        )
        return self._uploads_pending + calls

    def _ramp_over(self) -> None:
        """The measured call's ramp is over: read its peak, and wake the next large call."""
        self._ramp_timer = None
        self._end_measuring()
        self._wake_all()

    def _end_measuring(self) -> None:
        """Close the measured call's sample and let stage 1 admit the next large call."""
        if self._ramp_timer is not None:
            self._ramp_timer.cancel()
            self._ramp_timer = None
        self._settle_sample()
        self._measuring = None

    def _settle_sample(self) -> None:
        """Close the open call measurement, if any, and learn from it.

        The peak since the call got its slot, less the resident bytes it started from, per
        resolved byte. Anything else that peaked in that window counts too, so it can only
        over-charge. WHY closed at the ramp's end or the call's end, never later: a peak after
        that is not this call's (review of #2231: a 300 MB rise a second after a call ended read
        as a factor of 30).
        """
        sample: _CallSample | None = self._sample
        probe: _PeakProbe | None = self._probe
        if sample is None or probe is None:
            return
        self._sample = None
        peak: int | None = probe.peak()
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

    def _admitted_over_mark(self) -> None:
        """Warn about a request admitted over the mark with nothing in flight (stage 6).

        WHY here and not in `admits`: the pool's own estimate check runs after the guard's and
        can still refuse; only a request really held is worth the warning.
        """
        fields: dict[str, int] | None = self._over_mark
        self._over_mark = None
        if fields is None:
            return
        logger.warning(
            "real-memory guard: admitted with nothing in flight although real use %s + "
            "charge %s passes the mark %s of the %s limit",
            f"{fields['container_memory_in_use_bytes']:,}",
            f"{fields['container_memory_charge_bytes']:,}",
            f"{fields['container_memory_mark_bytes']:,}",
            f"{fields['container_memory_limit_bytes']:,}",
            extra=fields,
        )

    def _note_holding_back(
        self,
        pool: str,
        holding: bool,
        reading: ContainerMemory,
        pending: int,
        charge: int,
        mark: int,
    ) -> None:
        """Log when the guard starts and stops holding ``pool`` back, with on-call's numbers.

        WHY one state per pool: with one for both, an upload held back and a call admitted beside
        it flipped the line several times a second (review of #2231).
        """
        if holding == self._holding_back[pool]:
            return
        self._holding_back[pool] = holding
        logger.info(
            "real-memory guard %s: real use %s + pending %s + charge %s against the mark %s of "
            "the %s limit",
            f"holding {pool} back" if holding else f"admitting {pool} again",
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
        """The poll: re-check every pool's waiters against real memory."""
        self._poll = None
        self._wake_all()

    def _wake_all(self) -> None:
        """Wake every pool's waiters to re-check."""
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
