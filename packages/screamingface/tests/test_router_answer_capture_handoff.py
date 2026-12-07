"""The capture reader hands its stream to the calling thread once the 200 body is read (C13).

FEATURE: inline capture and pinned replay (C13, Unit 6). While the one execution GET runs, a
reader thread drains the capability's events. Once the body is read it is stopped between reads
and joined with the time that remains, so a frame it already read is kept; the calling thread
then does every remaining read, the one reattach and the close inside the same 25.0 s deadline.

``_Handed`` frames listed as ``later`` are written after the answer: only the calling thread ever
reads them, as a reader stopped at the answer never sees them. Like the installed ``websockets``,
it refuses a second read while one is under way. The fake ``Clock`` moves only when a scripted
frame is read, so "at the deadline" is exact.
INVARIANT: no capture reader thread is alive when ``summary`` returns with its time not spent
before the answer, and a frame the reader held when it was stopped is applied.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from typing import Any

import pytest
from _capture_fixtures import COPY, READER, Clock, Stream, Streams, log, readers, sealed
from _inline_router_fixtures import result, started, terminated
from websockets.exceptions import ConcurrencyError, ConnectionClosed, ConnectionClosedError

from screamingface._engine.capture_stream import Collector
from screamingface._engine.topic_events import _SUBPROTOCOL, OPEN_TIMEOUT_S, recover, socket

_CUT = ConnectionClosedError(None, None)
_CALLER = threading.current_thread().name


class _Handed(Stream):
    """A topic socket whose ``later`` frames only a thread other than the reader reads."""

    def __init__(self, frames: list[Any], later: list[Any] | None = None) -> None:
        super().__init__(frames)
        self.later: deque[Any] = deque(later or ())
        self.read_by: list[str] = []
        self._busy = threading.Lock()

    def recv(self, timeout: float | None = None) -> str:
        if not self._busy.acquire(blocking=False):
            raise ConcurrencyError("cannot call recv while another thread is already running recv")
        try:
            name = threading.current_thread().name
            if name != READER and not self.frames and self.later:
                self.frames.append(self.later.popleft())
            if self.frames:
                self.read_by.append(name)
            return super().recv(timeout)
        finally:
            self._busy.release()


class _LateOpen(_Handed):
    """A reattached socket whose opening handshake ends at ``moment``; it notes the reader
    threads alive while it opened."""

    def __init__(self, clock: Clock, moment: float, later: list[Any]) -> None:
        super().__init__([], later)
        self.clock, self.moment = clock, moment
        self.beside: list[threading.Thread] | None = None

    def __enter__(self) -> Stream:
        self.clock.now = self.moment
        self.beside = readers()
        return self


class _Held:
    """A frame whose read lasts until ``release``; ``reading`` is set once the read began."""

    def __init__(self, frame: str) -> None:
        self.frame = frame
        self.reading = threading.Event()
        self.release = threading.Event()

    def __call__(self) -> str:
        self.reading.set()
        assert self.release.wait(5.0), "the test never released the read"
        return self.frame


def _collector(clock: Clock, *opens: Stream | BaseException) -> tuple[Collector, Streams]:
    streams = Streams(*opens)

    def opener(open_timeout: float = OPEN_TIMEOUT_S) -> Stream:
        return streams("ws://engine.test/ws?ticket=t", open_timeout=open_timeout)

    return Collector(opener, clock), streams


@contextmanager
def _spent_after(clock: Clock, seconds: float = 3.0) -> Iterator[None]:
    """WHY: a call that never reads after the answer would wait on a clock that never moves;
    after ``seconds`` this spends its budget, so that call returns instead of hanging."""

    timer = threading.Timer(seconds, lambda: setattr(clock, "now", 30.0))
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


def _never_redeemed(ticket: Mapping[str, Any]) -> bytes:
    raise AssertionError(f"nothing to redeem: {ticket}")


@pytest.mark.parametrize(
    ("moment", "kept", "left"),
    [(24.999, True, 0.001), (25.0, False, 0.0)],
    ids=["24.999", "25.000"],
)
def test_a_summary_written_after_the_answer_is_read_by_the_call_itself(
    moment: float, kept: bool, left: float
) -> None:
    clock = Clock()
    stream = _Handed([started(1)], later=[clock.at(moment, sealed())])
    collector, streams = _collector(clock, stream)
    collector.attach()

    with _spent_after(clock):
        found = collector.summary(25.0)

    # INVARIANT: no reader thread is alive at return, with no wait for one to end.
    assert readers() == []
    assert (found is not None and found["capture.frozen_copy_id"] == COPY) is kept
    assert stream.read_by[-1] == _CALLER
    assert stream.closed_with == [pytest.approx(left)]
    assert len(streams.calls) == 1


def test_a_quiet_stream_after_the_answer_ends_at_the_deadline_with_no_reader() -> None:
    clock = Clock()
    stream = _Handed([started(1)], later=[clock.at(24.9, log(2, {"cache.hits": 2}))])
    collector, _ = _collector(clock, stream)
    collector.attach()

    with _spent_after(clock):
        found = collector.summary(25.0)

    assert found is None and readers() == []
    assert collector.progress.last == 2 and stream.read_by[-1] == _CALLER
    # WHY: the last read waited out what remained on the transport's own timer.
    assert stream.closed_with == [pytest.approx(0.1)]


@pytest.mark.parametrize("work", [0.25, 0.75], ids=["0.25s_left", "0.75s_left"])
def test_a_frame_the_reader_holds_when_the_answer_arrives_is_waited_for_and_kept(
    work: float,
) -> None:
    clock = Clock()
    held = _Held(sealed())
    stream = _Handed([started(1), held])
    collector, _ = _collector(clock, stream)
    collector.attach()
    assert held.reading.wait(5.0)
    finish = threading.Timer(work, held.release.set)
    finish.start()
    began = time.monotonic()

    found = collector.summary(25.0)
    took = time.monotonic() - began

    finish.join()
    assert readers() == []
    assert found is not None and found["capture.frozen_copy_id"] == COPY
    assert took >= work * 0.9, "the call did not wait for the frame the reader held"
    assert stream.closed_with == [pytest.approx(25.0)]


def test_a_late_reattach_read_and_close_reaching_the_deadline_stay_on_the_calling_thread() -> None:
    clock = Clock()
    first = _Handed([started(1)], later=[clock.at(13.0, _CUT)])
    second = _LateOpen(clock, 20.0, later=[clock.at(25.0, sealed())])
    collector, streams = _collector(clock, first, second)
    collector.attach()

    with _spent_after(clock):
        found = collector.summary(25.0)

    assert found is None and readers() == []
    # INVARIANT: exactly one reattach, opened and read on the calling thread.
    assert len(streams.calls) == 2 and second.beside == []
    assert second.read_by == [_CALLER] and second.attached_from == 2
    assert second.socket.timeouts == [pytest.approx(5.0), None]
    assert first.closed_with == [pytest.approx(12.0)] and second.closed_with == [0.0]


def test_a_lost_answer_joins_the_reader_keeps_its_frame_and_recovery_reads_after_it() -> None:
    clock = Clock()
    held = _Held(log(2, {"cache.hits": 2}))
    first = _Handed([started(1), held])
    collector, _ = _collector(clock, first)
    collector.attach()
    assert held.reading.wait(5.0)
    finish = threading.Timer(0.25, held.release.set)
    finish.start()

    collector.close()
    alive, seen = readers(), collector.progress.last
    second = Stream([result('{"ok": true}', 3), terminated(sequence=4)])
    body = recover(lambda: second, _never_redeemed, accepted=True, progress=collector.progress)

    finish.join()
    assert alive == [] and seen == 2
    assert second.attached_from == 3
    assert body == b'{"ok": true}'


def test_on_a_real_socket_no_reader_is_left_when_the_wait_ends_at_its_deadline() -> None:
    """The installed ``websockets`` server writes frames until the client closes: the wait ends
    at its deadline with frames still arriving, the moment a concurrent reader is most likely
    to be inside a read."""

    from websockets.sync.server import ServerConnection, serve

    def engine(peer: ServerConnection) -> None:
        peer.recv(timeout=5.0)
        sequence = 1
        with suppress(ConnectionClosed):
            peer.send(started(sequence))
            while True:
                sequence += 1
                peer.send(log(sequence, {"cache.hits": sequence}))
                time.sleep(0.02)

    with serve(engine, "127.0.0.1", 0, subprotocols=[_SUBPROTOCOL]) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.socket.getsockname()[1]
        opener = socket(f"ws://127.0.0.1:{port}/ws?ticket=t", dict, None)
        collector = Collector(opener)
        collector.attach()
        deadline = time.monotonic() + 0.5

        found = collector.summary(deadline)
        alive, ended = readers(), time.monotonic()
        server.shutdown()

    assert found is None and alive == []
    assert collector.progress.last is not None and collector.progress.last > 2
    assert ended - deadline < 0.25, f"returned {ended - deadline:.3f} s after its deadline"
