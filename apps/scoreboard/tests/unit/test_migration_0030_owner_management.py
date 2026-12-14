import sqlite3
from pathlib import Path

from tests.unit.test_migration_0022_baseline_metadata import _migrate


def test_withdrawal_migration_is_additive(tmp_path: Path) -> None:
    db = tmp_path / "scores.sqlite3"
    _migrate(db, "0029_benchmark_overview")
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO benchmarks (id, display_name, created_at) "
            "VALUES ('old', 'Old', CURRENT_TIMESTAMP)"
        )
        connection.execute("""
            INSERT INTO scores (id, spec_id, benchmark_id, url4_expression, submitted_at,
                score, total_questions, ran_with_providers, content_hash, version,
                verified_by_screamingface)
            VALUES ('12345678901234567890123456789012','run','old','recipe',CURRENT_TIMESTAMP,
                    0.75,4,'[]','legacy-hash',1,1)
        """)
    _migrate(db, "0030_owner_submission_management")
    with sqlite3.connect(db) as connection:
        assert connection.execute(
            "SELECT score, variant_note, withdrawn_at FROM scores"
        ).fetchall() == [(0.75, None, None)]
