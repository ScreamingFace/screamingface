"""The same-token event reader of an inline sf.Router call with capture or replay (C13).

FEATURE: inline capture and pinned replay (C13, Unit 6). STORY: as a researcher,
``capture=True`` tells me the copy the Engine sealed, and ``pinned_cache=`` proves the Engine
replayed mine, both read from the call's own events while its one GET runs.

``attach`` opens the capability's topic BEFORE the execution GET (a synchronous GET never waits
for a reader, and the topic keeps every frame from the first) and starts ONE reader thread that
drains it while the GET runs, so the socket's bounded queue never stalls its keepalive. The
reader keeps only the run's progress (last sequence, first capture summary, result, terminal),
never the frames themselves.

After a 200, ``summary`` waits for the run summary or the run's end within ONE deadline,
``POST_200_METADATA_BUDGET_S`` after the body was read. It first stops the reader between two
reads and joins it, so a frame the reader already read is kept; the calling thread then does
every remaining read, at most one same-token reattach (its opening handshake and its attach write
included) and the close. Each blocking step gets only what remains, never more. A summary read
before the deadline is kept even when closing its socket is then cut short.

INVARIANT: nothing here sends the execution GET.
INVARIANT: one thread at a time reads the stream and writes the progress: the reader until it is
joined, then the calling thread. No reader thread is started after the 200.
INVARIANT: no wait goes past the deadline. A reader that does not stop in the time left, which
only a read ignoring its timeout can cause, is fenced off the progress, stays owned by the
collector and ends on its own once its read returns.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from contextlib import ExitStack, suppress
from typing import Any

from websockets.exceptions import WebSocketException

from screamingface._engine.topic_events import (
    _CLOSE_TIMEOUT_S,
    OPEN_TIMEOUT_S,
    Opener,
    _attach,
    _cloud_event,
    _Ended,
    _Interrupted,
    _Progress,
    _take,
)
from screamingface.errors import AuthenticationError

#: WHY 25 s: a read delayed 25 s still completed, while a paused reader's keepalive failed
#: at 40 s; one drained reader removes that cause, and 25 s keeps the margin.
POST_200_METADATA_BUDGET_S = 25.0
READER = "screamingface-router-events"
#: How long one read of the reader waits before it looks at its stop flag: what stopping it
#: costs at most, besides the frame it is reading.
_POLL_S = 0.1
#: What ends one stream: a refused or dropped socket, a lapsed sign-in, an error frame.
_ENDED: tuple[type[BaseException], ...] = (
    WebSocketException,
    OSError,
    AuthenticationError,
    _Ended,
    _Interrupted,
)


class Collector:
    """The call's one reader of its capability's events (see the module docstring)."""

    def __init__(self, open_socket: Opener, clock: Callable[[], float] = time.monotonic) -> None:
        self.progress = _Progress()
        self._open = open_socket
        self._clock = clock
        #: Held while a frame's news is written to the progress, and while fencing the reader.
        self._lock = threading.Lock()
        self._attaches = 0
        self._summary_at: float | None = None
        #: The one deadline every close of this collector shares, once known.
        self._deadline: float | None = None
        self._stack: ExitStack | None = None
        self._connection: Any = None
        #: Whether the open stream may still give frames.
        self._reading = False
        #: Asks the reader to stop before its next read; it finishes the read under way.
        self._stop = threading.Event()
        #: Keeps the reader off the progress once it outlived the time it had to stop.
        self._fence = threading.Event()
        self._reader: threading.Thread | None = None

    def attach(self, within: float = OPEN_TIMEOUT_S) -> None:
        """Open the stream and start the reader that drains it while the GET runs, the opening
        handshake and the attach write both within ``within`` seconds; a failed open or attach
        leaves the stream ended, never an error: the GET does not depend on it."""

        if self._open_stream(within):
            self._reader = threading.Thread(
                target=self._drain, args=(self._connection,), name=READER, daemon=True
            )
            self._reader.start()

    def deadline(self) -> float:
        """The metadata deadline of an answer whose body was read just now."""

        return self._clock() + POST_200_METADATA_BUDGET_S

    def summary(self, deadline: float) -> Mapping[str, object] | None:
        """The run summary read before ``deadline``, or None; the stream is closed either way."""

        self._deadline = deadline
        try:
            self._stop.set()
            if self._joined(deadline):
                self._follow(deadline)
        finally:
            self.close()
        found = self._summary_at
        return self.progress.capture if found is not None and found < deadline else None

    def close(self) -> None:
        """Stop the reader, close the socket and join the reader, all by the collector's one
        deadline: the metadata deadline after a 200, else the first close's own bound."""

        if self._deadline is None:
            self._deadline = self._clock() + _CLOSE_TIMEOUT_S
        self._shut(self._deadline)

    def _open_stream(self, within: float) -> bool:
        """Open the stream after the last frame seen; whether it opened and took the attach."""

        self._attaches += 1
        until = self._clock() + within
        stack = ExitStack()
        try:
            self._connection = stack.enter_context(self._open(within))
            self._stack = stack
            _send_within(self._connection, _attach(self.progress.last), until - self._clock())
        except _ENDED:
            return False
        self._reading = True
        return True

    def _follow(self, deadline: float) -> None:
        """Read on the calling thread until the summary, the run's end or ``deadline``, after
        the one reattach a stream that ended early may take."""

        while self._summary_at is None and self.progress.terminal is None:
            left = deadline - self._clock()
            going = left > 0 and (self._step(left) if self._reading else self._reattach(deadline))
            if not going:
                return

    def _step(self, left: float) -> bool:
        """One read on the calling thread within ``left`` seconds; whether to read on."""

        try:
            return self._read(self._connection, left)
        except TimeoutError:
            # WHY: that read waited out what remained on the transport's own timer.
            return False
        except _ENDED:
            self._reading = False
            return True

    def _reattach(self, deadline: float) -> bool:
        """Reopen a stream that ended early; whether there is a stream to read on."""

        if self._attaches > 1:
            return False
        # INVARIANT: at most one reattach, on this thread and inside the same deadline.
        self._shut(deadline)
        left = deadline - self._clock()
        return left > 0 and self._open_stream(min(OPEN_TIMEOUT_S, left))

    def _shut(self, deadline: float) -> None:
        """Stop the reader, close its socket and join it, all within ``deadline``."""

        self._stop.set()
        stack, connection = self._stack, self._connection
        self._stack, self._connection, self._reading = None, None, False
        if stack is not None:
            # INVARIANT: closing is inside the budget: the close handshake waits only what
            # remains, and an unanswered close is cut at the deadline.
            connection.close_timeout = max(0.0, deadline - self._clock())
            with suppress(*_ENDED):
                stack.close()
        self._joined(deadline)

    def _joined(self, deadline: float) -> bool:
        """Join the stopped reader within ``deadline``; whether no reader thread is left. One
        still inside a read is fenced off the progress and stays owned here."""

        reader = self._reader
        if reader is None:
            return True
        # WHY no grace: the deadline is the caller's.
        reader.join(max(0.0, deadline - self._clock()))
        if reader.is_alive():
            with self._lock:
                # INVARIANT: once this returns the reader never writes the progress again.
                self._fence.set()
            return False
        self._reader = None
        return True

    def _drain(self, connection: Any) -> None:
        # INVARIANT: the stop flag is read only between reads, so a frame already read is kept.
        while not self._stop.is_set() and self.progress.terminal is None:
            try:
                if not self._read(connection, _POLL_S):
                    return
            except TimeoutError:
                continue
            except _ENDED:
                # WHY: the calling thread reads this only once it joined this thread, so the
                # stream it reattaches is never marked ended from here.
                self._reading = False
                return

    def _read(self, connection: Any, timeout: float) -> bool:
        """Read one frame within ``timeout`` and keep what it says of the run; False when the
        reader was fenced while the frame was being read."""

        event = _cloud_event(connection.recv(timeout=timeout))
        with self._lock:
            # WHY under the lock: a frame whose read outlived the reader's time is dropped,
            # never written over what the call or its recovery continues from.
            if self._fence.is_set():
                return False
            _take(self.progress, event)
            if self.progress.capture is not None and self._summary_at is None:
                self._summary_at = self._clock()
        return True


def _send_within(connection: Any, message: str, seconds: float) -> None:
    """Send ``message`` on ``connection`` within ``seconds``, or end the stream.

    WHY the connection's own socket: websockets 17.4 bounds a write only once closing has begun,
    and closing waits for the lock a stuck write holds, so a write to a peer that stopped reading
    is cut here. The library bounds its own closing writes the same way while its reader runs.
    """

    if seconds <= 0:
        raise TimeoutError("no time left to attach")
    raw = connection.socket
    raw.settimeout(seconds)
    try:
        connection.send(message)
    finally:
        # WHY: the library reads a blocking socket after its handshake; a socket a cut write
        # already closed has nothing to restore.
        with suppress(OSError):
            raw.settimeout(None)


__all__ = ["POST_200_METADATA_BUDGET_S", "READER", "Collector"]
