"""FEATURE: C14 X5 M1 fences every stale claim before prepared bytes are released."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import overload
from uuid import uuid4

import pytest
from x5_fence import (
    AcceptedInput,
    BeginEvent,
    CapabilityBase,
    ClaimGrant,
    ClaimRefusal,
    InMemoryClaimFence,
    LostJournalAcknowledgement,
    ManualClock,
    PreparedKind,
    RefusalClass,
    VerifiedInput,
)
from x5_fence_controls import (
    AnyBindingFence,
    NoConfirmRecheckFence,
    NoLockSeqFence,
    QualificationFence,
    RetryMintsFence,
)
from x5_oracles import (
    ChildDisposition,
    assert_authority_order,
    assert_zero_byte_refusal,
    child_disposition,
)

pytestmark = pytest.mark.asyncio

KEYS = {"key-1": b"x5-m1-test-key", "key-2": b"x5-m1-rotation-key"}
START = datetime(2026, 12, 1, tzinfo=UTC)
JournalHook = Callable[[BeginEvent], Awaitable[None]]


@overload
def _fence(
    *, journal_hook: JournalHook | None = None
) -> tuple[InMemoryClaimFence, CapabilityBase]: ...


@overload
def _fence[FenceT: InMemoryClaimFence](
    fence_type: type[FenceT], *, journal_hook: JournalHook | None = None
) -> tuple[FenceT, CapabilityBase]: ...


def _fence(
    fence_type: type[InMemoryClaimFence] = InMemoryClaimFence,
    *,
    journal_hook: JournalHook | None = None,
) -> tuple[InMemoryClaimFence, CapabilityBase]:
    fence = (
        fence_type(KEYS, ManualClock(START))
        if journal_hook is None
        else fence_type(KEYS, ManualClock(START), journal_hook=journal_hook)
    )
    capability = fence.admit(
        run_id="run-m1",
        candidate=0,
        accepted=(
            AcceptedInput("router-a", PreparedKind.DEFINITION, "gen-a", "sha-a", b"alpha"),
            AcceptedInput("router-b", PreparedKind.DEFINITION, "gen-b", "sha-b", b"beta"),
        ),
        cutoff=START + timedelta(hours=1),
        incarnation="inc-1",
        key_id="key-1",
    )
    return fence, capability


async def test_replacement_during_journal_window_fences_stale_confirmation_and_release() -> None:
    claim_1, claim_2 = uuid4(), uuid4()
    old_journaled, resume_old = asyncio.Event(), asyncio.Event()

    async def hold_old(event: BeginEvent) -> None:
        if event.claim_id == claim_1:
            old_journaled.set()
            await resume_old.wait()

    fence, capability = _fence(QualificationFence, journal_hook=hold_old)
    old = asyncio.create_task(fence.begin(capability, claim_1, "worker-old"))
    await asyncio.wait_for(old_journaled.wait(), timeout=1)

    current = await fence.begin(capability, claim_2, "worker-current")
    assert isinstance(current, ClaimGrant) and current.epoch == 2
    resume_old.set()

    assert await old == ClaimRefusal(RefusalClass.SUPERSEDED)
    old_grant = fence.recorded_grant("run-m1", 0, claim_1)
    assert old_grant is not None
    stale_release = await fence.release(old_grant, "router-a", PreparedKind.DEFINITION)
    assert stale_release == ClaimRefusal(RefusalClass.SUPERSEDED)
    assert isinstance(stale_release, ClaimRefusal)
    assert stale_release.bytes_released == 0

    released = await fence.release(current, "router-a", PreparedKind.DEFINITION)
    assert released == VerifiedInput(PreparedKind.DEFINITION, "sha-a", b"alpha")
    assert await fence.release(current, "missing", PreparedKind.DEFINITION) == ClaimRefusal(
        RefusalClass.UNAVAILABLE
    )
    assert_authority_order(fence.rows("run-m1", 0))


async def test_lost_ack_then_replacement_keeps_stale_retry_from_minting() -> None:
    claim_1, claim_2 = uuid4(), uuid4()

    async def lose_old_ack(event: BeginEvent) -> None:
        if event.claim_id == claim_1:
            raise LostJournalAcknowledgement(str(claim_1))

    fence, capability = _fence(QualificationFence, journal_hook=lose_old_ack)
    with pytest.raises(LostJournalAcknowledgement):
        await fence.begin(capability, claim_1, "worker-old")
    assert fence.epoch_high_water("run-m1", 0) == 1
    unconfirmed = fence.recorded_grant("run-m1", 0, claim_1)
    assert unconfirmed is not None
    assert_zero_byte_refusal(
        await fence.release(unconfirmed, "router-a", PreparedKind.DEFINITION),
        RefusalClass.UNAVAILABLE,
    )
    before = fence.grant_count("run-m1", 0)

    current = await fence.begin(capability, claim_2, "worker-current")
    assert isinstance(current, ClaimGrant)
    assert fence.epoch_high_water("run-m1", 0) == 2
    assert await fence.begin(capability, claim_1, "worker-old") == ClaimRefusal(
        RefusalClass.SUPERSEDED
    )
    assert fence.grant_count("run-m1", 0) == before + 1
    assert fence.epoch_high_water("run-m1", 0) == 2

    old_grant = fence.recorded_grant("run-m1", 0, claim_1)
    assert old_grant is not None
    assert await fence.release(old_grant, "router-a", PreparedKind.DEFINITION) == ClaimRefusal(
        RefusalClass.SUPERSEDED
    )
    assert await fence.release(current, "router-b", PreparedKind.DEFINITION) == VerifiedInput(
        PreparedKind.DEFINITION, "sha-b", b"beta"
    )
    assert_authority_order(fence.rows("run-m1", 0))


async def test_retry_mints_control_is_killed_by_stale_retry_schedule() -> None:
    fence, capability = _fence(RetryMintsFence)
    stale_id = uuid4()
    assert isinstance(await fence.begin(capability, stale_id, "worker-old"), ClaimGrant)
    assert isinstance(await fence.begin(capability, uuid4(), "worker-new"), ClaimGrant)

    with pytest.raises(AssertionError):
        assert await fence.begin(capability, stale_id, "worker-old") == ClaimRefusal(
            RefusalClass.SUPERSEDED
        )


async def test_no_confirm_recheck_control_is_killed_by_takeover_schedule() -> None:
    claim_1 = uuid4()
    old_journaled, resume_old = asyncio.Event(), asyncio.Event()

    async def hold_old(event: BeginEvent) -> None:
        if event.claim_id == claim_1:
            old_journaled.set()
            await resume_old.wait()

    fence, capability = _fence(NoConfirmRecheckFence, journal_hook=hold_old)
    old = asyncio.create_task(fence.begin(capability, claim_1, "worker-old"))
    await asyncio.wait_for(old_journaled.wait(), timeout=1)
    assert isinstance(await fence.begin(capability, uuid4(), "worker-new"), ClaimGrant)
    resume_old.set()

    with pytest.raises(AssertionError):
        assert await old == ClaimRefusal(RefusalClass.SUPERSEDED)


async def test_no_lock_sequence_control_is_killed_by_total_order_oracle() -> None:
    sequential, _ = _fence(NoLockSeqFence)
    await sequential.record_outside_lock("run-m1", 0, "begin_mint", wait_for_peer=False)
    await sequential.record_outside_lock("run-m1", 0, "begin_confirm", wait_for_peer=False)
    assert_authority_order(sequential.ledger.rows("run-m1", 0))

    fence, capability = _fence(NoLockSeqFence)
    await asyncio.gather(
        fence.record_outside_lock("run-m1", 0, "begin_mint"),
        fence.record_outside_lock("run-m1", 0, "begin_confirm"),
    )

    with pytest.raises(AssertionError):
        assert_authority_order(fence.ledger.rows("run-m1", 0))


async def test_any_binding_control_is_killed_by_exact_binding_assertion() -> None:
    fence, capability = _fence(AnyBindingFence)
    grant = await fence.begin(capability, uuid4(), "worker")
    assert isinstance(grant, ClaimGrant)

    with pytest.raises(AssertionError):
        assert await fence.release(grant, "router-b", PreparedKind.DEFINITION) == VerifiedInput(
            PreparedKind.DEFINITION, "sha-b", b"beta"
        )


async def test_active_retry_is_idempotent_and_changed_identity_is_unavailable() -> None:
    fence, capability = _fence(QualificationFence)
    claim_id = uuid4()
    grant = await fence.begin(capability, claim_id, "worker")
    assert isinstance(grant, ClaimGrant)

    assert await fence.begin(capability, claim_id, "worker") == grant
    assert await fence.begin(capability, claim_id, "other-worker") == ClaimRefusal(
        RefusalClass.UNAVAILABLE
    )
    changed = fence.resigned_capability(capability, accepted_ref="different-ref")
    assert await fence.begin(changed, claim_id, "worker") == ClaimRefusal(RefusalClass.UNAVAILABLE)
    assert fence.grant_count("run-m1", 0) == 1


async def test_release_requires_exact_recorded_grant_and_current_authority() -> None:
    fence, capability = _fence(QualificationFence)
    grant = await fence.begin(capability, uuid4(), "worker")
    assert isinstance(grant, ClaimGrant)
    forged = (
        fence.resigned_grant(grant, worker="other-worker"),
        fence.resigned_grant(grant, incarnation="other-incarnation"),
        fence.resigned_grant(grant, key_id="key-2"),
        fence.resigned_grant(grant, incarnation="inc-2", key_id="key-2"),
        fence.resigned_grant(grant, claim_id=uuid4()),
        fence.resigned_grant(grant, claim_id=uuid4(), epoch=0),
        fence.resigned_grant(grant, epoch=grant.epoch + 8),
    )

    for candidate in forged:
        assert_zero_byte_refusal(
            await fence.release(candidate, "router-a", PreparedKind.DEFINITION),
            RefusalClass.UNAVAILABLE,
        )

    await fence.rotate_authority("run-m1", 0, incarnation="inc-2", key_id="key-2")
    assert_zero_byte_refusal(
        await fence.release(grant, "router-a", PreparedKind.DEFINITION),
        RefusalClass.UNAVAILABLE,
    )


async def test_unauthenticated_objects_reveal_no_authority_state() -> None:
    fence, capability = _fence(QualificationFence)
    grant = await fence.begin(capability, uuid4(), "worker")
    assert isinstance(grant, ClaimGrant)
    await fence.terminal("run-m1", 0, "hidden-terminal")
    before = fence.rows("run-m1", 0)

    invalid_capability = replace(capability, signature="invalid")
    assert_zero_byte_refusal(
        await fence.begin(invalid_capability, uuid4(), "worker"), RefusalClass.UNAVAILABLE
    )
    invalid_grant = replace(grant, signature="invalid")
    assert_zero_byte_refusal(
        await fence.release(invalid_grant, "router-a", PreparedKind.DEFINITION),
        RefusalClass.UNAVAILABLE,
    )
    assert fence.rows("run-m1", 0) == before


async def test_expiry_revocation_and_sweep_are_zero_byte_refusals() -> None:
    expired, expired_cap = _fence(QualificationFence)
    expired.clock.now = START + timedelta(hours=2)
    assert_zero_byte_refusal(
        await expired.begin(expired_cap, uuid4(), "worker"), RefusalClass.EXPIRED
    )

    swept, swept_cap = _fence(QualificationFence)
    await swept.sweep(START + timedelta(hours=2))
    assert_zero_byte_refusal(await swept.begin(swept_cap, uuid4(), "worker"), RefusalClass.EXPIRED)

    revoked, revoked_cap = _fence(QualificationFence)
    await revoked.revoke("run-m1", 0, "router-a", PreparedKind.DEFINITION)
    assert_zero_byte_refusal(
        await revoked.begin(revoked_cap, uuid4(), "worker"), RefusalClass.REVOKED
    )


async def test_terminal_and_superseded_precede_expiry_and_revocation() -> None:
    terminal, capability = _fence(QualificationFence)
    grant = await terminal.begin(capability, uuid4(), "worker")
    assert isinstance(grant, ClaimGrant)
    terminal.clock.now = START + timedelta(hours=2)
    await terminal.revoke("run-m1", 0, "router-a", PreparedKind.DEFINITION)
    await terminal.terminal("run-m1", 0, "done")
    assert_zero_byte_refusal(
        await terminal.release(grant, "router-a", PreparedKind.DEFINITION),
        RefusalClass.TERMINAL,
    )

    superseded, superseded_cap = _fence(QualificationFence)
    old = await superseded.begin(superseded_cap, uuid4(), "old")
    assert isinstance(old, ClaimGrant)
    assert isinstance(await superseded.begin(superseded_cap, uuid4(), "new"), ClaimGrant)
    superseded.clock.now = START + timedelta(hours=2)
    await superseded.revoke("run-m1", 0, "router-a", PreparedKind.DEFINITION)
    assert_zero_byte_refusal(
        await superseded.release(old, "router-a", PreparedKind.DEFINITION),
        RefusalClass.SUPERSEDED,
    )


async def test_recorded_epoch_above_current_is_unavailable_and_mints_nothing() -> None:
    fence, capability = _fence(QualificationFence)
    claim_id = uuid4()
    assert isinstance(await fence.begin(capability, claim_id, "worker"), ClaimGrant)
    await fence.inject_recorded_epoch("run-m1", 0, claim_id, 9)
    before = fence.grant_count("run-m1", 0)

    assert_zero_byte_refusal(
        await fence.begin(capability, claim_id, "worker"), RefusalClass.UNAVAILABLE
    )
    recorded = fence.recorded_grant("run-m1", 0, claim_id)
    assert recorded is not None
    assert_zero_byte_refusal(
        await fence.release(recorded, "router-a", PreparedKind.DEFINITION),
        RefusalClass.UNAVAILABLE,
    )
    assert fence.grant_count("run-m1", 0) == before


@pytest.mark.parametrize("expected", list(RefusalClass))
async def test_begin_exercises_each_refusal_class(expected: RefusalClass) -> None:
    fence, capability = _fence(QualificationFence)
    claim_id = uuid4()
    if expected is RefusalClass.SUPERSEDED:
        assert isinstance(await fence.begin(capability, claim_id, "worker"), ClaimGrant)
        assert isinstance(await fence.begin(capability, uuid4(), "replacement"), ClaimGrant)
    elif expected is RefusalClass.TERMINAL:
        await fence.terminal("run-m1", 0, "done")
    elif expected is RefusalClass.EXPIRED:
        fence.clock.now = START + timedelta(hours=2)
    elif expected is RefusalClass.REVOKED:
        await fence.revoke("run-m1", 0, "router-a", PreparedKind.DEFINITION)
    else:
        capability = fence.resigned_capability(capability, accepted_ref="wrong")

    assert_zero_byte_refusal(await fence.begin(capability, claim_id, "worker"), expected)


@pytest.mark.parametrize("expected", list(RefusalClass))
async def test_release_exercises_each_refusal_class(expected: RefusalClass) -> None:
    fence, capability = _fence(QualificationFence)
    grant = await fence.begin(capability, uuid4(), "worker")
    assert isinstance(grant, ClaimGrant)
    binding = "router-a"
    if expected is RefusalClass.SUPERSEDED:
        assert isinstance(await fence.begin(capability, uuid4(), "replacement"), ClaimGrant)
    elif expected is RefusalClass.TERMINAL:
        await fence.terminal("run-m1", 0, "done")
    elif expected is RefusalClass.EXPIRED:
        fence.clock.now = START + timedelta(hours=2)
    elif expected is RefusalClass.REVOKED:
        await fence.revoke("run-m1", 0, binding, PreparedKind.DEFINITION)
    else:
        binding = "missing"

    assert_zero_byte_refusal(await fence.release(grant, binding, PreparedKind.DEFINITION), expected)


@pytest.mark.parametrize("terminal_first", [False, True])
async def test_terminal_release_race_obeys_the_candidate_lock_order(
    terminal_first: bool,
) -> None:
    fence, capability = _fence(QualificationFence)
    grant = await fence.begin(capability, uuid4(), "worker")
    assert isinstance(grant, ClaimGrant)

    async with fence.hold_candidate("run-m1", 0):
        release = fence.release(grant, "router-a", PreparedKind.DEFINITION)
        terminal = fence.terminal("run-m1", 0, "race")
        first, second = (terminal, release) if terminal_first else (release, terminal)
        tasks = asyncio.create_task(first), asyncio.create_task(second)
        await asyncio.sleep(0)
        assert not any(task.done() for task in tasks)
    results = await asyncio.gather(*tasks)
    released = results[1] if terminal_first else results[0]
    rows = fence.rows("run-m1", 0)
    assert_authority_order(rows)
    operations = [row.operation for row in rows if row.operation in {"release", "terminal"}]
    if not terminal_first:
        assert isinstance(released, VerifiedInput)
        assert operations == ["release", "terminal"]
    else:
        assert_zero_byte_refusal(released, RefusalClass.TERMINAL)
        assert operations == ["terminal", "release"]


@pytest.mark.parametrize(
    ("refusal", "expected"),
    [
        (RefusalClass.SUPERSEDED, ChildDisposition.STEP_ASIDE),
        (RefusalClass.TERMINAL, ChildDisposition.STEP_ASIDE),
        (RefusalClass.EXPIRED, ChildDisposition.FAIL_CLOSED),
        (RefusalClass.REVOKED, ChildDisposition.FAIL_CLOSED),
        (RefusalClass.UNAVAILABLE, ChildDisposition.FAIL_CLOSED),
    ],
)
async def test_refusal_class_has_exact_zero_byte_child_disposition(
    refusal: RefusalClass, expected: ChildDisposition
) -> None:
    result = ClaimRefusal(refusal)
    assert_zero_byte_refusal(result, refusal)
    assert child_disposition(result) is expected
