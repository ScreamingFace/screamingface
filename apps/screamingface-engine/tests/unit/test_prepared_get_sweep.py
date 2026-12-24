"""The sweep of prepared root GETs on every App replica: lost, repair, stops, markers (Unit 6).

FEATURE: Unit 6 prepared Router inputs (C14). One pass settles each GET left unset past the lost
threshold as ``failed``, appends a committed terminal again inside the repair window, sends the
bound stop of every pending stop and completes or releases it, and deletes spent stop markers.
INVARIANT: the sweep appends only a committed kind, with its fixed code, through the conditional
append; whether a terminal is there already is the append's answer, never the sweep's guess.
INVARIANT: the lost settlement releases no stop; an obligation completes only in a pass whose own
bound stop was sent, on proof that no input was released, else by the time release.
INVARIANT: one row's or one step's failure leaves the rest of the pass running, and its log names
the error's type only.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from _fakes import RecordingJobRunner
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import QUESTION, Slot, authority, granted, open_authority, slot, stored
from prepared_input_support import POSTGRES, SCHEMA, World, world
from run_registry_support import postgres_server

from screamingface_engine.ports import AppendOutcome, TerminalStatus
from screamingface_engine.runs.prepared_get_sweep import PreparedGetSweeper, SweepPass
from screamingface_engine.runs.prepared_marker_budget import GLOBAL_MARKERS, MARKER_GRACE
from screamingface_engine.runs.prepared_stops import PreparedStops
from screamingface_engine.runs.prepared_terminal_rows import Committed, Due, Kind, Position
from screamingface_engine.runs.prepared_terminals import PreparedTerminals
from url4.streaming.protocol import ErrorInfo

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

LOST_AFTER = timedelta(hours=48)
AFTER = timedelta(seconds=90)
WINDOW = timedelta(seconds=1400)
SECOND = timedelta(seconds=1)
Log = list[tuple[object, ...]]


class _Runner(RecordingJobRunner):
    """The queue runner's prepared slice, recording each append and bound stop."""

    def __init__(self, log: Log, *, sends: bool = True) -> None:
        super().__init__()
        self._log = log
        self.sends = sends

    async def stop_prepared(self, topic: str) -> None:
        self._log.append(("bound stop", topic))
        if not self.sends:
            raise ConnectionError("the broker is gone")

    async def append_prepared_terminal(
        self, topic: str, status: TerminalStatus, error: ErrorInfo | None
    ) -> AppendOutcome:
        self._log.append(("append", topic, status, None if error is None else error.code))
        return AppendOutcome.WRITTEN


class _Listed(PreparedTerminals):
    """The store, whose lost listing answers what was listed before a stop committed."""

    def __init__(self, terminals: PreparedTerminals, listed: list[Due]) -> None:
        super().__init__(terminals._store, lost_after=timedelta(0))
        self._listed = listed

    async def lost(self, limit: int, after: Position | None = None) -> list[Due]:
        return self._listed


class _Faulty(PreparedTerminals):
    """The store, where the lost listing or one admission's completion cannot answer."""

    def __init__(
        self,
        world: World,
        *,
        unlisted: bool = False,
        stuck: UUID | None = None,
        lost_after: timedelta = LOST_AFTER,
    ) -> None:
        super().__init__(world.store(), lost_after=lost_after)
        self._unlisted = unlisted
        self._stuck = stuck

    async def lost(self, limit: int, after: Position | None = None) -> list[Due]:
        if self._unlisted:
            raise ConnectionError("database down for alice@example.com")
        return await super().lost(limit, after)

    async def commit(self, admission_id: UUID, kind: Kind) -> Committed | None:
        if admission_id == self._stuck:
            raise TimeoutError("the store did not answer for alice@example.com")
        return await super().commit(admission_id, kind)

    async def complete_unreleased(self, admission_id: UUID) -> bool:
        if admission_id == self._stuck:
            raise TimeoutError("the store did not answer for alice@example.com")
        return await super().complete_unreleased(admission_id)


async def _gets(world: World, count: int = 1) -> list[Slot]:
    await open_authority(world.conn)
    question = await stored(world.conn, QUESTION, "question")
    return [await slot(world, {"question": question}) for _ in range(count)]


def _now() -> datetime:
    return datetime.now(UTC)


def _at(stamp: datetime) -> Callable[[], datetime]:
    return lambda: stamp


def _terminals(
    world: World, lost_after: timedelta = LOST_AFTER, clock: Callable[[], datetime] = _now
) -> PreparedTerminals:
    return PreparedTerminals(world.store(), lost_after=lost_after, clock=clock)


def _sweeper(
    terminals: PreparedTerminals, log: Log, runner: _Runner | None = None, *, batch: int = 500
) -> PreparedGetSweeper:
    stops = PreparedStops(terminals, runner or _Runner(log))
    return PreparedGetSweeper(stops, batch=batch, repair_after=AFTER, repair_window=WINDOW)


async def _kind(world: World, admission_id: UUID) -> str | None:
    return await world.conn.fetchval(
        f"SELECT terminal_kind FROM {SCHEMA}.admission_decisions WHERE admission_id = $1",
        admission_id,
    )


async def _pending(world: World) -> list[UUID]:
    rows = await world.conn.fetch(
        f"SELECT admission_id FROM {SCHEMA}.stop_obligations WHERE completed_at IS NULL "
        "ORDER BY terminal_at"
    )
    return [row["admission_id"] for row in rows]


async def _obligations(world: World) -> int:
    return len(await world.conn.fetch(f"SELECT admission_id FROM {SCHEMA}.stop_obligations"))


# --- the lost settlement ----------------------------------------------------------------------


async def test_a_get_unset_past_the_lost_threshold_is_failed_once_with_the_fixed_frame(
    world: World,
) -> None:
    lost, settled = await _gets(world, 2)
    await _terminals(world).commit(settled.admission_id, "succeeded")
    log: Log = []
    sweeper = _sweeper(_terminals(world, timedelta(0)), log)

    assert (await sweeper.sweep_once()).settled == 1

    assert log == [("append", lost.topic, "failed", "internal_error")]
    assert (await _kind(world, lost.admission_id), await _kind(world, settled.admission_id)) == (
        "failed",
        "succeeded",
    )
    assert await _obligations(world) == 0, "a lost GET owes no stop"
    log.clear()
    assert await sweeper.sweep_once() == SweepPass()
    assert log == []


async def test_a_get_inside_the_lost_threshold_is_left_unset(world: World) -> None:
    (target,) = await _gets(world)
    log: Log = []

    assert await _sweeper(_terminals(world), log).sweep_once() == SweepPass()
    assert (log, await _kind(world, target.admission_id)) == ([], None)


async def test_a_lost_settlement_that_loses_to_a_stop_appends_the_stop_it_lost_to(
    world: World,
) -> None:
    (target,) = await _gets(world)
    listed = await _terminals(world, timedelta(0)).lost(10)
    await _terminals(world).stop(target.topic)
    log: Log = []

    done = await _sweeper(_Listed(_terminals(world), listed), log).sweep_once()

    assert done.settled == 0
    assert log[0] == ("append", target.topic, "stopped", "cancelled")
    assert await _kind(world, target.admission_id) == "stopped"


# --- the delivery repair ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("offset", "repaired"),
    [(AFTER - SECOND, False), (AFTER, True), (WINDOW, True), (WINDOW + SECOND, False)],
    ids=["before-the-grace", "at-the-grace", "at-the-window-end", "after-the-window"],
)
async def test_the_repair_appends_the_committed_kind_only_inside_its_window(
    world: World, offset: timedelta, repaired: bool
) -> None:
    (target,) = await _gets(world)
    stamp = _now().replace(microsecond=0)
    await _terminals(world, clock=_at(stamp)).commit(target.admission_id, "succeeded")
    log: Log = []

    await _sweeper(_terminals(world, clock=_at(stamp + offset)), log).sweep_once()

    assert log == ([("append", target.topic, "succeeded", None)] if repaired else [])


@pytest.mark.parametrize(
    ("kind", "frame"),
    [("failed", ("failed", "internal_error")), ("stopped", ("stopped", "cancelled"))],
)
async def test_the_repair_writes_the_kind_with_its_fixed_code_on_every_eligible_pass(
    world: World, kind: Kind, frame: tuple[str, str]
) -> None:
    (target,) = await _gets(world)
    stamp = _now().replace(microsecond=0)
    await _terminals(world, clock=_at(stamp)).commit(target.admission_id, kind)
    log: Log = []
    sweeper = _sweeper(_terminals(world, clock=_at(stamp + AFTER + SECOND)), log)

    for _ in range(2):
        await sweeper.sweep_once()

    appended = [entry for entry in log if entry[0] == "append"]
    assert appended == [("append", target.topic, *frame)] * 2


# --- the stop sweep ---------------------------------------------------------------------------


async def test_a_pending_stop_gets_its_bound_stop_and_completes_when_nothing_was_released(
    world: World,
) -> None:
    (target,) = await _gets(world)
    await _terminals(world).stop(target.topic)
    log: Log = []
    sweeper = _sweeper(_terminals(world), log)

    assert await sweeper.sweep_once() == SweepPass(completed=1)

    assert log == [("bound stop", target.topic)]
    assert await _pending(world) == []
    log.clear()
    assert await sweeper.sweep_once() == SweepPass()
    assert log == []


async def test_a_stop_whose_bound_stop_was_not_sent_stays_pending_past_the_lost_threshold(
    world: World,
) -> None:
    (target,) = await _gets(world)
    await _terminals(world).stop(target.topic)
    log: Log = []
    runner = _Runner(log, sends=False)
    sweeper = _sweeper(_terminals(world, timedelta(0)), log, runner)

    assert await sweeper.sweep_once() == SweepPass(unsent=1)
    assert log == [("bound stop", target.topic)]
    assert await _pending(world) == [target.admission_id]

    runner.sends = True
    assert await sweeper.sweep_once() == SweepPass(completed=1)
    assert await _pending(world) == []


async def test_a_released_input_keeps_its_stop_sent_every_pass_until_the_time_release(
    world: World,
) -> None:
    (target,) = await _gets(world)
    auth = authority(world)
    token = await granted(auth, target)
    assert await auth.read(token, target.generation("question"), target.refs()) == QUESTION
    await _terminals(world).stop(target.topic)
    log: Log = []
    sweeper = _sweeper(_terminals(world), log)

    for _ in range(2):
        assert await sweeper.sweep_once() == SweepPass(kept=1)
    assert log == [("bound stop", target.topic)] * 2
    assert await _pending(world) == [target.admission_id]

    log.clear()
    assert await _sweeper(_terminals(world, timedelta(0)), log).sweep_once() == SweepPass(
        released=1
    )
    assert log == [("bound stop", target.topic)]
    assert await _pending(world) == []


# --- the markers, and what one failure leaves running -----------------------------------------


async def test_a_pass_deletes_only_the_spent_markers_and_sends_nothing_for_them(
    world: World,
) -> None:
    spent, live = "spent-topic", "live-topic"
    terminals, now = _terminals(world), await world.db_now()
    await terminals.mark(spent, now - MARKER_GRACE - timedelta(minutes=1), GLOBAL_MARKERS)
    await terminals.mark(live, now + timedelta(hours=1), GLOBAL_MARKERS)
    log: Log = []

    assert await _sweeper(terminals, log).sweep_once() == SweepPass(markers=1)

    assert log == []
    assert await terminals.decision(spent) is None
    assert await terminals.decision(live) is not None


async def test_one_stop_that_cannot_complete_leaves_the_next_to_the_pass(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    first, second = await _gets(world, 2)
    for target in (first, second):
        await _terminals(world).stop(target.topic)
    log: Log = []

    with caplog.at_level(logging.WARNING):
        done = await _sweeper(_Faulty(world, stuck=first.admission_id), log).sweep_once()

    assert done == SweepPass(completed=1, failed=1)
    assert log == [("bound stop", first.topic), ("bound stop", second.topic)]
    assert await _pending(world) == [first.admission_id]
    assert "TimeoutError" in caplog.text
    assert "alice@example.com" not in caplog.text


async def test_a_step_that_cannot_list_leaves_the_rest_of_the_pass_running(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    (target,) = await _gets(world)
    await _terminals(world).stop(target.topic)
    log: Log = []

    with caplog.at_level(logging.WARNING):
        done = await _sweeper(_Faulty(world, unlisted=True), log).sweep_once()

    assert done == SweepPass(completed=1, failed=1)
    assert log == [("bound stop", target.topic)]
    assert "ConnectionError" in caplog.text
    assert "alice@example.com" not in caplog.text


# --- progress past the rows a pass leaves due -------------------------------------------------
# WHY a batch of one: a row a step acts on can stay due (repaired, kept or failed), so a listing
# that always starts at the oldest row would act on it every pass and never reach the next one.


async def test_the_repair_reaches_every_row_of_its_window_past_a_full_batch(world: World) -> None:
    sweep_at = WINDOW + 2 * SECOND
    ages = (WINDOW + SECOND, WINDOW - SECOND, timedelta(seconds=500), AFTER + SECOND)
    targets = await _gets(world, len(ages))
    stamp = _now().replace(microsecond=0)
    for target, age in zip(targets, ages, strict=True):
        clock = _at(stamp + sweep_at - age)
        await _terminals(world, clock=clock).commit(target.admission_id, "succeeded")
    log: Log = []
    sweeper = _sweeper(_terminals(world, clock=_at(stamp + sweep_at)), log, batch=1)

    for _ in range(3):
        await sweeper.sweep_once()

    assert [entry[1] for entry in log] == [target.topic for target in targets[1:]]


async def test_the_stop_sweep_reaches_every_pending_stop_past_a_full_batch(world: World) -> None:
    targets = await _gets(world, 2)
    auth = authority(world)
    for target in targets:
        token = await granted(auth, target)
        assert await auth.read(token, target.generation("question"), target.refs()) == QUESTION
        await _terminals(world).stop(target.topic)
    log: Log = []
    sweeper = _sweeper(_terminals(world), log, batch=1)

    for _ in range(2):
        assert await sweeper.sweep_once() == SweepPass(kept=1)

    assert log == [("bound stop", target.topic) for target in targets]


async def test_the_lost_settlement_reaches_the_next_get_past_one_that_cannot_commit(
    world: World,
) -> None:
    stuck, lost = await _gets(world, 2)
    log: Log = []
    faulty = _Faulty(world, stuck=stuck.admission_id, lost_after=timedelta(0))
    sweeper = _sweeper(faulty, log, batch=1)

    passes = [await sweeper.sweep_once() for _ in range(2)]

    assert passes == [SweepPass(failed=1), SweepPass(settled=1)]
    assert (await _kind(world, stuck.admission_id), await _kind(world, lost.admission_id)) == (
        None,
        "failed",
    )
