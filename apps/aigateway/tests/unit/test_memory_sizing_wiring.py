"""``create_app`` builds the Case-file memory budgets at the values sized from the pod's limit.

FEATURE: Case files by blob reference (OME-1970); the self-sized memory total (OME-2004, PR 3).
STORY: as an operator, I read one startup line to learn which memory limit the gateway saw, the
memory total and dispatch budget it chose, and where each came from.
INVARIANT under test: ``app.state.blob_memory``, ``app.state.blob_dispatch_budget`` and
``app.state.settings`` all carry the sized values, not the 512 Mi defaults; one log line names the
limit, both values and their sources; a pod too small refuses to build the app. Only the gateway's
own entry (``aigateway.main.app``) reads the limit; an embedder such as the Client SDK's local
runtime keeps the defaults (review of #2223).
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

import aigateway.main as main_module
from aigateway.config import Settings
from aigateway.core import container_limits
from aigateway.core.container_limits import MemoryLimitTooSmallError
from aigateway.main import create_app

SIZING_LOGGER: str = "aigateway.main"
MI: int = 1024 * 1024
GI: int = 1024 * MI
#: Docker's ``--memory 500m``: under the 535,872,960 bytes a derived total needs to start.
DOCKER_500M_BYTES: int = 500 * MI
#: A raised resolved-size cap: one call at it with its file needs a 435,002,048-byte total.
RAISED_RESOLVED_CAP: int = 50_000_000
#: How long a fresh interpreter may take to import the gateway (litellm is slow to import).
IMPORT_PROBE_TIMEOUT_SECONDS: int = 120

#: Imports the gateway in a new interpreter with ``memory.max`` pointed at ``argv[1]``, then
#: prints whether the import built an app.
_IMPORT_PROBE: str = """
import sys
from pathlib import Path
from aigateway.core import container_limits
container_limits.CGROUP_V2_MEMORY_MAX_PATH = Path(sys.argv[1])
import aigateway.main
print("built an app at import:", "app" in vars(aigateway.main))
"""


@pytest.fixture
def memory_max(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the gateway at a stand-in ``memory.max`` the test writes, not the host's cgroup."""
    path: Path = tmp_path / "memory.max"
    monkeypatch.setattr(container_limits, "CGROUP_V2_MEMORY_MAX_PATH", path)
    monkeypatch.delenv("AIGW_BLOB_MEMORY_MAX_BYTES", raising=False)
    monkeypatch.delenv("AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES", raising=False)
    monkeypatch.delenv("AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES", raising=False)
    return path


@pytest.fixture
def fresh_module_app() -> Iterator[dict[str, Any]]:
    """The gateway module's globals without a built ``app``, so the test builds the first one.

    WHY: another test may already have read ``aigateway.main.app``; the built app is cached as a
    module global. Any app this test builds is dropped after it, and the earlier one put back.
    """
    module_globals: dict[str, Any] = main_module.__dict__
    earlier: Any = module_globals.pop("app", None)
    yield module_globals
    module_globals.pop("app", None)
    if earlier is not None:
        module_globals["app"] = earlier


class _Lines(logging.Handler):
    """Keep every record's message, so a test can read the startup lines."""

    def __init__(self) -> None:
        """An empty record list."""
        super().__init__(level=logging.INFO)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        """Keep the rendered message."""
        self.messages.append(record.getMessage())


@pytest.fixture
def startup_log() -> Iterator[_Lines]:
    """The gateway's own log lines during the test.

    WHY not ``caplog``: ``logs.configure`` turns off propagation on the ``aigateway`` logger, so
    its records never reach the root logger ``caplog`` listens on.
    """
    handler: _Lines = _Lines()
    logger: logging.Logger = logging.getLogger(SIZING_LOGGER)
    logger.addHandler(handler)
    yield handler
    logger.removeHandler(handler)


def _sizing_lines(log: _Lines) -> list[str]:
    """The startup lines that report the Case-file memory sizing."""
    return [message for message in log.messages if "Case-file memory" in message]


def test_a_2_gi_pod_builds_its_budgets_at_the_derived_values(
    memory_max: Path, startup_log: _Lines
) -> None:
    memory_max.write_text("2147483648\n", encoding="ascii")

    app: FastAPI = create_app(Settings(), read_container_limit=True)

    assert app.state.blob_memory.max_bytes == 1_711_551_462
    assert app.state.blob_dispatch_budget.max_bytes == 222_279_410
    # WHY: anything reading settings later sees the values the budgets were built with.
    assert app.state.settings.blob_memory_max_bytes == 1_711_551_462
    assert app.state.settings.blob_dispatch_inflight_max_bytes == 222_279_410
    lines: list[str] = _sizing_lines(startup_log)
    assert len(lines) == 1
    assert "2,147,483,648" in lines[0]
    assert "1,711,551,462 (derived from the memory limit)" in lines[0]
    assert "222,279,410 (derived from the memory total)" in lines[0]
    # WHY (review of #2223): only the total and the dispatch budget follow the limit; the file
    # store and the upload gate keep their settings, so a bigger pod alone stores no more files.
    assert app.state.media_store.max_bytes == Settings().blob_store_max_bytes == 40_100_000
    assert app.state.blob_upload_gate.max_bytes == Settings().blob_upload_inflight_max_bytes


def test_explicit_env_values_win_and_the_line_says_so(
    memory_max: Path, monkeypatch: pytest.MonkeyPatch, startup_log: _Lines
) -> None:
    memory_max.write_text("2147483648\n", encoding="ascii")
    monkeypatch.setenv("AIGW_BLOB_MEMORY_MAX_BYTES", "300000000")
    monkeypatch.setenv("AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES", "45000000")

    app: FastAPI = create_app(Settings(), read_container_limit=True)

    assert app.state.blob_memory.max_bytes == 300_000_000
    assert app.state.blob_dispatch_budget.max_bytes == 45_000_000
    lines: list[str] = _sizing_lines(startup_log)
    assert "300,000,000 (env)" in lines[0]
    assert "45,000,000 (env)" in lines[0]


def test_no_limit_keeps_the_defaults_and_the_line_says_so(
    memory_max: Path, startup_log: _Lines
) -> None:
    memory_max.write_text("max\n", encoding="ascii")

    app: FastAPI = create_app(Settings(), read_container_limit=True)

    assert app.state.blob_memory.max_bytes == 262_000_000
    assert app.state.blob_dispatch_budget.max_bytes == 40_000_000
    lines: list[str] = _sizing_lines(startup_log)
    assert "no memory limit read" in lines[0]
    assert "262,000,000 (default)" in lines[0]
    assert "40,000,000 (default)" in lines[0]


def test_a_pod_too_small_refuses_to_build_the_app(memory_max: Path) -> None:
    memory_max.write_text(str(256 * 1024 * 1024), encoding="ascii")

    with pytest.raises(MemoryLimitTooSmallError, match="268,435,456"):
        create_app(Settings(), read_container_limit=True)


def test_env_values_equal_to_the_defaults_still_win(
    memory_max: Path, monkeypatch: pytest.MonkeyPatch, startup_log: _Lines
) -> None:
    # WHY (decision of 2 Dec): an operator who pins today's values on a 2 Gi pod keeps them. Equal
    # to the defaults, they are told apart only by being set, never by their value.
    memory_max.write_text("2147483648\n", encoding="ascii")
    monkeypatch.setenv("AIGW_BLOB_MEMORY_MAX_BYTES", "262000000")
    monkeypatch.setenv("AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES", "40000000")

    app: FastAPI = create_app(Settings(), read_container_limit=True)

    assert app.state.blob_memory.max_bytes == 262_000_000
    assert app.state.blob_dispatch_budget.max_bytes == 40_000_000
    lines: list[str] = _sizing_lines(startup_log)
    assert "262,000,000 (env)" in lines[0]
    assert "40,000,000 (env)" in lines[0]


# --- who reads the limit (review of #2223) ------------------------------------------------------


def test_an_embedder_keeps_the_defaults_in_a_container_too_small_to_derive(
    memory_max: Path, startup_log: _Lines
) -> None:
    # WHY: the Client SDK's local runtime builds this app in one process beside the Engine and
    # the scoreboard (`packages/screamingface/.../_runtime/server.py`); the container's limit is
    # theirs too. Under `docker run --memory 500m` it must start as it did before sizing existed.
    memory_max.write_text(f"{DOCKER_500M_BYTES}\n", encoding="ascii")

    app: FastAPI = create_app(Settings())

    assert app.state.blob_memory.max_bytes == 262_000_000
    assert app.state.blob_dispatch_budget.max_bytes == 40_000_000
    lines: list[str] = _sizing_lines(startup_log)
    assert "container limit not read" in lines[0]
    assert "262,000,000 (default)" in lines[0]


def test_the_gateways_own_app_sizes_from_the_limit(
    memory_max: Path, fresh_module_app: dict[str, Any]
) -> None:
    # The image runs `aigateway` (`cli.main`), which serves "aigateway.main:app".
    memory_max.write_text("2147483648\n", encoding="ascii")

    app: FastAPI = main_module.app

    assert app.state.blob_memory.max_bytes == 1_711_551_462
    assert app.state.blob_dispatch_budget.max_bytes == 222_279_410
    assert fresh_module_app["app"] is app, "built once, then read as a plain global"


def test_importing_the_gateway_builds_no_app_and_reads_no_limit(tmp_path: Path) -> None:
    # WHY a new interpreter: this one imported `aigateway.main` long ago. A 256 Mi limit would
    # refuse an app sized from it, so an import that built one would fail here.
    memory_max: Path = tmp_path / "memory.max"
    memory_max.write_text(str(256 * MI), encoding="ascii")

    result: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-c", _IMPORT_PROBE, str(memory_max)],
        env=dict(os.environ),
        capture_output=True,
        text=True,
        timeout=IMPORT_PROBE_TIMEOUT_SECONDS,
        check=False,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "built an app at import: False" in result.stdout


# --- the floors run on the sized values (review of #2223) ---------------------------------------


def test_a_raised_resolved_size_cap_alone_starts_and_derives_in_a_2_gi_pod(
    memory_max: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # WHY: 1,711,551,462 / 222,279,410 both clear the 50,000,000 cap's floors (435,002,048 and
    # 50,000,000); the 262,000,000 / 40,000,000 defaults, never in effect here, must not refuse it.
    memory_max.write_text("2147483648\n", encoding="ascii")
    monkeypatch.setenv("AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES", str(RAISED_RESOLVED_CAP))

    app: FastAPI = create_app(Settings(), read_container_limit=True)

    assert app.state.blob_memory.max_bytes == 1_711_551_462
    assert app.state.blob_dispatch_budget.max_bytes == 222_279_410


def test_sized_values_below_a_raised_caps_floor_are_refused_naming_the_sized_value(
    memory_max: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No limit read keeps the 262,000,000 default, below the 435,002,048 a 50,000,000 cap needs.
    memory_max.write_text("max\n", encoding="ascii")
    monkeypatch.setenv("AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES", str(RAISED_RESOLVED_CAP))

    with pytest.raises(
        ValueError, match=r"memory total .* 262,000,000 \(default\) is below 435,002,048"
    ):
        create_app(Settings(), read_container_limit=True)


# --- a rebuild sizes again (review of #2223) ----------------------------------------------------


def test_an_app_rebuilt_from_the_sized_settings_derives_again(memory_max: Path) -> None:
    # WHY: derived values stay "not set by the environment", so a rebuild reads the limit afresh
    # instead of keeping the first pod's numbers as if an operator had pinned them.
    memory_max.write_text(str(2 * GI), encoding="ascii")
    first: FastAPI = create_app(Settings(), read_container_limit=True)
    memory_max.write_text(str(4 * GI), encoding="ascii")

    rebuilt: FastAPI = create_app(first.state.settings, read_container_limit=True)

    assert rebuilt.state.blob_memory.max_bytes == 3_644_286_745
    assert rebuilt.state.blob_dispatch_budget.max_bytes == 473_283_992
