"""The App's `/metrics` tell whether its outcome writer works (OME-1785, E5 P1 spec R4).

FEATURE: first-class Runs. STORY: as an operator, I see that outcomes are not being written before
the broker drops the first of them.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from run_driver_support import DriverRunner

from screamingface_engine.adapters.candidate_outcomes_jetstream import (
    JetStreamCandidateOutcomeStream,
)
from screamingface_engine.adapters.memory import InMemoryCandidateOutcomeStream, InMemoryEventStream
from screamingface_engine.app import create_app
from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.config import Settings
from screamingface_engine.runs.wiring import install_runs

_PREFIX = "screamingface_engine_outcome_writer"


def _written(client: TestClient, stream: InMemoryCandidateOutcomeStream) -> bool:
    """Whether the one published outcome was delivered to the writer and acked."""
    assert client.portal is not None
    client.portal.call(stream.probe)
    backlog = stream.flow.backlog
    return backlog is not None and (backlog.delivered, backlog.ack_pending) == (1, 0)


def test_an_app_with_runs_on_reports_its_writer(tmp_path: Path) -> None:
    app = create_app()
    stream = InMemoryCandidateOutcomeStream()
    settings = Settings(database_url=f"sqlite://{tmp_path}/engine.sqlite3")
    install_runs(app, settings, stream, local=True, writer_retry_s=60)

    with TestClient(app) as client:
        assert f"{_PREFIX}_stalled 0.0" in client.get("/metrics").text
        assert client.portal is not None
        client.portal.call(stream.publish, "a topic no Run has", CandidateOutcome("succeeded"))
        deadline = time.monotonic() + 5
        # WHY the stream's own count: nothing is held before the pull either, so `held` alone would
        # end this wait while the outcome is still to come.
        while not _written(client, stream) or stream.flow.unbound_since is not None:
            assert time.monotonic() < deadline, "the writer never pulled"
            time.sleep(0.01)
        body = client.get("/metrics").text

    assert f"{_PREFIX}_local_held 0.0" in body
    assert f"{_PREFIX}_rebinds_total 0.0" in body


def test_an_app_with_runs_off_reports_no_writer() -> None:
    with TestClient(create_app()) as client:
        assert _PREFIX not in client.get("/metrics").text


def test_an_app_reports_a_pull_its_nats_user_may_not_make(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The broker tells the connection, not the call, and only the App pulls: a probe that may
    look the consumer up succeeds, so no other series moves until the stall."""

    async def declared(self: JetStreamCandidateOutcomeStream, **kwargs: bool) -> None:
        return None

    monkeypatch.setattr(JetStreamCandidateOutcomeStream, "ensure_stream", declared)
    app = create_app()
    stream = JetStreamCandidateOutcomeStream("nats://127.0.0.1:1")
    settings = Settings(
        database_url=f"sqlite://{tmp_path}/engine.sqlite3",
    )
    install_runs(app, settings, stream, local=True, writer_retry_s=60)

    with TestClient(app) as client:
        assert f"{_PREFIX}_nats_acl_errors_total 0.0" in client.get("/metrics").text
        assert client.portal is not None
        denied = Exception('nats: permissions violation for publish to "$js.api.consumer.msg.next"')
        client.portal.call(stream._on_error, denied)
        body = client.get("/metrics").text

    assert f"{_PREFIX}_nats_acl_errors_total 1.0" in body


def test_an_app_that_stopped_has_no_writer_to_report(tmp_path: Path) -> None:
    app = create_app()
    settings = Settings(database_url=f"sqlite://{tmp_path}/engine.sqlite3")
    install_runs(app, settings, InMemoryCandidateOutcomeStream(), local=True)
    assert app.state.outcome_writer_alarm is None

    with TestClient(app):
        assert app.state.outcome_writer_alarm is not None

    assert app.state.outcome_writer_alarm is None


@pytest.mark.asyncio
async def test_the_local_stream_counts_what_its_consumer_holds() -> None:
    """INVARIANT: as on the broker: held from the delivery to its ack, and nothing once the consumer
    has ended."""
    stream = InMemoryCandidateOutcomeStream()
    for topic in ("a", "b"):
        await stream.publish(topic, CandidateOutcome("succeeded"))
    deliveries = stream.consume()

    first = await anext(deliveries)
    await stream.probe()
    assert stream.flow.backlog is not None
    assert (stream.flow.held, stream.flow.backlog.ack_pending) == (1, 1)

    await first.ack()
    assert stream.flow.held == 0
    await anext(deliveries)
    assert stream.flow.held == 1

    await deliveries.aclose()
    assert stream.flow.held == 0


def test_an_app_with_runs_on_reports_the_fallbacks_of_its_drivers(tmp_path: Path) -> None:
    app = create_app()
    settings = Settings(database_url=f"sqlite://{tmp_path}/engine.sqlite3")
    install_runs(
        app,
        settings,
        InMemoryCandidateOutcomeStream(),
        local=True,
        job_runner=DriverRunner(),
        events=InMemoryEventStream(),
    )

    with TestClient(app) as client:
        app.state.run_drivers.fallbacks.attempts = 3
        body = client.get("/metrics").text

    assert "screamingface_engine_r7_fallback_without_record_attempt_total 3.0" in body
    assert "screamingface_engine_r7_fallback_without_record_won_total 0.0" in body


@pytest.mark.parametrize(
    ("ack_wait_s", "bound_s"),
    [(30.0, 10.0), (90.0, 10.0), (15.0, 5.0), (0.9, 0.5)],
)
def test_the_registry_settles_within_a_third_of_the_streams_ack_wait(
    tmp_path: Path, ack_wait_s: float, bound_s: float
) -> None:
    app = create_app()
    settings = Settings(database_url=f"sqlite://{tmp_path}/engine.sqlite3")
    stream = InMemoryCandidateOutcomeStream(ack_wait_s=ack_wait_s)
    install_runs(app, settings, stream, local=True)

    with TestClient(app):
        assert app.state.run_registry._settle_within_s == pytest.approx(bound_s)
