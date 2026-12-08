"""How the runner slot listener is wired into the App (OME-2133 spec D2): the listener and its
table exist next to the runner-demand sampler on the queue backend, and nothing else gets them.

WHY these tests never enter the lifespan on the queue backend: the listener would dial the real
broker. The listener's default `connect` is bound when the class is defined, so a monkeypatch of
`nats.connect` would not reach it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from _fakes import RecordingJobRunner
from fastapi import FastAPI

from screamingface_engine.app import create_app
from screamingface_engine.config import Settings
from screamingface_engine.runner_queue import BucketReading
from screamingface_engine.testing import InMemoryEventStream

SECRET = "runner-slots-wiring-secret-0123456789abcdef"
T0 = datetime(2026, 11, 10, 12, 0, 0, tzinfo=UTC)


class _DemandRunner(RecordingJobRunner):
    """A queue-backed fake: it answers `bucket_readings()`, so the App installs the sampler."""

    async def bucket_readings(self) -> list[BucketReading | None]:
        return [BucketReading(0, 0, 4)]


def _app(runner: Literal["none", "queue"], *, sample_s: float = 5.0) -> FastAPI:
    settings = Settings(
        jwt_secret=SECRET,
        runner=runner,
        runner_demand_sample_s=sample_s,
        artifact_store="s3",
        artifact_s3_bucket="results",
        artifact_s3_endpoint_url="http://localhost:9000",
        artifact_s3_access_key="test-access",
        artifact_s3_secret_key="test-secret",
    )
    return create_app(
        settings,
        stream=InMemoryEventStream(),
        job_runner=_DemandRunner(),
        clock=lambda: T0,
    )


def test_the_queue_backend_gets_a_listener_whose_table_feeds_the_sampler() -> None:
    app = _app("queue")

    listener = app.state.runner_slots_listener
    assert listener is not None
    assert app.state.runner_demand is not None
    assert app.state.runner_demand._slots.__self__ is listener._table


def test_the_queue_backend_starts_no_task_before_the_lifespan() -> None:
    app = _app("queue")

    assert app.state.runner_slots_task is None


def test_the_stream_only_backend_gets_no_listener_and_no_task() -> None:
    app = _app("none")

    assert app.state.runner_demand is not None
    assert app.state.runner_slots_listener is None
    assert app.state.runner_slots_task is None


def test_a_sampler_turned_off_gets_no_listener_and_no_task() -> None:
    app = _app("queue", sample_s=0.0)

    assert app.state.runner_demand is None
    assert app.state.runner_slots_listener is None
    assert app.state.runner_slots_task is None
