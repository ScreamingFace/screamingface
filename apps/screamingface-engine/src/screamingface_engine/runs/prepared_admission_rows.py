"""The C14 rows a Run's prepared admission owns: the driver's look at a Candidate's slot before it
sends the Candidate, and their delete as Run retention expires the Run (Unit 6).

FEATURE: Unit 6 prepared Router inputs, a registered Run on PostgreSQL. A Candidate whose start
carries the prepared marker reads the inputs its slot binds; the driver sends it only while a
worker's claim fence could still read them (`dispatchable`).
INVARIANT: the look writes nothing, and refuses for good only what no later look could change.

FEATURE: Run retention on PostgreSQL. Migration 0005 points ``admission_decisions.run_id`` at the
Run with ``ON DELETE RESTRICT``, so a Run that carries a `run` admission is deleted only after its
admission's rows.
INVARIANT: a Run whose admission still holds an input is kept, with every admission row. Its
hold goes with the held bytes, in the input sweep, once the latest cleanup instant of the
generation's holds has passed (C14); only then is the Run retention's to delete.
INVARIANT (lock order): the caller has locked the Runs; their admissions are locked next, before
anything is decided, so a hold that commits first is seen, and one that commits later fails its
foreign key on the deleted admission.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final
from uuid import UUID

from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.runs.prepared_input_quota import SCHEMA
from screamingface_engine.world.router_prepared_input import INPUT_INVALID, INPUT_UNAVAILABLE

# The frozen schema's RESTRICT order: each table before the ones its foreign keys name.
_ADMISSION_TABLES: Final = (
    "input_bindings",
    "input_holds",
    "claim_grants",
    "authority_decisions",
    "authority_events",
    "claim_fences",
    "admission_slots",
)
_OF_RUNS: Final = (
    f"admission_id IN (SELECT admission_id FROM {SCHEMA}.admission_decisions "
    "WHERE run_id = ANY($1::varchar[]))"
)
# The Run's admission and what its Candidate's slot holds, with the cutoff on the database clock.
_OF_SLOT: Final = "WHERE b.admission_id = a.admission_id AND b.slot_index = $2"
_SLOT: Final = (
    "SELECT a.admission_id, clock_timestamp() >= a.t_read AS expired, "
    f"EXISTS (SELECT 1 FROM {SCHEMA}.claim_fences b {_OF_SLOT}) AS fenced, "
    f"EXISTS (SELECT 1 FROM {SCHEMA}.input_bindings b {_OF_SLOT}) AS bound, "
    f"EXISTS (SELECT 1 FROM {SCHEMA}.input_bindings b JOIN {SCHEMA}.generations g "
    f"ON g.id = b.generation_id {_OF_SLOT} AND g.revoked_at IS NOT NULL) AS revoked "
    f"FROM {SCHEMA}.admission_decisions a JOIN {SCHEMA}.admission_slots s "
    "ON s.admission_id = a.admission_id AND s.slot_index = $2 "
    "WHERE a.run_id = $1 AND a.admission_kind = 'run'"
)


class PreparedSlotRefused(Exception):
    """A marked Candidate's slot can never be read: the Candidate fails with ``code``, and nothing
    is sent. ``permanent``: the driver never sends it again."""

    permanent = True

    def __init__(self, code: str) -> None:
        super().__init__(f"the Candidate's prepared slot was refused: {code}")
        self.code = code


async def dispatchable(conn: BaseDBAsyncClient, run_id: str, index: int) -> UUID:
    """The admission of the Run's Candidate ``index`` while a worker could still read its slot.

    WHY these checks, and no others: they are what the worker's claim fence refuses for good (a
    read cutoff passed, a revoked input) or cannot read at all. The authority's state is the
    fence's own to judge when the worker begins; a stop or a settled Candidate is the driver's.

    Raises:
        PreparedSlotRefused: ``router_input_unavailable``: no slot for the Candidate (a marked
            Candidate is never started as an ordinary one), a passed read cutoff, or a revoked
            bound input; ``router_input_invalid``: a slot with no claim fence or no binding.
    """
    rows = await conn.execute_query_dict(_SLOT, [run_id, index])
    if not rows:
        raise PreparedSlotRefused(INPUT_UNAVAILABLE)
    row = rows[0]
    if not (row["fenced"] and row["bound"]):
        raise PreparedSlotRefused(INPUT_INVALID)
    if row["expired"] or row["revoked"]:
        raise PreparedSlotRefused(INPUT_UNAVAILABLE)
    return row["admission_id"]


async def unheld(conn: BaseDBAsyncClient, run_ids: Sequence[str]) -> list[str]:
    """Lock the admissions of ``run_ids``; those whose admission holds no input, in order."""
    ids = list(run_ids)
    await conn.execute_query(
        f"SELECT 1 FROM {SCHEMA}.admission_decisions WHERE run_id = ANY($1::varchar[]) "
        "ORDER BY decision_id FOR UPDATE",
        [ids],
    )
    # WHY a statement of its own: under READ COMMITTED it reads after the locks above are
    # granted, so it sees every hold committed before them.
    rows = await conn.execute_query_dict(
        f"SELECT DISTINCT d.run_id FROM {SCHEMA}.admission_decisions d "
        f"JOIN {SCHEMA}.input_holds h ON h.admission_id = d.admission_id "
        "WHERE d.run_id = ANY($1::varchar[])",
        [ids],
    )
    held = {row["run_id"] for row in rows}
    return [run_id for run_id in ids if run_id not in held]


async def delete_admissions(conn: BaseDBAsyncClient, run_ids: Sequence[str]) -> None:
    """Delete the admission rows of ``run_ids``, children first, then the decisions."""
    ids = list(run_ids)
    for table in _ADMISSION_TABLES:
        await conn.execute_query(f"DELETE FROM {SCHEMA}.{table} WHERE {_OF_RUNS}", [ids])
    await conn.execute_query(
        f"DELETE FROM {SCHEMA}.admission_decisions WHERE run_id = ANY($1::varchar[])", [ids]
    )


__all__ = ["PreparedSlotRefused", "delete_admissions", "dispatchable", "unheld"]
