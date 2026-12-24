"""A claim handed over while its begin is in flight: the store's epoch, not the bucket, decides.

FEATURE: Unit 6 prepared Router inputs (C14). The begin service checks the claims bucket twice,
but a takeover can still land after its last read. These tests run the service against the
PostgreSQL claim fence and show which durable write fences the old claim: the new holder's
begin, which raises the slot's epoch and names the new claim current.
INVARIANT: however a takeover and the old holder's begin interleave, at most one grant reads.
INVARIANT: a begin delivered again for one confirmed claim answers the same grant, at the same
epoch: a repeated delivery never makes a second execution.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from uuid import UUID

from orm_cache_support import orm_cache_cleared
from prepared_claim_support import (
    OTHER_WORKER,
    QUESTION,
    WORKER,
    Refusal,
    Slot,
    authority,
    grant_states,
    open_authority,
    slot,
    stored,
)
from prepared_input_support import POSTGRES, SCHEMA, World, world
from run_registry_support import postgres_server

from screamingface_engine.adapters.memory import InMemoryTopicClaims
from screamingface_engine.prepared_begin import (
    BeginAnswer,
    BeginKey,
    ClaimProof,
    claim_id_for,
    encode_begin,
)
from screamingface_engine.runs.prepared_authority import ClaimAuthority, Minted
from screamingface_engine.runs.prepared_begin_service import BeginService

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

INBOX = "_INBOX.worker-a.1"
OTHER_INBOX = "_INBOX.worker-b.1"


class _ConfirmLate:
    """The store, with ``before_confirm`` run after the service's last bucket read."""

    def __init__(self, inner: ClaimAuthority, before_confirm: Callable[[], Awaitable[None]]):
        self._inner, self._before_confirm = inner, before_confirm

    async def begin(self, topic: str, worker: str, claim_id: UUID) -> Minted | Refusal:
        return await self._inner.begin(topic, worker, claim_id)

    async def confirm(self, minted: Minted) -> str | Refusal:
        await self._before_confirm()
        return await self._inner.confirm(minted)


async def _target(world: World) -> Slot:
    await open_authority(world.conn)
    return await slot(world, {"question": await stored(world.conn, QUESTION, "question")})


async def _take(claims: InMemoryTopicClaims, topic: str, worker: str) -> ClaimProof:
    """``worker`` wins ``topic`` the way the worker gate does: claim, then a keyed takeover."""
    current = await claims.claim(topic, worker)
    key = BeginKey()
    confirmed = await claims.take_over(topic, worker, current.revision, begin_key=key.public)
    assert confirmed is not None
    return ClaimProof(topic, worker, confirmed.revision, key)


async def _fence(world: World, target: Slot) -> tuple[int, int, UUID, str]:
    row = await world.conn.fetchrow(
        "SELECT current_epoch, epoch_high_water, current_claim_id, current_worker "
        f"FROM {SCHEMA}.claim_fences WHERE admission_id = $1",
        target.admission_id,
    )
    assert row is not None
    return (
        row["current_epoch"],
        row["epoch_high_water"],
        row["current_claim_id"],
        row["current_worker"],
    )


def _claim_id(proof: ClaimProof) -> UUID:
    return claim_id_for(proof.topic, proof.worker, proof.revision)


async def test_a_takeover_after_the_last_bucket_read_is_fenced_by_the_new_begin(
    world: World,
) -> None:
    target, claims, store = await _target(world), InMemoryTopicClaims(), authority(world)
    old = await _take(claims, target.topic, WORKER)
    handed: list[tuple[ClaimProof, BeginAnswer]] = []

    async def take_over_and_begin() -> None:
        new = await _take(claims, target.topic, OTHER_WORKER)
        body = encode_begin(*new.begin(OTHER_INBOX))
        handed.append((new, await BeginService(claims, store).answer(body, OTHER_INBOX)))

    late = BeginService(claims, _ConfirmLate(store, take_over_and_begin))
    old_answer = await late.answer(encode_begin(*old.begin(INBOX)), INBOX)

    assert old_answer == BeginAnswer(refusal="superseded")
    [(new, new_answer)] = handed
    new_grant, new_id = new_answer.grant, _claim_id(new)
    assert new_grant is not None
    assert await grant_states(world.conn, target.admission_id) == {
        _claim_id(old): "superseded",
        new_id: "active",
    }
    assert await _fence(world, target) == (2, 2, new_id, OTHER_WORKER)
    assert isinstance(await store.authorize(new_grant, target.refs()), tuple)


async def test_a_takeover_after_the_old_confirm_supersedes_its_grant(world: World) -> None:
    target, claims, store = await _target(world), InMemoryTopicClaims(), authority(world)
    old = await _take(claims, target.topic, WORKER)
    old_answer = await BeginService(claims, store).answer(encode_begin(*old.begin(INBOX)), INBOX)
    assert old_answer.grant is not None
    assert await _fence(world, target) == (1, 1, _claim_id(old), WORKER)

    new = await _take(claims, target.topic, OTHER_WORKER)
    new_answer = await BeginService(claims, store).answer(
        encode_begin(*new.begin(OTHER_INBOX)), OTHER_INBOX
    )

    assert new_answer.grant is not None
    # The fencing write: the new claim's begin raised the epoch and named itself current.
    assert await _fence(world, target) == (2, 2, _claim_id(new), OTHER_WORKER)
    assert await store.authorize(old_answer.grant, target.refs()) is Refusal.SUPERSEDED
    assert (
        await store.read(old_answer.grant, target.generation("question"), target.refs())
        is Refusal.SUPERSEDED
    )
    assert isinstance(await store.authorize(new_answer.grant, target.refs()), tuple)


async def test_a_begin_delivered_again_answers_the_same_grant_at_the_same_epoch(
    world: World,
) -> None:
    target, claims, store = await _target(world), InMemoryTopicClaims(), authority(world)
    proof = await _take(claims, target.topic, WORKER)
    body = encode_begin(*proof.begin(INBOX))
    service = BeginService(claims, store)

    first = await service.answer(body, INBOX)
    again = await service.answer(body, INBOX)

    assert first.grant is not None
    assert again == first
    assert await grant_states(world.conn, target.admission_id) == {_claim_id(proof): "active"}
    assert await _fence(world, target) == (1, 1, _claim_id(proof), WORKER)


async def test_the_old_holders_begin_delivered_after_a_takeover_gets_nothing(
    world: World,
) -> None:
    target, claims, store = await _target(world), InMemoryTopicClaims(), authority(world)
    old = await _take(claims, target.topic, WORKER)
    body = encode_begin(*old.begin(INBOX))
    service = BeginService(claims, store)
    assert (await service.answer(body, INBOX)).grant is not None
    await _take(claims, target.topic, OTHER_WORKER)

    assert await service.answer(body, INBOX) == BeginAnswer(refusal="unavailable")
    assert await _fence(world, target) == (1, 1, _claim_id(old), WORKER)
