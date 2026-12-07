"""Migration 0028 adds a note to each revision record and writes none (OME-2001, PR 2)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from tests.unit.test_migration_0022_baseline_metadata import _migrate


def _seed_revision(database: Path) -> None:
    """Migrate to 0027 and store one revision record from before notes existed."""

    _migrate(database, "0027_hubspot_sync_sota_snapshot")
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO benchmarks (id, display_name, created_at) VALUES (?, ?, ?)",
            ("demo", "Demo", "2026-11-01 12:00:00"),
        )
        connection.execute(
            "INSERT INTO benchmark_revisions (benchmark_id, revision, first_seen_at, "
            "first_seen_inferred, case_count, case_count_inferred) "
            "VALUES ('demo', 'rev-1', '2026-11-01 12:00:00', 0, 100, 0)"
        )


def test_note_migration_leaves_every_existing_revision_without_a_note(tmp_path: Path) -> None:
    """WHY no backfill: the notes come from the Engine on the next deploy; a migration that
    wrote text would put words in front of readers that no author wrote."""

    database: Path = tmp_path / "note.sqlite3"
    _seed_revision(database)

    _migrate(database, "0028_benchmark_revision_note")

    with sqlite3.connect(database) as connection:
        row: tuple[object, ...] | None = connection.execute(
            "SELECT revision, first_seen_at, case_count, note FROM benchmark_revisions"
        ).fetchone()
    assert row is not None
    assert (row[0], row[2], row[3]) == ("rev-1", 100, None)
    assert str(row[1]).startswith("2026-11-01 12:00:00")


def test_two_revisions_of_one_benchmark_hold_two_notes(tmp_path: Path) -> None:
    """INVARIANT: the note is per revision row, so each revision keeps its own."""

    database: Path = tmp_path / "note.sqlite3"
    _seed_revision(database)
    _migrate(database, "0028_benchmark_revision_note")

    with sqlite3.connect(database) as connection:
        connection.execute("UPDATE benchmark_revisions SET note = 'First note.'")
        connection.execute(
            "INSERT INTO benchmark_revisions (benchmark_id, revision, first_seen_at, "
            "first_seen_inferred, case_count, case_count_inferred, note) "
            "VALUES ('demo', 'rev-2', '2026-11-23 12:00:00', 0, 100, 0, 'Second note.')"
        )
        notes: list[tuple[object, ...]] = connection.execute(
            "SELECT revision, note FROM benchmark_revisions ORDER BY revision"
        ).fetchall()
    assert notes == [("rev-1", "First note."), ("rev-2", "Second note.")]
