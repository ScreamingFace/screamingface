"""FEATURE: C14 X5 M2 partition schedules on the real claim gate and supervisor.

STORY: as a researcher, when a claim's holder does not answer, the next delivery takes the claim
over. The holder's child is then refused `superseded` and steps aside, its late acknowledgement
cannot finish the new holder's claim, and the new holder settles the Candidate once. A holder
that died before its ack loses its unfinished claim the same way.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import pytest
from x5_child import Barrier, ChildExecution, ExitNonZeroChild, cancelled
from x5_fence import BeginEvent, RefusalClass
from x5_fence_protocol import WorldFactory
from x5_oracles import assert_authority_order
from x5_worker import (
    TOPIC,
    WAIT_S,
    Peer,
    World,
    assert_authority_async,
    assert_settled_once,
    assert_stepped_aside,
    peer,
    start,
)

from screamingface_engine.subjects import claim_subject_for
from screamingface_engine.worker.supervisor import CHILD_EXITED

pytest_plugins = ["x5_pg_plugin"]
pytestmark = pytest.mark.asyncio


class Silent:
    """A control client whose every request goes unanswered."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, bytes]] = []

    async def request(self, subject: str, payload: bytes, *, timeout: float) -> Any:
        self.asked.append((subject, payload))
        raise TimeoutError

    async def subscribe(self, subject: str) -> Any:
        raise AssertionError("no worker here serves its control subjects")


@dataclass
class Partition:
    first: Peer
    second: Peer
    ask: Silent
    second_run: asyncio.Task[None]

    async def settle(self) -> None:
        """The new holder's child goes on and its supervision ends."""
        self.second.resume()
        await asyncio.wait_for(self.second_run, WAIT_S)


async def _partition(w: World, child: type[ChildExecution] = ChildExecution) -> Partition:
    """The holder's child parks; its message comes back to a worker that hears no answer from
    the holder, takes the claim over and parks too; then the holder's child goes on."""
    ask = Silent()
    first = peer(w, "w1", hold=Barrier(), child=child)
    second = peer(w, "w2", hold=Barrier(), ask=ask)
    message = w.log.publish(start())
    first_run = first.run(w.log.deliver(message))
    await first.parked(first_run)
    second_run = second.run(w.log.deliver(message))
    await second.parked(second_run)
    first.resume()
    await asyncio.wait_for(first_run, WAIT_S)
    return Partition(first, second, ask, second_run)


async def test_an_unanswering_holder_loses_its_claim_and_its_child_steps_aside(
    m2_world: WorldFactory,
) -> None:
    w = await m2_world()
    p = await _partition(w)

    assert p.ask.asked == [(claim_subject_for(TOPIC), p.first.id.encode())]
    assert p.first.child.observation.refusal is RefusalClass.SUPERSEDED
    assert_stepped_aside(p.first.child)
    assert w.stream.terminals == [] and w.outcomes.seen == []
    # INVARIANT: the stale acknowledgement finishes only a claim its own worker still holds.
    # WHY no transport claim: this in-memory log acks a message on any delivery's ack; what the
    # broker does with the newer delivery after an older one is acked is the broker run's case.
    claim = await w.bucket.claim(TOPIC, "probe")
    assert (claim.holder, claim.finished) == (p.second.id, False)
    # INVARIANT: while the new holder is parked, normal supervision has acked the stale delivery
    # itself; the replacement's own delivery is still unacked.
    assert (p.first.deliveries[-1].acked, p.second.deliveries[-1].acked) == (True, False)

    await p.settle()

    second = p.second.child.observation
    assert (second.refusal, second.released_bytes, second.provider_calls) == (None, 5, 1)
    assert_settled_once(w, "succeeded", None)
    claim = await w.bucket.claim(TOPIC, "probe")
    assert (claim.holder, claim.finished) == (p.second.id, True)
    assert p.second.deliveries[-1].acked and w.log.remaining() == []
    await assert_authority_async(w, grants=2)


async def test_a_fence_without_the_epoch_check_releases_to_the_partitioned_holder(
    m2_world: WorldFactory,
) -> None:
    w = await m2_world(naive=True)
    p = await _partition(w)
    await p.settle()

    assert p.first.child.observation.released_bytes == 5
    with pytest.raises(AssertionError):
        assert_authority_order(await w.fence.read_rows(w.admission_id, w.slot_index))


async def test_a_partitioned_holder_exiting_non_zero_poisons_the_candidate(
    m2_world: WorldFactory,
) -> None:
    w = await m2_world()
    p = await _partition(w, ExitNonZeroChild)
    await p.settle()

    assert w.stream.terminals[0] == ("failed", CHILD_EXITED)
    assert p.second.child.observation.refusal is RefusalClass.TERMINAL
    with pytest.raises(AssertionError):
        assert_settled_once(w, "succeeded", None)


class JournalWindow:
    """Holds the first `begin` between its mint and its confirmation."""

    def __init__(self) -> None:
        self.hold = Barrier()
        self.events: list[BeginEvent] = []

    async def __call__(self, event: BeginEvent) -> None:
        self.events.append(event)
        if len(self.events) == 1:
            await self.hold()


async def test_a_takeover_between_mint_and_confirm_supersedes_the_first_begin(
    m2_world: WorldFactory,
) -> None:
    window = JournalWindow()
    w = await m2_world(journal_hook=window)
    first = peer(w, "w1")
    second = peer(w, "w2", hold=Barrier(), ask=Silent())
    message = w.log.publish(start())
    first_run = first.run(w.log.deliver(message))
    await window.hold.reached(first_run)
    second_run = second.run(w.log.deliver(message))
    await second.parked(second_run)

    window.hold.resume.set()
    await asyncio.wait_for(first_run, WAIT_S)

    assert [event.epoch for event in window.events] == [1, 2]
    assert first.child.observation.refusal is RefusalClass.SUPERSEDED
    assert_stepped_aside(first.child)
    confirms = [
        (row.epoch, row.decision)
        for row in await w.fence.read_rows(w.admission_id, w.slot_index)
        if row.operation == "begin_confirm"
    ]
    assert confirms == [(2, "granted"), (1, "superseded")]

    second.resume()
    await asyncio.wait_for(second_run, WAIT_S)

    assert_settled_once(w, "succeeded", None)
    await assert_authority_async(w, grants=2)


async def test_an_unfinished_claims_redelivery_takes_the_run_over(
    m2_world: WorldFactory,
) -> None:
    w = await m2_world()
    first = peer(w, "w1", hold=Barrier())
    message = w.log.publish(start())
    run = first.run(w.log.deliver(message))
    await first.parked(run)
    await cancelled(run)
    claim = await w.bucket.claim(TOPIC, "probe")
    assert (claim.holder, claim.finished) == (first.id, False)
    ask = Silent()
    second = peer(w, "w2", ask=ask)

    await second.supervise(w.log.deliver(message))

    assert ask.asked == [(claim_subject_for(TOPIC), first.id.encode())]
    assert second.launcher.launches == 1 and second.deliveries[-1].acked
    assert first.child.observation.released_bytes == 0
    assert_settled_once(w, "succeeded", None)
    claim = await w.bucket.claim(TOPIC, "probe")
    assert (claim.holder, claim.finished) == (second.id, True)
    assert w.log.remaining() == []
    await assert_authority_async(w, grants=2)
