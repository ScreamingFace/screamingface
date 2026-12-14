"""FEATURE: C14 X5 M2 claim schedules on the real worker, supervisor and claim gate.

STORY: as a researcher, a Candidate whose start ran twice is settled by the execution that holds
the current epoch. A stale execution steps aside, and when its acknowledgement finishes the claim
and the superseding execution then dies, the Candidate ends as an expected `lost`.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import test_x5_m0 as m0
import x5_child as xc
import x5_worker as xw
import x5_world
from nats.aio.msg import Msg
from tortoise.backends.base.executor import EXECUTOR_CACHE
from x5_child import Barrier, ChildExecution, cancelled
from x5_fence import RefusalClass
from x5_fence_protocol import WorldFactory
from x5_nats_server import NatsServer
from x5_oracles import ManualClock, assert_authority_order
from x5_proxy import DOWN, UP, FaultProxy
from x5_worker import (
    NOW,
    TOPIC,
    WAIT_S,
    Delivery,
    Outcomes,
    Peer,
    World,
    assert_settled_once,
    assert_stepped_aside,
    peer,
    start,
)

from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.runs import db
from screamingface_engine.runs.consumer import OutcomeWriter
from screamingface_engine.runs.records import CandidateRecord, RunSpec, owner_key
from screamingface_engine.runs.store import TortoiseRunStore
from screamingface_engine.runs.sweeps import RunSweeper
from screamingface_engine.subjects import PREFIX
from screamingface_engine.topic_claims import Claim, decode_claim
from screamingface_engine.worker.supervisor import CHILD_EXITED

pytest_plugins = ["x5_pg_plugin"]
pytestmark = pytest.mark.asyncio

LOST_AFTER = timedelta(minutes=5)
OWNER = owner_key("alice@example.org")
type RegistryIter = AsyncIterator[Registry]
archive, server = m0.archive, m0.server  # WHY: M0's module-scoped pinned broker, reused


async def both_copies(
    w: World, first: Peer, second: Peer, *, second_dies: bool = False
) -> tuple[Delivery, Delivery]:
    """Two stored copies of one start. Each child begins and parks, copy 1 then goes on, and
    copy 2 either goes on or dies before it publishes or acks."""
    one = w.log.deliver(w.log.publish(start()))
    two = w.log.deliver(w.log.publish(start()))
    first_run = first.run(one)
    await first.parked(first_run)
    second_run = second.run(two)
    await second.parked(second_run)
    first.resume()
    await asyncio.wait_for(first_run, WAIT_S)
    if second_dies:
        await cancelled(second_run)
    else:
        second.resume()
        await asyncio.wait_for(second_run, WAIT_S)
    return one, two


class Clock(ManualClock):
    def __call__(self) -> datetime:
        return self.now


@dataclass
class Registry:
    store: TortoiseRunStore
    clock: Clock
    run_id: str
    settled: list[str] = field(default_factory=list)

    async def settle(self, topic: str, outcome: CandidateOutcome) -> None:
        await self.store.settle(topic, outcome)
        self.settled.append(outcome.status)

    async def candidate(self) -> CandidateRecord:
        record = await self.store.get(OWNER, self.run_id)
        assert record is not None
        return record.candidates[0]

    async def sweep_at(self, age: timedelta) -> None:
        self.clock.now = NOW + age
        await RunSweeper(self.store, retention=timedelta(days=30), clock=self.clock).sweep_once()

    async def written(self, count: int) -> None:
        async with asyncio.timeout(WAIT_S):
            while len(self.settled) < count:
                await asyncio.sleep(0.01)


@asynccontextmanager
async def registry(tmp_path: Path, outcomes: Outcomes, topic: str = TOPIC) -> RegistryIter:
    url = f"sqlite://{tmp_path}/runs.sqlite3"
    EXECUTOR_CACHE.clear()  # WHY: inserts are cached per connection name across databases
    await db.migrate(url)
    await db.init_db(url)
    clock = Clock(NOW)
    store = TortoiseRunStore(
        clock=clock,
        lost_after=LOST_AFTER,
        outcomes_survive_restart=True,
        started_at=NOW,
        orphan_grace=timedelta(seconds=120),
        default_deadline=timedelta(hours=48),
    )
    writer: asyncio.Task[None] | None = None
    try:
        spec = RunSpec(
            client_key="key-1",
            benchmark="gsm8k",
            case_count=1,
            candidates=("x5",),
            client_version="1.2.3",
        )
        run_id = (await store.create(OWNER, spec)).id
        await store.bind(OWNER, run_id, 0, topic)
        assert await store.mark_scheduled(topic)
        reg = Registry(store, clock, run_id)
        writer = asyncio.create_task(OutcomeWriter(outcomes, reg, retry_s=0.01).run())
        yield reg
    finally:
        if writer is not None:
            writer.cancel()
            await asyncio.gather(writer, return_exceptions=True)
        await db.close_db()


def _pair(
    w: World, path: str = "slow", child: type[ChildExecution] = ChildExecution
) -> tuple[Peer, Peer]:
    """Copy 1 reaches a healthy claim bucket; copy 2's path to it is cut or frozen."""
    return peer(w, "w1", hold=Barrier(), child=child), peer(w, "w2", hold=Barrier(), claims=path)


@pytest.mark.parametrize("path", ["cut", "slow"])
async def test_both_copies_run_and_the_stale_child_steps_aside(
    m2_world: WorldFactory, path: str
) -> None:
    """INVARIANT: an exit-0 child with no frame gets no worker frame and no settlement."""
    w = await m2_world()
    first, second = _pair(w, path)

    one, two = await both_copies(w, first, second)

    assert first.child.observation.refusal is RefusalClass.SUPERSEDED
    assert_stepped_aside(first.child)
    live = second.child.observation
    assert (live.refusal, live.released_bytes, live.provider_calls) == (None, 5, 1)
    assert_settled_once(w, "succeeded", None)
    assert one.acked and two.acked and w.log.remaining() == []
    # WHY: copy 2 never claimed (its bucket path failed open), so copy 1's ack finished the claim.
    claim = await w.bucket.claim(TOPIC, "probe")
    assert (claim.holder, claim.finished) == (first.id, True)
    await xw.assert_authority_async(w, grants=2)


async def test_a_fence_without_the_epoch_check_releases_stale_bytes(m2_world: WorldFactory) -> None:
    w = await m2_world(naive=True)
    first, second = _pair(w)

    await both_copies(w, first, second)

    assert first.child.observation.released_bytes == 5
    with pytest.raises(AssertionError):
        assert_authority_order(await w.fence.read_rows(w.admission_id, w.slot_index))


async def test_a_stale_child_exiting_non_zero_poisons_the_candidate(m2_world: WorldFactory) -> None:
    w = await m2_world()
    first, second = _pair(w, child=xc.ExitNonZeroChild)

    await both_copies(w, first, second)

    assert w.stream.terminals[0] == ("failed", CHILD_EXITED)
    assert second.child.observation.refusal is RefusalClass.TERMINAL
    with pytest.raises(AssertionError):
        assert_settled_once(w, "succeeded", None)


async def _redeliver(w: World, dead: Peer, *, gated: bool = True) -> Peer:
    """The dead copy's message comes back to a fresh worker with a healthy bucket path."""
    third = peer(w, "w3", gated=gated)
    delivery = w.log.deliver(dead.deliveries[-1].message)
    assert delivery.metadata.num_delivered == 2
    await third.supervise(delivery)
    return third


async def _lost_schedule(
    w: World, reg: Registry, child: type[ChildExecution] = ChildExecution
) -> tuple[Peer, Peer]:
    first, second = _pair(w, child=child)
    one, two = await both_copies(w, first, second, second_dies=True)
    assert one.acked and not two.acked
    await reg.written(len(w.outcomes.seen))
    return first, second


async def _assert_expected_lost(reg: Registry) -> None:
    """Nothing at the exact age; `lost` one tick after, with no cost or error; then a no-op."""
    assert (await reg.candidate()).state == "scheduled"
    await reg.sweep_at(LOST_AFTER)
    assert (await reg.candidate()).state == "scheduled"
    await reg.sweep_at(LOST_AFTER + timedelta(microseconds=1))
    lost = await reg.candidate()
    assert (lost.state, lost.cost_usd, lost.error_code) == ("lost", None, None)
    assert await reg.store.reconcile() == 0


async def test_a_step_aside_ack_then_a_dead_replacement_is_an_expected_lost(
    m2_world: WorldFactory, tmp_path: Path
) -> None:
    w = await m2_world()
    async with registry(tmp_path, w.outcomes) as reg:
        first, second = await _lost_schedule(w, reg)
        assert first.child.observation.refusal is RefusalClass.SUPERSEDED
        assert_stepped_aside(first.child)
        claim = await w.bucket.claim(TOPIC, "probe")
        assert (claim.holder, claim.finished) == (first.id, True)
        dead = second.child.observation
        assert (dead.exit_code, dead.released_bytes, dead.provider_calls) == (-9, 0, 0)
        assert dead.frames == [] and not second.worker._children  # cleaned up, nothing left

        third = await _redeliver(w, second)

        assert third.launcher.launches == 0 and third.deliveries[-1].acked
        assert w.log.remaining() == []
        assert w.stream.terminals == [] and w.outcomes.seen == []
        await xw.assert_authority_async(w, grants=2)
        await _assert_expected_lost(reg)


async def test_a_settling_step_aside_child_is_not_an_expected_lost(
    m2_world: WorldFactory, tmp_path: Path
) -> None:
    w = await m2_world()
    async with registry(tmp_path, w.outcomes) as reg:
        await _lost_schedule(w, reg, child=xc.SettlingStepAsideChild)

        with pytest.raises(AssertionError):
            await _assert_expected_lost(reg)


async def test_a_redelivery_without_the_finished_claim_check_launches_a_third_child(
    m2_world: WorldFactory, tmp_path: Path
) -> None:
    w = await m2_world()
    async with registry(tmp_path, w.outcomes) as reg:
        _, second = await _lost_schedule(w, reg)

        third = await _redeliver(w, second, gated=False)

        assert third.launcher.launches == 1
        with pytest.raises(AssertionError):
            await xw.assert_authority_async(w, grants=2)


async def test_a_live_replacement_settles_and_is_never_lost(
    m2_world: WorldFactory, tmp_path: Path
) -> None:
    w = await m2_world()
    async with registry(tmp_path, w.outcomes) as reg:
        first, second = _pair(w, "cut")

        await both_copies(w, first, second)
        await reg.written(1)
        await reg.sweep_at(LOST_AFTER + timedelta(seconds=1))

        settled = await reg.candidate()
        assert (settled.state, settled.error_code) == ("succeeded", None)
        assert reg.settled == ["succeeded"]


def _wire(main: FaultProxy) -> list[tuple[str, bool]]:
    """Queue acks (less `+WPI`) and run events sent up `main`, as (subject, carries no payload)."""
    up = [f for f in main.since(0, UP) if f.subject.startswith(("$JS.ACK", PREFIX))]
    return [(f.subject, not f.size) for f in up if f.payload != b"+WPI"]


async def _bucket_claim(b: x5_world.World) -> Claim:  # WHY: a bypass read, not the adapter's
    kv = await b.bypass.jetstream().key_value(f"x5claims_{b.ns}")
    [key] = await kv.keys()
    entry = await kv.get(key)
    return decode_claim(entry.value or b"", entry.revision or 0)


async def _s2c_on_jetstream(
    server: NatsServer, seed: int, w: World
) -> tuple[Peer, Peer, str, Claim]:
    """Copy 1 parks on W1. Copy 2, stored past the window, reaches W2 over its frozen KV path."""
    h1, h2, kv2 = Barrier(), Barrier(), FaultProxy(server.port, "kv-w2")
    first, second = peer(w, "w1", hold=h1), peer(w, "w2", hold=h2)
    fakes: list[Any] = [w.outcomes, first.launcher, second.launcher]  # WHY: M0 types its own
    async with x5_world.world(server, m0.PROFILE, seed) as b:
        async with AsyncExitStack() as stack:  # INVARIANT: kv2 thaws before W2 drains; it closes
            stack.push_async_callback(kv2.close)
            await kv2.start()
            holder = await stack.enter_async_context(m0._running_worker(b, fakes[0], fakes[1]))
            await b.queue(server.url).publish(message := m0._start(b, "s2c", exclusive=True))
            assert await x5_world.wait_until(h1.parked.is_set, WAIT_S)
            [copy1] = [f.reply for f in b.main.since(0, DOWN) if f.reply.startswith("$JS.ACK")]
            await stack.enter_async_context(m0._running_worker(replace(b, kv=kv2), *fakes[::2]))
            stack.push_async_callback(kv2.heal)
            kv2.freeze(UP)  # WHY up: W2's claim request is held unanswered (slow, not cut)
            at = await b.stored_time() + timedelta(seconds=m0.PROFILE.duplicate_window_s + 1)
            idle = b.wait_server_time(at, lambda: not second.launcher.launches)  # WHY: can stall
            await asyncio.wait_for(idle, m0.PROFILE.duplicate_window_s + 1 + WAIT_S)
            await b.queue(server.url).publish(message)
            assert await b.stored_count() == 2  # past the window, a second stored copy
            assert await x5_world.wait_until(h2.parked.is_set, 2 * WAIT_S)
            first.resume()  # WHY: W1 alone acks its stale copy, plainly, while W2 stays parked
            assert await x5_world.wait_until(lambda: _wire(b.main) == [(copy1, True)], WAIT_S)
            second.resume()
            assert await x5_world.wait_until(lambda: m0._drained(b), 3 * WAIT_S, 0.1)
            assert [plain for _, plain in _wire(b.main)] == [True, True]  # no run frame, no NAK
        return first, second, holder, await _bucket_claim(b)


@pytest.mark.skipif(not m0._OPT_IN, reason="opt-in")
@pytest.mark.parametrize("seed", m0.SEEDS)
async def test_s2c_slow_kv_on_jetstream(server: NatsServer, seed: int) -> None:
    """INVARIANT: on the broker too, the stale W1 is refused `superseded`; W2 settles once."""
    w = xw.world()
    first, second, holder, claim = await _s2c_on_jetstream(server, seed, w)
    assert (claim.holder, claim.finished) == (holder, True)  # W2 never claimed: fail-open
    assert first.child.observation.refusal is RefusalClass.SUPERSEDED
    assert_stepped_aside(first.child)
    live = second.child.observation
    assert (live.refusal, live.released_bytes, live.provider_calls) == (None, 5, 1)
    assert_settled_once(w, "succeeded", None)
    xw.assert_authority(w, grants=2)


@asynccontextmanager
async def _crashing_worker(b: Any, outcomes: Any, launcher: Any) -> AsyncIterator[Any]:
    config = m0.TopicClaimsBucketConfig(f"x5claims_{b.ns}", b.profile.claims_max_age_s)
    claims = m0.JetStreamTopicClaims(b.kv.url, config=config)
    await claims.ensure_bucket()
    publisher = m0.JetStreamPublisher(b.main.url, writer="supervisor")
    await publisher.declare_events_stream()
    control = await m0.nats.connect(b.main.url)
    queue = b.queue(b.main.url)
    worker = m0.Worker(
        queue=queue,
        publisher=publisher,
        slots=1,
        drain_grace_s=1.0,
        io_capacity=4,
        memory_budget_bytes=m0.MIB * 1024,
        spawn=asyncio.create_subprocess_exec,
        control=control,
        pull_timeout_s=0.5,
        heartbeat_interval_s=b.profile.heartbeat_interval_s,
        outcomes=outcomes,
        claims=claims,
        topic_claim_budget_s=b.profile.topic_claim_budget_s,
    )
    assert isinstance(worker._supervisor._launcher, m0.DirectLauncher)
    worker._supervisor._launcher, running = launcher, asyncio.create_task(worker.run())

    async def crash() -> None:
        running.cancel()
        [result] = await asyncio.gather(running, return_exceptions=True)
        await queue.close()  # INVARIANT: W2 cannot consume its own redelivery.
        assert isinstance(result, asyncio.CancelledError) and not worker._children

    try:
        yield worker._worker_id, crash
    finally:
        if not running.done():
            running.cancel()
        [result] = await asyncio.gather(running, return_exceptions=True)
        closers = (queue.close, control.close, claims.close, publisher.close)
        closed = await asyncio.gather(*(close() for close in closers), return_exceptions=True)
        assert isinstance(result, asyncio.CancelledError) and not worker._children, result
        assert not any(isinstance(item, BaseException) for item in closed), closed


@pytest.mark.skipif(not m0._OPT_IN, reason="opt-in")
@pytest.mark.parametrize("seed", m0.SEEDS)
async def test_s2d_dead_replacement_on_jetstream(  # noqa: PLR0915 - ordered schedule evidence
    server: NatsServer, seed: int, tmp_path: Path
) -> None:
    w = xw.world()
    h1, h2, kv2 = Barrier(), Barrier(), FaultProxy(server.port, "kv-w2")
    first, second = peer(w, "w1", hold=h1), peer(w, "w2", hold=h2)
    fakes: list[Any] = [w.outcomes, first.launcher, second.launcher]
    async with x5_world.world(server, m0.PROFILE, seed) as b:
        topic = f"x5-{b.ns}-s2d"
        async with registry(tmp_path, w.outcomes, topic) as reg:
            async with AsyncExitStack() as stack:
                stack.push_async_callback(kv2.close)
                await kv2.start()
                holder = await stack.enter_async_context(m0._running_worker(b, *fakes[:2]))
                await b.queue(server.url).publish(message := m0._start(b, "s2d", exclusive=True))
                assert await x5_world.wait_until(h1.parked.is_set, WAIT_S)
                [copy1] = [f.reply for f in b.main.since(0, DOWN) if f.reply.startswith("$JS.ACK")]
                crashing = _crashing_worker(replace(b, kv=kv2), *fakes[::2])
                _, crash = await stack.enter_async_context(crashing)
                stack.push_async_callback(kv2.heal)
                kv2.freeze(UP)
                at = await b.stored_time() + timedelta(seconds=m0.PROFILE.duplicate_window_s + 1)
                idle = b.wait_server_time(at, lambda: not second.launcher.launches)
                await asyncio.wait_for(idle, m0.PROFILE.duplicate_window_s + 1 + WAIT_S)
                await b.queue(server.url).publish(message)
                assert await b.stored_count() == 2
                assert await x5_world.wait_until(h2.parked.is_set, 2 * WAIT_S)
                replies = (f.reply for f in b.main.since(0, DOWN) if f.reply.startswith("$JS.ACK"))
                copy2 = next(reply for reply in replies if reply != copy1)
                first.resume()
                assert await x5_world.wait_until(lambda: _wire(b.main) == [(copy1, True)], WAIT_S)
                await crash()  # WHY: drain publishes `worker_draining`, which is S9a, not D3(a).
                await kv2.heal()
                bound = m0.PROFILE.ack_wait_s + 2 * WAIT_S
                assert await x5_world.wait_until(lambda: m0._drained(b), bound, 0.1)
                wire = _wire(b.main)
                assert len(wire) == 2 and wire[0] == (copy1, True) and wire[1][1]
                first_seq = Msg.Metadata._from_reply(copy2).sequence.stream
                redelivery = Msg.Metadata._from_reply(wire[1][0])
                assert redelivery.num_delivered == 2 and redelivery.sequence.stream == first_seq
            assert ((claim := await _bucket_claim(b)).holder, claim.finished) == (holder, True)
            assert first.child.observation.refusal is RefusalClass.SUPERSEDED
            assert_stepped_aside(first.child)
            dead = second.child.observation
            assert (dead.exit_code, dead.released_bytes, dead.provider_calls) == (-9, 0, 0)
            assert dead.frames == [] and dead.settlement is None
            assert first.launcher.launches == second.launcher.launches == 1
            assert reg.settled == [] and w.stream.terminals == [] and w.outcomes.seen == []
            xw.assert_authority(w, grants=2)
            await _assert_expected_lost(reg)
