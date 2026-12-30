"""Unused-topic stop markers bounded per verified caller, beside the global cap (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs (C14 gate 3: verified caller isolation). A stop of a topic
nothing holds writes a marker charged to the caller that sent it; one caller's markers never take
another caller's room.
INVARIANT: at most `CALLER_MARKERS` live markers per caller and `GLOBAL_MARKERS` in all; a marker
past either is refused before anything is written, with the release estimate of each refusing
scope, the later one when both refuse (the k-th smallest release, keep-until plus the sweep's lag,
or one lag from now when that is already past).
INVARIANT: a stop of a topic an admission or a marker already holds is decided, never charged.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from _fakes import RecordingJobRunner
from orm_cache_support import orm_cache_cleared
from prepared_input_support import POSTGRES, SCHEMA, World, world
from run_registry_support import postgres_server
from test_prepared_stop_markers import SLACK_S, _markers, _now, _target, _terminals
from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.runs import prepared_terminal_rows as rows
from screamingface_engine.runs.prepared_marker_budget import (
    CALLER_MARKERS,
    GLOBAL_MARKERS,
    MARKER_GRACE,
    SWEEP_LAG,
    MarkerRefused,
)
from screamingface_engine.runs.prepared_stops import PreparedStops, StopAnswer, Stopper
from screamingface_engine.runs.prepared_terminal_rows import Committed
from screamingface_engine.runs.prepared_terminals import StopDecision
from screamingface_engine.runs.records import owner_key

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

ALICE, BOB, CAROL = (owner_key(f"{name}@example.com") for name in ("alice", "bob", "carol"))
GRACE_S = int(MARKER_GRACE.total_seconds())
LAG_S = int(SWEEP_LAG.total_seconds())


def _release_s(exp_in_s: int) -> int:
    """The estimate for a marker whose token expires ``exp_in_s`` from now: exp + 7,200 - now."""
    return exp_in_s + GRACE_S + LAG_S


def _close_to(actual: int, expected: int) -> bool:
    return expected - SLACK_S <= actual <= expected + SLACK_S


async def _seed(world: World, caller: str | None, exps: list[datetime]) -> list[str]:
    """Write one marker per ``exps`` with the marker writer, charged to ``caller`` (None: as an
    Engine that charges no caller writes it), in one transaction."""
    topics = [uuid4().hex for _ in exps]

    async def write(conn: BaseDBAsyncClient) -> None:
        for topic, exp in zip(topics, exps, strict=True):
            assert await rows.mark_stopped(conn, topic, exp, MARKER_GRACE, caller=caller)

    await world.store().transact(write)
    return topics


async def _callers(world: World) -> dict[str, str]:
    """Each attributed marker's topic and the caller it is charged to."""
    found = await world.conn.fetch(
        "SELECT m.topic, c.caller FROM public.c14_marker_callers c "
        f"JOIN {SCHEMA}.admission_decisions m ON m.decision_id = c.decision_id"
    )
    return {row["topic"]: row["caller"] for row in found}


async def test_a_callers_257th_marker_is_refused_with_its_own_earliest_release(
    world: World,
) -> None:
    """At the qualified values: caller A at 256 is refused with its own earliest release
    (expiry + 7,200 - now), and caller B still marks."""
    terminals, now = _terminals(world), await _now(world)
    later = [now + timedelta(hours=2)] * (CALLER_MARKERS - 1)
    await _seed(world, ALICE, [now + timedelta(seconds=100), *later])
    refused_topic, bobs = uuid4().hex, uuid4().hex

    with pytest.raises(MarkerRefused) as refused:
        await terminals.mark(refused_topic, now + timedelta(hours=1), GLOBAL_MARKERS, caller=ALICE)
    marked = await terminals.mark(bobs, now + timedelta(hours=1), GLOBAL_MARKERS, caller=BOB)

    assert _close_to(refused.value.retry_after_s, _release_s(100))
    assert marked == StopDecision(None)
    callers = await _callers(world)
    assert Counter(callers.values()) == {ALICE: CALLER_MARKERS, BOB: 1}
    assert refused_topic not in await _markers(world), "a refusal writes nothing"


async def test_the_17th_caller_is_refused_by_the_global_cap_and_live_stops_stay_uncharged(
    world: World,
) -> None:
    """16 callers at 256 fill the global 4,096; a 17th caller with no marker is refused with the
    global earliest release, while an admitted stop and a live ordinary stop are decided."""
    target, now = await _target(world), await _now(world)
    callers = [owner_key(f"caller-{n}@example.com") for n in range(16)]
    await _seed(world, callers[0], [now + timedelta(seconds=300)] * CALLER_MARKERS)
    for caller in callers[1:]:
        await _seed(world, caller, [now + timedelta(hours=3)] * CALLER_MARKERS)
    terminals, exp = _terminals(world), now + timedelta(hours=1)
    stops = PreparedStops(terminals, RecordingJobRunner(exists=True))
    before = await _callers(world)

    with pytest.raises(MarkerRefused) as refused:
        await terminals.mark(uuid4().hex, exp, GLOBAL_MARKERS, caller=CAROL)
    admitted = await terminals.mark(target.topic, exp, GLOBAL_MARKERS, caller=CAROL)
    live = await stops.stop(uuid4().hex, Stopper(caller=CAROL, expires_at=exp))

    assert len(before) == GLOBAL_MARKERS
    assert _close_to(refused.value.retry_after_s, _release_s(300))
    assert admitted == StopDecision(Committed(target.admission_id, True, "stopped"))
    assert live is StopAnswer.ORDINARY
    assert await _callers(world) == before, "neither stop is charged"


@pytest.mark.parametrize(
    ("alice_s", "bob_s", "cap", "expected_s"),
    [
        # Caller at 2 of 2 with late markers, global at 3 of 3 led by an early one: the caller's.
        ([5000, 5000], [100], 3, 5000),
        # Global lowered to 2 under 4 standing: its 3rd release, later than the caller's first.
        ([100, 200], [300, 400], 2, 300),
    ],
    ids=["the caller's is later", "the global one is later"],
)
async def test_when_both_scopes_refuse_the_later_release_is_the_estimate(
    world: World, alice_s: list[int], bob_s: list[int], cap: int, expected_s: int
) -> None:
    now = await _now(world)
    await _seed(world, ALICE, [now + timedelta(seconds=s) for s in alice_s])
    await _seed(world, BOB, [now + timedelta(seconds=s) for s in bob_s])

    with pytest.raises(MarkerRefused) as refused:
        await _terminals(world).mark(
            uuid4().hex, now + timedelta(hours=1), cap, caller=ALICE, caller_cap=2
        )

    assert _close_to(refused.value.retry_after_s, _release_s(expected_s))


async def test_an_overdue_callers_release_counts_one_lag_from_now(world: World) -> None:
    now = await _now(world)
    await _seed(world, ALICE, [now - MARKER_GRACE - SWEEP_LAG - timedelta(seconds=100)])

    with pytest.raises(MarkerRefused) as refused:
        await _terminals(world).mark(
            uuid4().hex, now + timedelta(hours=1), GLOBAL_MARKERS, caller=ALICE, caller_cap=1
        )

    assert _close_to(refused.value.retry_after_s, LAG_S)


async def test_a_caller_at_its_cap_still_decides_what_already_holds_a_topic(
    world: World,
) -> None:
    target, now = await _target(world), await _now(world)
    (alices,) = await _seed(world, ALICE, [now + timedelta(hours=1)])
    (bobs,) = await _seed(world, BOB, [now + timedelta(hours=1)])
    terminals, exp = _terminals(world), now + timedelta(hours=1)

    admitted = await terminals.mark(target.topic, exp, GLOBAL_MARKERS, caller=ALICE, caller_cap=1)
    marked = await terminals.mark(bobs, exp, GLOBAL_MARKERS, caller=ALICE, caller_cap=1)

    assert admitted == StopDecision(Committed(target.admission_id, True, "stopped"))
    assert marked == StopDecision(None)
    assert await _callers(world) == {alices: ALICE, bobs: BOB}, "no charge, no change of owner"
