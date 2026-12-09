from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE_ROOT = HERE.parents[2]
FORBIDDEN = ("screamingface_engine.runs", "tortoise", "asyncpg", "aiosqlite")
LINE_BUDGETS = {
    "x4_protocol.py": 220,
    "x4_models.py": 300,
    "x4_schema.py": 380,
    "x4_repository.py": 450,
    "x4_claim_fence.py": 420,
    "x4_lifecycle.py": 350,
    "x4_journal.py": 240,
    "x4_faults.py": 300,
    "x4_metrics.py": 250,
    "x4_world.py": 350,
    "conftest.py": 350,
    "test_x4_transactions.py": 450,
    "test_x4_quota_sweep.py": 450,
    "test_x4_fence_contract.py": 450,
    "test_x4_claim_restore.py": 450,
    "test_x4_pool_wal_capacity.py": 450,
    "test_x4_negative_controls.py": 380,
    "test_x4_import_marker_guards.py": 300,
}


def _loaded(probe: str, env: dict[str, str] | None = None) -> list[str]:
    result = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=ENGINE_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    return json.loads(result.stdout.strip().splitlines()[-1])


def _probe(module: str) -> str:
    return f"""
import importlib, json, sys
importlib.import_module({module!r})
forbidden = {FORBIDDEN!r}
print(json.dumps(sorted(name for name in sys.modules if any(
    name == root or name.startswith(root + '.') for root in forbidden
))))
"""


def test_protocol_and_fake_worker_import_no_database_stack() -> None:
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(HERE), *sys.path])}
    assert _loaded(_probe("x4_protocol"), env) == []


def test_import_probe_positive_control_catches_transitive_database_module(tmp_path: Path) -> None:
    (tmp_path / "tortoise").mkdir()
    (tmp_path / "tortoise" / "__init__.py").write_text("")
    (tmp_path / "x4_bad_worker.py").write_text("import tortoise\n")
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join([str(tmp_path), str(HERE), *sys.path]),
    }
    assert "tortoise" in _loaded(_probe("x4_bad_worker"), env)


def test_default_collection_cannot_import_testcontainers(tmp_path: Path) -> None:
    package = tmp_path / "testcontainers"
    package.mkdir()
    (package / "__init__.py").write_text(
        "raise RuntimeError('testcontainers imported at collection')"
    )
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join([str(tmp_path), str(HERE), *sys.path]),
    }
    env.pop("URL4_CLOUD_TEST_PG", None)
    env.pop("URL4_CLOUD_X4", None)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", str(HERE), "--collect-only", "-q"],
        cwd=ENGINE_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_exact_qualification_paths_and_line_budgets_are_preserved() -> None:
    actual = {path.name for path in HERE.iterdir() if path.is_file()}
    assert actual == set(LINE_BUDGETS)
    assert not list(HERE.parent.rglob("__init__.py"))
    assert all(name == "conftest.py" or name.startswith(("x4_", "test_x4_")) for name in actual)
    for name, budget in LINE_BUDGETS.items():
        assert len((HERE / name).read_text().splitlines()) <= budget, name
