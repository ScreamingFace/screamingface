"""The capture reader's one post-200 metadata budget, on a fake clock (C13).

FEATURE: inline capture and pinned replay (C13, Unit 6). After the root's 200 body is read, ONE
25.0 s deadline covers waiting for the run summary, at most one same-token reattach (its opening
handshake included), every read, closing the socket and joining the reader. No step gets a fresh
budget; each blocking step is clamped to what remains.

The fake ``Clock`` moves only when a scripted frame is read, so a frame stamped 24.999 s or
25.0 s lands exactly there whatever the scheduler does.
INVARIANT: a summary read before the deadline is kept; one read at or after it is not.
INVARIANT: with time left, no reader thread outlives ``summary`` or ``close``; at the deadline the
reader is not waited for, and it ends on its own (``test_router_answer_capture_reader``).
"""

from __future__ import annotations

import time

import pytest
from _capture_fixtures import Clock, Stream, Streams, log, readers, readers_end, sealed
from _inline_router_fixtures import frame, result, started, terminated
from websockets.exceptions import ConnectionClosedError

from screamingface._engine.capture_stream import POST_200_METADATA_BUDGET_S, Collector
from screamingface._engine.topic_events import OPEN_TIMEOUT_S
from screamingface.errors import AuthenticationError

_CUT = ConnectionClosedError(None, None)
_SEALED = {"capture.frozen_copy_id": "0f3c2a1e-7b5d-4c9a-8e2f-1a2b3c4d5e6f"}


def _collector(clock: Clock, *opens: Stream | BaseException) -> tuple[Collector, Streams]:
    streams = Streams(*opens)

    def opener(open_timeout: float = OPEN_TIMEOUT_S) -> Stream:
        return streams("ws://engine.test/ws?ticket=t", open_timeout=open_timeout)

    return Collector(opener, clock), streams


def _copy(found: object) -> object:
    assert found is None or isinstance(found, dict)
    return None if found is None else found.get("capture.frozen_copy_id")


def test_the_budget_is_one_twenty_five_second_deadline_from_the_answer() -> None:
    collector, _ = _collector(Clock(7.0))

    assert POST_200_METADATA_BUDGET_S == 25.0
    assert collector.deadline() == 32.0


@pytest.mark.parametrize(
    ("moment", "kept", "left"),
    [(24.999, True, 0.001), (25.0, False, 0.0), (25.5, False, 0.0)],
    ids=["24.999", "25.000", "25.500"],
)
def test_a_summary_counts_only_when_read_before_the_deadline(
    moment: float, kept: bool, left: float
) -> None:
    clock = Clock()
    stream = Stream([started(1), clock.at(moment, sealed())])
    collector, streams = _collector(clock, stream)
    collector.attach()

    found = collector.summary(25.0)

    assert (_copy(found) == _SEALED["capture.frozen_copy_id"]) is kept
    assert (found is None) is not kept
    # INVARIANT: closing is inside the same budget: its wait is what remains, never a fresh one.
    assert stream.closed_with == [pytest.approx(left)]
    assert streams.calls[0][1]["open_timeout"] == 30.0
    assert readers_end()


def test_the_one_reattach_opens_with_the_time_that_remains() -> None:
    clock = Clock()
    first = Stream([started(1), clock.at(13.0, _CUT)])
    second = Stream([clock.at(14.0, sealed())])
    collector, streams = _collector(clock, first, second)
    collector.attach()

    found = collector.summary(25.0)

    assert _copy(found) == _SEALED["capture.frozen_copy_id"]
    assert [options["open_timeout"] for _, options in streams.calls] == [30.0, 12.0]
    assert [first.attached_from, second.attached_from] == [None, 2]
    # WHY clamped: the dead socket's close is inside the budget too.
    assert first.closed_with == [12.0] and second.closed_with == [11.0]
    assert readers() == []


def test_no_reattach_once_the_deadline_has_passed() -> None:
    clock = Clock()
    first = Stream([started(1), clock.at(25.0, _CUT)])
    collector, streams = _collector(clock, first)
    collector.attach()

    assert collector.summary(25.0) is None
    assert len(streams.calls) == 1 and readers_end()


def test_at_most_one_reattach() -> None:
    collector, streams = _collector(Clock(), Stream([started(1), _CUT]), Stream([_CUT]))
    collector.attach()

    assert collector.summary(25.0) is None
    assert len(streams.calls) == 2 and readers() == []


@pytest.mark.parametrize(
    "refused",
    [OSError("refused"), TimeoutError("handshake"), AuthenticationError("sign in again")],
    ids=["refused", "timed_out", "sign_in"],
)
def test_a_failed_first_open_leaves_the_one_attach_for_after_the_answer(
    refused: BaseException,
) -> None:
    clock = Clock(3.0)
    stream = Stream([started(1), sealed()])
    collector, streams = _collector(clock, refused, stream)
    collector.attach()

    found = collector.summary(25.0)

    assert _copy(found) == _SEALED["capture.frozen_copy_id"]
    assert [options["open_timeout"] for _, options in streams.calls] == [30.0, 22.0]
    assert stream.attached_from is None


def test_a_terminal_before_the_deadline_ends_the_wait() -> None:
    stream = Stream([started(1), result("{}", 2), terminated(sequence=3)])
    collector, streams = _collector(Clock(), stream)
    collector.attach()
    began = time.monotonic()

    assert collector.summary(25.0) is None
    assert time.monotonic() - began < 2.0, "waited the budget out after the terminal"
    assert len(streams.calls) == 1


@pytest.mark.parametrize(
    "broken",
    ["not json", "[1, 2]", frame("error", None, {"code": "stream_failed", "message": "m"})],
    ids=["not_json", "not_an_event", "error_frame"],
)
def test_a_broken_stream_ends_the_reader_and_takes_the_one_reattach(broken: str) -> None:
    second = Stream([sealed()])
    collector, streams = _collector(Clock(), Stream([started(1), broken]), second)
    collector.attach()

    assert _copy(collector.summary(25.0)) == _SEALED["capture.frozen_copy_id"]
    assert second.attached_from == 2 and len(streams.calls) == 2


def test_the_reader_drains_the_stream_while_the_caller_is_elsewhere() -> None:
    """A burst larger than the socket's own queue is read while the GET is still running."""

    burst = [log(n, {"cache.hits": n}) for n in range(1, 41)]
    stream = Stream([*burst, sealed(sequence=41)])
    collector, _ = _collector(Clock(), stream)
    collector.attach()

    assert stream.drained.wait(5.0), "nobody read the stream"
    found = collector.summary(25.0)

    assert _copy(found) == _SEALED["capture.frozen_copy_id"]
    assert collector.progress.last == 41 and collector.progress.result is None


def test_close_stops_the_reader_and_is_idempotent() -> None:
    stream = Stream([started(1)])
    collector, _ = _collector(Clock(), stream)
    collector.attach()

    collector.close()
    collector.close()

    assert len(stream.closed_with) == 1 and readers() == []


def test_close_without_an_attach_is_a_no_op() -> None:
    collector, streams = _collector(Clock())

    collector.close()

    assert streams.calls == [] and readers() == []
