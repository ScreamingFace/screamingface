"""What the outcome writer holds stays its own, one outcome at a time (E5 P1 spec R4).

FEATURE: first-class Runs. STORY: as an operator, one message whose extension fails does not have
the broker deliver every other outcome again.
INVARIANT: each outcome held is extended on its own: no other one's failure, or wait, is its own.
"""

from __future__ import annotations

import asyncio
import logging

import pytest
from test_outcome_writer_parked import _Registry, _Stream, _until, _writer, _writing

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
