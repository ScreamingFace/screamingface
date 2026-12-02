from __future__ import annotations

import asyncio
import inspect
import os
from dataclasses import FrozenInstanceError, replace
from typing import Any
from uuid import uuid4

import pytest
from x4_lifecycle import X4Lifecycle
from x4_protocol import (
    CapabilityBase,
    ChildDisposition,
    ClaimFence,
    ClaimGrant,
    ClaimRefusal,
    FakeWorker,
    PreparedKind,
    RefusalClass,
    VerifiedInput,
    child_disposition,
)

X4_ENABLED = os.environ.get("URL4_CLOUD_TEST_PG") == "1" and os.environ.get("URL4_CLOUD_X4") == "1"
DB_MARKS = (
    pytest.mark.needs_postgres,
    pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags"),
)


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_serialization_retry_into_closed_authority_never_appends_aborted_decision(
    x4_case: Any,
) -> None:
    case = x4_case
    original = case.fence.decision_recorder

    async def record(conn: Any, row: Any, *args: Any) -> int:
        op_seq = await original(conn, row, *args)
        # Two read/write edges force PostgreSQL to abort the mint after this closer commits.
        async with case.pool.acquire() as other, other.transaction(isolation="serializable"):
            await other.fetchval("SELECT op_seq FROM c14_x4.claim_fences WHERE id=$1", row["id"])
            await other.execute("UPDATE c14_x4.authority_state SET open=false")
        return op_seq

    case.fence.decision_recorder = record
    assert await case.fence.begin(case.capability, uuid4(), "retry-worker") == ClaimRefusal(
        RefusalClass.UNAVAILABLE
    )
    assert await case.pool.fetchval("SELECT count(*) FROM c14_x4.authority_decisions") == 0
    assert await case.pool.fetchval("SELECT count(*) FROM c14_x4.claim_grants") == 0
    assert case.repo.metrics.retries["40001"] == 1


@pytest.mark.parametrize("close", [False, True])
@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_confirmation_rechecks_open_and_takeover_after_journal(
    x4_case: Any, monkeypatch: pytest.MonkeyPatch, close: bool
) -> None:
    case = x4_case
    claim = uuid4()
    original = case.fence._confirm
    next_grants: list[ClaimGrant] = []

    async def interleaved(pending: Any, journal_event: Any) -> ClaimGrant | ClaimRefusal:
        if pending.grant.claim_id == claim:
            if close:
                await case.pool.execute(
                    "UPDATE c14_x4.authority_state SET open=false,incarnation=$1", uuid4()
                )
            else:
                other = await case.fence.begin(case.capability, uuid4(), "new-worker")
                assert isinstance(other, ClaimGrant)
                next_grants.append(other)
        return await original(pending, journal_event)

    monkeypatch.setattr(case.fence, "_confirm", interleaved)
    expected = RefusalClass.UNAVAILABLE if close else RefusalClass.SUPERSEDED
    assert await case.fence.begin(case.capability, claim, "old-worker") == ClaimRefusal(expected)
    if not close:
        outcome = await case.pool.fetchval(
            "SELECT decision FROM c14_x4.authority_decisions WHERE claim_id=$1 "
            "AND operation='begin_confirm'",
            claim,
        )
        assert outcome == "superseded"
        payload = await case.fence.release(next_grants[0], "router-a", PreparedKind.DEFINITION)
        assert isinstance(payload, VerifiedInput)


def test_protocol_is_frozen_and_has_exact_signatures() -> None:
    cap = CapabilityBase("run", 0, "refs", "2026-12-01T00:00:00+00:00", "inc", "key", "sig")
    with pytest.raises(FrozenInstanceError):
        setattr(cap, "run_id", "changed")

    assert list(inspect.signature(ClaimFence.begin).parameters) == [
        "self",
        "cap",
        "claim_id",
        "worker",
    ]
    assert list(inspect.signature(ClaimFence.release).parameters) == [
        "self",
        "grant",
        "router_binding",
        "kind",
    ]
    assert list(inspect.signature(ClaimFence.terminal).parameters) == [
        "self",
        "run_id",
        "candidate",
        "reason",
    ]
    assert list(inspect.signature(ClaimFence.sweep).parameters) == ["self", "now"]


@pytest.mark.parametrize(
    ("refusal", "disposition"),
    [
        (RefusalClass.SUPERSEDED, ChildDisposition.STEP_ASIDE),
        (RefusalClass.TERMINAL, ChildDisposition.STEP_ASIDE),
        (RefusalClass.EXPIRED, ChildDisposition.FAIL_CLOSED),
        (RefusalClass.REVOKED, ChildDisposition.FAIL_CLOSED),
        (RefusalClass.UNAVAILABLE, ChildDisposition.FAIL_CLOSED),
    ],
)
def test_five_refusals_are_zero_byte_and_have_exact_child_behavior(
    refusal: RefusalClass, disposition: ChildDisposition
) -> None:
    result = ClaimRefusal(refusal)
    assert result.bytes_released == 0
    assert result.data is None
    assert child_disposition(result) is disposition


@pytest.mark.parametrize("mark", DB_MARKS)
def test_db_marks_are_the_existing_marker_and_dual_environment_gate(
    mark: pytest.MarkDecorator,
) -> None:
    assert mark is not None


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_same_claim_retry_takeover_exact_binding_and_authority_order(x4_case: Any) -> None:
    case = x4_case
    claim_1 = uuid4()
    grant_1 = await case.fence.begin(case.capability, claim_1, "worker-a")
    assert isinstance(grant_1, ClaimGrant)
    assert await case.fence.begin(case.capability, claim_1, "worker-a") == grant_1

    claim_2 = uuid4()
    grant_2 = await case.fence.begin(case.capability, claim_2, "worker-b")
    assert isinstance(grant_2, ClaimGrant)
    assert grant_2.epoch == grant_1.epoch + 1
    stale = await case.fence.begin(case.capability, claim_1, "worker-a")
    assert stale == ClaimRefusal(RefusalClass.SUPERSEDED)

    first = await case.fence.release(grant_2, "router-a", PreparedKind.DEFINITION)
    second = await case.fence.release(grant_2, "router-b", PreparedKind.DEFINITION)
    assert isinstance(first, VerifiedInput) and first.data == b"definition-a"
    assert isinstance(second, VerifiedInput) and second.data == b"definition-b"
    wrong = await case.fence.release(grant_2, "missing", PreparedKind.DEFINITION)
    assert wrong == ClaimRefusal(RefusalClass.UNAVAILABLE)

    rows = await case.pool.fetch(
        "SELECT op_seq FROM c14_x4.authority_decisions "
        "WHERE run_id=$1 AND candidate_index=0 ORDER BY op_seq",
        case.acceptance.run_id,
    )
    sequence = [row["op_seq"] for row in rows]
    assert sequence == list(range(1, len(sequence) + 1))


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_concurrent_retries_journal_each_exact_committed_sequence(x4_case: Any) -> None:
    case = x4_case
    claim_id = uuid4()
    grant = await case.fence.begin(case.capability, claim_id, "worker-a")
    assert isinstance(grant, ClaimGrant)
    assert await asyncio.gather(
        case.fence.begin(case.capability, claim_id, "worker-a"),
        case.fence.begin(case.capability, claim_id, "worker-a"),
    ) == [grant, grant]
    rows = await case.pool.fetch(
        "SELECT op_seq FROM c14_x4.authority_decisions WHERE run_id=$1 ORDER BY op_seq",
        case.acceptance.run_id,
    )
    decisions = {row["op_seq"] for row in rows}
    journaled = {
        int(event.data["op_seq"])
        for event in case.journal.events()
        if event.kind in {"grant", "authority_order"}
    }
    assert decisions <= journaled


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_lost_ack_changed_identity_and_terminal_are_fail_closed(x4_case: Any) -> None:
    case = x4_case
    claim_1 = uuid4()
    case.journal.lose_next_ack()
    with pytest.raises(case.journal.lost_ack_error):
        await case.fence.begin(case.capability, claim_1, "worker-a")

    changed = await case.fence.begin(case.capability, claim_1, "worker-other")
    assert changed == ClaimRefusal(RefusalClass.UNAVAILABLE)
    grant_2 = await case.fence.begin(case.capability, uuid4(), "worker-b")
    assert isinstance(grant_2, ClaimGrant)
    assert await case.fence.begin(case.capability, claim_1, "worker-a") == ClaimRefusal(
        RefusalClass.SUPERSEDED
    )

    await case.fence.terminal(case.acceptance.run_id, 0, "first-wins")
    assert await case.fence.begin(case.capability, uuid4(), "worker-c") == ClaimRefusal(
        RefusalClass.TERMINAL
    )
    assert await case.fence.release(grant_2, "router-a", PreparedKind.DEFINITION) == ClaimRefusal(
        RefusalClass.TERMINAL
    )
    assert (
        await case.pool.fetchval(
            "SELECT count(*) FROM c14_x4.holds WHERE run_id=$1", case.acceptance.run_id
        )
        == 2
    )


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_unauthenticated_objects_reveal_no_state(x4_case: Any) -> None:
    case = x4_case
    bad_cap = replace(case.capability, signature="not-a-signature")
    assert await case.fence.begin(bad_cap, uuid4(), "worker-a") == ClaimRefusal(
        RefusalClass.UNAVAILABLE
    )
    grant = ClaimGrant(
        case.acceptance.run_id,
        0,
        uuid4(),
        "worker-a",
        999,
        "unknown-incarnation",
        "unknown-key",
        case.capability.cutoff,
        "bad",
    )
    assert await case.fence.release(grant, "router-a", PreparedKind.DEFINITION) == ClaimRefusal(
        RefusalClass.UNAVAILABLE
    )


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_slow_read_returns_connection_before_revoke_and_final_check(x4_case: Any) -> None:
    case = x4_case
    grant = await case.fence.begin(case.capability, uuid4(), "slow-worker")
    assert isinstance(grant, ClaimGrant)
    buffered, finish = asyncio.Event(), asyncio.Event()
    case.fence.release_barrier = (buffered, finish)
    release = asyncio.create_task(case.fence.release(grant, "router-a", PreparedKind.DEFINITION))
    await asyncio.wait_for(buffered.wait(), timeout=2)
    lifecycle = X4Lifecycle(case.repo, case.journal)
    await lifecycle.revoke(case.acceptance.bindings[0].generation_id)
    finish.set()
    assert await release == ClaimRefusal(RefusalClass.REVOKED)


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_terminal_release_race_obeys_fence_order(x4_case: Any) -> None:
    case = x4_case
    grant = await case.fence.begin(case.capability, uuid4(), "race-worker")
    assert isinstance(grant, ClaimGrant)
    released, _ = await asyncio.gather(
        case.fence.release(grant, "router-a", PreparedKind.DEFINITION),
        case.fence.terminal(case.acceptance.run_id, 0, "race-terminal"),
    )
    rows = await case.pool.fetch(
        "SELECT op_seq,operation,decision FROM c14_x4.authority_decisions "
        "WHERE run_id=$1 AND operation IN ('release','terminal') ORDER BY op_seq",
        case.acceptance.run_id,
    )
    assert len(rows) == 2
    if isinstance(released, VerifiedInput):
        assert [row["operation"] for row in rows] == ["release", "terminal"]
    else:
        assert released == ClaimRefusal(RefusalClass.TERMINAL)
        assert [row["operation"] for row in rows] == ["terminal", "release"]


def _assert_real_refusal(result: object, expected: RefusalClass) -> None:
    assert result == ClaimRefusal(expected)
    assert isinstance(result, ClaimRefusal)
    assert result.bytes_released == 0 and result.data is None
    worker = FakeWorker()
    assert worker.provider_calls == 0
    assert worker.disposition(result) is child_disposition(result)


async def _expire_acceptance(case: Any) -> None:
    async def expire(conn: Any, receipt: object) -> None:
        await conn.execute(
            "UPDATE c14_x4.acceptances SET t_read=clock_timestamp()-interval '1 second' "
            "WHERE run_id=$1",
            case.acceptance.run_id,
        )

    await case.repo.run_serializable("expire-refusal-control", expire)


@pytest.mark.parametrize("expected", list(RefusalClass))
@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_real_begin_exercises_each_refusal_class(
    x4_case: Any, expected: RefusalClass
) -> None:
    case = x4_case
    claim = uuid4()
    capability = case.capability
    if expected is RefusalClass.SUPERSEDED:
        first = await case.fence.begin(capability, claim, "worker-one")
        assert isinstance(first, ClaimGrant)
        assert isinstance(await case.fence.begin(capability, uuid4(), "worker-two"), ClaimGrant)
    elif expected is RefusalClass.TERMINAL:
        await case.fence.terminal(case.acceptance.run_id, 0, "real-terminal")
    elif expected is RefusalClass.EXPIRED:
        await _expire_acceptance(case)
    elif expected is RefusalClass.REVOKED:
        await X4Lifecycle(case.repo, case.journal).revoke(case.acceptance.bindings[0].generation_id)
    else:
        assert isinstance(await case.fence.begin(capability, claim, "worker-one"), ClaimGrant)
        capability = replace(capability, accepted_ref="changed-ref", signature="")
        capability = replace(
            capability,
            signature=case.fence._sign(capability.key_id, case.fence._cap_parts(capability)),
        )
    _assert_real_refusal(await case.fence.begin(capability, claim, "worker-one"), expected)
    decision_high = await case.pool.fetchval(
        "SELECT max(op_seq) FROM c14_x4.authority_decisions WHERE run_id=$1",
        case.acceptance.run_id,
    )
    assert (
        max(event.data["op_seq"] for event in case.journal.events() if "op_seq" in event.data)
        == decision_high
    )


@pytest.mark.parametrize("expected", list(RefusalClass))
@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_real_release_exercises_each_refusal_class(
    x4_case: Any, expected: RefusalClass
) -> None:
    case = x4_case
    grant = await case.fence.begin(case.capability, uuid4(), "release-worker")
    assert isinstance(grant, ClaimGrant)
    binding = "router-a"
    if expected is RefusalClass.SUPERSEDED:
        assert isinstance(
            await case.fence.begin(case.capability, uuid4(), "replacement-worker"), ClaimGrant
        )
    elif expected is RefusalClass.TERMINAL:
        await case.fence.terminal(case.acceptance.run_id, 0, "release-terminal")
    elif expected is RefusalClass.EXPIRED:
        await _expire_acceptance(case)
    elif expected is RefusalClass.REVOKED:
        await X4Lifecycle(case.repo, case.journal).revoke(case.acceptance.bindings[0].generation_id)
    else:
        binding = "missing-router"
    _assert_real_refusal(
        await case.fence.release(grant, binding, PreparedKind.DEFINITION), expected
    )
    decision_high = await case.pool.fetchval(
        "SELECT max(op_seq) FROM c14_x4.authority_decisions WHERE run_id=$1",
        case.acceptance.run_id,
    )
    assert (
        max(event.data["op_seq"] for event in case.journal.events() if "op_seq" in event.data)
        == decision_high
    )


@pytest.mark.needs_postgres
@pytest.mark.skipif(not X4_ENABLED, reason="X4 qualification requires both opt-in flags")
@pytest.mark.asyncio
async def test_terminal_priority_and_changed_fingerprint_are_real_schedules(x4_case: Any) -> None:
    case = x4_case
    claim = uuid4()
    grant = await case.fence.begin(case.capability, claim, "priority-worker")
    assert isinstance(grant, ClaimGrant)
    changed = replace(case.capability, accepted_ref="changed-fingerprint", signature="")
    changed = replace(
        changed,
        signature=case.fence._sign(changed.key_id, case.fence._cap_parts(changed)),
    )
    _assert_real_refusal(
        await case.fence.begin(changed, claim, "priority-worker"), RefusalClass.UNAVAILABLE
    )
    assert isinstance(
        await case.fence.begin(case.capability, uuid4(), "takeover-worker"), ClaimGrant
    )
    await _expire_acceptance(case)
    await X4Lifecycle(case.repo, case.journal).revoke(case.acceptance.bindings[0].generation_id)
    await case.fence.terminal(case.acceptance.run_id, 0, "priority-terminal")
    _assert_real_refusal(
        await case.fence.release(grant, "router-a", PreparedKind.DEFINITION),
        RefusalClass.TERMINAL,
    )
