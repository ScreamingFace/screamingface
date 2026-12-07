"""The capture reader's ownership at the post-200 deadline, with a read still under way (C13).

FEATURE: inline capture and pinned replay (C13, Unit 6). ONE 25.0 s deadline covers the wait,
the one reattach (its opening handshake and its attach write), closing the socket and joining
the reader. A reader can still be inside a read when that time runs out: the call does not wait
for it past the deadline, and from then on the reader can no longer write the call's progress.

A ``_Slow`` frame holds its reader inside ``recv`` until the test releases it, whatever the
socket's close says, as a read already under way does. The fake ``Clock`` moves only when the
test or a scripted frame moves it, so "at the deadline" is exact.
INVARIANT: no wait goes past the deadline, however long the reader's last read takes.
INVARIANT: once ``summary`` or ``close`` returns, that reader never writes the progress again,
so recovery continues from exactly what it saw.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Mapping
from typing import Any

import pytest
from _capture_fixtures import COPY, Clock, Stream, Streams, log, readers, readers_end, sealed
from _inline_router_fixtures import result, started, terminated
from websockets.exceptions import ConnectionClosedError

from screamingface._engine.capture_stream import Collector
from screamingface._engine.topic_events import OPEN_TIMEOUT_S, recover

_CUT = ConnectionClosedError(None, None)
_CLOSE_BOUND_S = 2.0
#: Well above scheduling noise, well below the 0.25 s of the faster slow reader.
_PROMPT_S = 0.1


class _Slow:
    """A frame whose read lasts until ``release``; ``reading`` is set once the read began."""

    def __init__(self, frame: str) -> None:
        self.frame = frame
        self.reading = threading.Event()
        self.release = threading.Event()

    def __call__(self) -> str:
        self.reading.set()
        assert self.release.wait(5.0), "the test never released the read"
        return self.frame


class _CostlyClose(Stream):
    """A socket whose closing handshake uses its whole close bound on ``clock``."""

    def __init__(self, clock: Clock, frames: list[Any]) -> None:
        super().__init__(frames)
        self.clock = clock

    def close(self) -> None:
        self.clock.now += _CLOSE_BOUND_S
        super().close()


class _SlowOpen(Stream):
    """A socket whose opening handshake ends exactly at ``moment`` on ``clock``."""

    def __init__(self, clock: Clock, moment: float, frames: list[Any]) -> None:
        super().__init__(frames)
        self.clock, self.moment = clock, moment

    def __enter__(self) -> Stream:
        self.clock.now = self.moment
        return self


def _collector(clock: Clock, *opens: Stream | BaseException) -> tuple[Collector, Streams]:
    streams = Streams(*opens)

    def opener(open_timeout: float = OPEN_TIMEOUT_S) -> Stream:
        return streams("ws://engine.test/ws?ticket=t", open_timeout=open_timeout)

    return Collector(opener, clock), streams


def _never_redeemed(ticket: Mapping[str, Any]) -> bytes:
    raise AssertionError(f"nothing to redeem: {ticket}")


@pytest.mark.parametrize("work", [0.25, 0.75], ids=["0.25s_left", "0.75s_left"])
def test_a_reader_still_reading_at_the_deadline_neither_holds_the_call_nor_writes_after_it(
    work: float,
) -> None:
    clock = Clock()
    slow = _Slow(log(3, {"cache.hits": 3}))
    collector, _ = _collector(clock, Stream([started(1), slow]))
    collector.attach()
    assert slow.reading.wait(5.0)
    clock.now = 25.0
    finish = threading.Timer(work, slow.release.set)
    finish.start()
    began = time.monotonic()

    found = collector.summary(25.0)
    took = time.monotonic() - began
    collector.close()
    closed_again = time.monotonic() - began

    finish.join()
    assert found is None
    assert took < _PROMPT_S, f"the call waited {took:.3f} s past the deadline"
    # WHY: the caller's own cleanup runs after the answer too; it may not wait again either.
    assert closed_again < _PROMPT_S, f"a later close waited {closed_again:.3f} s"
    assert readers_end(), "the reader cut at the deadline never ended"
    # INVARIANT: what the cut reader read after the deadline is not the call's.
    assert collector.progress.last == 1


def test_a_summary_read_before_the_deadline_is_kept_when_closing_is_cut_short() -> None:
    clock = Clock()
    slow = _Slow(terminated(status="failed", sequence=4))
    stream = Stream([started(1), clock.at(24.999, sealed()), slow])
    collector, _ = _collector(clock, stream)
    collector.attach()
    assert slow.reading.wait(5.0)
    began = time.monotonic()

    found = collector.summary(25.0)
    took = time.monotonic() - began

    slow.release.set()
    assert isinstance(found, dict) and found["capture.frozen_copy_id"] == COPY
    assert took < _PROMPT_S, f"cleanup took {took:.3f} s with 1 ms left"
    assert stream.closed_with == [pytest.approx(0.001)]
    assert readers_end()
    assert collector.progress.terminal is None


def test_a_reader_stopped_for_recovery_never_writes_the_progress_recovery_continues() -> None:
    """A lost answer: the reader is closed and recovery reads on from what it saw. The stopped
    reader's last read returns a stale failure only once recovery is reading."""

    clock = Clock()
    stale = _Slow(terminated(status="failed", sequence=2, code="stale"))
    first = _CostlyClose(clock, [started(1), stale])
    collector, _ = _collector(clock, first)
    collector.attach()
    assert stale.reading.wait(5.0)

    def handoff() -> str:
        stale.release.set()
        assert readers_end(), "the stopped reader never ended"
        return result('{"ok": true}', 2)

    second = Stream([handoff, terminated(sequence=3)])
    began = time.monotonic()
    collector.close()
    took = time.monotonic() - began
    alive = len(readers())

    body = recover(lambda: second, _never_redeemed, accepted=True, progress=collector.progress)

    assert took < _PROMPT_S, f"close waited {took:.3f} s after its bound was spent"
    assert alive == 1, "the stopped reader should still be inside its read here"
    assert body == b'{"ok": true}'
    assert second.attached_from == 2
    assert collector.progress.terminal == {"status": "succeeded", "error": None}


def test_every_attach_write_has_only_what_its_open_left() -> None:
    clock = Clock()
    first = Stream([started(1), clock.at(13.0, _CUT)])
    second = Stream([clock.at(14.0, sealed())])
    collector, _ = _collector(clock, first, second)
    collector.attach()

    assert collector.summary(25.0) is not None
    # INVARIANT: the write after the handshake is bounded, then the socket is blocking again.
    assert first.socket.timeouts == [OPEN_TIMEOUT_S, None]
    assert second.socket.timeouts == [12.0, None]


def test_a_reattach_whose_handshake_used_the_time_left_writes_nothing() -> None:
    clock = Clock()
    first = Stream([started(1), clock.at(13.0, _CUT)])
    second = _SlowOpen(clock, 25.0, [sealed()])
    collector, streams = _collector(clock, first, second)
    collector.attach()

    assert collector.summary(25.0) is None
    assert second.sent == [] and second.socket.timeouts == []
    assert second.closed_with == [0.0]
    assert len(streams.calls) == 2 and readers_end()
