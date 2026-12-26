import sqlite3

from tests.unit.test_migration_0022_baseline_metadata import _migrate


def test_frontier_state_migration_is_additive(tmp_path):
    database = tmp_path / "frontier.sqlite3"
    _migrate(database, "0029_benchmark_overview")
    _migrate(database, "0030_frontier_states")
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM frontier_states").fetchone() == (0,)
        [fk] = conn.execute("PRAGMA foreign_key_list(frontier_states)").fetchall()
        assert (fk[2], fk[3], fk[6]) == ("scores", "score_id", "CASCADE")
