"""The App's runner slot-report listener (OME-2133 spec D3): it subscribes to every runner's
report, records each one in the table, and stops the table whenever the subscription is lost.

WHY the table stops on every loss: the reports sent while the connection is down are gone, so
the App must not keep counting the copies it already holds.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest

from screamingface_engine.adapters.runner_slots_nats import SlotReportListener
from screamingface_engine.runner_slots import SlotCounts, SlotReport, SlotReportTable, encode_report
from screamingface_engine.subjects import slot_report_subject_for


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class _Msg:
    def __init__(self, subject: str, data: bytes) -> None:
        self.subject = subject
        self.data = data


_END = object()


class _FakeSub:
    """A subscription the test feeds: `send` queues a message, `end` ends the iterator."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[Any] = asyncio.Queue()
        self.messages: AsyncIterator[_Msg] = self._iterate()

    def send(self, subject: str, data: bytes) -> None:
        self._queue.put_nowait(_Msg(subject, data))

    def end(self) -> None:
        self._queue.put_nowait(_END)

    async def _iterate(self) -> AsyncIterator[_Msg]:
        while True:
            item = await self._queue.get()
            if item is _END:
                return
            yield item


class _FakeNC:
    def __init__(self, sub: _FakeSub, on_subscribe: Callable[[], None] | None = None) -> None:
        self.sub = sub
        self.subjects: list[str] = []
        self.closed = 0
        self._on_subscribe = on_subscribe

    async def subscribe(self, subject: str) -> _FakeSub:
        self.subjects.append(subject)
        if self._on_subscribe is not None:
            self._on_subscribe()
        return self.sub

    async def close(self) -> None:
        self.closed += 1


class _Connect:
    """Hands out one connection per call; an exception in the list is raised instead."""

    def __init__(self, *outcomes: _FakeNC | Exception) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.times: list[float] = []

    async def __call__(self, url: str, **kwargs: Any) -> _FakeNC:
        self.calls.append((url, kwargs))
        self.times.append(asyncio.get_running_loop().time())
        if not self._outcomes:
            raise ConnectionError("no connection left in this test")
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _table(clock: _Clock) -> SlotReportTable:
    return SlotReportTable(warmup_s=0.0, clock=clock)


def _shows(table: SlotReportTable, expected: SlotCounts) -> Callable[[], bool]:
    return lambda: table.counts() == expected


async def _until(predicate: Callable[[], bool], timeout_s: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.001)


async def _cancel(task: asyncio.Task[None]) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


def _listener(table: SlotReportTable, connect: _Connect) -> SlotReportListener:
    return SlotReportListener("nats://x", table, connect=connect, retry_delay_s=0.01)


@pytest.mark.asyncio
async def test_the_listener_subscribes_to_every_runner_report() -> None:
    nc = _FakeNC(_FakeSub())
    connect = _Connect(nc)
    listener = _listener(_table(_Clock()), connect)

    task = asyncio.create_task(listener.run())
    await _until(lambda: nc.subjects != [])
    await _cancel(task)

    assert nc.subjects == ["url4.runslots.*"]
    assert connect.calls[0][0] == "nats://x"


@pytest.mark.asyncio
async def test_each_decodable_report_is_recorded() -> None:
    table = _table(_Clock())
    sub = _FakeSub()
    listener = _listener(table, _Connect(_FakeNC(sub)))

    task = asyncio.create_task(listener.run())
    sub.send(slot_report_subject_for("r1"), encode_report(SlotReport("r1", busy=3, slots=4)))
    sub.send(
        slot_report_subject_for("r2"),
        encode_report(SlotReport("r2", busy=1, slots=4, draining=True)),
    )
    expected = SlotCounts(live_busy=3, draining_busy=1, live_runners=1, draining_runners=1)
    await _until(_shows(table, expected))
    assert table.counts() == expected
    await _cancel(task)


@pytest.mark.asyncio
async def test_a_malformed_or_wrong_subject_message_is_skipped_and_the_next_is_recorded() -> None:
    table = _table(_Clock())
    sub = _FakeSub()
    listener = _listener(table, _Connect(_FakeNC(sub)))

    task = asyncio.create_task(listener.run())
    sub.send(slot_report_subject_for("r1"), b"not json")
    sub.send("url4.other.r1", encode_report(SlotReport("r1", busy=9, slots=4)))
    sub.send(slot_report_subject_for("r2"), encode_report(SlotReport("r2", busy=2, slots=4)))
    expected = SlotCounts(live_busy=2, draining_busy=0, live_runners=1, draining_runners=0)
    await _until(_shows(table, expected))
    assert table.counts() == expected
    await _cancel(task)


@pytest.mark.asyncio
async def test_the_table_starts_only_after_the_subscribe_completes() -> None:
    table = _table(_Clock())
    seen: list[SlotCounts | None] = []
    nc = _FakeNC(_FakeSub(), on_subscribe=lambda: seen.append(table.counts()))
    listener = _listener(table, _Connect(nc))

    task = asyncio.create_task(listener.run())
    await _until(lambda: table.counts() is not None)
    await _cancel(task)

    assert seen == [None]


@pytest.mark.asyncio
async def test_a_lost_subscription_stops_the_table_and_closes_the_connection() -> None:
    table = _table(_Clock())
    sub = _FakeSub()
    nc = _FakeNC(sub)
    listener = _listener(table, _Connect(nc))

    task = asyncio.create_task(listener.run())
    sub.send(slot_report_subject_for("r1"), encode_report(SlotReport("r1", busy=3, slots=4)))
    await _until(_shows(table, SlotCounts(3, 0, 1, 0)))
    sub.end()
    await _until(lambda: nc.closed == 1)
    await _cancel(task)

    assert table.counts() is None


@pytest.mark.asyncio
async def test_the_connection_callbacks_stop_the_table_and_restart_it_empty() -> None:
    table = _table(_Clock())
    sub = _FakeSub()
    connect = _Connect(_FakeNC(sub))
    listener = _listener(table, connect)

    task = asyncio.create_task(listener.run())
    sub.send(slot_report_subject_for("r1"), encode_report(SlotReport("r1", busy=3, slots=4)))
    await _until(_shows(table, SlotCounts(3, 0, 1, 0)))
    kwargs = connect.calls[0][1]
    await kwargs["disconnected_cb"]()
    assert table.counts() is None
    await kwargs["reconnected_cb"]()
    assert table.counts() == SlotCounts(0, 0, 0, 0)
    await _cancel(task)


@pytest.mark.asyncio
async def test_a_failed_connect_is_retried_after_the_delay_and_served() -> None:
    table = _table(_Clock())
    sub = _FakeSub()
    connect = _Connect(ConnectionError("broker down"), _FakeNC(sub))
    listener = SlotReportListener("nats://x", table, connect=connect, retry_delay_s=0.05)

    task = asyncio.create_task(listener.run())
    sub.send(slot_report_subject_for("r1"), encode_report(SlotReport("r1", busy=2, slots=4)))
    await _until(_shows(table, SlotCounts(2, 0, 1, 0)))
    await _cancel(task)

    assert len(connect.times) == 2
    assert connect.times[1] - connect.times[0] >= 0.04


@pytest.mark.asyncio
async def test_cancelling_run_stops_the_table_and_closes_the_connection() -> None:
    table = _table(_Clock())
    nc = _FakeNC(_FakeSub())
    listener = _listener(table, _Connect(nc))

    task = asyncio.create_task(listener.run())
    await _until(lambda: table.counts() is not None)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert table.counts() is None
    assert nc.closed == 1


class _BadCloseNC(_FakeNC):
    async def close(self) -> None:
        self.closed += 1
        raise OSError("the transport is already gone")


async def _eventually(check: Callable[[], bool]) -> None:
    for _ in range(300):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the condition never held")


@pytest.mark.asyncio
async def test_a_close_that_fails_does_not_end_the_listener() -> None:
    # INVARIANT: only a cancel ends `run`. A dead listener would leave the table stopped, and
    # the sampler on the broker's count, until the App restarts.
    first_sub, second_sub = _FakeSub(), _FakeSub()
    first, second = _BadCloseNC(first_sub), _FakeNC(second_sub)
    table = SlotReportTable(warmup_s=0, clock=_Clock())
    listener = SlotReportListener(
        "nats://test", table, connect=_Connect(first, second), retry_delay_s=0.01
    )
    task = asyncio.create_task(listener.run())
    try:
        first_sub.end()
        await _eventually(lambda: bool(second.subjects))

        report = SlotReport("r1", busy=2, slots=4)
        second_sub.send(slot_report_subject_for("r1"), encode_report(report))
        await _eventually(lambda: table.counts() == SlotCounts(2, 0, 1, 0))
        assert first.closed == 1
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
