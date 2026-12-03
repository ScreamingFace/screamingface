"""The one memory total the Case file store, the uploads in flight and the resolved calls share.

FEATURE: Case files by blob reference (OME-1970, PR 6, review of #2164). Three pools hold Case
file memory, and each has its own cap: the file store (`core/media_store.py`, up to 40,100,000
charged bytes), the uploads being read (`core/upload_gate.py`, 60,000,000 reserved) and the
resolved calls in dispatch (`core/dispatch_budget.py`, 40,000,000 resolved bytes). Separately
they let all three be full at once, which a 512 Mi pod cannot hold. This total bounds their sum,
counted in estimated memory, not request bytes:

- the store: each file's charged bytes (its base64 text, about 1 x its memory);
- an upload: its reservation, 2.7 x its declared size + 64 KiB (`upload_reservation_bytes`);
- a resolved call: 7.7 x its resolved size (`dispatch_memory_bytes`), on top of its files.

INVARIANT: the bytes held never pass ``max_bytes``. Each pool keeps its own cap as a ceiling and
takes from this total only after checking it fits, with no await between the check and the take.
When the total is full: a resolved call waits in its FIFO line, and the store gives way to it
(drops its least recently used files, `MediaStore.make_room`); an upload waits at its gate and
is refused 503 ``blob_upload_busy`` after 10 s; the store makes room for a new file by dropping
its own least recently used files.
WHY uploads yield to a waiting call: the call line is FIFO so a 30,000,000-byte call is never
starved; a steady stream of uploads taking the room it waits for would starve it the same way.
A refused upload is retried by the Engine; a starved call would sit out its 1800 s queue budget.
WHY wakeups are deferred (``call_soon``): memory given back inside one synchronous step (an upload
giving its reservation back, then storing its file) must not be taken by a waiter in between.
The waiters run on the next loop turn and see the state after the whole step.
WHY no lock: every pool lives on the one event loop and calls in here synchronously.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Hashable

__all__ = ["BlobMemoryBudget", "GiveWay"]

#: The store's ``make_room``: drop files not in ``keep`` until ``nbytes`` fit, else drop nothing.
GiveWay = Callable[[int, frozenset[Hashable]], bool]


class BlobMemoryBudget:
    """One memory total for Case files: every pool takes from it before holding memory.

    In one line: ``fits(n)`` then ``take(n)`` in the same synchronous step, ``give(n)`` on every
    exit; ``take_giving_way(n, keep)`` first lets the file store drop files for a resolved call.

    Worked example, total 262,000,000: the store holds 39,930,000 charged bytes, a call's two
    files (29,330,000) and another run's file (10,600,000). The call, 29,333,782 bytes resolved,
    asks for 225,870,122. Room is 222,070,000, so the store drops its least recently used file
    not in the call's ``keep`` (the other run's): room 232,670,000, and the call takes its
    225,870,122. A largest upload (40,565,536) arriving now waits: room is 6,799,878.

    Args:
        max_bytes: the most estimated memory held at once, across every pool.
    """

    def __init__(self, *, max_bytes: int) -> None:
        """An empty total of ``max_bytes``."""
        if max_bytes <= 0:
            raise ValueError("the blob memory total must be positive")
        self._max_bytes: int = max_bytes
        self._held: int = 0
        self._give_way: GiveWay | None = None
        self._wakers: list[Callable[[], None]] = []
        self._wake_scheduled: bool = False
        self._call_waiting: bool = False

    @property
    def held_bytes(self) -> int:
        """The estimated memory held right now, across every pool."""
        return self._held

    @property
    def max_bytes(self) -> int:
        """The total this was built with."""
        return self._max_bytes

    @property
    def call_waiting(self) -> bool:
        """Whether a resolved call heads its line waiting for room in this total."""
        return self._call_waiting

    def set_call_waiting(self, waiting: bool) -> None:
        """Note whether the head of the resolved-call line waits for room here.

        When it stops waiting, the uploads it held back are woken to re-check.
        """
        changed: bool = self._call_waiting and not waiting
        self._call_waiting = waiting
        if changed:
            self._schedule_wake()

    def bind_give_way(self, give_way: GiveWay) -> None:
        """Let the file store drop files to make room for a resolved call (`MediaStore`)."""
        self._give_way = give_way

    def on_room(self, waker: Callable[[], None]) -> None:
        """Call ``waker`` (on a later loop turn) whenever memory is given back."""
        self._wakers.append(waker)

    def fits(self, nbytes: int) -> bool:
        """Whether ``nbytes`` more fit the total right now."""
        return self._held + nbytes <= self._max_bytes

    def take(self, nbytes: int) -> None:
        """Hold ``nbytes``; the caller checked `fits` in the same synchronous step.

        Raises:
            ValueError: they do not fit; nothing is held (a bug in the caller, never a wait).
        """
        if not self.fits(nbytes):
            raise ValueError(
                f"{nbytes:,} bytes do not fit the blob memory total "
                f"({self._held:,} of {self._max_bytes:,} held)"
            )
        self._held += nbytes

    def take_giving_way(self, nbytes: int, keep: frozenset[Hashable]) -> bool:
        """Hold ``nbytes`` for a resolved call, letting the store drop files not in ``keep``.

        Returns whether they are held. The store drops nothing unless dropping is enough.
        """
        if not self.fits(nbytes) and (self._give_way is None or not self._give_way(nbytes, keep)):
            return False
        self.take(nbytes)
        return True

    def give(self, nbytes: int) -> None:
        """Give ``nbytes`` back, and wake every pool's waiters on the next loop turn."""
        self._held -= nbytes
        self._schedule_wake()

    def _schedule_wake(self) -> None:
        """Wake the pools' waiters once, on the next loop turn (see the module's WHY)."""
        if self._wake_scheduled or not self._wakers:
            return
        try:
            loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
        except RuntimeError:
            # WHY: no loop, no waiters (they all await on the loop); a sync caller (a test) only.
            return
        self._wake_scheduled = True
        loop.call_soon(self._wake)

    def _wake(self) -> None:
        """Run every pool's waker; each re-checks its own waiters against the total."""
        self._wake_scheduled = False
        for waker in self._wakers:
            waker()
