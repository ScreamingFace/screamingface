"""The byte budget in front of the upstream slot: resolved reference calls share one memory budget.

FEATURE: Case files by blob reference (OME-1970, PR 6). A chat call that names its Case files by
blob reference is a few KB until its upstream slot swaps each reference for the stored file's
``data:`` URI (`core/blob_refs.py::RunFiles.inline`); from then until the provider answers it
holds a provider request of up to 30,000,000 bytes (its **resolved size**), and LiteLLM's copies
of it. Prod runs 50 OpenRouter slots per pod, so the slots do not bound that memory; this budget
does. Each such call holds its resolved size here, taken before its slot (decision 6), for its
whole dispatch.

INVARIANT: the bytes held never pass ``max_bytes``. Every hold is given back on every exit
(answered, failed, timed out, disconnected, cancelled while waiting or just after being granted),
synchronously, so no await can lose it.
WHY FIFO (unlike the upload gate): a 30,000,000-byte call must not be starved by a steady stream
of 1 MB calls that each fit beside the calls in flight. The upload gate can let small uploads
pass because a starved upload gets a 503 in 10 s and the Engine retries; a starved model call
would sit out its whole queue budget (1800 s in prod) and then fail.
WHY no lock: the budget lives on one event loop, and every check-then-take runs with no await
between them, so the pair is one step.
FEATURE (review of #2164): given the gateway's one memory total (`core/blob_memory.py`), a call
also needs room there for 7.7 x its resolved size (`dispatch_memory_bytes`), the file store gives
way to it (drops old files it does not name), and while it waits at the head of the line, uploads
wait behind it. Without the total (``memory=None``) only ``max_bytes`` bounds it, as before.
FEATURE (OME-2004, PR 4): given the real-memory guard (`core/container_usage.py`), a call also
needs the pod's real memory plus its 7.7 x charge to stay under the guard's high-water mark. Short
of it, the call waits in the same FIFO line (uploads behind it) and is re-checked on every
give-back and on the guard's poll. A call of 10 MB or more also waits its turn while the last such
call is still being measured (the guard's ramp); uploads do not wait behind that. The hold hands
its caller a ``building`` hook to call once the call has its provider slot: until then, and for
the guard's ramp after it, the call's charge counts on top of real use (review of #2231). Without
the guard (``guard=None``) nothing changes.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Callable, Hashable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from functools import partial

from .blob_limits import DISPATCH_MEMORY_FACTOR, dispatch_memory_bytes
from .blob_memory import BlobMemoryBudget
from .container_usage import GuardedCall, RealMemoryGuard

__all__ = ["DispatchByteBudget", "DispatchHold"]

# What a call that does not fit is short of (`DispatchByteBudget._try_take`).
_SHORT_OF_BYTES: str = "max_bytes"
_SHORT_OF_MEMORY: str = "memory"
_SHORT_OF_REAL_MEMORY: str = "real memory"
_SHORT_OF_RAMP: str = "ramp"
# The shortfalls uploads wait behind (`BlobMemoryBudget.call_waiting`): memory, not bytes or turn.
_SHORT_OF_ANY_MEMORY: frozenset[str] = frozenset({_SHORT_OF_MEMORY, _SHORT_OF_REAL_MEMORY})


def _no_guard() -> None:
    """The ``building`` hook of a hold with no real-memory guard: nothing to note."""


@dataclass(frozen=True, slots=True)
class DispatchHold:
    """What one reference call asks of the byte budget, from the chat route down to admission.

    ``nbytes``: its resolved size. ``keep``: its own files' store keys, which the store must not
    drop to make room for it. ``release_with``: the exit stack the hold is entered on, so its
    owner (the chat route) gives the bytes back only once the call's failure, if any, has become
    the gateway's own error and the provider's exception, which still holds the resolved body, is
    gone (review of #2164); ``None`` gives them back when the dispatch ends.
    """

    nbytes: int
    keep: frozenset[Hashable] = frozenset()
    release_with: AsyncExitStack | None = None


class DispatchByteBudget:
    """Admits a resolved call's bytes only while every call in flight fits the budget, in order.

    In one line: ``async with budget.hold(n) as building:`` holds ``n`` bytes for the block, after
    every call that asked before it has been served; ``building()`` once the call has its slot.

    Worked example, budget 60,000,000: calls of 18,346,668 (GDP.pdf resolved) and 30,000,000 are
    in flight, 48,346,668 held. A third call of 18,346,668 would make 66,693,336: it waits. An
    8,000,000-byte call arriving after it would fit (56,346,668), but waits behind it. When the
    30,000,000-byte call ends, 18,346,668 are held; the PDF call goes (36,693,336), then the small
    one (44,693,336).

    With the memory total, the head must also fit there (after the store gives way), at 7.7 x its
    resolved size. Total 262,000,000, the store holding only a cap call's two files (29,330,000):
    the call (29,333,782 resolved, 225,870,122 of memory) runs, 255,200,122 held. A 4,000,000-byte
    call behind it fits ``max_bytes`` (33,333,782 of 40,000,000) but not the total (30,800,000
    asked, 6,799,878 left; the running call's files are leased, so the store cannot drop them):
    it waits until the first call ends.

    Args:
        max_bytes: the most resolved bytes held at once, across every resolved call.
        memory: the gateway's one memory total for Case files; ``None`` keeps only ``max_bytes``.
        guard: the pod's real-memory guard; ``None`` admits on the estimates alone.
    """

    def __init__(
        self,
        *,
        max_bytes: int,
        memory: BlobMemoryBudget | None = None,
        guard: RealMemoryGuard | None = None,
    ) -> None:
        """An empty budget of ``max_bytes``, drawing from ``memory`` and checking ``guard`` too."""
        if max_bytes <= 0:
            raise ValueError("the dispatch byte budget must be positive")
        self._max_bytes: int = max_bytes
        self._held: int = 0
        self._memory: BlobMemoryBudget | None = memory
        # The calls waiting, oldest first: (bytes asked, files to keep, the guard's record of the
        # call or None, the future set once they are granted).
        self._waiters: deque[
            tuple[int, frozenset[Hashable], GuardedCall | None, asyncio.Future[None]]
        ] = deque()
        if memory is not None:
            memory.on_room(self._grant)
        self._guard: RealMemoryGuard | None = guard
        if guard is not None:
            guard.on_poll(self._grant)

    @property
    def held_bytes(self) -> int:
        """The bytes held right now by calls granted their hold."""
        return self._held

    @property
    def max_bytes(self) -> int:
        """The byte budget this was built with."""
        return self._max_bytes

    @property
    def waiting(self) -> int:
        """How many calls are queued for bytes right now."""
        return len(self._waiters)

    @property
    def largest_hold(self) -> int:
        """The largest resolved size that can ever be held: ``max_bytes``, or less with a total.

        e.g. ``max_bytes`` 40,000,000 and a total of 262,000,000 → 34,025,974 (its 7.7 x rounds up
        to exactly 262,000,000); with no total, 40,000,000.
        """
        if self._memory is None:
            return self._max_bytes
        largest: int = min(self._max_bytes, int(self._memory.max_bytes / DISPATCH_MEMORY_FACTOR))
        while largest > 0 and dispatch_memory_bytes(largest) > self._memory.max_bytes:
            largest -= 1
        return largest

    @asynccontextmanager
    async def hold(
        self, nbytes: int, *, keep: frozenset[Hashable] = frozenset()
    ) -> AsyncIterator[Callable[[], None]]:
        """Hold ``nbytes`` of the budget for the ``async with`` block, waiting in line for room.

        The block gets ``building``: call it once the call has its provider slot and builds its
        body (`core/admission.py::_admitted`), so the guard starts its ramp there, not here.

        Stages, in execution order:

        1. Refuse a hold that could never fit (more than `largest_hold`): it would only wait out
           its caller's deadline. The chat route refuses such a call with 413 first; this is the
           backstop.
        2. Take the bytes now if nobody is waiting and they fit (with a memory total: there too,
           the store dropping files not in ``keep`` if that is enough); else queue behind the
           calls already waiting and sleep until a release grants them.
        3. Run the block, handing it the ``building`` hook.
        4. Give the bytes back (and the memory), then grant the calls at the head of the queue
           that now fit.

        WHY no timeout here: the caller owns the deadline (`core/admission.py::_admitted` wraps
        the byte wait and the slot wait in one ``asyncio.timeout``); a cancellation while waiting
        leaves nothing held.

        Raises:
            ValueError: ``nbytes`` is negative or more than the whole budget; nothing is held.
        """
        # Stage 1 — a hold that can never fit.
        if nbytes < 0:
            raise ValueError("a hold must not be negative")
        if nbytes > self.largest_hold:
            raise ValueError(
                f"a hold of {nbytes:,} bytes cannot fit the dispatch budget of "
                f"{self.largest_hold:,} bytes"
            )
        # Stage 2 — take the bytes, in turn.
        guard: RealMemoryGuard | None = self._guard
        call: GuardedCall | None = (
            None
            if guard is None
            else GuardedCall(resolved=nbytes, charge=dispatch_memory_bytes(nbytes))
        )
        await self._acquire(nbytes, keep, call)
        # Stage 3 — the block runs holding them.
        building: Callable[[], None] = (
            _no_guard if guard is None or call is None else partial(guard.call_building, call)
        )
        try:
            yield building
        finally:
            # Stage 4. INVARIANT: synchronous, so a cancellation arriving here cannot skip it.
            self._release(nbytes, call)

    async def _acquire(
        self, nbytes: int, keep: frozenset[Hashable], call: GuardedCall | None
    ) -> None:
        """Hold ``nbytes`` now if nobody is ahead and they fit; else wait in line until granted.

        A cancellation while waiting (a client disconnect, the queue budget's timeout) leaves no
        trace: an ungranted waiter leaves the line and wakes whoever now heads it; a waiter
        granted by a release but cancelled before it ran again gives the bytes straight back.
        """
        # WHY "nobody waiting": FIFO. A call that fits must still not pass one already waiting.
        if not self._waiters:
            short: str | None = self._try_take(nbytes, keep, call)
            if short is None:
                return
            # This call now heads the line; uploads wait behind it if memory is what it lacks.
            self._note_head_waiting(short in _SHORT_OF_ANY_MEMORY)
        turn: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        entry: tuple[int, frozenset[Hashable], GuardedCall | None, asyncio.Future[None]] = (
            nbytes,
            keep,
            call,
            turn,
        )
        self._waiters.append(entry)
        try:
            await turn
        except asyncio.CancelledError:
            if turn.done() and not turn.cancelled():
                # Granted by `_grant` (its bytes counted in `_held`) before this task resumed.
                self._release(nbytes, call)
            else:
                # `_grant` may already have dropped it (its future was cancelled first).
                if entry in self._waiters:
                    self._waiters.remove(entry)
                # WHY: this call may have headed the line, blocking calls behind it that fit.
                self._grant()
            raise

    def _try_take(
        self, nbytes: int, keep: frozenset[Hashable], call: GuardedCall | None
    ) -> str | None:
        """Take ``nbytes`` (and their memory) if they fit everything: ``None``; else take nothing.

        Returns what the call is short of when it does not fit: ``max_bytes``, its turn behind the
        guard's ramp, the pod's real memory, or the memory total (only for the last two do
        uploads wait behind it, `BlobMemoryBudget.call_waiting`).
        WHY the guard before the total: the total may make the store drop files for this call,
        which must not happen for a call that then waits anyway.
        WHY the ramp is its own reason: a call waiting its turn is not short of memory, and
        uploads held behind it would starve far under the mark (review of #2231).
        """
        if self._held + nbytes > self._max_bytes:
            return _SHORT_OF_BYTES
        charge: int = dispatch_memory_bytes(nbytes)
        guard: RealMemoryGuard | None = self._guard
        if guard is not None:
            if guard.call_waits_for_ramp(nbytes):
                return _SHORT_OF_RAMP
            if not guard.admits(charge, resolved=nbytes):
                return _SHORT_OF_REAL_MEMORY
        memory: BlobMemoryBudget | None = self._memory
        if memory is not None and not memory.take_giving_way(charge, keep):
            return _SHORT_OF_MEMORY
        self._held += nbytes
        if guard is not None and call is not None:
            guard.call_admitted(call)
        return None

    def _note_head_waiting(self, short_of_memory: bool) -> None:
        """Tell the memory total whether the head of the line waits for room there."""
        if self._memory is not None:
            self._memory.set_call_waiting(short_of_memory)

    def _release(self, nbytes: int, call: GuardedCall | None) -> None:
        """Give ``nbytes`` (and their memory) back, then let in whoever heads the line and fits."""
        self._held -= nbytes
        if self._guard is not None and call is not None:
            self._guard.call_ended(call)
        if self._memory is not None:
            self._memory.give(dispatch_memory_bytes(nbytes))
        self._grant()

    def _grant(self) -> None:
        """Grant the waiting calls in order, from the head, while the next one fits.

        WHY the head's state is noted once, at the end: noting "not waiting" then "waiting" again
        for the same head would wake the uploads, whose wake runs this again, every loop turn.
        """
        short: str | None = None
        while self._waiters:
            nbytes, keep, call, turn = self._waiters[0]
            if turn.done():
                # WHY: a cancelled waiter's future is cancelled at once, but it leaves the line
                # only when its task runs again; it must not block the line or be granted.
                self._waiters.popleft()
                continue
            short = self._try_take(nbytes, keep, call)
            if short is not None:
                break
            self._waiters.popleft()
            turn.set_result(None)
        self._note_head_waiting(short in _SHORT_OF_ANY_MEMORY)
