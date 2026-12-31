"""E5 P2 spec R6: a publish that has to make its deleted stream again ends when it is told to, and
tells a refusal that will pass from one that will not.

FEATURE: a detached Run (OME-1837). STORY: as an operator who stops a worker during a broker
fault, nothing of it runs on, and a refusal I have to fix is counted instead of retried unseen.
"""

from __future__ import annotations

import asyncio

import pytest
from stub_nats import NO_RESPONDERS, Reply, stub_nats
from test_outcome_publish_ack import (
    NOT_FOUND,
    OUTCOME,
    SUBJECT,
    _client,
    _hang_transport,
    _replies_awaited,
)
from test_outcome_retry_backlog import DROPPED, _sample

from screamingface_engine.adapters.candidate_outcomes_jetstream import (
    JetStreamCandidateOutcomeStream,
)
from screamingface_engine.worker.metrics import build_worker_metrics
from screamingface_engine.worker.outcome_retry import OutcomeRetries

pytestmark = pytest.mark.asyncio

INVALID = b'{"error": {"code": 400, "err_code": 10052, "description": "invalid config"}}'
UNAVAILABLE = b'{"error": {"code": 503, "err_code": 10008, "description": "not available"}}'


@pytest.mark.parametrize(("grace_s", "silent_lookups"), [(4.52, 0), (10.03, 1)])
async def test_a_drain_that_ends_while_a_timed_out_attempt_is_ending_leaves_nothing_running(
    grace_s: float, silent_lookups: int
) -> None:
    """The attempt runs out of its 4.5 s while nats-py forces a flush, which swallows the cancel;
    the drain gives up a moment later. INVARIANT: its cancel does not leave the call running.

    WHY at the real pace: the two ends are 30 ms apart, by the deployed budgets."""
    async with stub_nats() as stub:
        stream = JetStreamCandidateOutcomeStream(stub.url)
        await stream.publish("t", OUTCOME)
        client = _client(stream)
        loop = asyncio.get_running_loop()
        lookups: list[str] = []

        def hang_then_answer() -> None:
            _hang_transport(client)
            stub.answer_late(NOT_FOUND)

        def no_stream(subject: str, payload: bytes) -> Reply:
            if subject == SUBJECT:
                return NO_RESPONDERS
            lookups.append(subject)
            if len(lookups) == silent_lookups + 1:
                loop.call_later(4.25, hang_then_answer)
            return None

        stub.handler = no_stream
        retries = OutcomeRetries(stream)
        await retries.publish("t", OUTCOME)
        started = loop.time()

        await asyncio.wait_for(retries.drain(grace_s), grace_s + 3)

        assert loop.time() - started < grace_s + 0.5
        assert len(lookups) == silent_lookups + 1
        assert retries.pending == 0
        assert [task for task in asyncio.all_tasks() if "Stream._send" in repr(task)] == []
        assert _replies_awaited(stream) == (0, 0)
        await asyncio.wait_for(stream.close(), 5)


@pytest.mark.parametrize(("answer", "final"), [(INVALID, True), (UNAVAILABLE, False)])
async def test_only_a_refusal_that_can_pass_is_tried_again_when_making_the_stream(
    answer: bytes, final: bool
) -> None:
    """A refusal for good was retried for the worker's life, and every later outcome joined it."""
    async with stub_nats() as stub:
        stream = JetStreamCandidateOutcomeStream(stub.url)
        stub.handler = lambda subject, payload: NO_RESPONDERS if subject == SUBJECT else answer
        metrics = build_worker_metrics()
        retries = OutcomeRetries(stream, first_delay_s=0.01, max_delay_s=0.02, metrics=metrics)

        await retries.publish("t", OUTCOME)
        await asyncio.sleep(0.3)

        lookups = [subject for subject, _ in stub.published if subject != SUBJECT]
        assert (len(lookups) == 1) is final
        assert retries.pending == (0 if final else 1)
        assert _sample(metrics, DROPPED) == (1 if final else 0)
        await retries.drain(0)
        await asyncio.wait_for(stream.close(), 5)
