"""How the lost-run sweep is wired into the App (OME-2058 spec D4, Q2): when it exists, which
grace and cadence it uses, and how its one process-wide task starts and stops.

FEATURE: find and fail a run the queue will never start (GitHub #2107).
"""

import asyncio
from datetime import UTC, datetime
from typing import Any

from _fakes import RecordingJobRunner
from fastapi import FastAPI
from fastapi.testclient import TestClient

from screamingface_engine.app import create_app
from screamingface_engine.config import Settings
from screamingface_engine.lost_runs import LostRunSweeper
from screamingface_engine.runner_queue import BucketReading
from screamingface_engine.testing import InMemoryEventStream
from url4.streaming.protocol import OutboundFrame

SECRET = "lost-runs-wiring-secret-0123456789abcdef"
T0 = datetime(2026, 12, 7, 9, 0, 0, tzinfo=UTC)


class _LostRunRunner(RecordingJobRunner):
    """A queue-aware fake that answers every read the sweep makes; `reads_lost_runs` says
    whether its queue can, as `QueueJobRunner` does."""

    def __init__(self, *, reads_lost_runs: bool = True) -> None:
        super().__init__()
        self.reads_lost_runs = reads_lost_runs
        self.ages: dict[str, float] = {}
        self.seqs: dict[str, int] = {}
        self.failed: list[str] = []

    def accepted_ages(self) -> dict[str, float]:
        return dict(self.ages)

    def accepted_sequences(self) -> dict[str, int]:
        return dict(self.seqs)

    async def status(self, topic: str) -> Any:
        return "scheduled"

    async def last_frame(self, topic: str) -> OutboundFrame | None:
        return None

    async def message_subject(self, seq: int) -> str | None:
        return None

    async def bucket_reading(self, subject: str) -> BucketReading | None:
        return None

    async def owned_by_worker(self, topic: str) -> bool:
        return False

    async def fail_lost_run(self, topic: str) -> bool:
        self.failed.append(topic)
        return True


def _app(*, grace_s: float = 300.0, job_runner: RecordingJobRunner | None = None) -> FastAPI:
    settings = Settings(jwt_secret=SECRET, iat_window_s=60, unclaimed_run_warn_s=grace_s)
    return create_app(
        settings, stream=InMemoryEventStream(), job_runner=job_runner, clock=lambda: T0
    )


def test_a_queue_runner_that_reads_lost_runs_gets_a_sweeper_on_the_unclaimed_grace() -> None:
    app = _app(grace_s=300.0, job_runner=_LostRunRunner())

    sweeper = app.state.lost_run_sweeper
    assert isinstance(sweeper, LostRunSweeper)
    # Q2: the grace is `unclaimed_run_warn_s`; the cadence is `tick_for_grace` (an eighth).
    assert sweeper.grace_s == 300.0
    assert sweeper.tick_s == 37.5


def test_a_zero_grace_disables_the_sweeper() -> None:
    assert _app(grace_s=0.0, job_runner=_LostRunRunner()).state.lost_run_sweeper is None


def test_a_queue_that_cannot_read_messages_gets_no_sweeper() -> None:
    runner = _LostRunRunner(reads_lost_runs=False)
    assert _app(job_runner=runner).state.lost_run_sweeper is None


def test_a_runner_with_no_queue_gets_no_sweeper() -> None:
    assert _app(job_runner=RecordingJobRunner()).state.lost_run_sweeper is None


def test_a_stream_only_app_gets_no_sweeper_and_no_task() -> None:
    app = _app(job_runner=None)

    with TestClient(app):
        assert app.state.lost_run_sweeper is None
        assert app.state.lost_run_sweeper_task is None


def test_the_task_starts_with_the_app_and_is_cancelled_with_it() -> None:
    app = _app(job_runner=_LostRunRunner())

    with TestClient(app):
        task = app.state.lost_run_sweeper_task
        assert isinstance(task, asyncio.Task)
        assert not task.done()

    assert app.state.lost_run_sweeper_task.done()


def test_the_sweep_fails_a_lost_run_with_no_client_attached() -> None:
    runner = _LostRunRunner()
    runner.ages["t"] = 301.0
    runner.seqs["t"] = 7
    app = _app(job_runner=runner)

    with TestClient(app) as client:
        assert client.portal is not None
        client.portal.call(app.state.lost_run_sweeper.sweep)

    assert runner.failed == ["t"]


def test_the_lost_run_counter_is_on_the_apps_metrics() -> None:
    runner = _LostRunRunner()
    runner.ages["t"] = 301.0
    runner.seqs["t"] = 7
    app = _app(job_runner=runner)

    with TestClient(app) as client:
        assert client.portal is not None
        client.portal.call(app.state.lost_run_sweeper.sweep)
        body = client.get("/metrics").text

    assert 'screamingface_engine_queue_lost_runs_total{reason="message_gone"} 1.0' in body
    assert 'screamingface_engine_queue_lost_runs_total{reason="consumer_forgot"} 0.0' in body
