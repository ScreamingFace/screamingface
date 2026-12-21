"""A prepared root GET's run child: fenced frames, its ending on the pipe, no reclaim of its own.

FEATURE: Unit 6 prepared Router inputs (C14). The child of a prepared root GET appends its frames
under its own fence and never its terminal; the outcome it reports is the one its supervisor
proposes, and the subject is the App's to purge.
INVARIANT: a run whose publishing was refused reports no outcome.
INVARIANT: a Run's Candidate and an ordinary run publish and reclaim as before.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from screamingface_engine import job_env
from screamingface_engine.adapters.jetstream import JetStreamPublisher
from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.runner import main
from screamingface_engine.runner.summary import RunSummary
from screamingface_engine.tracing.span_tree import Span
from url4.streaming.protocol import (
    LogData,
    LogEvent,
    OutboundFrame,
    TerminatedData,
    TerminatedEvent,
    source_for,
)

TOPIC = "url4-cloud.prepared-get-run"
ADMISSION = "0b8f8f3e-8d3c-4a53-9d2c-6a0f3c1e7b21"


class _Broker(JetStreamPublisher):
    """The run's subject: fenced appends, pipelined publishes and purges, recorded."""

    def __init__(self, *, refuse: bool = False) -> None:
        super().__init__("nats://unused:4222")
        self.fenced: list[tuple[int, OutboundFrame]] = []
        self.piped: list[OutboundFrame] = []
        self.purged: list[str] = []
        self._refuse = refuse

    async def ensure_stream(self, topic: str) -> None:
        return None

    async def append_after(self, topic: str, event: OutboundFrame, *, after: int) -> int | None:
        self.fenced.append((after, event))
        return None if self._refuse else after + 1

    async def publish(self, topic: str, event: OutboundFrame) -> None:
        self.piped.append(event)

    async def flush(self) -> None:
        return None

    async def last_frame(self, topic: str) -> OutboundFrame | None:
        return self.piped[-1] if self.piped else None

    async def delete_stream(self, topic: str) -> None:
        self.purged.append(topic)

    def dropped(self, topic: str) -> bool:
        return False


class _Sink:
    def emit(self, span: Span) -> None:
        return None

    def close(self) -> None:
        return None


def _frame(n: int, status: Any = None) -> OutboundFrame:
    common: dict[str, Any] = {
        "id": uuid4().hex,
        "source": source_for(TOPIC),
        "subject": TOPIC,
        "time": datetime.now(UTC),
        "sequence": str(n),
        "sequencetype": "Integer",
    }
    if status is None:
        return LogEvent(**common, data=LogData.at("INFO", f"frame {n}"))
    return TerminatedEvent(**common, data=TerminatedData(status=status))


async def _lifecycle(publisher: Any, *args: Any, **kwargs: Any) -> None:
    """Two frames, then the terminal; a refused frame ends in the failed arm, as url4's does."""
    status = "succeeded"
    try:
        for n in (1, 2):
            await publisher.publish(TOPIC, _frame(n))
    except Exception:
        status = "failed"
    await publisher.publish(TOPIC, _frame(3, status))


@pytest.fixture(autouse=True)
def _process(monkeypatch: pytest.MonkeyPatch) -> None:
    """`_run_process` with no world and no url4; the subject is reclaimed by the child itself."""
    monkeypatch.setenv(job_env.TOPIC, TOPIC)
    monkeypatch.setenv(job_env.EXPRESSION, "'hi'")
    monkeypatch.setenv(job_env.STREAM_GRACE_S, "0")
    monkeypatch.setenv(job_env.PREPARED_ADMISSION, ADMISSION)
    for name in (job_env.RECLAIM_OWNER, job_env.RESULT_PREFIX, job_env.TRACEPARENT):
        monkeypatch.delenv(name, raising=False)
    summary = RunSummary(outcome="succeeded", trace_id=None, cost_usd=Decimal("1"))
    executor = SimpleNamespace(last_summary=lambda: summary)
    monkeypatch.setattr(main, "build_executor", lambda *a, **k: executor)
    monkeypatch.setattr(main, "span_sink", lambda env: _Sink())
    monkeypatch.setattr(main, "_log_terminal", lambda *a, **k: None)
    monkeypatch.setattr(main, "run", _lifecycle)


@pytest.mark.asyncio
async def test_a_prepared_get_fences_its_frames_holds_its_terminal_and_reports_its_ending() -> None:
    broker = _Broker()
    reported: list[CandidateOutcome] = []

    outcome = await main._run_process(broker, report=reported.append)

    assert [(after, frame.sequence) for after, frame in broker.fenced] == [(0, "1"), (1, "2")]
    assert broker.piped == []
    assert reported == [CandidateOutcome("succeeded", None, Decimal("1"))] == [outcome]


@pytest.mark.asyncio
async def test_a_prepared_get_leaves_its_subject_to_the_app() -> None:
    broker = _Broker()

    await main._run_process(broker)

    assert broker.purged == []


@pytest.mark.asyncio
async def test_a_refused_prepared_get_reports_nothing() -> None:
    broker = _Broker(refuse=True)
    reported: list[CandidateOutcome] = []

    outcome = await main._run_process(broker, report=reported.append)

    assert outcome is None and reported == []
    assert len(broker.fenced) == 1 and broker.piped == [] and broker.purged == []


@pytest.mark.asyncio
async def test_a_runs_candidate_publishes_its_frames_and_terminal_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(job_env.RESULT_PREFIX, "runs/r1/c1")
    broker = _Broker()

    outcome = await main._run_process(broker)

    assert broker.fenced == []
    assert [frame.sequence for frame in broker.piped] == ["1", "2", "3"]
    assert outcome is not None and outcome.status == "succeeded"


@pytest.mark.asyncio
async def test_an_ordinary_run_is_still_reclaimed_by_its_child(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(job_env.PREPARED_ADMISSION)
    broker = _Broker()

    await main._run_process(broker)

    assert broker.fenced == [] and len(broker.piped) == 3
    assert broker.purged == [TOPIC]
