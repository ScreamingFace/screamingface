"""The one outcome writer while some of its writes fail (E5 P1 spec R4).

FEATURE: first-class Runs. STORY: as a researcher, my Candidate settles even while another Run's
write hangs or fails, and once the database is back it settles with no further outcome to wake it.
INVARIANT: one write at a time, whatever waits; a topic's outcomes are written in their order.
INVARIANT: a consumer that ends never leaves a write running, and a pull that fails never cuts one.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import asynccontextmanager
from decimal import Decimal
from functools import partial
from typing import Any, cast
from uuid import UUID

import pytest

from screamingface_engine.adapters.memory import InMemoryCandidateOutcomeStream
from screamingface_engine.candidate_outcomes import CandidateOutcome, OutcomeDelivery
from screamingface_engine.outcome_flow import OutcomeFlow
from screamingface_engine.runs.consumer import IN_PLACE_TRIES, OutcomeWriter
from screamingface_engine.runs.writer_alarm import WriterAlarm

pytestmark = pytest.mark.asyncio

OUTCOME = CandidateOutcome("succeeded", None, Decimal("0.25"), record={"score": 1})
PROPOSAL = CandidateOutcome("succeeded", admission_id=UUID(int=1))


class _Stream:
    """A stream the test feeds: a delivery, or the error the next pull ends with."""

    def __init__(self, *, ack_wait_s: float = 30) -> None:
        self.flow = OutcomeFlow(ack_wait_s=ack_wait_s)
        self.items: asyncio.Queue[OutcomeDelivery | Exception] = asyncio.Queue()
        self.taken = 0
        self.consumers = 0
        self.acked: list[str] = []
        self.extended: Counter[str] = Counter()
        self.refuses_extensions = False
        self.refuses_acks = 0

    def put(self, topic: str, key: str = "", outcome: CandidateOutcome = OUTCOME) -> None:
        key = key or topic
        self.items.put_nowait(
            OutcomeDelivery(
                topic,
                outcome,
                partial(self._ack, key),
                key=key,
                _extend=partial(self._extend, key),
                _release=partial(self.flow.settled, key),
            )
        )

    async def _ack(self, key: str) -> None:
        if self.refuses_acks:
            self.refuses_acks -= 1
            raise ConnectionError("the link is down")
        self.acked.append(key)
        self.flow.settled(key)

    async def _extend(self, key: str) -> None:
        if self.refuses_extensions:
            raise ConnectionError("the link is down")
        self.extended[key] += 1

    async def probe(self) -> None:
        return None

    async def consume(self) -> AsyncGenerator[OutcomeDelivery, None]:
        self.consumers += 1
        self.flow.binding()
        try:
            while True:
                item = await self.items.get()
                if isinstance(item, Exception):
                    raise item
                self.taken += 1
                self.flow.fetched([item.key])
                yield item
        finally:
            self.flow.released()


class _Registry:
    """Fails the topics in ``down``, hangs on those in ``hangs``, and counts writes at once."""

    def __init__(self) -> None:
        self.down: set[str] = set()
        self.up_after: tuple[str, int] | None = None
        """The topic, and which of its failures is the outage's last."""
        self.hangs: dict[str, asyncio.Event] = {}
        self.tries: Counter[str] = Counter()
        self.settled: list[tuple[str, CandidateOutcome]] = []
        self.active = self.most_active = 0
        self.log: list[str] = []

    @property
    def topics(self) -> list[str]:
        return [topic for topic, _ in self.settled]

    async def settle(self, topic: str, outcome: CandidateOutcome) -> bool:
        self.tries[topic] += 1
        self.active += 1
        self.most_active = max(self.most_active, self.active)
        try:
            await asyncio.sleep(0)
            if topic in self.hangs:
                await self.hangs[topic].wait()
            if topic in self.down:
                if self.up_after == (topic, self.tries[topic]):
                    self.down = set()
                raise ConnectionError("the database is down")
            self.settled.append((topic, outcome))
            return True
        except asyncio.CancelledError:
            # The clean-up a cancelled transaction still has to do.
            await asyncio.sleep(0.05)
            self.log.append("cancelled write ended")
            raise
        finally:
            self.active -= 1


@asynccontextmanager
async def _writing(writer: OutcomeWriter) -> AsyncIterator[asyncio.Task[None]]:
    task = asyncio.create_task(writer.run())
    try:
        yield task
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def _until(condition: Callable[[], object], timeout: float = 3) -> None:
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.005)


def _writer(stream: _Stream, registry: _Registry, **options: Any) -> OutcomeWriter:
    options.setdefault("retry_s", 0.02)
    return OutcomeWriter(cast(Any, stream), registry, **options)


async def test_one_failed_write_is_tried_again_with_no_further_traffic() -> None:
    """The writer wakes by its own clock: nothing else is published, and nothing delivered."""
    stream, registry = InMemoryCandidateOutcomeStream(ack_wait_s=30), _Registry()
    registry.down = {"t1"}
    registry.up_after = ("t1", 1)
    async with _writing(OutcomeWriter(stream, registry, retry_s=0.05)):
        await stream.publish("t1", OUTCOME)
        await _until(lambda: registry.settled)

    ((topic, written),) = registry.settled
    assert (topic, written.record, written.cost_usd) == ("t1", {"score": 1}, Decimal("0.25"))
    assert registry.tries["t1"] == 2
    assert stream._delivered == 1


async def test_a_topic_whose_writes_fail_holds_no_other_topic_back() -> None:
    stream, registry = InMemoryCandidateOutcomeStream(ack_wait_s=30), _Registry()
    registry.down = {"bad"}
    async with _writing(OutcomeWriter(stream, registry, retry_s=2)):
        await stream.publish("bad", OUTCOME)
        await _until(lambda: registry.tries["bad"])
        for topic in ("t1", "t2", "t3"):
            await stream.publish(topic, OUTCOME)
        await _until(lambda: len(registry.settled) == 3, timeout=1.8)

        assert registry.topics == ["t1", "t2", "t3"]
        assert registry.tries["bad"] == 1

    assert registry.most_active == 1


async def test_later_outcomes_of_a_failing_topic_wait_behind_its_first() -> None:
    stream, registry = _Stream(), _Registry()
    registry.down = {"t"}
    outcomes = [CandidateOutcome("failed", f"code_{n}") for n in range(3)]
    async with _writing(_writer(stream, registry)):
        for number, outcome in enumerate(outcomes):
            stream.put("t", f"k{number}", outcome)
        await _until(lambda: registry.tries["t"] >= 3)
        registry.down = set()
        await _until(lambda: len(registry.settled) == 3)

    assert [outcome for _, outcome in registry.settled] == outcomes
    assert stream.acked == ["k0", "k1", "k2"]


async def test_topics_that_fail_together_are_tried_again_oldest_first() -> None:
    stream, registry = _Stream(), _Registry()
    registry.down = {f"t{n}" for n in range(5)}
    # WHY the last topic's failure: an outage that ends within a round lets the rest of it go first.
    registry.up_after = ("t4", 2)
    async with _writing(_writer(stream, registry, retry_s=0.05)):
        for n in range(5):
            stream.put(f"t{n}")
            await asyncio.sleep(0.007)
        await _until(lambda: len(registry.settled) == 5)

    assert registry.topics == [f"t{n}" for n in range(5)]


async def test_an_outcome_delivered_again_while_it_waits_is_written_once() -> None:
    stream, registry = _Stream(), _Registry()
    registry.down = {"t"}
    async with _writing(_writer(stream, registry)):
        stream.put("t", "same")
        await _until(lambda: registry.tries["t"])
        stream.put("t", "same")
        await _until(lambda: stream.taken == 2)
        assert stream.flow.held == 1
        registry.down = set()
        await _until(lambda: stream.acked)
        await asyncio.sleep(0.1)

    assert len(registry.settled) == 1
    assert stream.acked == ["same"]


async def test_a_writer_that_holds_all_it_may_takes_no_more_until_one_is_written() -> None:
    stream, registry = _Stream(), _Registry()
    registry.down = {f"t{n}" for n in range(6)}
    async with _writing(_writer(stream, registry, max_parked=4, retry_s=0.05)):
        for n in range(6):
            stream.put(f"t{n}")
        await _until(lambda: stream.flow.pulls_paused)
        await asyncio.sleep(0.05)
        assert (stream.taken, stream.flow.held) == (4, 4)

        registry.down = set()
        await _until(lambda: len(registry.settled) == 6)
        await _until(lambda: not stream.flow.held)
        assert not stream.flow.pulls_paused


async def test_what_the_writer_holds_is_extended_and_what_it_acked_is_not() -> None:
    stream, registry = _Stream(ack_wait_s=0.3), _Registry()
    registry.down = {"waits"}
    async with _writing(_writer(stream, registry, retry_s=10)):
        stream.put("done")
        stream.put("waits")
        await _until(lambda: stream.extended["waits"] >= 3)

    assert stream.extended["done"] == 0


async def test_the_write_in_hand_is_extended_too() -> None:
    stream, registry = _Stream(ack_wait_s=0.3), _Registry()
    registry.hangs = {"t": asyncio.Event()}
    async with _writing(_writer(stream, registry)):
        stream.put("t")
        await _until(lambda: stream.extended["t"] >= 2)
        registry.hangs["t"].set()
        await _until(lambda: stream.acked == ["t"])


async def test_an_extension_that_fails_stops_no_write() -> None:
    stream, registry = _Stream(ack_wait_s=0.3), _Registry()
    stream.refuses_extensions = True
    registry.down = {"t"}
    async with _writing(_writer(stream, registry, retry_s=0.05)):
        stream.put("t")
        await asyncio.sleep(0.25)
        registry.down = set()
        await _until(lambda: stream.acked == ["t"])

    assert stream.consumers == 1


async def test_a_committed_outcome_whose_ack_fails_is_left_to_come_again() -> None:
    stream, registry = _Stream(), _Registry()
    stream.refuses_acks = 1
    async with _writing(_writer(stream, registry)):
        stream.put("t1")
        stream.put("t2")
        await _until(lambda: stream.acked == ["t2"])
        assert stream.flow.held == 0
        stream.put("t1")
        await _until(lambda: stream.acked == ["t2", "t1"])

    assert stream.consumers == 1


async def test_only_the_first_and_the_last_failure_of_an_outcome_log_a_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A full writer tries again every outcome it holds: a traceback each would flood the log."""
    stream, registry = _Stream(), _Registry()
    registry.down = {"t"}
    async with _writing(_writer(stream, registry, retry_s=0.005)):
        stream.put("t")
        await _until(lambda: registry.tries["t"] == IN_PLACE_TRIES and not stream.flow.held)

    failures = [r for r in caplog.records if "could not write" in r.getMessage()]
    assert [bool(r.exc_info) for r in failures] == [True, *[False] * (IN_PLACE_TRIES - 2), True]
    assert all("ConnectionError" in (r.exc_text or r.getMessage()) for r in failures)


async def test_an_outcome_given_up_leaves_the_rest_of_its_topic_and_the_consumer() -> None:
    stream, registry = _Stream(), _Registry()
    registry.down = {"t"}
    async with _writing(_writer(stream, registry, retry_s=0.005)):
        stream.put("t", "first")
        stream.put("t", "second")
        await _until(lambda: registry.tries["t"] > IN_PLACE_TRIES)
        assert stream.flow.held == 1
        registry.down = set()
        await _until(lambda: stream.acked == ["second"])

    assert stream.consumers == 1


async def test_a_pull_that_fails_never_cuts_the_write_in_hand() -> None:
    """INVARIANT: the write ends, then what waits goes back, then a new pull starts."""
    stream, registry = _Stream(), _Registry()
    registry.hangs = {"t1": asyncio.Event()}
    async with _writing(_writer(stream, registry)):
        stream.put("t1")
        stream.put("t2")
        await _until(lambda: registry.active and stream.taken == 2)
        stream.items.put_nowait(ConnectionError("the pull failed"))
        await asyncio.sleep(0.1)
        assert registry.active == 1
        assert stream.consumers == 1
        assert stream.flow.held == 1, "the write in hand still counts, what waited does not"

        registry.hangs["t1"].set()
        await _until(lambda: stream.consumers == 2)
        assert stream.acked == ["t1"]
        assert registry.topics == ["t1"], "what waited went back to the stream"
        assert stream.flow.held == 0

    assert registry.log == []


async def test_a_pull_that_fails_beside_a_failing_write_leaves_nothing_held() -> None:
    stream, registry = _Stream(), _Registry()
    registry.hangs, registry.down = {"t1": asyncio.Event()}, {"t1"}
    async with _writing(_writer(stream, registry)):
        stream.put("t1")
        await _until(lambda: registry.active)
        stream.items.put_nowait(ConnectionError("the pull failed"))
        await asyncio.sleep(0.02)
        registry.hangs["t1"].set()
        await _until(lambda: stream.consumers == 2)
        assert stream.flow.held == 0

    assert stream.acked == []


async def test_a_cancelled_writer_ends_its_write_before_it_lets_anything_go() -> None:
    stream, registry = _Stream(), _Registry()
    registry.hangs = {"t1": asyncio.Event()}
    released = stream.flow.released
    stream.flow.released = lambda: (registry.log.append("released"), released())[1]
    async with _writing(_writer(stream, registry)) as task:
        stream.put("t1")
        stream.put("t2")
        await _until(lambda: registry.active and stream.taken == 2)
        task.cancel()
        await asyncio.sleep(0.01)
        # WHY twice: a shutdown that is itself cut short must not leave the write behind.
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

        assert registry.active == 0
        assert registry.log == ["cancelled write ended", "released"]
        assert stream.flow.held == 0
        assert stream.acked == []


async def test_a_long_first_settlement_of_a_proposal_is_never_cut() -> None:
    """A valid one is several transactions and a stop, longer than any limit of an ordinary write.
    The limits on what waits are checked only between tries."""

    class _Slow:
        asked = 0

        async def settle(self, topic: str, outcome: CandidateOutcome) -> bool:
            self.asked += 1
            await asyncio.sleep(0.3)
            return True

    stream, registry, prepared = _Stream(ack_wait_s=0.3), _Registry(), _Slow()
    async with _writing(_writer(stream, registry, prepared=prepared, max_park_age_s=0.1)):
        stream.put("t", outcome=PROPOSAL)
        await _until(lambda: stream.acked == ["t"])

    assert prepared.asked == 1
    assert registry.settled == []


async def test_a_full_writer_in_a_healthy_long_settlement_is_saturated_not_stalled() -> None:
    settling = asyncio.Event()

    class _Slow:
        async def settle(self, topic: str, outcome: CandidateOutcome) -> bool:
            if outcome.admission_id is None:
                return False
            await settling.wait()
            return True

    stream, registry = _Stream(), _Registry()
    writer = _writer(stream, registry, prepared=_Slow(), max_parked=4)
    writer.alarm = WriterAlarm(stream.flow, tick_s=0.01, stall_s=0.1, prepared_stall_s=5)
    async with _writing(writer):
        stream.put("slow", outcome=PROPOSAL)
        for n in range(5):
            stream.put(f"t{n}")
        await _until(lambda: stream.flow.pulls_paused)
        await asyncio.sleep(0.3)
        assert not writer.alarm.stalled
        settling.set()
        await _until(lambda: len(registry.settled) == 5)

    assert stream.acked == ["slow", *(f"t{n}" for n in range(5))]


async def test_a_full_writer_whose_database_is_down_is_reported_and_keeps_its_pull() -> None:
    stream, registry = _Stream(), _Registry()
    registry.down = {f"t{n}" for n in range(4)}
    writer = _writer(stream, registry, max_parked=4, retry_s=0.2)
    writer.alarm = WriterAlarm(stream.flow, tick_s=0.01, stall_s=0.15)
    async with _writing(writer):
        for n in range(4):
            stream.put(f"t{n}")
        await _until(lambda: writer.alarm.stalled)
        assert stream.flow.pulls_paused
        registry.down = set()
        await _until(lambda: len(registry.settled) == 4)
        await _until(lambda: not writer.alarm.stalled)

    assert sorted(registry.topics) == ["t0", "t1", "t2", "t3"]
    assert (stream.consumers, stream.flow.rebinds) == (1, 0)
