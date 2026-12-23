"""The prepared root GET counters from real rows and a real stream to the App's /metrics (C14).

FEATURE: Unit 6 prepared Router inputs, operator signals. The decision rows are PostgreSQL's, the
appends go through the real queue runner and JetStream, and the stops are built and observed by the
App's own factory; only the run queue and the control client are fakes.
INVARIANT: the decision's winner, each answer and the stream are what they were without the
counters: an append over a terminal of another kind writes nothing and ends its step.
INVARIANT: the scrape carries both counters without labels.

Needs PostgreSQL (`URL4_CLOUD_TEST_PG=1`) and a broker (`URL4_CLOUD_TEST_NATS_URL`).
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import httpx
from fastapi import FastAPI
from httpx import ASGITransport
from nats.aio.client import Client
from orm_cache_support import orm_cache_cleared
from prepared_input_support import POSTGRES, World, world
from run_registry_support import postgres_server
from test_prepared_get_sweep_stream import _get, _runner, _stored, _terminal, nc, publisher
from test_topic_claims_contract import NO_BROKER

from screamingface_engine.adapters.jetstream import JetStreamPublisher
from screamingface_engine.app import create_app
from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.config import Settings
from screamingface_engine.ports import AppendOutcome, TerminalStatus
from screamingface_engine.runs.prepared_outcomes import PreparedOutcomes
from screamingface_engine.runs.prepared_wiring import (
    PreparedParts,
    prepared_stops,
    publish_prepared,
)
from screamingface_engine.testing import InMemoryEventStream
from url4.streaming.protocol import TerminatedData, TerminatedEvent, source_for

pytestmark = [*POSTGRES, NO_BROKER]
__all__ = ["nc", "orm_cache_cleared", "postgres_server", "publisher", "world"]

SECRET = "prepared-counters-pg-nats-secret-0123456789"


def _ending(topic: str, status: TerminalStatus) -> TerminatedEvent:
    return TerminatedEvent(
        id=uuid4().hex,
        source=source_for(topic),
        subject=topic,
        time=datetime.now(UTC),
        data=TerminatedData(status=status),
    )


async def _scrape(app: FastAPI) -> list[str]:
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        return (await c.get("/metrics")).text.splitlines()


async def test_the_counters_reach_the_scrape_from_real_rows_and_a_real_stream(
    world: World, publisher: JetStreamPublisher, nc: Client
) -> None:
    target, other = await _get(world), uuid4().hex
    runner = _runner(publisher)
    settings = Settings(jwt_secret=SECRET)
    app = create_app(settings, stream=InMemoryEventStream(), job_runner=runner)
    stops = prepared_stops(settings, world.store(), runner)
    assert stops is not None
    outcomes = PreparedOutcomes(stops)
    publish_prepared(app.state, PreparedParts(world.store(), None, stops, outcomes=outcomes))
    endings: tuple[tuple[str, TerminalStatus], ...] = (
        (target.topic, "succeeded"),
        (other, "timed_out"),
    )
    for topic, status in endings:
        assert await publisher.append_next(topic, _ending(topic, status)) is AppendOutcome.WRITTEN

    timed_out = CandidateOutcome("timed_out", "deadline_exceeded", admission_id=target.admission_id)
    assert await outcomes.settle(target.topic, timed_out) is True
    assert await stops.terminals.kind(target.admission_id) == "failed", "the winner is unchanged"
    assert _terminal(await _stored(nc, target.topic)).data.status == "succeeded", "none written"
    assert await stops.append(other, "failed", None) is True, "the same kind is no mismatch"
    for topic in (target.topic, uuid4().hex):
        stray = CandidateOutcome("succeeded", None, admission_id=uuid4())
        assert await outcomes.settle(topic, stray) is False
    assert await outcomes.settle(target.topic, CandidateOutcome("succeeded", None)) is False

    lines = await _scrape(app)
    assert "screamingface_engine_prepared_terminal_mismatch_total 1.0" in lines
    assert "screamingface_engine_prepared_proposal_unbound_total 2.0" in lines
