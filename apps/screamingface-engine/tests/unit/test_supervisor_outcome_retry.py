"""E5 P2 spec R6 in the worker: only a driver-started run's refused outcome is retried.

FEATURE: a detached Run (OME-1837).
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any, cast

import pytest
from stub_nats import ACCEPTED, stub_nats
from test_supervisor_outcomes import _Settling
from test_supervisor_terminal_root_source import _Msg, _Proc, _Publisher, _worker

from screamingface_engine import child_protocol, job_env
from screamingface_engine.adapters.candidate_outcomes_jetstream import (
    JetStreamCandidateOutcomeStream,
)
from screamingface_engine.candidate_outcomes import (
    CandidateOutcome,
    OutcomeNotAccepted,
    decode_outcome,
)
from screamingface_engine.worker.outcome_retry import OutcomeRetries

pytestmark = pytest.mark.asyncio


class _Counting(_Settling):
    """Counts the children it launched."""

    launched = 0

    async def launch(self, env: Any, *, io_budget: Any) -> Any:
        self.launched += 1
        return await super().launch(env, io_budget=io_budget)


async def test_a_lost_acknowledgement_sends_the_whole_outcome_again_and_runs_nothing_twice() -> (
    None
):
    """The stream stored the outcome and its answer was lost. INVARIANT: both copies carry the
    record, the exact cost and the end time, and the run's child ran once."""
    record = {"probe": [1, "ok"]}
    settled = child_protocol.Settled("succeeded", None, Decimal("0.123456789"), record=record)
    launcher = _Counting(_Proc(code=0), settled)
    msg = _driver_started(_Msg("t-lost-ack"))
    async with stub_nats() as stub:
        answers = [None, ACCEPTED]
        stub.handler = lambda subject, payload: answers.pop(0)
        stream = JetStreamCandidateOutcomeStream(stub.url)
        stream._publish_timeout_s = 0.2  # noqa: SLF001
        worker = _worker(_Publisher(), launcher)
        retries = OutcomeRetries(stream, first_delay_s=0.01, max_delay_s=0.02)
        worker._supervisor._outcomes = cast(Any, stream)  # noqa: SLF001
        worker._supervisor._outcome_retries = retries  # noqa: SLF001

        await worker._supervisor.supervise(cast(Any, msg))
        await retries.drain(grace_s=5)
        await stream.close()

    copies = [decode_outcome(payload) for _, payload in stub.published]
    assert [
        (topic, sent.status, sent.cost_usd, sent.finished_at, sent.record) for topic, sent in copies
    ] == [("t-lost-ack", "succeeded", settled.cost_usd, settled.finished_at, record)] * 2
    assert msg.acked
    assert launcher.launched == 1


class _Refusing:
    """An outcome stream that cannot take the first ``refusals`` publishes."""

    def __init__(self, refusals: int) -> None:
        self.refusals = refusals
        self.published: list[tuple[str, CandidateOutcome]] = []

    async def publish(self, topic: str, outcome: CandidateOutcome) -> None:
        if self.refusals:
            self.refusals -= 1
            raise OutcomeNotAccepted("the stream is full")
        self.published.append((topic, outcome))


def _driver_started(msg: _Msg) -> _Msg:
    body = json.loads(msg.data)
    body.update({job_env.EXCLUSIVE: "1", job_env.SPEC_VERSION: "3"})
    msg.data = json.dumps(body).encode()
    return msg


def _worker_with(stream: _Refusing) -> Any:
    settled = child_protocol.Settled("succeeded", None, Decimal("0.3"))
    worker = _worker(_Publisher(), _Settling(_Proc(code=0), settled))
    retries = OutcomeRetries(stream, first_delay_s=0.01, max_delay_s=0.02)
    worker._supervisor._outcomes = cast(Any, stream)  # noqa: SLF001 - the seam under test
    worker._supervisor._outcome_retries = retries  # noqa: SLF001
    return worker, retries


async def test_a_driver_started_runs_refused_outcome_is_retried_until_it_lands() -> None:
    stream = _Refusing(2)
    worker, retries = _worker_with(stream)
    msg = _driver_started(_Msg("t-driver"))

    await worker._supervisor.supervise(msg)
    await retries.drain(grace_s=5)

    assert msg.acked
    assert [(topic, outcome.status) for topic, outcome in stream.published] == [
        ("t-driver", "succeeded")
    ]


async def test_any_other_runs_refused_outcome_is_dropped_as_today() -> None:
    stream = _Refusing(1)
    worker, retries = _worker_with(stream)

    await worker._supervisor.supervise(_Msg("t-raw"))
    await retries.drain(grace_s=5)

    assert stream.published == []
    assert retries.pending == 0


async def test_a_drain_whose_runs_used_its_whole_grace_still_lets_outcomes_land(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R6 (review round 3): a run killed at the end of the drain grace has its outcome queued
    for retry right then; it still gets the outcome floor, inside the pod's terminal-publish
    budget, instead of none."""
    from test_worker_claim import _FakePublisher, _FakeQueue
    from test_worker_claim import _worker as claim_worker

    from screamingface_engine.worker import loop as worker_loop

    worker = claim_worker(_FakeQueue(), _FakePublisher(), drain_grace_s=0.0)
    granted: list[float] = []

    async def drain_outcomes(grace_s: float) -> None:
        granted.append(grace_s)

    monkeypatch.setattr(worker._supervisor, "drain_outcomes", drain_outcomes)

    await worker._drain()

    assert granted == [worker_loop.OUTCOME_DRAIN_FLOOR_S]


async def test_a_cancel_accepted_while_a_driver_started_run_starts_retries_its_outcome() -> None:
    """#1759 review: the cancel branch ran before the run was known as driver-started, so its
    `stopped` outcome was published once, and a refusal left the Candidate scheduled."""
    stream = _Refusing(2)
    worker, retries = _worker_with(stream)
    msg = _driver_started(_Msg("t-canceled"))
    worker._supervisor._cancelled.add("t-canceled")  # noqa: SLF001 - accepted while starting

    await worker._supervisor.supervise(msg)
    await retries.drain(grace_s=5)

    assert msg.acked
    assert [(topic, outcome.status) for topic, outcome in stream.published] == [
        ("t-canceled", "stopped")
    ]
