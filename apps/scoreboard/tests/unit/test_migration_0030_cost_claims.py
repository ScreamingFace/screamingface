"""Private claim columns are nullable; adding them never reclassifies existing scores."""

import sqlite3
from pathlib import Path
from uuid import uuid4

from tests.unit.test_migration_0022_baseline_metadata import _migrate


def test_cost_claim_migration_preserves_existing_costs(tmp_path: Path) -> None:
    database = tmp_path / "claims.sqlite3"
    _migrate(database, "0029_benchmark_overview")
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO benchmarks (id, display_name, created_at) VALUES (?, ?, ?)",
            ("demo", "Demo", "2026-12-01 12:00:00"),
        )
        connection.execute(
            "INSERT INTO scores (id, benchmark_id, version, spec_id, url4_expression, "
            "score, total_questions, ran_with_providers, submitted_at, verified_by_screamingface, "
            "run_cost_usd, run_cost_status, client_name, client_version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                str(uuid4()),
                "demo",
                1,
                "model",
                "url4://model",
                0.75,
                100,
                "[]",
                "2026-12-01 12:00:00",
                True,
                "0",
                "complete",
                "screamingface",
                "0.1.1",
            ),
        )
        before = connection.execute("SELECT * FROM scores").fetchall()
    _migrate(database, "0030_score_cost_claims")
    with sqlite3.connect(database) as connection:
        after = connection.execute("SELECT * FROM scores").fetchall()
        columns = {row[1]: row[3] for row in connection.execute("PRAGMA table_info(scores)")}
    assert after == [(*before[0], None, None, None)]
    assert columns["claimed_run_cost_usd"] == 0
    assert columns["claimed_cache_saved_cost_usd"] == 0
    assert columns["claimed_cache_saved_cost_archive_usd"] == 0
