"""``create_app`` builds the Case-file memory budgets at the values sized from the pod's limit.

FEATURE: Case files by blob reference (OME-1970); the self-sized memory total (OME-2004, PR 3).
STORY: as an operator, I read one startup line to learn which memory limit the gateway saw, the
memory total and dispatch budget it chose, and where each came from.
INVARIANT under test: ``app.state.blob_memory``, ``app.state.blob_dispatch_budget`` and
``app.state.settings`` all carry the sized values, not the 512 Mi defaults; one log line names the
limit, both values and their sources; a pod too small refuses to build the app.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI

from aigateway.config import Settings
from aigateway.core import container_limits
from aigateway.core.container_limits import MemoryLimitTooSmallError
from aigateway.main import create_app

SIZING_LOGGER: str = "aigateway.main"


@pytest.fixture
def memory_max(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the gateway at a stand-in ``memory.max`` the test writes, not the host's cgroup."""
    path: Path = tmp_path / "memory.max"
    monkeypatch.setattr(container_limits, "CGROUP_V2_MEMORY_MAX_PATH", path)
    monkeypatch.delenv("AIGW_BLOB_MEMORY_MAX_BYTES", raising=False)
    monkeypatch.delenv("AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES", raising=False)
    monkeypatch.delenv("AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES", raising=False)
    return path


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

    app: FastAPI = create_app(Settings())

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


def test_explicit_env_values_win_and_the_line_says_so(
    memory_max: Path, monkeypatch: pytest.MonkeyPatch, startup_log: _Lines
) -> None:
    memory_max.write_text("2147483648\n", encoding="ascii")
    monkeypatch.setenv("AIGW_BLOB_MEMORY_MAX_BYTES", "300000000")
    monkeypatch.setenv("AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES", "45000000")

    app: FastAPI = create_app(Settings())

    assert app.state.blob_memory.max_bytes == 300_000_000
    assert app.state.blob_dispatch_budget.max_bytes == 45_000_000
    lines: list[str] = _sizing_lines(startup_log)
    assert "300,000,000 (env)" in lines[0]
    assert "45,000,000 (env)" in lines[0]


def test_no_limit_keeps_the_defaults_and_the_line_says_so(
    memory_max: Path, startup_log: _Lines
) -> None:
    memory_max.write_text("max\n", encoding="ascii")

    app: FastAPI = create_app(Settings())

    assert app.state.blob_memory.max_bytes == 262_000_000
    assert app.state.blob_dispatch_budget.max_bytes == 40_000_000
    lines: list[str] = _sizing_lines(startup_log)
    assert "no memory limit read" in lines[0]
    assert "262,000,000 (default)" in lines[0]
    assert "40,000,000 (default)" in lines[0]


def test_a_pod_too_small_refuses_to_build_the_app(memory_max: Path) -> None:
    memory_max.write_text(str(256 * 1024 * 1024), encoding="ascii")

    with pytest.raises(MemoryLimitTooSmallError, match="268,435,456"):
        create_app(Settings())
