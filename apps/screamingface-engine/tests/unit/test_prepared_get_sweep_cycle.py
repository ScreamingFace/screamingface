"""A sweep step comes back to every row still due while later rows keep each page full (Unit 6).

FEATURE: Unit 6 prepared Router inputs (C14). A step reads at most a batch a pass, oldest
first, and later rows can arrive before every pass, so no page of it is ever short.
INVARIANT (progress): a step's cycle ends at the newest row that was due when it began, and the
next cycle starts again from the oldest; so a row that stays due (a kept stop, a stop not sent, a
settlement that failed) is acted on again within one cycle, and a kept stop is released by time
once past the lost threshold, however many later rows arrive.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Final

from orm_cache_support import orm_cache_cleared
from prepared_claim_support import QUESTION, Slot, authority, granted, slot
from prepared_input_support import POSTGRES, World, world
from run_registry_support import postgres_server
from test_prepared_get_sweep import Log, _Faulty, _gets, _kind, _pending, _sweeper, _terminals

from screamingface_engine.runs.prepared_get_sweep import SweepPass

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

PASSES: Final = 4


async def _get(world: World, like: Slot) -> Slot:
    """One more GET on the question ``like`` binds; the authority is already open."""
    return await slot(world, {"question": like.generation("question")})


async def test_a_kept_stop_is_sent_again_and_released_by_time_while_later_stops_fill_each_page(
    world: World,
) -> None:
    (first,) = await _gets(world)
    auth = authority(world)
    token = await granted(auth, first)
    assert await auth.read(token, first.generation("question"), first.refs()) == QUESTION
    terminals = _terminals(world)
    await terminals.stop(first.topic)
    log: Log = []
    sweeper = _sweeper(terminals, log, batch=1)
    later: list[str] = []

    async def pass_after_a_later_stop() -> SweepPass:
        later.append((await _get(world, first)).topic)
        await terminals.stop(later[-1])
        return await sweeper.sweep_once()

    assert await sweeper.sweep_once() == SweepPass(kept=1)
    for _ in range(PASSES):
        await pass_after_a_later_stop()

    assert log.count(("bound stop", first.topic)) >= 2
    # The kept stop holds no cycle back either: later stops are sent between its sends.
    assert any(("bound stop", topic) in log for topic in later)
    # WHY the threshold drops here: the time release is due only on a pass that reaches the stop.
    terminals._lost_after = timedelta(0)
    passes = [await pass_after_a_later_stop() for _ in range(PASSES)]

    assert first.admission_id not in await _pending(world)
    assert [each.released for each in passes].count(1) == 1
    assert all(log.count(("bound stop", topic)) <= 1 for topic in later)


async def test_a_cycle_starts_again_from_the_oldest_on_the_pass_after_its_newest_row(
    world: World,
) -> None:
    """No pass is spent past a cycle's newest row: the next reads the oldest again."""
    targets = await _gets(world, 2)
    auth = authority(world)
    for target in targets:
        token = await granted(auth, target)
        assert await auth.read(token, target.generation("question"), target.refs()) == QUESTION
        await _terminals(world).stop(target.topic)
    log: Log = []
    sweeper = _sweeper(_terminals(world), log, batch=1)

    for _ in range(3):
        assert await sweeper.sweep_once() == SweepPass(kept=1)

    assert log == [("bound stop", target.topic) for target in (*targets, targets[0])]


async def test_a_settlement_that_failed_is_tried_again_while_later_lost_gets_fill_each_page(
    world: World,
) -> None:
    (stuck,) = await _gets(world)
    faulty = _Faulty(world, stuck=stuck.admission_id, lost_after=timedelta(0))
    sweeper = _sweeper(faulty, [], batch=1)

    assert await sweeper.sweep_once() == SweepPass(failed=1)
    faulty._stuck = None
    for _ in range(PASSES):
        await _get(world, stuck)
        await sweeper.sweep_once()

    assert await _kind(world, stuck.admission_id) == "failed"
