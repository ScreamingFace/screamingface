"""One App's share of unused-topic marker work (Unit 6, C14 gate 3).

FEATURE: Unit 6 prepared Router inputs. A stop that needs a new marker holds a slot for its
transaction: at most 2 per verified caller, and never more than the Runs pool less its reserved
fifth, so stops of admitted and of live ordinary work always find a connection.
INVARIANT: a refused slot is `MarkerRefused` with ``Retry-After`` 30 (one transaction's bound), and
a released slot is free again whatever its block raised.
"""

from __future__ import annotations

import pytest

from screamingface_engine.runs.prepared_marker_budget import (
    BUSY_RETRY_AFTER_S,
    GLOBAL_MARKERS,
    IN_FLIGHT_PER_CALLER,
    MARKER_GRACE,
    SWEEP_LAG,
    MarkerBudget,
    MarkerRefused,
    marker_share,
)


def test_the_qualified_values() -> None:
    assert MARKER_GRACE.total_seconds() == 3600
    assert SWEEP_LAG.total_seconds() == 3600
    assert (GLOBAL_MARKERS, IN_FLIGHT_PER_CALLER, BUSY_RETRY_AFTER_S) == (4096, 2, 30)


@pytest.mark.parametrize(
    ("pool", "share"), [(5, 4), (20, 16), (15, 12), (10, 8), (6, 4), (1, 0), (0, 0)]
)
def test_marker_work_never_takes_the_reserved_fifth_rounded_up(pool: int, share: int) -> None:
    assert marker_share(pool) == share


def test_a_third_transaction_of_one_caller_is_refused_and_another_caller_is_not() -> None:
    budget = MarkerBudget(20)
    with budget.slot("a"), budget.slot("a"):
        with pytest.raises(MarkerRefused) as third, budget.slot("a"):
            pass
        with budget.slot("b"):
            pass

    assert third.value.retry_after_s == BUSY_RETRY_AFTER_S
    with budget.slot("a"), budget.slot("a"):
        pass


@pytest.mark.parametrize(("pool", "share"), [(5, 4), (20, 16)])
def test_marker_work_holds_at_most_the_unreserved_share(pool: int, share: int) -> None:
    budget = MarkerBudget(pool)
    callers = [f"caller-{n}" for n in range(share)]
    with _held(budget, callers):
        with pytest.raises(MarkerRefused) as over, budget.slot("one-more"):
            pass
    assert over.value.retry_after_s == BUSY_RETRY_AFTER_S
    with budget.slot("one-more"):
        pass


def test_a_slot_whose_block_raises_is_released() -> None:
    budget = MarkerBudget(5)
    for _ in range(3):
        with pytest.raises(TimeoutError), budget.slot("a"):
            raise TimeoutError
    with budget.slot("a"), budget.slot("a"):
        pass


def test_the_global_cap_is_the_budgets_own() -> None:
    assert MarkerBudget(5).cap == GLOBAL_MARKERS
    assert MarkerBudget(5, cap=3).cap == 3


class _held:
    """Hold one slot per caller for the block."""

    def __init__(self, budget: MarkerBudget, callers: list[str]) -> None:
        self._slots = [budget.slot(caller) for caller in callers]

    def __enter__(self) -> None:
        for slot in self._slots:
            slot.__enter__()

    def __exit__(self, *exc: object) -> None:
        for slot in reversed(self._slots):
            slot.__exit__(None, None, None)
