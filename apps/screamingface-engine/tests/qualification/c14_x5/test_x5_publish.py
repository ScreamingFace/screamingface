"""FEATURE: C14 X5 M2 local publish evidence, exact files and import boundaries.

STORY: as a researcher, a start delivered after its read cutoff fails closed at `begin`. The
publish-window schedules stay with the broker run, so this module also pins the exact
qualification files and keeps broker, database-server and container clients out of the helpers.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from x5_child import ROUTER_INPUT_UNAVAILABLE
from x5_fence import RefusalClass
from x5_fence_protocol import WorldFactory
from x5_worker import NOW, assert_settled_once, peer, start

pytest_plugins = ["x5_pg_plugin"]

HERE = Path(__file__).parent
HELPERS = ("x5_worker.py", "x5_child.py")
FORBIDDEN = {"asyncpg", "nats", "testcontainers"}


@pytest.mark.asyncio
async def test_a_start_past_its_read_cutoff_fails_closed_at_begin(
    m2_world: WorldFactory,
) -> None:
    w = await m2_world()
    w.fence.clock.now = NOW + timedelta(hours=2)
    late = peer(w, "w1")

    await late.supervise(w.log.deliver(w.log.publish(start())))

    seen = late.child.observation
    assert seen.refusal is RefusalClass.EXPIRED
    assert (seen.released_bytes, seen.provider_calls) == (0, 0)
    assert_settled_once(w, "failed", ROUTER_INPUT_UNAVAILABLE)
    rows = await w.fence.read_rows(w.admission_id, w.slot_index)
    decisions = [(row.operation, row.decision) for row in rows]
    assert decisions == [("begin_mint", "expired"), ("terminal", "terminal")]
    assert await w.fence.read_grant_count(w.admission_id, w.slot_index) == 0
    assert late.deliveries[-1].acked and w.log.remaining() == []


def test_m2_exact_files_and_line_caps() -> None:
    directory = Path(__file__).parent
    caps = {
        "x5_worker.py": 260,
        "x5_child.py": 260,
        "test_x5_publish.py": 300,
        "test_x5_claim.py": 455,
        "test_x5_partition.py": 285,
        "test_x5_expiry_drain.py": 320,
    }
    counts = {name: len((directory / name).read_text().splitlines()) for name in caps}
    assert all(counts[name] <= cap for name, cap in caps.items())
    assert sum(counts.values()) <= 1_880
    tests_root = directory.parents[1]
    for name in caps:
        assert len(list(tests_root.rglob(name))) == 1


def _direct_imports(source: str) -> set[str]:
    tree = ast.parse(source)
    names = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    names |= {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    return {name.split(".", 1)[0] for name in names}


def test_the_helpers_use_the_engine_and_import_no_broker_or_container_client() -> None:
    planted = _direct_imports("import nats.js\nfrom testcontainers.postgres import Container\n")
    assert planted & FORBIDDEN == {"nats", "testcontainers"}
    for name in HELPERS:
        imports = _direct_imports((HERE / name).read_text())
        assert "screamingface_engine" in imports, name
        assert imports.isdisjoint(FORBIDDEN), name


def _exit_code(tmp_path: Path, statement: str) -> int:
    """Run ``statement`` in a fresh interpreter whose container client fails on import."""
    package = tmp_path / "testcontainers"
    package.mkdir(exist_ok=True)
    (package / "__init__.py").write_text("raise ImportError('a container client was loaded')\n")
    code = f"import sys; sys.path[:0] = sys.argv[1:]; {statement}"
    command = [sys.executable, "-c", code, str(tmp_path), str(HERE)]
    return subprocess.run(command, capture_output=True, timeout=120, check=False).returncode


def test_loading_the_helpers_never_imports_a_container_client(tmp_path: Path) -> None:
    assert _exit_code(tmp_path, "import testcontainers") != 0
    assert _exit_code(tmp_path, "import x5_worker, x5_child") == 0
