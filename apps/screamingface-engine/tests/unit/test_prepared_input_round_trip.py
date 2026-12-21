"""Prepared Router inputs over the deployed path: a real broker, PostgreSQL and the run's executor.

FEATURE: Unit 6 prepared Router inputs (C14). The worker that confirmed a run's claim signs its
begin; the App checks it against the claims bucket and the store, and grants; the run reads its
sources with that grant. Every hop here is the deployed one: the claims bucket, the App's
responder and services, the worker's begin, the run's read client and its executor.
STORY: as a researcher with a prepared Router run, it answers as the same inline run does, and a
worker that does not hold the run's claim reads nothing and spends nothing.

INVARIANT: only the claim's holder, signing for the inbox its answer arrives on, gets a grant.
INVARIANT: a takeover supersedes the old holder's grant: its reads are refused, and its run fails
before any provider call, whether its question is prepared or inline.
INVARIANT: with no App answering, the begin and the read are outages, never a grant or bytes.

WHY one lane for all of it: the path needs PostgreSQL (`URL4_CLOUD_TEST_PG=1`) and a broker
(`URL4_CLOUD_TEST_NATS_URL`); where either is missing, the module is skipped.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from typing import Final
from uuid import uuid4

import nats
import pytest
import pytest_asyncio
from nats.aio.client import Client
from nats.errors import NoRespondersError
from nats.errors import TimeoutError as NatsTimeoutError
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import (
    OTHER_WORKER,
    WORKER,
    Slot,
    grant_states,
    open_authority,
    sha,
    slot,
    stored,
)
from prepared_input_support import POSTGRES, World, world
from pydantic import SecretStr
from router_block_support import QUESTION, SCOPE
from router_block_support import world as gateway_world
from router_support import ROUTER, fixed_definition, router_gateway
from routing_support import Gateway
from run_registry_support import postgres_server
from test_router_prepared_executor import _DEFINITION_REF, _body, _inline, _prepared
from test_topic_claims_contract import NATS_URL, NO_BROKER, _delete
from test_worker_topic_claim import _Fleet, _gate

from screamingface_engine.adapters.topic_claims_jetstream import (
    JetStreamTopicClaims,
    TopicClaimsBucketConfig,
)
from screamingface_engine.config import Settings
from screamingface_engine.operation_calls import capture_operation_calls
from screamingface_engine.prepared_begin import (
    BeginAnswer,
    BeginKey,
    ClaimProof,
    decode_answer,
    encode_begin,
)
from screamingface_engine.request_scope import request_scope
from screamingface_engine.router_definition import canonical
from screamingface_engine.runner.executor import Url4Executor
from screamingface_engine.runner.prepared_input_client import prepared_input_opener
from screamingface_engine.runs.prepared_grant import GrantKey
from screamingface_engine.runs.prepared_input_serving import prepared_input_serving
from screamingface_engine.subjects import PREPARED_INPUT_BEGIN_SUBJECT, PREPARED_INPUT_READ_SUBJECT
from screamingface_engine.worker.prepared_start import PreparedBegin
from screamingface_engine.world.router_prepared_input import (
    INPUT_UNAVAILABLE,
    QUESTION_BINDING,
    QUESTION_KIND,
    PreparedInputOutage,
    PreparedInputUnavailable,
    SourceBinding,
)
from url4.core.errors import ResolutionError
from url4.streaming.interfaces import Completed, ExecStep

pytestmark = [*POSTGRES, NO_BROKER]
__all__ = ["orm_cache_cleared", "postgres_server", "world"]

SECRET: Final = "prepared-input-grant-key-round-trip!"
# WHY a claim that outlives every test: these tests move a claim by takeover, never by expiry.
CLAIM_AGE_S: Final = 300.0
BUDGET_S: Final = 5.0
UNAVAILABLE: Final = BeginAnswer(refusal="unavailable")


@pytest_asyncio.fixture
async def claims() -> AsyncIterator[JetStreamTopicClaims]:
    """The workers' claims bucket: a fresh one per test, the broker being shared."""
    config = TopicClaimsBucketConfig(bucket=f"test-claims-{uuid4().hex}", max_age_s=CLAIM_AGE_S)
    bucket = JetStreamTopicClaims(NATS_URL, config=config)
    await bucket.ensure_bucket(update=True)
    try:
        yield bucket
    finally:
        await _delete(config)
        await bucket.close()


@pytest_asyncio.fixture
async def nc() -> AsyncIterator[Client]:
    """A worker's control connection."""
    conn = await nats.connect(NATS_URL)
    try:
        yield conn
    finally:
        await conn.close()


@pytest_asyncio.fixture
async def app(world: World, claims: JetStreamTopicClaims) -> AsyncIterator[None]:
    """The App serving begins and reads, as a hosted node with a grant key starts it."""
    settings = Settings(
        runner="queue", nats_url=NATS_URL, prepared_input_grant_key=SecretStr(SECRET)
    )
    serving = prepared_input_serving(
        settings,
        world.store(),
        claims=lambda: JetStreamTopicClaims(NATS_URL, config=claims.config),
    )
    assert serving is not None
    task = asyncio.create_task(serving.run())
    try:
        await _answering(task)
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def _answering(serving: asyncio.Task[None]) -> None:
    """Until the App answers on both subjects. A malformed ask reaches no store step."""
    probe = await nats.connect(NATS_URL)
    try:
        async with asyncio.timeout(10):
            for subject in (PREPARED_INPUT_BEGIN_SUBJECT, PREPARED_INPUT_READ_SUBJECT):
                while not await _answers(probe, subject):
                    assert not serving.done(), "the App stopped serving"
                    await asyncio.sleep(0.05)
    finally:
        await probe.close()


async def _answers(probe: Client, subject: str) -> bool:
    try:
        await probe.request(subject, b"{}", timeout=0.5)
    except (NoRespondersError, NatsTimeoutError):
        return False
    return True


async def _slot(world: World) -> Slot:
    """An authority open under the App's key, and one admitted slot binding the Router's
    definition and its question."""
    await open_authority(world.conn, key_id=GrantKey(SECRET.encode()).key_id)
    definition = await stored(world.conn, canonical(fixed_definition()), "definition")
    question = await stored(world.conn, QUESTION.encode(), QUESTION_KIND)
    return await slot(world, {ROUTER: definition, QUESTION_BINDING: question})


async def _won(claims: JetStreamTopicClaims, topic: str, worker: str) -> ClaimProof:
    """``worker`` claims ``topic`` as its queue copy would, and holds the proof of it.

    WHY a fleet of its own: an earlier holder answers for nothing here, as a worker that died,
    so the claim is taken over.
    """
    gate = _gate(worker, claims, _Fleet())
    assert await gate.admit(topic)
    proof = gate.proof(topic)
    assert proof is not None
    return proof


async def _begin(nc: Client, proof: ClaimProof, budget_s: float = BUDGET_S) -> BeginAnswer:
    return await PreparedBegin(nc, budget_s=budget_s).begin(proof)


async def _granted(nc: Client, proof: ClaimProof) -> str:
    answer = await _begin(nc, proof)
    assert answer.grant is not None, answer
    return answer.grant


async def _run(
    gateway: Gateway, expression: str, grant: str | None = None
) -> tuple[list[ExecStep], ResolutionError | None]:
    """One run of ``expression`` through the executor; its prepared inputs read with ``grant``."""
    frames: list[ExecStep] = []
    error: ResolutionError | None = None
    opener = None if grant is None else prepared_input_opener(NATS_URL, grant)
    async with gateway_world(gateway) as node:
        runner = Url4Executor(io=node, prepared_inputs=opener)
        with request_scope(SCOPE), capture_operation_calls():
            try:
                async for frame in runner.execute(expression):
                    frames.append(frame)
            except ResolutionError as exc:
                error = exc
    return frames, error


def _completed(frames: list[ExecStep]) -> Completed:
    last = frames[-1]
    assert isinstance(last, Completed)
    return last


# --- the holder is granted, and its run reads its inputs ---------------------------------------


async def test_the_claims_holder_is_granted_and_reads_its_inputs(
    world: World, claims: JetStreamTopicClaims, app: None, nc: Client
) -> None:
    target = await _slot(world)

    grant = await _granted(nc, await _won(claims, target.topic, WORKER))

    async with prepared_input_opener(NATS_URL, grant)() as reads:
        question = await reads.authorize(target.refs(QUESTION_BINDING))
        assert await reads.read_verified(question) == QUESTION.encode()
        definition = await reads.authorize(target.refs(ROUTER))
        assert await reads.read_verified(definition) == canonical(fixed_definition())
    assert list((await grant_states(world.conn, target.admission_id)).values()) == ["active"]


async def test_a_prepared_run_over_the_wire_answers_as_its_inline_run(
    world: World, claims: JetStreamTopicClaims, app: None, nc: Client
) -> None:
    target = await _slot(world)
    grant = await _granted(nc, await _won(claims, target.topic, WORKER))
    inline_gateway, prepared_gateway = router_gateway(), router_gateway()

    inline, inline_error = await _run(inline_gateway, _inline(_body()))
    prepared, error = await _run(prepared_gateway, _prepared(_body(_DEFINITION_REF)), grant)

    assert inline_error is None and error is None, (inline_error, error)
    assert _completed(prepared).result == _completed(inline).result
    assert prepared_gateway.calls() == inline_gateway.calls() != []


# --- nobody else is granted -------------------------------------------------------------------


async def test_a_begin_signed_for_another_inbox_is_refused_before_the_store(
    world: World, claims: JetStreamTopicClaims, app: None, nc: Client
) -> None:
    target = await _slot(world)
    proof = await _won(claims, target.topic, WORKER)
    request, signature = proof.begin(nc.new_inbox())

    # `request` waits on an inbox of its own: not the one the begin was signed for.
    reply = await nc.request(
        PREPARED_INPUT_BEGIN_SUBJECT, encode_begin(request, signature), timeout=BUDGET_S
    )

    assert decode_answer(reply.data) == UNAVAILABLE
    assert await grant_states(world.conn, target.admission_id) == {}
    assert (await _begin(nc, proof)).grant is not None, "the holder's own begin is still granted"


async def test_a_worker_that_does_not_hold_the_claim_is_refused_before_the_store(
    world: World, claims: JetStreamTopicClaims, app: None, nc: Client
) -> None:
    target = await _slot(world)
    held = await _won(claims, target.topic, WORKER)
    copies = (
        # A copy that names itself at the holder's revision.
        ClaimProof(target.topic, OTHER_WORKER, held.revision, BeginKey()),
        # A copy that names the holder, signing with a key that is not the claim's.
        ClaimProof(target.topic, WORKER, held.revision, BeginKey()),
    )

    answers = [await _begin(nc, copy) for copy in copies]

    assert answers == [UNAVAILABLE, UNAVAILABLE]
    assert await grant_states(world.conn, target.admission_id) == {}


async def test_a_grant_the_app_never_gave_reads_nothing(world: World, app: None) -> None:
    target = await _slot(world)

    async with prepared_input_opener(NATS_URL, "a-grant-nobody-gave")() as reads:
        with pytest.raises(PreparedInputUnavailable):
            await reads.authorize(target.refs())


# --- a takeover supersedes the old holder ---------------------------------------------------


async def test_a_takeover_supersedes_the_old_holders_grant_mid_read(
    world: World, claims: JetStreamTopicClaims, app: None, nc: Client
) -> None:
    target = await _slot(world)
    old = await _won(claims, target.topic, WORKER)

    async with prepared_input_opener(NATS_URL, await _granted(nc, old))() as reads:
        group = await reads.authorize(target.refs(QUESTION_BINDING))
        new_grant = await _granted(nc, await _won(claims, target.topic, OTHER_WORKER))
        # INVARIANT: every read rechecks its grant: a group authorized before the takeover reads
        # nothing after it, and the old grant authorizes nothing more.
        assert await reads.read_verified(group) is None
        with pytest.raises(PreparedInputUnavailable):
            await reads.authorize(target.refs(QUESTION_BINDING))

    assert await _begin(nc, old) == UNAVAILABLE, "the old claim moved on: its begin is refused"
    async with prepared_input_opener(NATS_URL, new_grant)() as reads:
        group = await reads.authorize(target.refs(QUESTION_BINDING))
        assert await reads.read_verified(group) == QUESTION.encode()


@pytest.mark.parametrize("root", ["prepared", "inline"], ids=["prepared-q", "inline-q"])
async def test_a_run_with_a_superseded_grant_fails_before_any_provider_call(
    world: World, claims: JetStreamTopicClaims, app: None, nc: Client, root: str
) -> None:
    """INVARIANT: zero provider calls, whether the run's question is prepared or inline beside
    its prepared definition."""
    target = await _slot(world)
    old = await _granted(nc, await _won(claims, target.topic, WORKER))
    await _granted(nc, await _won(claims, target.topic, OTHER_WORKER))
    body = _body(_DEFINITION_REF)
    gateway = router_gateway()

    frames, error = await _run(
        gateway, _prepared(body) if root == "prepared" else _inline(body), old
    )

    assert isinstance(error, ResolutionError)
    assert (error.code, error.permanent) == (INPUT_UNAVAILABLE, True)
    assert frames == []
    assert gateway.calls() == []


# --- no App answering -----------------------------------------------------------------------


async def test_with_no_app_answering_the_begin_and_the_read_are_outages(
    claims: JetStreamTopicClaims, nc: Client
) -> None:
    proof = await _won(claims, uuid4().hex, WORKER)
    question = SourceBinding(QUESTION_BINDING, QUESTION_KIND, sha(QUESTION.encode()))

    assert await _begin(nc, proof, budget_s=0.5) == BeginAnswer(refusal="outage")
    async with prepared_input_opener(NATS_URL, "any-grant", timeout_s=0.5)() as reads:
        with pytest.raises(PreparedInputOutage):
            await reads.authorize((question,))
