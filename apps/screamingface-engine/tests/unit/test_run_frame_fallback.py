"""R7's fallback is counted, and an operator is told when it ended a Candidate (E5 P2 spec R7).

FEATURE: a detached Run (OME-1837). STORY: as an operator, I see how often a Candidate ended from
its terminal frame alone, so with no cost and no record, because its own outcome never arrived.
INVARIANT: a fallback that came second ended nothing, so it warns of nothing.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from run_driver_support import SETTINGS, DriverRunner, drivers
from run_registry_support import (
    Registry,
    open_registry,
    start_spec,
)

from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.metrics import build_metrics
from screamingface_engine.runs.models import Candidate
from screamingface_engine.runs.records import owner_key
from screamingface_engine.runs.writer_metrics import register_outcome_writer_metrics
from url4.streaming.protocol import TerminatedEvent, source_for

pytestmark = pytest.mark.asyncio

ALICE = owner_key("alice@example.org")
PREFIX = "screamingface_engine_r7_fallback_without_record"


@pytest_asyncio.fixture(params=["sqlite"])
async def registry(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Registry]:
    async for opened in open_registry(request, tmp_path):
        yield opened


def _terminated(topic: str, at: object) -> TerminatedEvent:
    return TerminatedEvent.model_validate(
        {
            "id": "e" * 32,
            "source": source_for(topic),
            "subject": topic,
            "time": at,
            "data": {"status": "succeeded", "error": None},
        }
    )


async def _overdue(registry: Registry, runner: DriverRunner) -> tuple[Any, str, str]:
    """A driven Run whose Candidate's terminal frame is older than the grace."""
    run, _ = await registry.store.register(ALICE, start_spec("a"))
    driver = drivers(registry.store, runner, registry.clock)
    await driver.drive_once(run.id)
    topic = runner.starts[0]["topic"]
    runner.frames[topic] = _terminated(topic, registry.clock())
    registry.clock.advance(seconds=SETTINGS.outcome_grace_s + 1)
    return driver, run.id, topic


def _series(driver: Any) -> dict[str, float | None]:
    metrics = build_metrics()
    register_outcome_writer_metrics(metrics, lambda: None, lambda: driver.fallbacks)
    return {
        name: metrics.registry.get_sample_value(f"{PREFIX}_{name}_total")
        for name in ("attempt", "won")
    }


async def test_a_candidate_ended_from_its_frame_alone_is_counted_and_warned_of(
    registry: Registry, caplog: pytest.LogCaptureFixture
) -> None:
    driver, run_id, topic = await _overdue(registry, DriverRunner())
    assert _series(driver) == {"attempt": 0, "won": 0}

    with caplog.at_level(logging.WARNING):
        await driver.drive_once(run_id)

    row = await Candidate.get(topic=topic)
    assert (row.state, row.cost_usd, row.record) == ("succeeded", None, None)
    assert _series(driver) == {"attempt": 1, "won": 1}
    warned = [r for r in caplog.records if topic in r.getMessage()]
    assert [r.levelno for r in warned] == [logging.WARNING]


async def test_an_outcome_that_lands_after_the_fallback_brings_the_record(
    registry: Registry,
) -> None:
    driver, run_id, topic = await _overdue(registry, DriverRunner())
    await driver.drive_once(run_id)

    late = CandidateOutcome("succeeded", record={"n": 1})
    assert await registry.store.settle(topic, late) is False

    assert (await Candidate.get(topic=topic)).record == {"n": 1}
    assert _series(driver) == {"attempt": 1, "won": 1}


async def test_an_outcome_that_lands_first_leaves_the_fallback_nothing_to_win(
    registry: Registry, caplog: pytest.LogCaptureFixture
) -> None:
    class _Beaten(DriverRunner):
        async def last_frame(self, topic: str) -> Any:
            await registry.store.settle(topic, CandidateOutcome("succeeded", record={"n": 1}))
            return await super().last_frame(topic)

    driver, run_id, topic = await _overdue(registry, _Beaten())

    with caplog.at_level(logging.WARNING):
        await driver.drive_once(run_id)

    assert (await Candidate.get(topic=topic)).record == {"n": 1}
    assert _series(driver) == {"attempt": 1, "won": 0}
    assert topic not in caplog.text


async def test_no_series_while_no_run_is_driven() -> None:
    metrics = build_metrics()
    register_outcome_writer_metrics(metrics, lambda: None)

    assert metrics.registry.get_sample_value(f"{PREFIX}_attempt_total") is None
