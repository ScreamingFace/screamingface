"""Per-caller stop markers across Apps, restarts, older writers and the sweep (Unit 6).

FEATURE: Unit 6 prepared Router inputs (C14). The database charges each new stop marker to its
verified caller, so a caller's cap is one count however many Apps write and whatever any App
remembers.
INVARIANT: two Apps racing for a caller's last room never both take it; an App started again
refuses a caller at its cap before any write.
INVARIANT: a marker no caller is charged with (written by an Engine before the attribution table,
or by one rolled back to it) counts against the global cap only and is never given an owner.
INVARIANT: the sweep's deletion of a marker takes its charge with it, so its caller has room again.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import timedelta
from uuid import uuid4

import pytest
from _fakes import RecordingJobRunner
from orm_cache_support import orm_cache_cleared
from prepared_input_support import POSTGRES, SCHEMA, World, world
from run_registry_support import postgres_server
from test_prepared_stop_caller_markers import (
    ALICE,
    BOB,
    GRACE_S,
    _callers,
    _close_to,
    _release_s,
    _seed,
)
from test_prepared_stop_markers import _markers, _now, _Paused, _terminals
from tortoise.context import TortoiseContext

from screamingface_engine.runs import db
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_marker_budget import (
    GLOBAL_MARKERS,
    MARKER_GRACE,
    MarkerBudget,
    MarkerRefused,
)
from screamingface_engine.runs.prepared_stops import PreparedStops, StopAnswer, Stopper
from screamingface_engine.runs.prepared_terminals import StopDecision

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

UNATTRIBUTED = (
    f"SELECT count(*) FROM {SCHEMA}.admission_decisions m "
    "LEFT JOIN public.c14_marker_callers c ON c.decision_id = m.decision_id "
    "WHERE m.admission_id IS NULL AND c.decision_id IS NULL"
)
"""The live markers no caller is charged with. WHY a test of it: zero here, read before the
per-caller cap is relied on and again after any rollback, is the proof that every writer charges."""
CHARGES = "SELECT count(*) FROM public.c14_marker_callers"


def _stops(world: World, context: TortoiseContext, caller_cap: int) -> PreparedStops:
    """One App's stops: its own pool on ``context``, its own in-memory budget, no live work."""
    terminals = _terminals(world, PreparedInputStore(context=context))
    return PreparedStops(terminals, RecordingJobRunner(), MarkerBudget(5, caller_cap=caller_cap))


async def test_two_apps_racing_for_a_callers_last_room_never_both_take_it(world: World) -> None:
    """The per-caller cap across replicas: each App has its own pool; the count under the lock
    decides, so the second App waits, then is refused with the caller's earliest release."""
    now = await _now(world)
    await _seed(world, ALICE, [now + timedelta(seconds=100)])
    first, second, exp = uuid4().hex, uuid4().hex, now + timedelta(hours=1)
    other = await db.open_context(world.url)
    paused = _Paused(World(world.url, world.conn, other))
    try:
        holding = asyncio.create_task(
            _terminals(world, paused).mark(first, exp, GLOBAL_MARKERS, caller=ALICE, caller_cap=2)
        )
        await asyncio.wait_for(paused.inside.wait(), 5)
        racing = asyncio.create_task(
            _terminals(world).mark(second, exp, GLOBAL_MARKERS, caller=ALICE, caller_cap=2)
        )
        await asyncio.sleep(0.3)
        assert not racing.done(), "the second App waits for the first App's marker write"
        paused.go.set()
        assert await holding == StopDecision(None)
        with pytest.raises(MarkerRefused) as refused:
            await racing
    finally:
        paused.go.set()
        await other.close_connections()

    assert _close_to(refused.value.retry_after_s, _release_s(100))
    callers = await _callers(world)
    assert Counter(callers.values()) == {ALICE: 2}
    assert first in callers
    assert second not in await _markers(world)


async def test_an_app_started_again_refuses_a_caller_at_its_cap_before_any_write(
    world: World,
) -> None:
    """The per-caller cap across restarts: the count lives in the database, not in an App; the
    stop entry's own path charges the verified caller."""
    now = await _now(world)
    exp, refused_topic = now + timedelta(hours=1), uuid4().hex
    first_run = await db.open_context(world.url)
    try:
        for _ in range(2):
            answer = await _stops(world, first_run, 2).stop(uuid4().hex, Stopper(ALICE, exp))
            assert answer is StopAnswer.ORDINARY
    finally:
        await first_run.close_connections()

    started_again = await db.open_context(world.url)
    try:
        stops = _stops(world, started_again, 2)
        with pytest.raises(MarkerRefused) as refused:
            await stops.stop(refused_topic, Stopper(ALICE, exp))
        bobs = await stops.stop(uuid4().hex, Stopper(BOB, exp))
    finally:
        await started_again.close_connections()

    assert _close_to(refused.value.retry_after_s, _release_s(3600))
    assert bobs is StopAnswer.ORDINARY
    assert Counter((await _callers(world)).values()) == {ALICE: 2, BOB: 1}
    assert refused_topic not in await _markers(world)


async def test_markers_no_caller_is_charged_with_count_against_the_global_cap_only(
    world: World,
) -> None:
    """Markers an older Engine wrote are never given an owner: they fill the global cap, with
    their releases in its estimate, while each caller's own count starts at zero."""
    terminals, now = _terminals(world), await _now(world)
    two_hours = now + timedelta(hours=2)
    legacy = await _seed(world, None, [now + timedelta(seconds=200), two_hours, two_hours])
    alices, bobs, exp = uuid4().hex, uuid4().hex, now + timedelta(hours=1)

    marked = await terminals.mark(alices, exp, 4, caller=ALICE, caller_cap=1)
    with pytest.raises(MarkerRefused) as refused:
        await terminals.mark(bobs, exp, 4, caller=BOB, caller_cap=1)

    assert marked == StopDecision(None)
    assert _close_to(refused.value.retry_after_s, _release_s(200))
    assert await _callers(world) == {alices: ALICE}
    assert set(await _markers(world)) == {*legacy, alices}
    assert await world.conn.fetchval(UNATTRIBUTED) == len(legacy)


async def test_the_sweep_takes_a_spent_markers_charge_and_frees_its_callers_room(
    world: World,
) -> None:
    """A charge goes with its marker: a spent marker the sweep has not reached still counts, at
    its keep-until plus the lag; the sweep's delete cascades, and the caller marks again."""
    terminals, now = _terminals(world), await _now(world)
    await _seed(world, ALICE, [now - MARKER_GRACE - timedelta(seconds=10)] * 2)
    retry, exp = uuid4().hex, now + timedelta(hours=1)
    with pytest.raises(MarkerRefused) as before_sweep:
        await terminals.mark(retry, exp, GLOBAL_MARKERS, caller=ALICE, caller_cap=2)
    assert await world.conn.fetchval(UNATTRIBUTED) == 0

    assert await terminals.delete_spent_markers(10) == 2

    assert await world.conn.fetchval(CHARGES) == 0
    assert await terminals.mark(retry, exp, GLOBAL_MARKERS, caller=ALICE, caller_cap=2) == (
        StopDecision(None)
    )
    assert _close_to(before_sweep.value.retry_after_s, _release_s(-GRACE_S - 10))
    assert await _callers(world) == {retry: ALICE}
