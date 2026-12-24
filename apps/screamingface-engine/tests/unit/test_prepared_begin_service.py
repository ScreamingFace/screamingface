"""The App's begin service: only the claim's holder, asking on its own inbox, gets a grant.

FEATURE: Unit 6 prepared Router inputs (C14). The service reads the topic's claim, checks that
the begin names that claim's holder, revision and claim id and is signed by the claim's own key for
the inbox it arrived on, binds the claim in the store, reads the claim again, and only then
confirms and answers the grant.
INVARIANT: a begin that fails any check reaches no store step.
INVARIANT: a claim that changed between the two reads is never confirmed.
INVARIANT: a bucket or store that cannot answer is an outage, never a grant.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from types import MappingProxyType
from uuid import UUID, uuid4

import pytest

from screamingface_engine.adapters.memory import InMemoryTopicClaims
from screamingface_engine.prepared_begin import (
    BeginAnswer,
    BeginKey,
    BeginRequest,
    ClaimProof,
    claim_id_for,
    encode_begin,
)
from screamingface_engine.runs.prepared_authority import Minted
from screamingface_engine.runs.prepared_authority_rules import Refusal
from screamingface_engine.runs.prepared_begin_service import BeginService
from screamingface_engine.topic_claims import Claim, TopicClaimsUnavailable

pytestmark = pytest.mark.asyncio

TOPIC = "c" * 64
WORKER = "runner-0:1"
INBOX = "_INBOX.runner-0.1"
UNAVAILABLE = BeginAnswer(refusal="unavailable")
OUTAGE = BeginAnswer(refusal="outage")


class _Authority:
    """Records each store step; ``on_begin`` runs inside begin, as a racing writer would."""

    def __init__(
        self,
        *,
        begun: Minted | Refusal | None = None,
        confirmed: str | Refusal = "v1.grant.mac",
        raises: Exception | None = None,
        on_begin: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.calls: list[tuple[str, object]] = []
        self._begun, self._confirmed, self._raises, self._on_begin = (
            begun,
            confirmed,
            raises,
            on_begin,
        )

    async def begin(self, topic: str, worker: str, claim_id: UUID) -> Minted | Refusal:
        self.calls.append(("begin", (topic, worker, claim_id)))
        if self._raises is not None:
            raise self._raises
        if self._on_begin is not None:
            await self._on_begin()
        return self._begun or Minted(uuid4(), 0, claim_id, worker, MappingProxyType({}))

    async def confirm(self, minted: Minted) -> str | Refusal:
        self.calls.append(("confirm", minted.claim_id))
        return self._confirmed


async def _held(claims: InMemoryTopicClaims, worker: str = WORKER) -> ClaimProof:
    won = await claims.claim(TOPIC, worker)
    key = BeginKey()
    confirmed = await claims.take_over(TOPIC, worker, won.revision, begin_key=key.public)
    assert confirmed is not None
    return ClaimProof(TOPIC, worker, confirmed.revision, key)


def _body(proof: ClaimProof, reply: str = INBOX) -> bytes:
    return encode_begin(*proof.begin(reply))


async def test_the_holder_asking_on_its_inbox_gets_its_grant() -> None:
    claims, authority = InMemoryTopicClaims(), _Authority()
    proof = await _held(claims)

    answer = await BeginService(claims, authority).answer(_body(proof), INBOX)

    assert answer == BeginAnswer(grant="v1.grant.mac")
    claim_id = claim_id_for(TOPIC, WORKER, proof.revision)
    assert authority.calls == [("begin", (TOPIC, WORKER, claim_id)), ("confirm", claim_id)]


async def test_a_nonholder_copying_the_live_tuple_gets_nothing() -> None:
    claims, authority = InMemoryTopicClaims(), _Authority()
    proof = await _held(claims)
    copier = ClaimProof(TOPIC, WORKER, proof.revision, BeginKey())

    answer = await BeginService(claims, authority).answer(_body(copier, INBOX), INBOX)

    assert answer == UNAVAILABLE
    assert authority.calls == []


async def test_the_holders_body_answered_on_another_inbox_gets_nothing() -> None:
    claims, authority = InMemoryTopicClaims(), _Authority()
    proof = await _held(claims)

    answer = await BeginService(claims, authority).answer(_body(proof), "_INBOX.copier.9")

    assert answer == UNAVAILABLE
    assert authority.calls == []


async def test_a_claim_id_that_is_not_the_revisions_own_gets_nothing() -> None:
    claims, authority = InMemoryTopicClaims(), _Authority()
    proof = await _held(claims)
    request = BeginRequest(TOPIC, WORKER, proof.revision, uuid4())
    body = encode_begin(request, proof.key.sign(request, INBOX))

    assert await BeginService(claims, authority).answer(body, INBOX) == UNAVAILABLE
    assert authority.calls == []


@pytest.mark.parametrize("state", ["no key", "finished", "stale revision", "other holder"])
async def test_a_claim_that_is_not_this_confirmed_claim_gets_nothing(state: str) -> None:
    claims, authority = InMemoryTopicClaims(), _Authority()
    proof = await _held(claims)
    if state == "no key":
        moved = await claims.take_over(TOPIC, WORKER, proof.revision)
        assert moved is not None
        proof = ClaimProof(TOPIC, WORKER, moved.revision, proof.key)
    elif state == "finished":
        await claims.finish(TOPIC, WORKER)
    elif state == "stale revision":
        proof = ClaimProof(TOPIC, WORKER, proof.revision - 1, proof.key)
    else:
        proof = ClaimProof(TOPIC, "runner-1:1", proof.revision, proof.key)

    assert await BeginService(claims, authority).answer(_body(proof), INBOX) == UNAVAILABLE
    assert authority.calls == []


async def test_a_takeover_before_the_second_read_withholds_the_confirm() -> None:
    claims = InMemoryTopicClaims()
    proof = await _held(claims)

    async def take_over() -> None:
        assert await claims.take_over(TOPIC, "runner-1:1", proof.revision) is not None

    authority = _Authority(on_begin=take_over)

    assert await BeginService(claims, authority).answer(_body(proof), INBOX) == UNAVAILABLE
    assert [name for name, _ in authority.calls] == ["begin"]


@pytest.mark.parametrize("refusal", [Refusal.SUPERSEDED, Refusal.TERMINAL, Refusal.EXPIRED])
async def test_a_store_refusal_is_answered_as_it_is(refusal: Refusal) -> None:
    claims = InMemoryTopicClaims()
    proof = await _held(claims)

    at_begin = await BeginService(claims, _Authority(begun=refusal)).answer(_body(proof), INBOX)
    at_confirm = await BeginService(claims, _Authority(confirmed=refusal)).answer(
        _body(proof), INBOX
    )

    assert at_begin == at_confirm == BeginAnswer(refusal=refusal.value)


class _Bucket(InMemoryTopicClaims):
    """Reads fail from the ``fail_from``-th read on (1-based), or stall when ``stall``."""

    def __init__(self, *, fail_from: int | None = None, stall: bool = False) -> None:
        super().__init__()
        self.reads = 0
        self._fail_from, self._stall = fail_from, stall

    async def read(self, topic: str) -> Claim | None:
        self.reads += 1
        if self._stall:
            await asyncio.sleep(10)
        if self._fail_from is not None and self.reads >= self._fail_from:
            raise TopicClaimsUnavailable("the bucket is gone")
        return await super().read(topic)


@pytest.mark.parametrize(("fail_from", "steps"), [(1, []), (2, ["begin"])])
async def test_a_bucket_outage_is_an_outage_and_confirms_nothing(
    fail_from: int, steps: list[str]
) -> None:
    claims, authority = _Bucket(fail_from=fail_from), _Authority()
    proof = await _held(claims)

    assert await BeginService(claims, authority).answer(_body(proof), INBOX) == OUTAGE
    assert [name for name, _ in authority.calls] == steps


async def test_a_bucket_that_never_answers_is_an_outage_within_the_budget() -> None:
    claims, authority = _Bucket(stall=True), _Authority()
    proof = await _held(claims)
    service = BeginService(claims, authority, budget_s=0.05)

    async with asyncio.timeout(5):
        assert await service.answer(_body(proof), INBOX) == OUTAGE
    assert authority.calls == []


@pytest.mark.parametrize("error", [OSError("connection refused"), TimeoutError()])
async def test_a_store_outage_is_an_outage(error: Exception) -> None:
    claims, authority = InMemoryTopicClaims(), _Authority(raises=error)
    proof = await _held(claims)

    assert await BeginService(claims, authority).answer(_body(proof), INBOX) == OUTAGE


@pytest.mark.parametrize(("body", "reply"), [(b"not json", INBOX), (None, ""), (None, None)])
async def test_a_malformed_begin_or_no_reply_gets_nothing(
    body: bytes | None, reply: str | None
) -> None:
    claims, authority = InMemoryTopicClaims(), _Authority()
    proof = await _held(claims)

    answer = await BeginService(claims, authority).answer(body or _body(proof), reply)

    assert answer == UNAVAILABLE
    assert authority.calls == []
