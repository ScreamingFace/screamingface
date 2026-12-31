"""What the outcome writer holds stays its own, one outcome at a time (E5 P1 spec R4).

FEATURE: first-class Runs. STORY: as an operator, one message whose extension fails does not have
the broker deliver every other outcome again.
INVARIANT: each outcome held is extended on its own: no other one's failure, or wait, is its own.
"""

from __future__ import annotations

import asyncio
import logging
from functools import partial

import pytest
from test_outcome_writer_parked import OUTCOME, _Registry, _Stream, _until, _writer, _writing

from screamingface_engine.outcome_delivery import OutcomeDelivery

pytestmark = pytest.mark.asyncio

TOPICS = ["first", "second", "third"]


class _OneBad(_Stream):
    """Cannot extend ``bad``: it fails, or waits for ever when ``hangs``."""

    def __init__(self, bad: str, *, hangs: bool = False) -> None:
        super().__init__(ack_wait_s=0.3)
        self.bad = bad
        self.hangs = hangs

    async def _extend(self, key: str) -> None:
        if key != self.bad:
            await super()._extend(key)
        elif self.hangs:
            await asyncio.Event().wait()
        else:
            raise ConnectionError("the link is down")


@pytest.mark.parametrize("hangs", [False, True], ids=["fails", "hangs"])
@pytest.mark.parametrize("bad", TOPICS)
async def test_an_extension_that_fails_or_hangs_keeps_no_other_from_its_own(
    bad: str, hangs: bool
) -> None:
    stream, registry = _OneBad(bad, hangs=hangs), _Registry()
    registry.down = set(TOPICS)
    async with _writing(_writer(stream, registry, retry_s=10)):
        for topic in TOPICS:
            stream.put(topic)
        await _until(lambda: all(stream.extended[topic] for topic in TOPICS if topic != bad))

    assert not stream.extended[bad]


class _OneSlow(_Stream):
    """Each extension of ``slow`` takes ``takes_s``, or never ends when that is None."""

    def __init__(self, slow: str, *, takes_s: float | None) -> None:
        super().__init__(ack_wait_s=0.3)
        self.slow = slow
        self.takes_s = takes_s
        self.begun = self.running = self.most_running = 0

    async def _extend(self, key: str) -> None:
        if key != self.slow:
            await super()._extend(key)
            return
        self.begun += 1
        self.running += 1
        self.most_running = max(self.most_running, self.running)
        try:
            if self.takes_s is None:
                await asyncio.Event().wait()
            await asyncio.sleep(self.takes_s or 0)
            await super()._extend(key)
        finally:
            # The clean-up a cancelled call still has to do.
            await asyncio.sleep(0.02)
            self.running -= 1


@pytest.mark.parametrize("slow", TOPICS)
async def test_an_extension_that_never_ends_costs_the_others_no_round(slow: str) -> None:
    """INVARIANT: one at a time for each outcome, also when it is delivered again meanwhile, and
    none is left running once the writer ended."""
    stream, registry = _OneSlow(slow, takes_s=None), _Registry()
    registry.down = set(TOPICS)
    others = [topic for topic in TOPICS if topic != slow]
    async with _writing(_writer(stream, registry, retry_s=10)):
        for topic in TOPICS:
            stream.put(topic)
        await _until(lambda: all(stream.extended[topic] >= 2 for topic in others))
        stream.put(slow)
        await _until(lambda: all(stream.extended[topic] >= 5 for topic in others))
        assert (stream.begun, stream.running) == (1, 1)

    assert stream.running == 0


async def test_a_slow_extension_is_asked_again_once_it_ended() -> None:
    stream, registry = _OneSlow("first", takes_s=0.25), _Registry()
    registry.down = set(TOPICS)
    async with _writing(_writer(stream, registry, retry_s=10)):
        for topic in TOPICS:
            stream.put(topic)
        await _until(lambda: stream.extended["first"] >= 2)
        assert min(stream.extended["second"], stream.extended["third"]) >= 4

    assert stream.most_running == 1


async def test_an_extension_cancelled_from_within_ends_no_later_round() -> None:
    """As when the client drops its calls while it closes a link."""

    class _Dropped(_Stream):
        async def _extend(self, key: str) -> None:
            await super()._extend(key)
            if self.extended[key] == 1:
                raise asyncio.CancelledError

    stream, registry = _Dropped(ack_wait_s=0.3), _Registry()
    registry.down = {"t"}
    async with _writing(_writer(stream, registry, retry_s=10)):
        stream.put("t")
        await _until(lambda: stream.extended["t"] >= 3)


async def test_outcomes_their_stream_does_not_name_are_extended_each_on_its_own() -> None:
    stream, registry = _Stream(ack_wait_s=0.3), _Registry()
    registry.down = set(TOPICS)
    asked: list[str] = []

    async def extend(topic: str) -> None:
        asked.append(topic)
        await asyncio.Event().wait()

    async with _writing(_writer(stream, registry, retry_s=10)):
        for topic in TOPICS:
            unnamed = OutcomeDelivery(
                topic, OUTCOME, partial(stream._ack, ""), _extend=partial(extend, topic)
            )
            stream.items.put_nowait(unnamed)
        await _until(lambda: len(asked) >= len(TOPICS))
        await asyncio.sleep(0.25)

    assert sorted(asked) == sorted(TOPICS)


async def test_failed_extensions_are_reported_while_another_never_ends(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class _Down(_OneSlow):
        async def _extend(self, key: str) -> None:
            self.refuses_extensions = key != self.slow
            await super()._extend(key)

    stream, registry = _Down("second", takes_s=None), _Registry()
    registry.down = set(TOPICS)
    with caplog.at_level(logging.WARNING):
        async with _writing(_writer(stream, registry, retry_s=10)):
            for topic in TOPICS:
                stream.put(topic)
            await _until(lambda: "could not extend 2 of the 3" in caplog.text)


async def test_a_round_of_extensions_that_all_fail_is_one_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The writer may hold 128: a link that is down must not write that many lines a round."""
    stream, registry = _Stream(ack_wait_s=0.3), _Registry()
    stream.refuses_extensions = True
    registry.down = set(TOPICS)

    def warnings() -> list[str]:
        return [line for line in caplog.messages if line.startswith("could not extend")]

    with caplog.at_level(logging.WARNING):
        async with _writing(_writer(stream, registry, retry_s=10)):
            for topic in TOPICS:
                stream.put(topic)
            await _until(warnings)
            assert len(warnings()) == 1
    assert "3 of the 3" in warnings()[0]
