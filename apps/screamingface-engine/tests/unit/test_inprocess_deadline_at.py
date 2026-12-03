"""OME-2085 spec C4, section 4.3: a local run gets the time left to its deadline.

FEATURE: a detached Run's Candidates end at the Run's deadline (OME-2085), in local mode too.
"""

import asyncio
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from screamingface_engine.adapters import inprocess
from screamingface_engine.adapters.inprocess import InProcessJobRunner
from screamingface_engine.adapters.memory import InMemoryEventStream
from url4.streaming.interfaces import ExecStep, Executor, TraceContext

pytestmark = pytest.mark.asyncio


class _IdleExecutor(Executor):
    async def execute(
        self, url4: str, *, trace: TraceContext | None = None
    ) -> AsyncGenerator[ExecStep]:
        steps: tuple[ExecStep, ...] = ()
        for step in steps:
            yield step


async def _deadline_given(monkeypatch: pytest.MonkeyPatch, deadline_at: datetime | None) -> float:
    seen: list[float] = []
    done = asyncio.Event()

    async def fake_run(*args: Any, **kwargs: Any) -> None:
        seen.append(kwargs["deadline_s"])
        done.set()

    monkeypatch.setattr(inprocess, "lifecycle_run", fake_run)
    runner = InProcessJobRunner(
        stream=InMemoryEventStream(), executor_factory=lambda env: _IdleExecutor()
    )
    await runner.schedule("t-local", "'hi'", 57_600, deadline_at=deadline_at)
    await asyncio.wait_for(done.wait(), timeout=2)
    await runner.aclose()
    return seen[0]


async def test_a_local_run_with_a_deadline_gets_the_time_left(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    given = await _deadline_given(monkeypatch, datetime.now(UTC) + timedelta(hours=2))

    assert 7190 <= given <= 7200


async def test_a_local_run_without_a_deadline_keeps_its_job_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """guard: today's behaviour."""
    assert await _deadline_given(monkeypatch, None) == 57_600


async def test_a_local_run_past_its_deadline_gets_the_floor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert await _deadline_given(monkeypatch, datetime.now(UTC) - timedelta(seconds=5)) == 1.0
