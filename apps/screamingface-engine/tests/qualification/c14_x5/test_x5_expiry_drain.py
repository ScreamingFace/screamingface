"""FEATURE: C14 X5 M2 expiry, drain and fail-closed schedules on the real worker seams.

STORY: as a researcher, a copy that arrives after its run settled or drained, and after the claim
and the run frames expired, is refused `terminal` and steps aside. A child refused `expired`,
`revoked` or `unavailable` fails closed with one `failed` settlement.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta

import pytest
from x5_child import (
    ROUTER_INPUT_UNAVAILABLE,
    Barrier,
    ChildExecution,
    ExitNonZeroChild,
    ExitZeroFailClosedChild,
    SettlingStepAsideChild,
    StepAsideOnFailClosedChild,
)
from x5_fence import PreparedKind, RefusalClass
from x5_fence_protocol import WorldFactory
from x5_worker import (
    NOW,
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

from screamingface_engine.worker.supervisor import WORKER_DRAINING

pytest_plugins = ["x5_pg_plugin"]
pytestmark = pytest.mark.asyncio

# SCALED short-clock claim age for expiry schedules (EXACT uses derived production age).
CLAIM_AGE_S = 0.05


async def _settled(w: World) -> Peer:
    original = peer(w, "w1")
    await original.supervise(w.log.deliver(w.log.publish(start())))
    return original


async def _drained(w: World) -> Peer:
    """The worker's last drain phase reaches a parked child, which the kill grace then ends."""
    original = peer(w, "w1", hold=Barrier())
    run = original.run(w.log.deliver(w.log.publish(start())))
    await original.parked(run)
    original.worker._terminating.set()
    await asyncio.wait_for(run, WAIT_S)
    return original


ORIGINALS: dict[str, tuple[Callable[[World], Awaitable[Peer]], tuple[str, str | None]]] = {
    "settled": (_settled, ("succeeded", None)),
    "drained": (_drained, ("stopped", WORKER_DRAINING)),
}


async def _late_copy(w: World, child: type[ChildExecution] = ChildExecution) -> Peer:
    """Once the claim and the run's frames have expired, a fresh copy reaches a new worker."""
    await asyncio.sleep(CLAIM_AGE_S * 1.5)
    await w.stream.purge(TOPIC)
    late = peer(w, "w2", child=child)
    await late.supervise(w.log.deliver(w.log.publish(start())))
    return late


@pytest.mark.parametrize("original", list(ORIGINALS))
async def test_a_late_copy_after_expiry_is_refused_terminal_and_steps_aside(
    m2_world: WorldFactory, original: str
) -> None:
    run_original, ending = ORIGINALS[original]
    w = await m2_world(claims_max_age_s=CLAIM_AGE_S)
    first = await run_original(w)
    assert_settled_once(w, *ending)
    assert first.deliveries[-1].acked

    late = await _late_copy(w)

    assert late.launcher.launches == 1 and late.deliveries[-1].acked
    assert late.child.observation.refusal is RefusalClass.TERMINAL
    assert_stepped_aside(late.child)
    assert_settled_once(w, *ending)
    assert w.log.remaining() == []


@pytest.mark.parametrize("guard", ["tail", "claim"])
async def test_before_expiry_either_guard_alone_acks_a_late_copy(
    m2_world: WorldFactory, guard: str
) -> None:
    """WHY one guard at a time: the terminal frame and the finished claim both refuse the copy,
    so each case removes the other guard (no claim gate, or purged frames) to pin its own ack."""
    w = await m2_world()
    await _settled(w)
    if guard == "claim":
        await w.stream.purge(TOPIC)
    late = peer(w, "w2", gated=guard == "claim")

    await late.supervise(w.log.deliver(w.log.publish(start())))

    assert late.launcher.launches == 0 and late.deliveries[-1].acked
    assert_settled_once(w, "succeeded", None)


@pytest.mark.parametrize("child", [ExitNonZeroChild, SettlingStepAsideChild])
async def test_a_late_child_that_does_not_step_aside_cleanly_settles_twice(
    m2_world: WorldFactory,
    child: type[ChildExecution],
) -> None:
    w = await m2_world(claims_max_age_s=CLAIM_AGE_S)
    await _settled(w)

    await _late_copy(w, child)

    assert len(w.outcomes.seen) == 2
    with pytest.raises(AssertionError):
        assert_settled_once(w, "succeeded", None)


async def _expire(w: World) -> None:
    w.fence.clock.now = NOW + timedelta(hours=2)


async def _revoke(w: World) -> None:
    await w.fence.revoke(w.admission_id, w.slot_index, "router-a", PreparedKind.DEFINITION)


FAULTS: dict[str, tuple[str, Callable[[World], Awaitable[None]] | None]] = {
    "expired": ("router-a", _expire),
    "revoked": ("router-a", _revoke),
    "unavailable": ("missing", None),
}


async def _fault(w: World, name: str, child: type[ChildExecution] = ChildExecution) -> Peer:
    """The child begins, parks, meets the fault, then asks for its Router input."""
    binding, fault = FAULTS[name]
    faulted = peer(w, "w1", child=child, binding=binding, hold=Barrier())
    run = faulted.run(w.log.deliver(w.log.publish(start())))
    await faulted.parked(run)
    if fault is not None:
        await fault(w)
    faulted.resume()
    await asyncio.wait_for(run, WAIT_S)
    assert faulted.child.observation.refusal is RefusalClass(name)
    return faulted


@pytest.mark.parametrize("child", [ChildExecution, ExitZeroFailClosedChild], ids=["exit1", "exit0"])
@pytest.mark.parametrize("fault", list(FAULTS))
async def test_a_refused_read_fails_closed_with_one_failed_settlement(
    m2_world: WorldFactory, fault: str, child: type[ChildExecution]
) -> None:
    w = await m2_world()

    faulted = await _fault(w, fault, child)

    seen = faulted.child.observation
    assert (seen.released_bytes, seen.provider_calls) == (0, 0)
    assert_settled_once(w, "failed", ROUTER_INPUT_UNAVAILABLE)
    releases = [
        row.decision
        for row in await w.fence.read_rows(w.admission_id, w.slot_index)
        if row.operation == "release"
    ]
    assert releases == [fault]
    await assert_authority_async(w, grants=1)
    assert faulted.deliveries[-1].acked and w.log.remaining() == []


async def test_a_fail_closed_refusal_mapped_to_step_aside_never_settles(
    m2_world: WorldFactory,
) -> None:
    w = await m2_world()

    await _fault(w, "revoked", StepAsideOnFailClosedChild)

    assert w.outcomes.seen == [] and w.stream.terminals == []
    with pytest.raises(AssertionError):
        assert_settled_once(w, "failed", ROUTER_INPUT_UNAVAILABLE)
