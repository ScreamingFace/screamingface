"""The stall alarm's exact limits, and that it is raised and ended once (E5 P1 spec R4).

FEATURE: first-class Runs. STORY: as an operator, I am told once that outcomes are not being
written, in time however slowly the broker answers, and told that it ended only when it did.
INVARIANT: a limit is a minimum too, whatever the phase of the ticks, where the start is known.
That of deliveries that go up is an estimate: while every probe is answered the alarm is never late,
and may be early by the time an answer takes.

WHY the real loop on a clock of its own: the limits are minutes, and the ticks, the probes that
take seconds and the wake-ups between them are what is under test.
"""

from __future__ import annotations

import asyncio
import logging
import selectors
from collections.abc import Callable, Coroutine, Iterator
from typing import Any

import pytest

from screamingface_engine.outcome_flow import OutcomeBacklog, OutcomeFlow
from screamingface_engine.runs.writer_alarm import WriterAlarm

EMPTY = OutcomeBacklog(delivered=5, ack_floor=5)
AGAIN = "candidate outcomes are being written again"
# How often a test looks at the alarm, and how far a wake-up may be off.
LOOK_S = 0.01
SLACK_S = 2 * LOOK_S


class _Skipping(selectors.SelectSelector):
    """Waits by moving the clock."""

    now = 0.0

    def select(self, timeout: float | None = None) -> Any:
        self.now += timeout or 0.0
        return super().select(0)


class _SkippingLoop(asyncio.SelectorEventLoop):
    def __init__(self) -> None:
        self._clock = _Skipping()
        super().__init__(self._clock)

    def time(self) -> float:
        return self._clock.now


@pytest.fixture
def run() -> Iterator[Callable[[Coroutine[Any, Any, None]], None]]:
    loop = _SkippingLoop()
    try:
        yield lambda work: loop.run_until_complete(asyncio.wait_for(work, 100_000))
    finally:
        loop.close()


class _Watched:
    """An alarm over a pull that works. ``broker`` tells, at a moment, what the consumer is; each
    probe is answered ``latency_s`` after it began, with what was so then or, ``late``, with what is
    so by now."""

    def __init__(self, *, latency_s: float = 0.0, late: bool = False) -> None:
        clock = asyncio.get_running_loop().time
        self.clock = clock
        self.latency_s = latency_s
        self.late = late
        self.broker: Callable[[float], OutcomeBacklog | None] = lambda now: EMPTY
        self.flow = OutcomeFlow(ack_wait_s=30, clock=clock)
        self.alarm = WriterAlarm(self.flow, probe=self._probe)
        self.flow.binding()
        self.flow.bound()
        self.flow.fetched([])

    async def __aenter__(self) -> _Watched:
        self._task = asyncio.create_task(self.alarm.run())
        return self

    async def __aexit__(self, *exc: object) -> None:
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)

    async def _probe(self) -> None:
        started = self.clock()
        backlog = self.broker(started)
        await asyncio.sleep(self.latency_s)
        if self.late:
            backlog = self.broker(self.clock())
        if backlog is None:
            self.flow.probe_failed(started, linked=False)
        else:
            self.flow.probed(backlog, started)

    async def until(self, moment: float) -> None:
        await asyncio.sleep(moment - self.clock())

    async def fired(self) -> float:
        while not self.alarm.stalled:
            await asyncio.sleep(LOOK_S)
        return self.clock()


def _looping(onset: float, *, before: int) -> Callable[[float], OutcomeBacklog]:
    """One outcome delivered every second from ``onset``, and never written."""

    def broker(now: float) -> OutcomeBacklog:
        if now < onset:
            return OutcomeBacklog(delivered=before, ack_floor=before)
        delivered = before + 1 + int(now - onset)
        return OutcomeBacklog(ack_pending=1, delivered=delivered, ack_floor=before)

    return broker


@pytest.mark.parametrize("latency_s", [0.0, 0.5, 4.0, 4.9])
@pytest.mark.parametrize("onset", [0.1, 2.5, 4.95])
def test_a_redelivery_loop_is_reported_in_time_however_slow_the_answers(
    run: Callable[..., None], onset: float, latency_s: float
) -> None:
    async def check() -> None:
        async with _Watched(latency_s=latency_s) as watched:
            watched.broker = _looping(onset, before=5)
            assert 30 <= await watched.fired() - onset <= 35 + SLACK_S

    run(check())


@pytest.mark.parametrize("onset", [0.1, 4.0, 5.1, 8.0, 9.8])
def test_a_loop_seen_at_the_end_of_a_slow_answer_is_never_reported_late(
    run: Callable[..., None], onset: float
) -> None:
    """Two slow answers place its start within ten seconds, no closer. INVARIANT: the alarm takes
    the earliest start it may have had, so it can come early by a tick and never late."""

    async def check() -> None:
        async with _Watched(latency_s=4.9, late=True) as watched:
            watched.broker = _looping(onset, before=5)
            assert 25 <= await watched.fired() - onset <= 35 + SLACK_S

    run(check())


@pytest.mark.parametrize("latency_s", [0.0, 4.0])
def test_a_redelivery_loop_the_first_answer_already_shows_is_reported_in_time(
    run: Callable[..., None], latency_s: float
) -> None:
    """The first probe failed, so nothing says what the consumer was before the loop."""

    async def check() -> None:
        async with _Watched(latency_s=latency_s) as watched:
            loops = _looping(0.1, before=0)
            watched.broker = lambda now: None if now < 5 else loops(now)
            assert await watched.fired() - 0.1 <= 35 + SLACK_S

    run(check())


@pytest.mark.parametrize("latency_s", [0.0, 4.9])
def test_a_loop_after_a_commit_counts_from_the_commit(
    run: Callable[..., None], latency_s: float
) -> None:
    async def check() -> None:
        async with _Watched(latency_s=latency_s, late=True) as watched:
            watched.broker = _looping(0.1, before=5)
            await watched.until(28)
            watched.alarm.committed()
            assert 58 <= await watched.fired() <= 63 + SLACK_S

    run(check())


@pytest.mark.parametrize("latency_s", [0.0, 4.9])
@pytest.mark.parametrize("began", [0.1, 2.5, 4.95, 8.0])
def test_a_write_is_given_all_of_its_limit(
    run: Callable[..., None], began: float, latency_s: float
) -> None:
    async def check() -> None:
        async with _Watched(latency_s=latency_s, late=True) as watched:
            await watched.until(began)
            # Its outcome was delivered before the last probe: nothing goes up while it runs.
            watched.broker = lambda now: OutcomeBacklog(ack_pending=1, delivered=5, ack_floor=4)
            watched.flow.fetched(["reply-1"])
            watched.alarm.writing()
            assert 30 <= await watched.fired() - began <= 30 + SLACK_S

    run(check())


@pytest.mark.parametrize("latency_s", [0.0, 4.0, 4.9])
@pytest.mark.parametrize("began", [0.1, 2.5, 4.95, 8.0])
def test_a_write_whose_deliveries_go_up_may_be_reported_early_by_one_answer(
    run: Callable[..., None], began: float, latency_s: float
) -> None:
    """The start of the rise is an estimate, no closer than the time an answer takes."""

    async def check() -> None:
        async with _Watched(latency_s=latency_s, late=True) as watched:
            await watched.until(began)
            watched.broker = _looping(began, before=5)
            watched.flow.fetched(["reply-1"])
            watched.alarm.writing()
            assert 30 - latency_s <= await watched.fired() - began <= 35 + SLACK_S

    run(check())


@pytest.mark.parametrize("fails", [False, True], ids=["in hand", "failed"])
@pytest.mark.parametrize("wrote", [6.0, 9.0])
def test_a_write_begun_before_the_rise_is_seen_does_not_put_the_alarm_off(
    run: Callable[..., None], wrote: float, fails: bool
) -> None:
    """The answer that shows the rise takes 4.9 s, and an ordinary write starts meanwhile."""

    async def check() -> None:
        async with _Watched(latency_s=4.9) as watched:
            watched.broker = _looping(0.1, before=5)
            await watched.until(wrote)
            watched.flow.fetched(["reply-1"])
            watched.alarm.writing()
            if fails:
                watched.alarm.failed()
            assert 30 - 4.9 <= await watched.fired() - 0.1 <= 35 + SLACK_S

    run(check())


def _silent(
    begins: float, ends: float, broker: Callable[[float], OutcomeBacklog]
) -> Callable[[float], OutcomeBacklog | None]:
    """``broker``, which does not answer the probes sent from ``begins`` until ``ends``."""
    return lambda now: None if begins <= now < ends else broker(now)


@pytest.mark.parametrize("latency_s", [0.0, 4.0])
@pytest.mark.parametrize("onset", [4.0, 15.0, 29.9])
def test_a_rise_found_after_unanswered_probes_counts_from_the_probe_that_found_it(
    run: Callable[..., None], onset: float, latency_s: float
) -> None:
    """Nothing says when in the silence it began, so the alarm may be late by as much as the
    silence, and is never early by it. The probe sent at 30 is the first one answered again."""

    async def check() -> None:
        async with _Watched(latency_s=latency_s) as watched:
            watched.broker = _silent(4, 29, _looping(onset, before=5))
            assert 60 <= await watched.fired() <= 60 + SLACK_S

    run(check())


def test_a_loop_the_first_answer_shows_after_a_silent_start_is_not_reported_early(
    run: Callable[..., None],
) -> None:
    async def check() -> None:
        async with _Watched() as watched:
            watched.broker = _silent(0, 24, _looping(24.9, before=5))
            assert 60 <= await watched.fired() <= 60 + SLACK_S

    run(check())


@pytest.mark.parametrize(("onset", "latency_s"), [(29.99, 0.0), (34.89, 4.9)])
@pytest.mark.parametrize("silent_s", [0.0, 25.0])
def test_a_rise_after_a_first_answer_that_shows_none_is_early_by_one_answer_at_most(
    run: Callable[..., None], silent_s: float, onset: float, latency_s: float
) -> None:
    """One outcome is delivered and not acked, once, when the first answer comes. INVARIANT: a
    silence before that answer takes nothing from the limit of what begins after it."""

    def broker(now: float) -> OutcomeBacklog:
        delivered = 5 if now < onset else 6 + int(now - onset)
        return OutcomeBacklog(ack_pending=1, delivered=delivered, ack_floor=4)

    async def check() -> None:
        async with _Watched(latency_s=latency_s, late=True) as watched:
            watched.broker = _silent(0, silent_s, broker)
            assert 60 <= await watched.fired() <= 60 + SLACK_S

    run(check())


def test_unanswered_probes_do_not_put_off_a_rise_already_seen(run: Callable[..., None]) -> None:
    async def check() -> None:
        async with _Watched() as watched:
            watched.broker = _silent(9, 29, _looping(0.1, before=5))
            assert 30 <= await watched.fired() - 0.1 <= 35 + SLACK_S

    run(check())


def test_a_first_settlement_has_its_limit_whatever_goes_up_or_failed_before(
    run: Callable[..., None],
) -> None:
    async def check() -> None:
        async with _Watched(latency_s=4.9) as watched:
            watched.broker = _looping(0.1, before=5)
            await watched.until(6)
            watched.flow.fetched(["reply-1", "reply-2"])
            watched.alarm.writing()
            watched.alarm.failed()
            await watched.until(12)
            watched.alarm.writing(prepared=True)
            assert 120 <= await watched.fired() - 12 <= 120 + SLACK_S

    run(check())


@pytest.mark.parametrize("paused", [False, True])
@pytest.mark.parametrize("began", [0.1, 2.5, 4.95])
def test_a_prepared_settlement_is_given_all_of_its_limit(
    run: Callable[..., None], began: float, paused: bool
) -> None:
    async def check() -> None:
        async with _Watched() as watched:
            await watched.until(began)
            watched.flow.fetched(["reply-1"])
            watched.flow.pause(paused)
            watched.alarm.writing(prepared=True)
            assert 120 <= await watched.fired() - began <= 125 + SLACK_S

    run(check())


def _told(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        "ended" if record.getMessage() == AGAIN else record.levelname
        for record in caplog.records
        if record.name == "screamingface_engine.runs.writer_alarm"
    ]


def _unbind(watched: _Watched) -> None:
    watched.flow.released()


def _bind(watched: _Watched) -> None:
    watched.flow.bound()
    watched.flow.fetched([])


@pytest.mark.parametrize(
    ("breaks", "heals"),
    [
        pytest.param(_unbind, _bind, id="a pull that cannot be bound"),
        pytest.param(
            lambda watched: watched.flow.pause(True),
            lambda watched: watched.flow.pause(False),
            id="a writer that does not pull",
        ),
    ],
)
def test_an_empty_stream_ends_no_alarm_whose_cause_lasts(
    run: Callable[..., None],
    caplog: pytest.LogCaptureFixture,
    breaks: Callable[[_Watched], None],
    heals: Callable[[_Watched], None],
) -> None:
    """INVARIANT: one alarm is one error and, once it is over, one notice, however many probes find
    the stream empty meanwhile."""

    async def check() -> None:
        async with _Watched() as watched:
            await watched.until(2)
            breaks(watched)
            await watched.until(200)
            assert _told(caplog) == ["ERROR"]
            assert watched.alarm.stalled

            heals(watched)
            await watched.until(206)
            assert _told(caplog) == ["ERROR", "ended"]
            assert not watched.alarm.stalled

    with caplog.at_level(logging.INFO):
        run(check())


def test_a_broker_that_answers_again_ends_no_alarm_before_the_pull_is_bound(
    run: Callable[..., None], caplog: pytest.LogCaptureFixture
) -> None:
    async def check() -> None:
        async with _Watched() as watched:
            watched.broker = lambda now: None
            await watched.until(60)
            watched.flow.released()
            watched.broker = lambda now: EMPTY
            await watched.until(80)
            assert _told(caplog) == ["ERROR"]

            _bind(watched)
            await watched.until(86)
            assert _told(caplog) == ["ERROR", "ended"]

    with caplog.at_level(logging.INFO):
        run(check())


def test_a_commit_ends_no_alarm_of_a_pull_that_cannot_be_bound(
    run: Callable[..., None], caplog: pytest.LogCaptureFixture
) -> None:
    """A write in hand may finish after its pull broke."""

    async def check() -> None:
        async with _Watched() as watched:
            watched.flow.fetched(["reply-1"])
            watched.alarm.writing(prepared=True)
            watched.flow.released()
            await watched.until(60)
            watched.alarm.committed()
            await watched.until(80)
            assert _told(caplog) == ["ERROR"]

    with caplog.at_level(logging.INFO):
        run(check())


def test_a_full_writer_that_commits_again_is_no_longer_stalled(
    run: Callable[..., None], caplog: pytest.LogCaptureFixture
) -> None:
    """A long backlog keeps it full while it drains, one commit after another."""

    async def check() -> None:
        async with _Watched() as watched:
            watched.broker = lambda now: OutcomeBacklog(pending=9, ack_pending=128, delivered=133)
            watched.flow.fetched([f"reply-{index}" for index in range(128)])
            watched.flow.pause(True)
            watched.alarm.writing()
            watched.alarm.failed()
            await watched.until(60)
            for _ in range(10):
                watched.alarm.writing()
                await asyncio.sleep(9)
                watched.alarm.committed()
            assert _told(caplog) == ["ERROR", "ended"]

            assert 30 <= await watched.fired() - 150 <= 35 + SLACK_S

    with caplog.at_level(logging.INFO):
        run(check())
