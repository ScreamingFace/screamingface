"""A run's ack finishes the claim it confirmed, and no later one.

FEATURE: Unit 6 prepared Router inputs (C14). An exclusive start's ack first marks its claim
finished (E5 P2 spec R3). A late ack of an older delivery must not finish a newer claim of the same
topic, even one the same worker holds now: that run would be counted over while it runs.
INVARIANT: a revision-bound finish is a compare-and-set on that revision.
INVARIANT: an ack without a confirmed claim to bind finishes as before.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from test_topic_claims_contract import claims
from test_worker_topic_claim import _Fleet, _gate

from screamingface_engine.adapters.memory import InMemoryTopicClaims
from screamingface_engine.topic_claims import TopicClaims
from screamingface_engine.worker.topic_claim import FinishingMessage

__all__ = ["claims"]

TOPIC = "t" * 64
W = "runner-0:1"

pytestmark = pytest.mark.asyncio


class _Inner:
    def __init__(self) -> None:
        self.data, self.metadata, self.acked = b"{}", SimpleNamespace(num_delivered=1), 0

    async def ack(self) -> None:
        self.acked += 1

    async def in_progress(self) -> None:
        return None


async def _held(claims: Any, worker: str = W) -> int:
    won = await claims.claim(TOPIC, worker)
    confirmed = await claims.take_over(TOPIC, worker, won.revision, begin_key="k")
    return confirmed.revision


async def test_a_finish_at_the_current_revision_finishes_it(claims: TopicClaims) -> None:
    revision = await _held(claims)

    await claims.finish(TOPIC, W, revision=revision)

    claim = await claims.read(TOPIC)
    assert claim is not None and claim.finished


async def test_a_finish_at_an_older_revision_leaves_the_same_workers_newer_claim(
    claims: TopicClaims,
) -> None:
    old = await _held(claims)
    newer = await claims.take_over(TOPIC, W, old, begin_key="k2")
    assert newer is not None

    await claims.finish(TOPIC, W, revision=old)

    assert await claims.read(TOPIC) == newer


async def test_a_finish_at_a_newer_revision_than_held_writes_nothing(claims: TopicClaims) -> None:
    revision = await _held(claims)
    before = await claims.read(TOPIC)

    await claims.finish(TOPIC, W, revision=revision + 1)

    assert await claims.read(TOPIC) == before


async def test_a_finish_without_a_revision_finishes_as_before(claims: TopicClaims) -> None:
    await _held(claims)

    await claims.finish(TOPIC, W)

    claim = await claims.read(TOPIC)
    assert claim is not None and claim.finished


async def test_a_stale_deliverys_ack_does_not_finish_the_newer_claim() -> None:
    claims, fleet = InMemoryTopicClaims(), _Fleet()
    gate = _gate(W, claims, fleet)
    assert await gate.admit(TOPIC)
    first = gate.proof(TOPIC)
    assert first is not None
    stale = FinishingMessage(_Inner(), gate, TOPIC)
    stale.bind(first.revision)
    gate.release(TOPIC)
    assert await gate.admit(TOPIC)
    second = gate.proof(TOPIC)
    assert second is not None and second.revision > first.revision

    await stale.ack()

    claim = await claims.read(TOPIC)
    assert claim is not None and not claim.finished and claim.revision == second.revision
    assert gate.proof(TOPIC) == second
    assert TOPIC in fleet.claimed[W]


async def test_the_current_deliverys_ack_finishes_its_claim_and_acks() -> None:
    claims, fleet = InMemoryTopicClaims(), _Fleet()
    gate = _gate(W, claims, fleet)
    assert await gate.admit(TOPIC)
    proof = gate.proof(TOPIC)
    assert proof is not None
    inner = _Inner()
    msg = FinishingMessage(inner, gate, TOPIC)
    msg.bind(proof.revision)

    await msg.ack()

    claim = await claims.read(TOPIC)
    assert claim is not None and claim.finished
    assert inner.acked == 1
    assert gate.proof(TOPIC) is None


async def test_a_stale_ack_still_acks_its_own_message() -> None:
    claims, fleet = InMemoryTopicClaims(), _Fleet()
    gate = _gate(W, claims, fleet)
    assert await gate.admit(TOPIC)
    inner = _Inner()
    stale = FinishingMessage(inner, gate, TOPIC)
    stale.bind(1)

    await stale.ack()

    assert inner.acked == 1
