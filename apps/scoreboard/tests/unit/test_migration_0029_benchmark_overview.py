"""Migration 0029 adds the Benchmark Overview column and writes nothing into it (OME-2159)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from tests.unit.test_migration_0022_baseline_metadata import _migrate


def _seed_benchmark(database: Path) -> None:
    """Migrate to 0028 and store one Benchmark from before the overview column existed."""

    _migrate(database, "0028_benchmark_revision_note")
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO benchmarks (id, display_name, description, created_at) "
            "VALUES (?, ?, ?, ?)",
            ("demo", "Demo", "A plain description.", "2026-11-01 12:00:00"),
        )


def test_overview_migration_leaves_every_existing_benchmark_without_an_overview(
    tmp_path: Path,
) -> None:
    """WHY no backfill: the block comes from the Engine on the next deploy; a migration that
    wrote one would put words in front of readers that no author wrote. The existing columns
    must be untouched, because the page falls back to `description` while the block is NULL."""

    database: Path = tmp_path / "overview.sqlite3"
    _seed_benchmark(database)

    _migrate(database, "0029_benchmark_overview")

    with sqlite3.connect(database) as connection:
        row: tuple[object, ...] | None = connection.execute(
            "SELECT id, display_name, description, overview FROM benchmarks"
        ).fetchone()
        nullable: list[int] = [
            column[3]
            for column in connection.execute("PRAGMA table_info(benchmarks)")
            if column[1] == "overview"
        ]
    assert row == ("demo", "Demo", "A plain description.", None)
    # `notnull` is 0: the column must accept NULL, or a Benchmark with no block could not seed.
    assert nullable == [0]


def test_a_block_written_after_the_migration_belongs_to_its_own_benchmark(tmp_path: Path) -> None:
    """INVARIANT: the block is per Benchmark row, so seeding one Benchmark's overview leaves
    a Benchmark that declares none at NULL."""

    database: Path = tmp_path / "overview.sqlite3"
    _seed_benchmark(database)
    _migrate(database, "0029_benchmark_overview")
    block: str = json.dumps(
        {"summary": "A summary.", "sections": [{"title": "What it tests", "points": ["A point."]}]}
    )

    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO benchmarks (id, display_name, created_at, overview) VALUES (?, ?, ?, ?)",
            ("described", "Described", "2026-12-09 12:00:00", block),
        )
        stored: list[tuple[object, ...]] = connection.execute(
            "SELECT id, overview FROM benchmarks ORDER BY id"
        ).fetchall()
    assert stored == [("demo", None), ("described", block)]
