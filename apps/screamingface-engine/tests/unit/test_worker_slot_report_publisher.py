"""The worker's slot-report publisher (OME-2133, spec D2): what is pinned here.

Pins spec D2: a report on start, on each busy change (a burst coalesces to the latest count, at
least `min_interval_s` apart), and every `interval_s` with no change. After `set_draining` the
reports say `draining: true` and the refresh goes on. `aclose` sends one `gone: true` report.
Pins the INVARIANT: a failed publish never stops `run`, is retried after `retry_s` with the latest
count, and logs one WARNING per failure streak. No network: the publish is a fake.
"""

import asyncio
import contextlib
import logging

import pytest
from prometheus_client import CollectorRegistry, Counter

from screamingface_engine.runner_slots import SlotReport, decode_report
from screamingface_engine.worker.slot_report import SlotReportPublisher

_LOGGER = "screamingface_engine.worker.slot_report"
_SUBJECT = "url4.runslots.runner-1"
_WRITES = "screamingface_engine_worker_slot_report_writes"


class _FakeNats:
    """Records each publish as (subject, decoded report); can fail every publish."""

    def __init__(self) -> None:
        self.fail = False
        self.calls = 0
        self.call_times: list[float] = []
        self.sent: list[tuple[str, SlotReport]] = []

    async def publish(self, subject: str, payload: bytes) -> None:
        self.calls += 1
        self.call_times.append(asyncio.get_running_loop().time())
        if self.fail:
            raise RuntimeError("no route to the broker")
        report = decode_report(subject, payload)
        assert report is not None
        self.sent.append((subject, report))


def _counter() -> tuple[CollectorRegistry, Counter]:
    registry = CollectorRegistry()
    return registry, Counter(
        _WRITES, "Test copy of the slot-report counter.", ["outcome"], registry=registry
    )


def _count(registry: CollectorRegistry, outcome: str) -> float:
    return registry.get_sample_value(f"{_WRITES}_total", {"outcome": outcome}) or 0.0


def _publisher(
    nats: _FakeNats,
    writes: Counter,
    *,
    interval_s: float = 0.2,
    min_interval_s: float = 0.02,
    retry_s: float = 0.05,
) -> SlotReportPublisher:
    return SlotReportPublisher(
        nats.publish,
        runner_id="runner-1",
        slots=4,
        writes=writes,
        interval_s=interval_s,
        min_interval_s=min_interval_s,
        retry_s=retry_s,
    )


def _records(caplog: pytest.LogCaptureFixture, level: int) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == _LOGGER and r.levelno == level]


async def _wait_until(predicate, timeout_s: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.005)


async def _stop(task: asyncio.Task[None]) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_nothing_is_published_before_the_first_notify() -> None:
    nats = _FakeNats()
    _, writes = _counter()
    pub = _publisher(nats, writes)
    task = asyncio.create_task(pub.run())
    try:
        await asyncio.sleep(0.05)
        assert nats.calls == 0
    finally:
        await _stop(task)


@pytest.mark.asyncio
async def test_the_first_notify_publishes_one_report() -> None:
    nats = _FakeNats()
    registry, writes = _counter()
    # WHY a long interval: this test counts publishes, and a refresh must not add one.
    pub = _publisher(nats, writes, interval_s=10.0)
    task = asyncio.create_task(pub.run())
    try:
        pub.notify(2)
        await _wait_until(lambda: len(nats.sent) == 1)
        await asyncio.sleep(0.05)
        assert nats.sent == [
            (_SUBJECT, SlotReport("runner-1", busy=2, slots=4, draining=False, gone=False))
        ]
        assert _count(registry, "ok") == 1.0
    finally:
        await _stop(task)


@pytest.mark.asyncio
async def test_a_notify_with_the_same_count_publishes_nothing() -> None:
    nats = _FakeNats()
    _, writes = _counter()
    # WHY a long interval: this test counts publishes, and a refresh must not add one.
    pub = _publisher(nats, writes, interval_s=10.0)
    task = asyncio.create_task(pub.run())
    try:
        pub.notify(1)
        await _wait_until(lambda: len(nats.sent) == 1)
        pub.notify(1)
        await asyncio.sleep(0.05)
        assert len(nats.sent) == 1
    finally:
        await _stop(task)


@pytest.mark.asyncio
async def test_a_burst_of_notifies_gives_one_publish_of_the_latest_count() -> None:
    nats = _FakeNats()
    _, writes = _counter()
    # WHY a long interval: this test counts publishes, and a refresh must not add one.
    pub = _publisher(nats, writes, interval_s=10.0)
    task = asyncio.create_task(pub.run())
    try:
        pub.notify(0)
        await _wait_until(lambda: len(nats.sent) == 1)
        pub.notify(1)
        pub.notify(2)
        pub.notify(3)
        await _wait_until(lambda: len(nats.sent) == 2)
        await asyncio.sleep(0.05)
        assert [r.busy for _, r in nats.sent] == [0, 3]
    finally:
        await _stop(task)


@pytest.mark.asyncio
async def test_two_publishes_are_at_least_min_interval_apart() -> None:
    nats = _FakeNats()
    _, writes = _counter()
    pub = _publisher(nats, writes, interval_s=1.0, min_interval_s=0.1)
    task = asyncio.create_task(pub.run())
    try:
        pub.notify(0)
        await _wait_until(lambda: len(nats.sent) == 1)
        pub.notify(1)
        await _wait_until(lambda: len(nats.sent) == 2)
        assert nats.call_times[1] - nats.call_times[0] >= 0.09
    finally:
        await _stop(task)


@pytest.mark.asyncio
async def test_with_no_change_the_report_is_repeated_after_interval() -> None:
    nats = _FakeNats()
    _, writes = _counter()
    pub = _publisher(nats, writes, interval_s=0.1)
    task = asyncio.create_task(pub.run())
    try:
        pub.notify(1)
        await _wait_until(lambda: len(nats.sent) == 2)
        assert nats.call_times[1] - nats.call_times[0] >= 0.09
        assert [r.busy for _, r in nats.sent] == [1, 1]
        assert not any(r.draining for _, r in nats.sent)
    finally:
        await _stop(task)


@pytest.mark.asyncio
async def test_set_draining_publishes_draining_and_the_refresh_keeps_it() -> None:
    nats = _FakeNats()
    _, writes = _counter()
    pub = _publisher(nats, writes)
    task = asyncio.create_task(pub.run())
    try:
        pub.notify(1)
        await _wait_until(lambda: len(nats.sent) == 1)
        pub.set_draining()
        await _wait_until(lambda: sum(1 for _, r in nats.sent if r.draining) >= 2)
        assert not nats.sent[0][1].draining
        drained = [r for _, r in nats.sent if r.draining]
        assert drained[0] == SlotReport("runner-1", busy=1, slots=4, draining=True, gone=False)
        assert all(r.busy == 1 for r in drained)
    finally:
        await _stop(task)


@pytest.mark.asyncio
async def test_a_second_set_draining_publishes_nothing_extra() -> None:
    nats = _FakeNats()
    _, writes = _counter()
    # WHY a long interval: this test counts publishes, and a refresh must not add one.
    pub = _publisher(nats, writes, interval_s=10.0)
    task = asyncio.create_task(pub.run())
    try:
        pub.notify(1)
        await _wait_until(lambda: len(nats.sent) == 1)
        pub.set_draining()
        await _wait_until(lambda: len(nats.sent) == 2)
        pub.set_draining()
        seen = len(nats.sent)
        await asyncio.sleep(0.05)
        assert len(nats.sent) == seen
    finally:
        await _stop(task)


@pytest.mark.asyncio
async def test_a_failed_publish_is_counted_and_retried_after_retry_s() -> None:
    nats = _FakeNats()
    nats.fail = True
    registry, writes = _counter()
    pub = _publisher(nats, writes, retry_s=0.1)
    task = asyncio.create_task(pub.run())
    try:
        pub.notify(2)
        await _wait_until(lambda: nats.calls == 1)
        nats.fail = False
        await _wait_until(lambda: len(nats.sent) == 1)
        assert nats.call_times[1] - nats.call_times[0] >= 0.09
        assert nats.sent[0][1].busy == 2
        assert _count(registry, "error") == 1.0
        assert _count(registry, "ok") == 1.0
    finally:
        await _stop(task)


@pytest.mark.asyncio
async def test_the_retry_carries_the_latest_count() -> None:
    nats = _FakeNats()
    nats.fail = True
    _, writes = _counter()
    # The retry delay cannot fire inside the test: only a new count can wake the retry.
    pub = _publisher(nats, writes, retry_s=10.0)
    task = asyncio.create_task(pub.run())
    try:
        pub.notify(2)
        await _wait_until(lambda: nats.calls == 1)
        nats.fail = False
        pub.notify(3)
        await _wait_until(lambda: len(nats.sent) == 1)
        assert nats.sent[0][1].busy == 3
    finally:
        await _stop(task)


@pytest.mark.asyncio
async def test_one_warning_per_streak_then_debug_then_one_info_when_it_works_again(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    nats = _FakeNats()
    nats.fail = True
    _, writes = _counter()
    pub = _publisher(nats, writes, retry_s=0.01)
    task = asyncio.create_task(pub.run())
    try:
        pub.notify(1)
        await _wait_until(lambda: nats.calls >= 3)
        assert len(_records(caplog, logging.WARNING)) == 1
        assert len(_records(caplog, logging.DEBUG)) >= 2

        nats.fail = False
        await _wait_until(lambda: len(nats.sent) == 1)
        assert len(_records(caplog, logging.INFO)) == 1
        assert len(_records(caplog, logging.WARNING)) == 1

        # A NEW streak warns again.
        nats.fail = True
        pub.notify(2)
        await _wait_until(lambda: len(_records(caplog, logging.WARNING)) == 2)
    finally:
        await _stop(task)


@pytest.mark.asyncio
async def test_aclose_publishes_one_gone_report() -> None:
    nats = _FakeNats()
    _, writes = _counter()
    pub = _publisher(nats, writes)
    pub.notify(2)
    await pub.aclose()
    assert nats.sent == [
        (_SUBJECT, SlotReport("runner-1", busy=2, slots=4, draining=False, gone=True))
    ]


@pytest.mark.asyncio
async def test_aclose_with_a_failing_publish_does_not_raise() -> None:
    nats = _FakeNats()
    nats.fail = True
    _, writes = _counter()
    pub = _publisher(nats, writes)
    pub.notify(1)
    await pub.aclose()
    assert nats.calls == 1
    assert nats.sent == []


@pytest.mark.asyncio
async def test_cancelling_run_ends_it_with_cancelled_error_only() -> None:
    nats = _FakeNats()
    nats.fail = True
    _, writes = _counter()
    # A long retry: the task is parked in the retry wait when it is cancelled.
    pub = _publisher(nats, writes, retry_s=10.0)
    task = asyncio.create_task(pub.run())
    pub.notify(1)
    await _wait_until(lambda: nats.calls == 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_notify_and_set_draining_do_no_io_and_never_raise() -> None:
    nats = _FakeNats()
    _, writes = _counter()
    pub = _publisher(nats, writes)
    pub.notify(1)
    pub.notify(1)
    pub.notify(2)
    pub.set_draining()
    pub.set_draining()
    assert nats.calls == 0
    assert nats.sent == []
