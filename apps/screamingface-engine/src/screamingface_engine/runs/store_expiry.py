"""Run retention's queries: which Runs are old enough, and deleting them (E5 P2 spec R7, R13).

FEATURE: first-class Runs (OME-1785); Unit 6 prepared Router inputs on PostgreSQL. Moved out of
`runs/store.py`, which `TortoiseRunStore` still is.

INVARIANT: a pass pages in (created_at, id) order, each page after the last listed row by value,
so a page it could not expire (another sweeper's, or one whose Runs hold inputs) never ends it.
INVARIANT (C14): on PostgreSQL a Run whose `run` admission still holds an input is kept; any
other Run goes with its admission's rows (`runs/prepared_admission_rows.py`).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import cast

from tortoise.backends.base.client import BaseDBAsyncClient
from tortoise.expressions import Q

from screamingface_engine.runs.bounded_transaction import bounded_transaction
from screamingface_engine.runs.models import Candidate, Run
from screamingface_engine.runs.prepared_admission_rows import delete_admissions, unheld
from screamingface_engine.runs.records import ExpiryCursor, ExpiryPage
from screamingface_engine.runs.store_core import in_context
from screamingface_engine.runs.store_driver import DriverStore

# How many Runs one retention page lists, so its id list stays under every driver's
# bound-parameter limit.
EXPIRY_BATCH = 500
# WHY more than one Run's write takes: one page deletes up to `EXPIRY_BATCH` Runs, each with up to
# 256 Candidates and their records, and a page that never fitted would end every pass there.
EXPIRE_S = 300.0


class ExpiryStore(DriverStore):
    """Retention's reads and its delete. `runs.store.TortoiseRunStore` adds the rest."""

    @in_context
    async def expiring(self, older_than: datetime) -> list[str]:
        """The ids of the Runs created before ``older_than``, oldest first, at most one batch
        (E5 P2 spec R13). The sweep `expire`s them; their results go by age."""
        rows = (
            Run.filter(created_at__lt=older_than)
            .order_by("created_at", "id")
            .limit(EXPIRY_BATCH)
            .values_list("id", flat=True)
        )
        return cast(list[str], await rows)

    @in_context
    async def expiring_page(
        self, older_than: datetime, after: ExpiryCursor | None = None
    ) -> ExpiryPage:
        """The next page of Runs created before ``older_than``, after ``after`` in
        (created_at, id) order: at most one batch, with the cursor after its last row."""
        rows = Run.filter(created_at__lt=older_than)
        if after is not None:
            rows = rows.filter(
                Q(created_at__gt=after.created_at)
                | Q(created_at=after.created_at, id__gt=after.run_id)
            )
        page = cast(
            list[tuple[str, datetime]],
            await rows.order_by("created_at", "id")
            .limit(EXPIRY_BATCH)
            .values_list("id", "created_at"),
        )
        if not page:
            return ExpiryPage((), None)
        last_id, last_created = page[-1]
        return ExpiryPage(tuple(run_id for run_id, _ in page), ExpiryCursor(last_created, last_id))

    @in_context
    async def expire(self, run_ids: Sequence[str]) -> int:
        """Delete these Runs and their Candidates (spec R7); on PostgreSQL, also their unheld
        admissions, keeping each Run whose admission holds an input. Returns how many Runs."""
        if not run_ids:
            return 0

        async def delete(conn: BaseDBAsyncClient) -> int:
            # INVARIANT (lock order): the Runs first, as every write does, so a sweep and a
            # `settle` on an expiring Run never wait on each other in a cycle.
            locked = Run.filter(id__in=list(run_ids)).using_db(conn)
            await locked.select_for_update().only("id")
            ids = list(run_ids)
            if conn.capabilities.dialect == "postgres":
                ids = await unheld(conn, ids)
                if not ids:
                    return 0
                await delete_admissions(conn, ids)
            await Candidate.filter(run_id__in=ids).using_db(conn).delete()
            # WHY the Runs' own count: SQLite counts the rows a cascade deletes, so it is the one
            # count both databases agree on, and it is what this call deleted, not what a
            # concurrent sweep did.
            return await Run.filter(id__in=ids).using_db(conn).delete()

        return await bounded_transaction(delete, within_s=EXPIRE_S, name="Run retention")


__all__ = ["EXPIRY_BATCH", "ExpiryStore"]
