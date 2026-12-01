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
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

__all__ = ["DispatchByteBudget"]


class DispatchByteBudget:
    """Admits a resolved call's bytes only while every call in flight fits the budget, in order.

    In one line: ``async with budget.hold(n):`` holds ``n`` bytes for the block, after every call
    that asked before it has been served.

    Worked example, budget 60,000,000: calls of 18,346,668 (GDP.pdf resolved) and 30,000,000 are
    in flight, 48,346,668 held. A third call of 18,346,668 would make 66,693,336: it waits. An
    8,000,000-byte call arriving after it would fit (56,346,668), but waits behind it. When the
    30,000,000-byte call ends, 18,346,668 are held; the PDF call goes (36,693,336), then the small
    one (44,693,336).

    Args:
        max_bytes: the most bytes held at once, across every resolved call.
    """

    def __init__(self, *, max_bytes: int) -> None:
        """An empty budget of ``max_bytes``."""
        if max_bytes <= 0:
            raise ValueError("the dispatch byte budget must be positive")
        self._max_bytes: int = max_bytes
        self._held: int = 0
        # The calls waiting, oldest first: (bytes asked, the future set once they are granted).
        self._waiters: deque[tuple[int, asyncio.Future[None]]] = deque()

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

    @asynccontextmanager
    async def hold(self, nbytes: int) -> AsyncIterator[None]:
        """Hold ``nbytes`` of the budget for the ``async with`` block, waiting in line for room.

        Stages, in execution order:

        1. Refuse a hold that could never fit (more than the whole budget): it would only wait
           out its caller's deadline. The chat route refuses such a call with 413 first; this is
           the backstop.
        2. Take the bytes now if nobody is waiting and they fit; else queue behind the calls
           already waiting and sleep until a release grants them.
        3. Run the block.
        4. Give the bytes back, then grant the calls at the head of the queue that now fit.

        WHY no timeout here: the caller owns the deadline (`core/admission.py::_admitted` wraps
        the byte wait and the slot wait in one ``asyncio.timeout``); a cancellation while waiting
        leaves nothing held.

        Raises:
            ValueError: ``nbytes`` is negative or more than the whole budget; nothing is held.
        """
        # Stage 1 — a hold that can never fit.
        if nbytes < 0:
            raise ValueError("a hold must not be negative")
        if nbytes > self._max_bytes:
            raise ValueError(
                f"a hold of {nbytes:,} bytes cannot fit the dispatch budget of "
                f"{self._max_bytes:,} bytes"
            )
        # Stage 2 — take the bytes, in turn.
        await self._acquire(nbytes)
        # Stage 3 — the block runs holding them.
        try:
            yield
        finally:
            # Stage 4. INVARIANT: synchronous, so a cancellation arriving here cannot skip it.
            self._release(nbytes)

    async def _acquire(self, nbytes: int) -> None:
        """Hold ``nbytes`` now if nobody is ahead and they fit; else wait in line until granted.

        A cancellation while waiting (a client disconnect, the queue budget's timeout) leaves no
        trace: an ungranted waiter leaves the line and wakes whoever now heads it; a waiter
        granted by a release but cancelled before it ran again gives the bytes straight back.
        """
        # WHY "nobody waiting": FIFO. A call that fits must still not pass one already waiting.
        if not self._waiters and self._held + nbytes <= self._max_bytes:
            self._held += nbytes
            return
        turn: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        entry: tuple[int, asyncio.Future[None]] = (nbytes, turn)
        self._waiters.append(entry)
        try:
            await turn
        except asyncio.CancelledError:
            if turn.done() and not turn.cancelled():
                # Granted by `_grant` (its bytes counted in `_held`) before this task resumed.
                self._release(nbytes)
            else:
                # `_grant` may already have dropped it (its future was cancelled first).
                if entry in self._waiters:
                    self._waiters.remove(entry)
                # WHY: this call may have headed the line, blocking calls behind it that fit.
                self._grant()
            raise

    def _release(self, nbytes: int) -> None:
        """Give ``nbytes`` back, then let in whoever heads the line and now fits."""
        self._held -= nbytes
        self._grant()

    def _grant(self) -> None:
        """Grant the waiting calls in order, from the head, while the next one fits."""
        while self._waiters:
            nbytes, turn = self._waiters[0]
            if turn.done():
                # WHY: a cancelled waiter's future is cancelled at once, but it leaves the line
                # only when its task runs again; it must not block the line or be granted.
                self._waiters.popleft()
                continue
            if self._held + nbytes > self._max_bytes:
                return
            self._waiters.popleft()
            self._held += nbytes
            turn.set_result(None)
