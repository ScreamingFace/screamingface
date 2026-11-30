"""The byte gate in front of the Case file upload: uploads in flight share one memory budget.

FEATURE: Case files by blob reference (OME-1970, PR 4). One upload of the largest file holds
about 40 MB while it is read, encoded and decoded (`core/blob_limits.py`); a review of #2067
measured four at once at 160 MB, in a 512 Mi pod. The route reserves an upload's peak here
before it reads a byte, and gives the reservation back when it is done.

INVARIANT: the bytes reserved never pass ``max_bytes``. Every reservation is given back on every
exit (stored, refused, timed out, disconnected or cancelled), synchronously, so no await can
lose it.
WHY not FIFO: a small upload that fits beside the largest one goes ahead rather than queueing
behind a larger one that is waiting. A large one can then wait the whole bounded time and get
the retryable refusal, which the Engine retries (PR 8); the budget still holds either way.
WHY no lock: the gate lives on one event loop, and check-then-reserve runs with no await between
them, so the pair is one step.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from .errors import AigwError


class UploadGateBusy(AigwError):
    """The in-flight budget stayed full for the whole bounded wait; the route answers 503."""

    def __init__(self) -> None:
        super().__init__("the gateway is reading as many uploads as its memory budget allows")


class UploadByteGate:
    """Admits an upload only while the bytes reserved by every upload in flight fit the budget.

    In one line: ``async with gate.reserve(n):`` holds ``n`` bytes of the budget for the block,
    waiting up to ``wait_seconds`` for room first.

    Worked example, budget 60,000,000: a largest upload reserves 40,565,536; a 1,000,000-byte
    file (2,765,536) fits beside it; a second largest upload waits until the first gives its
    reservation back, or is refused after ``wait_seconds``.

    Args:
        max_bytes: the most bytes reserved at once, across every upload.
        wait_seconds: how long one upload waits for room before ``UploadGateBusy``.
    """

    def __init__(self, *, max_bytes: int, wait_seconds: float) -> None:
        if max_bytes <= 0:
            raise ValueError("the upload gate's byte budget must be positive")
        if wait_seconds < 0:
            raise ValueError("the upload gate's wait must not be negative")
        self._max_bytes: int = max_bytes
        self._wait_seconds: float = wait_seconds
        self._held: int = 0
        # One future per upload waiting for room; every give-back wakes them all to re-check.
        self._waiters: set[asyncio.Future[None]] = set()

    @property
    def held_bytes(self) -> int:
        """The bytes reserved right now by uploads in flight."""
        return self._held

    @property
    def max_bytes(self) -> int:
        """The byte budget this gate was built with."""
        return self._max_bytes

    @asynccontextmanager
    async def reserve(self, nbytes: int) -> AsyncIterator[None]:
        """Hold ``nbytes`` of the budget for the ``async with`` block, waiting briefly for room.

        Raises:
            UploadGateBusy: no room came back within ``wait_seconds``; nothing is held.
            ValueError: ``nbytes`` is more than the whole budget (settings refuse that).
        """
        if nbytes > self._max_bytes:
            raise ValueError(
                f"a reservation of {nbytes:,} bytes cannot fit the upload budget of "
                f"{self._max_bytes:,} bytes"
            )
        await self._acquire(nbytes)
        try:
            yield
        finally:
            # INVARIANT: synchronous, so a cancellation arriving here cannot skip it.
            self._held -= nbytes
            self._wake_waiters()

    async def _acquire(self, nbytes: int) -> None:
        """Wait until ``nbytes`` fit, then hold them; refuse once the wait runs out."""
        loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
        deadline: float = loop.time() + self._wait_seconds
        while self._held + nbytes > self._max_bytes:
            remaining: float = deadline - loop.time()
            if remaining <= 0:
                raise UploadGateBusy()
            room: asyncio.Future[None] = loop.create_future()
            self._waiters.add(room)
            try:
                # WHY `asyncio.wait`: it returns at the timeout instead of raising, and never
                # cancels `room`; the loop then re-checks the budget and the deadline.
                await asyncio.wait({room}, timeout=remaining)
            finally:
                self._waiters.discard(room)
        # No await between the check above and this line: the pair is one step on the loop.
        self._held += nbytes

    def _wake_waiters(self) -> None:
        """Wake every waiting upload to re-check the budget."""
        for room in self._waiters:
            if not room.done():
                room.set_result(None)
        self._waiters.clear()


__all__ = ["UploadByteGate", "UploadGateBusy"]
