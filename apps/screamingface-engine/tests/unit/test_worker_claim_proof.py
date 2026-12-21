"""A won claim's proof: its confirmed revision and the key its begin is signed with (C14, Unit 6).

FEATURE: Unit 6 prepared Router inputs. The claim gate makes one begin key per won claim and writes
its public half with the confirming compare-and-set, so the App can tell the claim's holder from
any other member of the pool.
INVARIANT: only a claim confirmed in the bucket has a proof. A copy that runs because the bucket
could not tell (R3) has none, so its begin is refused: prepared reads never fail open.
INVARIANT: a proof names the revision of the confirming write, and ends with the claim.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from test_worker_topic_claim import _Fleet, _gate, _LateAnswer, _Slow, _Unavailable

from screamingface_engine.adapters.memory import InMemoryTopicClaims
from screamingface_engine.prepared_begin import verify_begin

pytestmark = pytest.mark.asyncio

TOPIC = "url4-cloud.7a1d0c"
INBOX = "_INBOX.w1.1"


async def test_a_won_claim_has_a_proof_at_its_confirming_revision() -> None:
    claims = InMemoryTopicClaims()
    gate = _gate("w1", claims, _Fleet())

    assert await gate.admit(TOPIC)

    proof = gate.proof(TOPIC)
    stored = await claims.read(TOPIC)
    assert proof is not None and stored is not None
    assert (proof.topic, proof.worker, proof.revision) == (TOPIC, "w1", stored.revision)
    assert stored.begin_key == proof.key.public
    request, signature = proof.begin(INBOX)
    assert verify_begin(stored.begin_key, request, INBOX, signature)


async def test_each_won_claim_has_its_own_key() -> None:
    claims = InMemoryTopicClaims()
    gate = _gate("w1", claims, _Fleet())
    assert await gate.admit(TOPIC)
    assert await gate.admit("url4-cloud.other")

    first, second = gate.proof(TOPIC), gate.proof("url4-cloud.other")

    assert first is not None and second is not None
    assert first.key.public != second.key.public


@pytest.mark.parametrize("bucket", [_Unavailable(), _Slow()])
async def test_a_copy_run_because_the_bucket_could_not_tell_has_no_proof(bucket: Any) -> None:
    gate = _gate("w1", bucket, _Fleet(), budget_s=0.05)

    assert await gate.admit(TOPIC)
    assert gate.proof(TOPIC) is None


async def test_a_lost_claim_has_no_proof() -> None:
    claims, fleet = InMemoryTopicClaims(), _Fleet()
    assert await _gate("w1", claims, fleet).admit(TOPIC)
    loser = _gate("w2", claims, fleet)

    assert not await loser.admit(TOPIC)
    assert loser.proof(TOPIC) is None


async def test_a_claim_taken_over_before_its_confirmation_has_no_proof() -> None:
    claims, fleet = _LateAnswer("w1"), _Fleet()
    late = _gate("w1", claims, fleet)
    first = asyncio.create_task(late.admit(TOPIC))
    await claims.committed.wait()
    assert await _gate("w2", claims, fleet).admit(TOPIC)
    claims.release.set()

    assert not await first
    assert late.proof(TOPIC) is None


async def test_finish_and_release_end_the_proof() -> None:
    claims = InMemoryTopicClaims()
    finished, released = _gate("w1", claims, _Fleet()), _gate("w2", claims, _Fleet())
    assert await finished.admit(TOPIC)
    assert await released.admit("url4-cloud.other")

    await finished.finish(TOPIC)
    released.release("url4-cloud.other")

    assert finished.proof(TOPIC) is None
    assert released.proof("url4-cloud.other") is None
