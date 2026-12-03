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
from screamingface_engine.worker.supervisor import QUEUE_EXPIRED
from url4.streaming.interfaces import ExecStep, Executor, TraceContext
from url4.streaming.protocol import TerminatedEvent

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


async def test_a_local_run_past_its_deadline_is_refused_and_never_built() -> None:
    """INVARIANT (OME-2085 spec C5, section 4.3): local mode follows the worker's rule. A run
    whose deadline has passed does not start: no executor is built, so no model call is sent,
    and the run ends `failed` with the worker's `queue_expired` code."""
    built: list[object] = []
    stream = InMemoryEventStream()

    def factory(env: object) -> Executor:
        built.append(env)
        return _IdleExecutor()

    runner = InProcessJobRunner(stream=stream, executor_factory=factory)
    await runner.schedule(
        "t-local-past", "'hi'", 57_600, deadline_at=datetime.now(UTC) - timedelta(seconds=5)
    )
    await asyncio.wait_for(asyncio.gather(*runner._tasks.values()), timeout=2)  # noqa: SLF001

    frame = await runner.last_frame("t-local-past")
    await runner.aclose()
    assert built == []
    assert isinstance(frame, TerminatedEvent)
    assert frame.data.status == "failed"
    assert frame.data.error is not None
    assert frame.data.error.code == QUEUE_EXPIRED
    assert frame.data.error.message == "the Run's deadline passed before the run started"
