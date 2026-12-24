"""The claim fence's decisions, as pure functions of the rows a transaction locked (C14, Unit 6).

FEATURE: Unit 6 prepared Router inputs. STORY: as the Engine App, I decide a begin, a confirm and
a release from the locked fence, admission and grant rows alone, with the precedence the C14 X5
claim-fault qualification proved, so a stale, stopped, expired or revoked claim never reads.

INVARIANT: a presented grant that is not the recorded grant learns nothing: identity comes first.
INVARIANT: terminal and superseded outrank expiry and revocation (X5 precedence).
INVARIANT: a confirm whose begin record changed, or vanished, writes no grant state.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from screamingface_engine.runs.prepared_authority_rules import (
    BeginFacts,
    Refusal,
    ReleaseFacts,
    begin_refusal,
    confirm_outcome,
    record_current,
    release_refusal,
    terminal_state,
)

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
CUTOFF = NOW + timedelta(hours=1)
INCARNATION = UUID("00000000-0000-4000-8000-0000000000a1")
CLAIM = UUID("00000000-0000-4000-8000-0000000000c1")


def _row(**changes: Any) -> dict[str, Any]:
    """A locked GET authority row: open, live, epoch 1 held by ``CLAIM``."""
    row: dict[str, Any] = {
        "admission_kind": "get",
        "t_read": CUTOFF,
        "current_epoch": 1,
        "current_claim_id": CLAIM,
        "authority_incarnation": INCARNATION,
        "authority_key_id": "key-1",
        "terminal_at": None,
        "admission_terminal_kind": None,
        "admission_terminal_at": None,
    }
    row.update(changes)
    return row


def _record(**changes: Any) -> dict[str, Any]:
    """The claim's recorded grant: active at epoch 1, same identity as `_facts`."""
    record: dict[str, Any] = {
        "claim_id": CLAIM,
        "worker": "worker-a",
        "capability_fingerprint": "fp",
        "granted_epoch": 1,
        "incarnation": INCARNATION,
        "key_id": "key-1",
        "cutoff": CUTOFF,
        "state": "active",
        "journaled_at": None,
        "confirmed_at": NOW,
    }
    record.update(changes)
    return record


def _facts(**changes: Any) -> BeginFacts:
    base: dict[str, Any] = {
        "worker": "worker-a",
        "fingerprint": "fp",
        "current": _row(),
        "record": None,
        "now": NOW,
        "revoked": False,
    }
    base.update(changes)
    return BeginFacts(**base)


# --- terminal_state and record_current ---------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "terminal"),
    [
        ({}, False),
        ({"terminal_at": NOW}, True),
        ({"admission_terminal_kind": "stopped"}, True),
        ({"admission_terminal_at": NOW}, True),
    ],
)
def test_a_get_is_terminal_once_its_fence_or_admission_ended(
    changes: dict[str, Any], *, terminal: bool
) -> None:
    assert terminal_state(_row(**changes)) is terminal


@pytest.mark.parametrize(
    ("changes", "terminal"),
    [
        ({"candidate_state": "running"}, False),
        ({"candidate_state": "pending"}, False),
        ({"candidate_state": "scheduled"}, False),
        ({"candidate_state": "succeeded"}, True),
        ({"candidate_state": "running", "canceled": True}, True),
        ({"candidate_state": "running", "stopped_by": "owner"}, True),
        ({"candidate_state": "running", "terminal_at": NOW}, True),
    ],
)
def test_a_run_slot_is_terminal_once_its_candidate_or_run_ended(
    changes: dict[str, Any], *, terminal: bool
) -> None:
    row = _row(**{"admission_kind": "run", "canceled": False, "stopped_by": None, **changes})

    assert terminal_state(row) is terminal


@pytest.mark.parametrize(
    ("record", "row", "current"),
    [
        (_record(), _row(), True),
        (_record(granted_epoch=0), _row(), True),
        (_record(granted_epoch=2), _row(), False),
        (_record(claim_id=UUID(int=9)), _row(), False),
        (_record(), _row(authority_incarnation=UUID(int=8)), False),
        (_record(), _row(authority_key_id="key-2"), False),
        (_record(claim_id="not-a-uuid"), _row(), False),
    ],
)
def test_a_record_is_current_only_at_the_fence_claim_epoch_and_pair(
    record: dict[str, Any], row: dict[str, Any], *, current: bool
) -> None:
    assert record_current(record, row) is current


# --- begin -------------------------------------------------------------------------------------


def test_a_first_begin_on_a_live_fence_is_granted() -> None:
    assert begin_refusal(_facts()) is None


def test_a_retried_begin_with_the_same_active_identity_is_granted() -> None:
    assert begin_refusal(_facts(record=_record())) is None


@pytest.mark.parametrize(
    "change",
    [
        {"worker": "worker-b"},
        {"capability_fingerprint": "other"},
        {"incarnation": UUID(int=7)},
        {"key_id": "key-2"},
        {"cutoff": CUTOFF + timedelta(seconds=1)},
    ],
)
def test_a_retried_begin_with_any_other_identity_is_unavailable_first(
    change: dict[str, Any],
) -> None:
    # WHY terminal and revoked too: identity outranks every lifecycle fact.
    facts = _facts(record=_record(**change), current=_row(terminal_at=NOW), revoked=True)

    assert begin_refusal(facts) is Refusal.UNAVAILABLE


def test_a_terminal_slot_refuses_begin_before_supersession_expiry_and_revocation() -> None:
    facts = _facts(
        record=_record(granted_epoch=1),
        current=_row(current_epoch=2, terminal_at=NOW),
        now=CUTOFF,
        revoked=True,
    )

    assert begin_refusal(facts) is Refusal.TERMINAL


def test_a_record_below_the_current_epoch_is_superseded_before_expiry() -> None:
    facts = _facts(record=_record(), current=_row(current_epoch=2), now=CUTOFF, revoked=True)

    assert begin_refusal(facts) is Refusal.SUPERSEDED


def test_a_begin_at_or_past_the_read_cutoff_is_expired_before_revocation() -> None:
    assert begin_refusal(_facts(now=CUTOFF, revoked=True)) is Refusal.EXPIRED
    assert begin_refusal(_facts(now=CUTOFF - timedelta(microseconds=1))) is None


def test_a_begin_with_a_revoked_binding_is_revoked() -> None:
    assert begin_refusal(_facts(revoked=True)) is Refusal.REVOKED


@pytest.mark.parametrize(
    "record",
    [
        _record(state="denied"),
        _record(state="superseded"),
        _record(granted_epoch=2),
        _record(claim_id=UUID(int=9)),
    ],
)
def test_a_retried_begin_whose_record_is_not_live_and_current_is_unavailable(
    record: dict[str, Any],
) -> None:
    assert begin_refusal(_facts(record=record)) is Refusal.UNAVAILABLE


def test_a_retried_begin_of_a_minted_record_is_granted() -> None:
    assert begin_refusal(_facts(record=_record(state="minted", confirmed_at=None))) is None


# --- confirm -----------------------------------------------------------------------------------


def test_a_confirm_of_an_unchanged_minted_record_activates_it_now() -> None:
    record = _record(state="minted", confirmed_at=None)

    assert confirm_outcome(_row(), record, dict(record), True, False, NOW) == (None, "active", NOW)


def test_a_confirm_keeps_an_existing_confirmation_stamp() -> None:
    earlier = NOW - timedelta(seconds=5)
    record = _record(confirmed_at=earlier)

    assert confirm_outcome(_row(), record, dict(record), True, False, NOW) == (
        None,
        "active",
        earlier,
    )


def test_a_confirm_whose_record_vanished_or_changed_writes_nothing() -> None:
    snapshot = _record(state="minted", confirmed_at=None)
    changed = _record(state="minted", confirmed_at=None, worker="worker-b")

    assert confirm_outcome(_row(), None, snapshot, True, False, NOW) == (
        Refusal.UNAVAILABLE,
        None,
        None,
    )
    assert confirm_outcome(_row(), changed, snapshot, True, False, NOW) == (
        Refusal.UNAVAILABLE,
        None,
        None,
    )


def test_a_confirm_ignores_only_lifecycle_columns_of_the_snapshot() -> None:
    snapshot = _record(state="minted", confirmed_at=None, journaled_at=None)
    record = _record(state="minted", confirmed_at=None, journaled_at=NOW)

    assert confirm_outcome(_row(), record, snapshot, True, False, NOW)[0] is None


@pytest.mark.parametrize(
    ("row", "now", "revoked", "pair", "expected", "state"),
    [
        (_row(terminal_at=NOW), NOW, False, True, Refusal.TERMINAL, "denied"),
        (_row(current_epoch=2), NOW, False, True, Refusal.SUPERSEDED, "superseded"),
        (_row(), CUTOFF, False, True, Refusal.EXPIRED, "denied"),
        (_row(), NOW, True, True, Refusal.REVOKED, "denied"),
        (_row(), NOW, False, False, Refusal.UNAVAILABLE, "denied"),
        (_row(current_claim_id=UUID(int=9)), NOW, False, True, Refusal.UNAVAILABLE, "denied"),
    ],
)
def test_a_refused_confirm_denies_or_supersedes_and_stamps_nothing_new(
    row: dict[str, Any],
    now: datetime,
    *,
    revoked: bool,
    pair: bool,
    expected: Refusal,
    state: str,
) -> None:
    record = _record(state="minted", confirmed_at=None)

    assert confirm_outcome(row, record, dict(record), pair, revoked, now) == (
        expected,
        state,
        None,
    )


# --- release -----------------------------------------------------------------------------------


def _release(**changes: bool) -> ReleaseFacts:
    base = {
        "open": True,
        "identical": True,
        "terminal": False,
        "lower": False,
        "expired": False,
        "revoked": False,
        "integral": True,
        "matches": True,
    }
    base.update(changes)
    return ReleaseFacts(**base)


def test_a_release_with_every_fact_in_order_is_granted() -> None:
    assert release_refusal(_release()) is None


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"open": False, "identical": False, "terminal": True}, Refusal.UNAVAILABLE),
        ({"identical": False, "terminal": True, "lower": True}, Refusal.UNAVAILABLE),
        ({"terminal": True, "lower": True, "expired": True}, Refusal.TERMINAL),
        ({"lower": True, "expired": True, "revoked": True}, Refusal.SUPERSEDED),
        ({"expired": True, "revoked": True, "integral": False}, Refusal.EXPIRED),
        ({"revoked": True, "integral": False}, Refusal.REVOKED),
        ({"integral": False, "matches": False}, Refusal.UNAVAILABLE),
        ({"matches": False}, Refusal.UNAVAILABLE),
    ],
)
def test_a_release_refusal_takes_the_first_failing_fact_in_x5_order(
    changes: dict[str, bool], expected: Refusal
) -> None:
    assert release_refusal(_release(**changes)) is expected
