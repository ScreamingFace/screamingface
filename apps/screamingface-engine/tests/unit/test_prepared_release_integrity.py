"""A release's integrity refusal: ``invalid`` comes last, after every fact a read must pass (C14).

FEATURE: Unit 6 prepared Router inputs. STORY: as a run reading a prepared input it is entitled
to, I learn that the held bytes are corrupt (``router_input_invalid``); as anyone else, I learn
only the refusal my own read earns.

INVARIANT: ``invalid`` answers only a read that is identical, live, current, unexpired, unrevoked,
readable and the slot's own group; any earlier failing fact wins and discloses nothing about the
bytes.
INVARIANT: a generation that is not readable (tombstoned, past its hold, no payload, not a
readable state) stays ``unavailable``: it is gone, not corrupt.
"""

from __future__ import annotations

import pytest

from screamingface_engine.runs.prepared_authority_rules import (
    Refusal,
    ReleaseFacts,
    release_refusal,
)


def _facts(**changes: bool) -> ReleaseFacts:
    base = {
        "open": True,
        "identical": True,
        "terminal": False,
        "lower": False,
        "expired": False,
        "revoked": False,
        "integral": True,
        "matches": True,
        "readable": True,
    }
    base.update(changes)
    return ReleaseFacts(**base)


def test_the_integrity_refusal_is_its_own_value() -> None:
    assert Refusal.INVALID.value == "invalid"
    assert Refusal("invalid") is Refusal.INVALID


def test_only_bytes_that_are_not_whole_refuse_invalid() -> None:
    assert release_refusal(_facts(integral=False)) is Refusal.INVALID


def test_a_read_with_every_fact_whole_and_readable_is_granted() -> None:
    assert release_refusal(_facts()) is None


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        pytest.param({"open": False}, Refusal.UNAVAILABLE, id="closed"),
        pytest.param({"identical": False}, Refusal.UNAVAILABLE, id="foreign-grant"),
        pytest.param({"terminal": True}, Refusal.TERMINAL, id="terminal"),
        pytest.param({"lower": True}, Refusal.SUPERSEDED, id="superseded"),
        pytest.param({"expired": True}, Refusal.EXPIRED, id="expired"),
        pytest.param({"revoked": True}, Refusal.REVOKED, id="revoked"),
        pytest.param({"readable": False}, Refusal.UNAVAILABLE, id="unreadable"),
        pytest.param({"matches": False}, Refusal.UNAVAILABLE, id="not-the-group"),
    ],
)
def test_every_earlier_fact_outranks_corrupt_bytes(
    changes: dict[str, bool], expected: Refusal
) -> None:
    # WHY corrupt in every row: the read that fails an earlier fact must not learn of it.
    assert release_refusal(_facts(integral=False, **changes)) is expected


def test_an_unreadable_generation_is_unavailable_whatever_its_bytes() -> None:
    assert release_refusal(_facts(readable=False)) is Refusal.UNAVAILABLE
    assert release_refusal(_facts(readable=False, integral=False)) is Refusal.UNAVAILABLE


def test_a_release_built_without_the_readable_fact_keeps_the_x5_table() -> None:
    # WHY: the X5 table's callers name eight facts; ``readable`` defaults to a readable
    # generation, so their order is unchanged and ``integral`` alone still decides last.
    facts = ReleaseFacts(
        open=True,
        identical=True,
        terminal=False,
        lower=False,
        expired=False,
        revoked=False,
        integral=False,
        matches=True,
    )
    assert facts.readable is True
    assert release_refusal(facts) is Refusal.INVALID
