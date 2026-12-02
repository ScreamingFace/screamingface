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
FEATURE (OME-1970, PR 6, review of #2164): given the gateway's one memory total
(`core/blob_memory.py`), a reservation also takes its bytes there, and waits while the total has
no room or a resolved call heads its line waiting for room; the same bounded wait, then the same
503. Without the total (``memory=None``) the gate behaves as before.
FEATURE (OME-2004, PR 4): given the real-memory guard (`core/container_usage.py`), an upload also
waits while the pod's real memory plus its reservation would pass the guard's high-water mark,
re-checked on the guard's poll; the same bounded wait, then the same 503. Without the guard
(``guard=None``) nothing changes.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from .blob_memory import BlobMemoryBudget
from .container_usage import RealMemoryGuard
from .errors import AigwError


class UploadGateBusy(AigwError):
    """The in-flight budget stayed full for the whole bounded wait; the route answers 503."""

    def __init__(self) -> None:
        super().__init__("the gateway is reading as many uploads as its memory budget allows")


class UploadReservation:
    """One upload's reservation, which the route can give back before the ``async with`` ends.

    WHY: the upload route gives it back just before it stores the file, in the same synchronous
    step, so the file's store charge takes the room the reservation leaves (`routes/blobs.py`).
    """

    def __init__(self, gate: UploadByteGate, nbytes: int) -> None:
        """A reservation of ``nbytes`` already held in ``gate``."""
        self._gate: UploadByteGate = gate
        self._nbytes: int = nbytes
        self._held: bool = True

    def give_back(self) -> None:
        """Give the reservation back now; a second call (the block's own exit) does nothing."""
        if self._held:
            self._held = False
            self._gate._release(self._nbytes)  # noqa: SLF001 - the gate's own reservation


class UploadByteGate:
    """Admits an upload only while the bytes reserved by every upload in flight fit the budget.

    In one line: ``async with gate.reserve(n):`` holds ``n`` bytes of the budget for the block,
    waiting up to ``wait_seconds`` for room first.

    Worked example, budget 60,000,000: a largest upload reserves 40,565,536; a 1,000,000-byte
    file (2,765,536) fits beside it; a second largest upload waits until the first gives its
    reservation back, or is refused after ``wait_seconds``.

    With the memory total (PR 6), an upload also needs room there, and gives way to a resolved
    call waiting at the head of its line: total 262,000,000 with a call at the cap and its files
    holding 255,200,000, a largest upload (40,565,536) waits, then gets the 503.

    Args:
        max_bytes: the most bytes reserved at once, across every upload.
        wait_seconds: how long one upload waits for room before ``UploadGateBusy``.
        memory: the gateway's one memory total for Case files; ``None`` keeps only ``max_bytes``.
        guard: the pod's real-memory guard; ``None`` admits on the estimates alone.
    """

    def __init__(
        self,
        *,
        max_bytes: int,
        wait_seconds: float,
        memory: BlobMemoryBudget | None = None,
        guard: RealMemoryGuard | None = None,
    ) -> None:
        """An empty gate of ``max_bytes``, drawing from ``memory`` and checking ``guard`` too."""
        if max_bytes <= 0:
            raise ValueError("the upload gate's byte budget must be positive")
        if wait_seconds < 0:
            raise ValueError("the upload gate's wait must not be negative")
        self._max_bytes: int = max_bytes
        self._wait_seconds: float = wait_seconds
        self._held: int = 0
        # One future per upload waiting for room; every give-back wakes them all to re-check.
        self._waiters: set[asyncio.Future[None]] = set()
        self._memory: BlobMemoryBudget | None = memory
        if memory is not None:
            memory.on_room(self._wake_waiters)
        self._guard: RealMemoryGuard | None = guard
        if guard is not None:
            guard.on_poll(self._wake_waiters)

    @property
    def held_bytes(self) -> int:
        """The bytes reserved right now by uploads in flight."""
        return self._held

    @property
    def max_bytes(self) -> int:
        """The byte budget this gate was built with."""
        return self._max_bytes

    @asynccontextmanager
    async def reserve(self, nbytes: int) -> AsyncIterator[UploadReservation]:
        """Hold ``nbytes`` of the budget for the ``async with`` block, waiting briefly for room.

        The block gets the `UploadReservation`, to give it back early; the exit gives back what
        is still held.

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
        reservation = UploadReservation(self, nbytes)
        try:
            yield reservation
        finally:
            # INVARIANT: synchronous, so a cancellation arriving here cannot skip it.
            reservation.give_back()

    def _release(self, nbytes: int) -> None:
        """Give ``nbytes`` back to this gate and the memory total, and wake the waiting uploads."""
        self._held -= nbytes
        if self._guard is not None:
            self._guard.upload_ended(nbytes)
        if self._memory is not None:
            self._memory.give(nbytes)
        self._wake_waiters()

    def _fits(self, nbytes: int) -> bool:
        """Whether ``nbytes`` fit this gate, the total behind any waiting call, and real memory."""
        if self._held + nbytes > self._max_bytes:
            return False
        memory: BlobMemoryBudget | None = self._memory
        if memory is not None and (memory.call_waiting or not memory.fits(nbytes)):
            return False
        return self._guard is None or self._guard.admits(nbytes)

    async def _acquire(self, nbytes: int) -> None:
        """Wait until ``nbytes`` fit, then hold them; refuse once the wait runs out."""
        loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
        deadline: float = loop.time() + self._wait_seconds
        while not self._fits(nbytes):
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
        # No await between the check above and these lines: the pair is one step on the loop.
        self._held += nbytes
        if self._memory is not None:
            self._memory.take(nbytes)
        if self._guard is not None:
            self._guard.upload_admitted(nbytes)

    def _wake_waiters(self) -> None:
        """Wake every waiting upload to re-check the budget."""
        for room in self._waiters:
            if not room.done():
                room.set_result(None)
        self._waiters.clear()


__all__ = ["UploadByteGate", "UploadGateBusy", "UploadReservation"]
