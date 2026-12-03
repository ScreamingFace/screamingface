"""FEATURE: C14 X5 M1 oracles reject unsafe authority histories, not just model outputs."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from x5_fence import (
    AcceptedInput,
    BeginEvent,
    CapabilityBase,
    ClaimGrant,
    ManualClock,
    PreparedKind,
)
from x5_fence_controls import QualificationFence
from x5_ledger import DecisionRow
from x5_oracles import (
    ClaimRefusal,
    RefusalClass,
    assert_authority_order,
    assert_zero_byte_refusal,
)

RUN = "run-oracle"
NOW = datetime(2026, 12, 1, tzinfo=UTC)
KEYS = {"key-1": b"oracle-key", "key-2": b"rotated-key"}
JournalHook = Callable[[BeginEvent], Awaitable[None]]


def _fence(journal_hook: JournalHook) -> tuple[QualificationFence, CapabilityBase]:
    fence = QualificationFence(KEYS, ManualClock(NOW), journal_hook=journal_hook)
    capability = fence.admit(
        run_id=RUN,
        candidate=0,
        accepted=(AcceptedInput("router-a", PreparedKind.DEFINITION, "gen-a", "sha-a", b"alpha"),),
        cutoff=NOW + timedelta(hours=1),
        incarnation="inc-1",
        key_id="key-1",
    )
    return fence, capability


def _row(
    op_seq: int,
    operation: str,
    decision: str,
    epoch: int | None,
    current: int,
) -> DecisionRow:
    return DecisionRow(
        RUN,
        0,
        op_seq,
        operation,
        decision,
        epoch,
        current,
        uuid4(),
        NOW,
        "inc-1",
        "key-1",
    )


def test_authority_order_accepts_current_grants_and_terminal_refusals() -> None:
    rows = (
        _row(1, "begin_mint", "granted", 1, 1),
        _row(2, "begin_confirm", "granted", 1, 1),
        _row(3, "release", "granted", 1, 1),
        _row(4, "terminal", "terminal", 1, 1),
        _row(5, "release", "terminal", 1, 1),
    )

    assert_authority_order(rows)


@pytest.mark.parametrize(
    "rows",
    [
        (_row(1, "begin_mint", "granted", 1, 1), _row(1, "begin_confirm", "granted", 1, 1)),
        (_row(1, "begin_confirm", "granted", 1, 2),),
        (_row(1, "terminal", "terminal", 1, 1), _row(2, "release", "granted", 1, 1)),
        (
            _row(1, "begin_mint", "granted", 1, 1),
            _row(2, "begin_mint", "granted", 2, 2),
            _row(3, "release", "granted", 1, 1),
        ),
        (
            _row(1, "terminal", "terminal", 1, 1),
            _row(2, "begin_confirm", "granted", 1, 1),
        ),
        (
            _row(1, "terminal", "terminal", 0, 0),
            _row(2, "begin_mint", "granted", 1, 1),
        ),
        (replace(_row(1, "begin_mint", "granted", 1, 1), authority_time=NOW.replace(tzinfo=None)),),
        (replace(_row(1, "begin_mint", "granted", 1, 1), key_id=""),),
        (replace(_row(1, "begin_retry", "granted", 1, 1), decision="pending"),),
    ],
    ids=[
        "duplicate-sequence",
        "stale-confirmation",
        "release-after-terminal",
        "release-below-prior-mint",
        "confirmation-after-terminal",
        "mint-after-terminal",
        "naive-authority-time",
        "empty-key-id",
        "decision-outside-vocabulary",
    ],
)
def test_authority_order_rejects_unsafe_history(rows: tuple[DecisionRow, ...]) -> None:
    with pytest.raises(AssertionError):
        assert_authority_order(rows)


def test_refusal_oracle_requires_exact_class_and_zero_bytes() -> None:
    assert_zero_byte_refusal(ClaimRefusal(RefusalClass.SUPERSEDED), RefusalClass.SUPERSEDED)

    with pytest.raises(AssertionError):
        assert_zero_byte_refusal(
            ClaimRefusal(RefusalClass.SUPERSEDED, bytes_released=1),
            RefusalClass.SUPERSEDED,
        )


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("terminal", RefusalClass.TERMINAL),
        ("cutoff", RefusalClass.EXPIRED),
        ("revoked", RefusalClass.REVOKED),
        ("incarnation", RefusalClass.UNAVAILABLE),
        ("key", RefusalClass.UNAVAILABLE),
    ],
)
@pytest.mark.asyncio
async def test_confirmation_independently_rechecks_authority(
    change: str, expected: RefusalClass
) -> None:
    holder: dict[str, QualificationFence] = {}

    async def mutate(event: BeginEvent) -> None:
        fence = holder["fence"]
        if change == "terminal":
            await fence.terminal(event.run_id, event.candidate, "during-confirm")
        elif change == "cutoff":
            fence.clock.now = NOW + timedelta(hours=1)
        elif change == "revoked":
            await fence.revoke(event.run_id, event.candidate, "router-a", PreparedKind.DEFINITION)
        elif change == "incarnation":
            await fence.rotate_authority(
                event.run_id, event.candidate, incarnation="inc-2", key_id="key-1"
            )
        else:
            await fence.rotate_authority(
                event.run_id, event.candidate, incarnation="inc-1", key_id="key-2"
            )

    fence, capability = _fence(mutate)
    holder["fence"] = fence
    assert_zero_byte_refusal(await fence.begin(capability, uuid4(), "worker"), expected)


@pytest.mark.asyncio
async def test_begin_priority_pairs_follow_frozen_order() -> None:
    async def journal_ok(event: BeginEvent) -> None:
        del event

    fence, capability = _fence(journal_ok)
    old_id = uuid4()
    assert isinstance(await fence.begin(capability, old_id, "old"), ClaimGrant)
    assert isinstance(await fence.begin(capability, uuid4(), "new"), ClaimGrant)
    fence.clock.now = NOW + timedelta(hours=2)
    await fence.revoke(RUN, 0, "router-a", PreparedKind.DEFINITION)
    assert_zero_byte_refusal(await fence.begin(capability, old_id, "old"), RefusalClass.SUPERSEDED)

    terminal, terminal_capability = _fence(journal_ok)
    terminal.clock.now = NOW + timedelta(hours=2)
    await terminal.revoke(RUN, 0, "router-a", PreparedKind.DEFINITION)
    await terminal.terminal(RUN, 0, "done")
    assert_zero_byte_refusal(
        await terminal.begin(terminal_capability, uuid4(), "worker"), RefusalClass.TERMINAL
    )

    unavailable, unavailable_capability = _fence(journal_ok)
    changed = unavailable.resigned_capability(unavailable_capability, accepted_ref="wrong")
    assert_zero_byte_refusal(
        await unavailable.begin(changed, uuid4(), "worker"), RefusalClass.UNAVAILABLE
    )
    rows = unavailable.rows(RUN, 0)
    assert rows[-1].operation == "begin_mint"
    assert_authority_order(rows)
