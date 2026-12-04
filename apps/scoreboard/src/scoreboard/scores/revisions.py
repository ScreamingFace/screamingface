"""The revision history of each benchmark: recording revisions and listing them for the selector.

FEATURE: OME-1708 — the revision selector on each leaderboard. `Benchmark` keeps only the
current revision; this module keeps every revision's own record (`BenchmarkRevision`) and
serves the list the selector shows.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast

from pydantic import BaseModel, ConfigDict
from tortoise import BaseDBAsyncClient
from tortoise.exceptions import IntegrityError

from .models import BenchmarkRevision

if TYPE_CHECKING:
    from .store import ScoreStore

#: A safety bound on the revision note text the board stores (OME-2001). The Engine refuses a
#: note over 120 characters; this only stops another service's text from growing without limit.
REVISION_NOTE_STORAGE_BOUND: int = 500


def usable_revision_note(value: object) -> str | None:
    """Return the note when it is one non-empty line within the storage bound, else None.

    WHY dropped, never cut: a note ends with whether scores still compare, so a cut note can lose
    exactly that sentence and read as the opposite claim.
    """

    if not isinstance(value, str):
        return None
    note: str = value.strip()
    if not note or len(note) > REVISION_NOTE_STORAGE_BOUND or not note.isprintable():
        return None
    return note


class RevisionSummary(BaseModel):
    """One revision as the selector shows it."""

    model_config = ConfigDict(extra="forbid")

    revision: str
    first_seen_at: datetime
    first_seen_inferred: bool
    # The next chronological first-seen time; None for current or an unknown end date.
    until: datetime | None
    case_count: int | None
    case_count_inferred: bool
    # INVARIANT: the number of rows that revision's board shows (best complete run per spec),
    # read through the board's own query, so the label never promises a count the board lacks.
    result_count: int
    current: bool
    # OME-2001: what changed in this revision and whether scores still compare, as the Engine
    # served it. None when no note was ever served; plain text, never markup.
    note: str | None = None


async def record_revision(benchmark_id: str, revision: str, case_count: int | None) -> None:
    """Record a revision the first time the board sees it; fill only what is still unknown.

    INVARIANTS:
    - `first_seen_at` never moves: the seed job runs on every deploy, and a moving date would
      label every revision "since today".
    - A count the Engine gave is never rewritten. The Engine's count replaces a count that is
      unknown or was inferred by the migration (largest question count among results), because
      for the revision it still publishes the Engine's own count is authoritative.
    """

    existing = await BenchmarkRevision.get_or_none(benchmark_id=benchmark_id, revision=revision)
    if existing is None:
        try:
            await BenchmarkRevision.create(
                benchmark_id=benchmark_id,
                revision=revision,
                first_seen_at=datetime.now(UTC),
                case_count=case_count,
            )
        except IntegrityError:
            # WHY: two seed passes can race on the first sighting; the unique rule keeps one row
            # and the loser falls through to the fill step below.
            existing = await BenchmarkRevision.get(benchmark_id=benchmark_id, revision=revision)
        else:
            return
    if case_count is None:
        return
    if existing.case_count is None or existing.case_count_inferred:
        existing.case_count = case_count
        existing.case_count_inferred = False
        await existing.save(update_fields=["case_count", "case_count_inferred"])


async def record_revision_notes(benchmark_id: str, notes: Mapping[str, str]) -> None:
    """Write each served note onto the revision record it names (OME-2001).

    E.g. ``{"35c7d07e9058f52d": "Paper's length adjustment, ..."}`` sets that one row's note.

    INVARIANTS:
    - A note never creates a row: the revision table lists only revisions this board served,
      and a note is prose about a revision, never evidence that it was published.
    - Changed text replaces the stored note, so a typo fixed in the Engine reaches the page.
    - A revision missing from ``notes`` keeps its stored note: the Engine dropping a revision
      or its note must not erase the reason a reader already sees (review of PR 1, #2218).
    """

    if not notes:
        return
    rows: list[BenchmarkRevision] = await BenchmarkRevision.filter(
        benchmark_id=benchmark_id, revision__in=list(notes)
    )
    for row in rows:
        note: str = notes[row.revision]
        if row.note != note:
            row.note = note
            await row.save(update_fields=["note"])


async def unnoted_current_revision(benchmark_id: str, revision: str) -> bool:
    """True when the board holds an older revision of this Benchmark but no note on ``revision``.

    WHY the board and not the catalogue: the revision table is the record of what readers can
    select, and a note stored on an earlier deploy counts even when this catalogue omits it.
    """

    rows: list[dict[str, object]] = await BenchmarkRevision.filter(
        benchmark_id=benchmark_id
    ).values("revision", "note")
    current_note: object = next((row["note"] for row in rows if row["revision"] == revision), None)
    return len(rows) > 1 and current_note is None


async def find_revision(
    benchmark_id: str, revision: str, *, connection: BaseDBAsyncClient | None = None
) -> tuple[str, int | None, bool] | None:
    """Revision, Case count and whether it can support frontier claims; None if unknown."""

    rows = await (
        BenchmarkRevision.filter(benchmark_id=benchmark_id, revision=revision)
        .using_db(connection)
        .values("revision", "case_count", "case_count_inferred")
    )
    if not rows:
        return None
    row = rows[0]
    count = cast("int | None", row["case_count"])
    # INVARIANT: a client-supplied revision/count cannot establish a best-value claim.
    return cast("str", row["revision"]), count, count is not None and not row["case_count_inferred"]


async def list_revisions(
    store: ScoreStore,
    benchmark_id: str,
    *,
    registered_revision: str | None,
    registered_case_count: int | None,
    connection: BaseDBAsyncClient | None = None,
) -> list[RevisionSummary]:
    """Current first, then historical revisions by first sighting, with SQL-ranked counts."""

    if registered_revision is None:
        return []

    rows = await (
        BenchmarkRevision.filter(benchmark_id=benchmark_id)
        .using_db(connection)
        .order_by("-first_seen_at", "-id")
    )
    summaries: list[RevisionSummary] = []
    newer_seen_at: datetime | None = None
    for row in rows:
        current = row.revision == registered_revision
        # WHY: the seed can clear/change the live count without rewriting historical metadata.
        count = registered_case_count if current else row.case_count
        result_count = await store.leaderboard_count(
            benchmark_id,
            registered_revision=row.revision,
            registered_case_count=count,
            connection=connection,
        )
        summaries.append(
            RevisionSummary(
                revision=row.revision,
                first_seen_at=row.first_seen_at,
                first_seen_inferred=row.first_seen_inferred,
                until=None if current else newer_seen_at,
                case_count=count,
                case_count_inferred=False if current else row.case_count_inferred,
                result_count=result_count,
                current=current,
                note=row.note,
            )
        )
        newer_seen_at = row.first_seen_at
    # WHY: first sighting is not activation order. Empty Latest and rollbacks can have an
    # older first sighting than historical rows; preserve dates without mislabelling Latest.
    return sorted(summaries, key=lambda summary: not summary.current)
