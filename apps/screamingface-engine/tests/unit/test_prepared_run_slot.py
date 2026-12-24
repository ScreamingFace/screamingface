"""The driver's last look at a marked Candidate's admission slot, on PostgreSQL (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs, a registered Run. Before the driver sends a Candidate whose
start carries the prepared marker, it reads that Candidate's slot; the admission it answers is the
one the worker's claim fence reads.
INVARIANT: a Candidate with no slot is `router_input_unavailable`, never an ordinary start.
INVARIANT: a slot with no claim fence or no binding is `router_input_invalid`.
INVARIANT: a passed read cutoff or a revoked bound input is `router_input_unavailable`.
INVARIANT: every refusal is permanent, and the look writes nothing.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import DEFINITION, Slot, open_authority, run_id, slot, stored
from prepared_input_support import POSTGRES, SCHEMA, World, world
from run_registry_support import (
    DEADLINE,
    LOST_AFTER,
    ORPHAN_GRACE,
    T0,
    Clock,
    postgres_server,
)
from test_prepared_root_get_start import _rows

from screamingface_engine.runs.prepared_admission_rows import PreparedSlotRefused
from screamingface_engine.runs.store import TortoiseRunStore
from screamingface_engine.world.router_prepared_input import INPUT_INVALID, INPUT_UNAVAILABLE

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]


def _store(world: World) -> TortoiseRunStore:
    return TortoiseRunStore(
        clock=Clock(),
        lost_after=LOST_AFTER,
        outcomes_survive_restart=True,
        started_at=T0,
        orphan_grace=ORPHAN_GRACE,
        default_deadline=DEADLINE,
        context=world.context,
    )


async def _slot(
    world: World, *, read_in: timedelta = timedelta(hours=1), bound: bool = True
) -> tuple[str, Slot]:
    """A Run whose Candidate 0 holds an admission slot with a claim fence, and the Run's id."""
    # WHY first: a claim fence names the open authority's incarnation and key.
    await open_authority(world.conn)
    definition = await stored(world.conn, DEFINITION, "definition")
    target = await slot(
        world, {"router_1": definition} if bound else {}, read_in=read_in, kind="run"
    )
    run = await world.conn.fetchval(
        f"SELECT run_id FROM {SCHEMA}.admission_decisions WHERE admission_id = $1",
        target.admission_id,
    )
    return str(run), target


async def _refusal(world: World, run: str, index: int) -> str:
    """The refusal's code, once the look wrote nothing."""
    before = await _rows(world.conn)
    with pytest.raises(PreparedSlotRefused) as refused:
        await _store(world).prepared_slot(run, index)
    assert refused.value.permanent is True
    assert await _rows(world.conn) == before
    return refused.value.code


async def test_a_live_slot_answers_its_admission_and_writes_nothing(world: World) -> None:
    run, target = await _slot(world)
    before = await _rows(world.conn)

    assert await _store(world).prepared_slot(run, 0) == target.admission_id
    assert await _rows(world.conn) == before


async def test_a_candidate_with_no_slot_is_unavailable(world: World) -> None:
    run, _ = await _slot(world)

    assert await _refusal(world, run, 1) == INPUT_UNAVAILABLE


async def test_a_run_with_no_admission_is_unavailable(world: World) -> None:
    assert await _refusal(world, await run_id(world), 0) == INPUT_UNAVAILABLE


async def test_a_slot_without_its_claim_fence_is_invalid(world: World) -> None:
    run, target = await _slot(world)
    await world.conn.execute(
        f"DELETE FROM {SCHEMA}.claim_fences WHERE admission_id = $1", target.admission_id
    )

    assert await _refusal(world, run, 0) == INPUT_INVALID


async def test_a_slot_that_binds_no_input_is_invalid(world: World) -> None:
    run, _ = await _slot(world, bound=False)

    assert await _refusal(world, run, 0) == INPUT_INVALID


async def test_a_passed_read_cutoff_is_unavailable(world: World) -> None:
    run, _ = await _slot(world, read_in=-timedelta(seconds=1))

    assert await _refusal(world, run, 0) == INPUT_UNAVAILABLE


async def test_a_revoked_bound_input_is_unavailable(world: World) -> None:
    run, target = await _slot(world)
    await world.conn.execute(
        f"UPDATE {SCHEMA}.generations SET revoked_at = clock_timestamp() WHERE id = $1",
        target.generation("router_1"),
    )

    assert await _refusal(world, run, 0) == INPUT_UNAVAILABLE
