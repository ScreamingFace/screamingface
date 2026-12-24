"""The outcome writer hands a prepared root GET's proposals to the prepared consumer (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs, on the App's one outcome writer (E5 P1 spec R4).
INVARIANT: a proposal the prepared consumer settled is acked and never reaches the Run registry;
one it does not hold, and every other outcome, take the ordinary path.
INVARIANT: a proposal the prepared consumer could not settle is tried again in place, and left
unacked once the tries run out, as any outcome whose write failed.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest

from screamingface_engine.adapters.memory import InMemoryCandidateOutcomeStream
from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.runs.consumer import IN_PLACE_TRIES, OutcomeWriter

pytestmark = pytest.mark.asyncio

ACK_WAIT_S = 0.05
PROPOSAL = CandidateOutcome("succeeded", admission_id=uuid4())
ORDINARY = CandidateOutcome("failed", "provider_error")


class _Registry:
    def __init__(self) -> None:
        self.settled: list[tuple[str, CandidateOutcome]] = []

    async def settle(self, topic: str, outcome: CandidateOutcome) -> None:
        self.settled.append((topic, outcome))


class _Prepared:
    """The prepared consumer: holds the proposals named in ``holds``, failing ``fails`` times."""

    def __init__(self, *, holds: bool = True, fails: int = 0) -> None:
        self.holds = holds
        self.fails = fails
        self.asked: list[tuple[str, CandidateOutcome]] = []

    async def settle(self, topic: str, outcome: CandidateOutcome) -> bool:
        self.asked.append((topic, outcome))
        if self.fails:
            self.fails -= 1
            raise ConnectionError("the decision store is down")
        return self.holds and outcome.admission_id is not None


@asynccontextmanager
async def _writing(writer: OutcomeWriter) -> AsyncIterator[None]:
    task = asyncio.create_task(writer.run())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def _until(condition: Callable[[], object], timeout: float = 2.0) -> None:
    async def wait() -> None:
        while not condition():
            await asyncio.sleep(0.01)

    await asyncio.wait_for(wait(), timeout)


async def test_a_settled_proposal_is_acked_and_never_reaches_the_registry() -> None:
    stream = InMemoryCandidateOutcomeStream(ack_wait_s=ACK_WAIT_S)
    registry, prepared = _Registry(), _Prepared()
    async with _writing(OutcomeWriter(stream, registry, retry_s=0.01, prepared=prepared)):
        await stream.publish("t1", PROPOSAL)
        await _until(lambda: prepared.asked)
        await asyncio.sleep(ACK_WAIT_S * 3)

    assert prepared.asked == [("t1", PROPOSAL)], "acked: never delivered again"
    assert registry.settled == []


async def test_a_proposal_the_prepared_consumer_does_not_hold_takes_the_ordinary_path() -> None:
    stream = InMemoryCandidateOutcomeStream(ack_wait_s=ACK_WAIT_S)
    registry, prepared = _Registry(), _Prepared(holds=False)
    async with _writing(OutcomeWriter(stream, registry, retry_s=0.01, prepared=prepared)):
        await stream.publish("t1", PROPOSAL)
        await _until(lambda: registry.settled)
        await asyncio.sleep(ACK_WAIT_S * 3)

    assert registry.settled == [("t1", PROPOSAL)]


@pytest.mark.parametrize("wired", [True, False])
async def test_every_other_outcome_takes_the_ordinary_path(wired: bool) -> None:
    stream = InMemoryCandidateOutcomeStream(ack_wait_s=ACK_WAIT_S)
    registry, prepared = _Registry(), _Prepared()
    writer = OutcomeWriter(stream, registry, retry_s=0.01, prepared=prepared if wired else None)
    async with _writing(writer):
        await stream.publish("t1", ORDINARY)
        await _until(lambda: registry.settled)
        await asyncio.sleep(ACK_WAIT_S * 3)

    assert registry.settled == [("t1", ORDINARY)]


async def test_an_unsettled_proposal_is_tried_again_in_place_then_acked_once_settled() -> None:
    stream = InMemoryCandidateOutcomeStream(ack_wait_s=60.0)
    registry, prepared = _Registry(), _Prepared(fails=2)
    async with _writing(OutcomeWriter(stream, registry, retry_s=0.01, prepared=prepared)):
        await stream.publish("t1", PROPOSAL)
        await _until(lambda: len(prepared.asked) == 3)
        await asyncio.sleep(0.05)

    assert prepared.asked == [("t1", PROPOSAL)] * 3, "in place, with no redelivery"
    assert registry.settled == []


async def test_a_proposal_still_unsettled_after_every_try_is_left_unacked() -> None:
    stream = InMemoryCandidateOutcomeStream(ack_wait_s=ACK_WAIT_S)
    registry, prepared = _Registry(), _Prepared(fails=IN_PLACE_TRIES)
    async with _writing(OutcomeWriter(stream, registry, retry_s=0.001, prepared=prepared)):
        await stream.publish("t1", PROPOSAL)
        await _until(lambda: len(prepared.asked) > IN_PLACE_TRIES)
        await asyncio.sleep(ACK_WAIT_S * 3)

    assert len(prepared.asked) == IN_PLACE_TRIES + 1, "redelivered once the tries ran out"
    assert registry.settled == []
