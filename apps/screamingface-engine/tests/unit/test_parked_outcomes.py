"""Which outcome is written next, when one is tried again, and when it is given up (spec R4).

INVARIANT: how long an outcome waits behind others never counts against it: its limit starts at its
own first failed write, and it is read only right after a failure.
"""

from __future__ import annotations

import pytest

from screamingface_engine.candidate_outcomes import CandidateOutcome, OutcomeDelivery
from screamingface_engine.runs.parked_outcomes import Parked, ParkedOutcomes

RETRY_S = 5.0
HANG_S = 10.0


class _Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> _Clock:
    return _Clock()


@pytest.fixture
def parked(clock: _Clock) -> ParkedOutcomes:
    return ParkedOutcomes(retry_s=RETRY_S, max_age_s=60.0, clock=clock)


async def _nothing() -> None:
    return None


def _delivery(topic: str, key: str = "") -> OutcomeDelivery:
    return OutcomeDelivery(topic, CandidateOutcome("succeeded"), _nothing, key=key)


def _next(parked: ParkedOutcomes) -> Parked:
    entry = parked.next()
    assert entry is not None
    return entry


def test_a_failed_outcome_waits_its_delay_and_only_its_own_topic_waits_with_it(
    parked: ParkedOutcomes, clock: _Clock
) -> None:
    for topic, key in (("a", "a1"), ("a", "a2"), ("b", "b1")):
        parked.add(_delivery(topic, key))
    first = _next(parked)
    assert first.delivery.key == "a1"
    assert not parked.failed(first)

    other = _next(parked)
    assert other.delivery.key == "b1"
    parked.remove(other)
    assert parked.next() is None
    assert parked.due_in() == RETRY_S

    clock.now += RETRY_S
    assert _next(parked) is first
    parked.remove(first)
    assert _next(parked).delivery.key == "a2"


def test_an_outcome_due_again_goes_before_one_that_came_after(
    parked: ParkedOutcomes, clock: _Clock
) -> None:
    """INVARIANT: a steady flow of new outcomes never starves one that failed."""
    parked.add(_delivery("a"))
    failed = _next(parked)
    parked.failed(failed)
    clock.now += RETRY_S + 1
    parked.add(_delivery("b"))

    assert _next(parked) is failed


@pytest.mark.parametrize("apart_s", [0.0, 1.0, 2.25])
def test_each_topic_that_failed_waits_its_own_delay_and_the_first_to_fail_goes_first(
    parked: ParkedOutcomes, clock: _Clock, apart_s: float
) -> None:
    """INVARIANT: no topic is tried again sooner because another one is due."""
    began = clock.now
    for topic in ("a", "b", "c"):
        parked.add(_delivery(topic))
        parked.failed(_next(parked))
        clock.now += apart_s

    again = []
    for n in range(3):
        clock.now = began + n * apart_s + RETRY_S - 0.25
        assert parked.next() is None
        clock.now += 0.25
        entry = _next(parked)
        again.append(entry.delivery.topic)
        parked.remove(entry)

    assert again == ["a", "b", "c"]


def test_a_topic_that_fails_just_before_another_is_due_still_waits_its_delay(
    parked: ParkedOutcomes, clock: _Clock
) -> None:
    parked.add(_delivery("a"))
    parked.failed(_next(parked))
    clock.now += RETRY_S - 0.125
    parked.add(_delivery("b"))
    late = _next(parked)
    parked.failed(late)

    clock.now += 0.125
    parked.remove(_next(parked))
    assert parked.next() is None
    assert parked.due_in() == RETRY_S - 0.125
    clock.now += RETRY_S - 0.125
    assert _next(parked) is late


def test_eight_topics_whose_writes_hang_all_get_a_second_try(
    parked: ParkedOutcomes, clock: _Clock
) -> None:
    """More hung topics than fit in the limit: the last first fails 80 s after it came."""
    for n in range(8):
        parked.add(_delivery(f"t{n}"))
    tries: list[str] = []
    for _ in range(16):
        entry = _next(parked)
        tries.append(entry.delivery.topic)
        clock.now += HANG_S
        given_up = parked.failed(entry)
        assert given_up == (len(tries) > 8), "one failure is never enough"

    assert sorted(tries[:8]) == sorted(tries[8:]) == [f"t{n}" for n in range(8)]


def test_one_failure_of_a_very_long_write_is_not_the_limit(
    parked: ParkedOutcomes, clock: _Clock
) -> None:
    parked.add(_delivery("a"))
    entry = _next(parked)
    clock.now += 119

    assert not parked.failed(entry)


def test_an_outcome_is_given_up_after_its_tries_and_the_next_of_its_topic_is_ready(
    parked: ParkedOutcomes, clock: _Clock
) -> None:
    parked.add(_delivery("a", "a1"))
    parked.add(_delivery("a", "a2"))
    given_up = []
    for _ in range(12):
        entry = _next(parked)
        given_up.append(parked.failed(entry))
        clock.now += RETRY_S - 0.5
        if not given_up[-1]:
            clock.now += 0.5

    assert given_up == [False] * 11 + [True]
    assert _next(parked).delivery.key == "a2"
    assert _next(parked).tries == 0
    assert len(parked) == 1


def test_the_wait_behind_a_head_given_up_for_its_age_is_not_the_next_ones_age(
    parked: ParkedOutcomes, clock: _Clock
) -> None:
    parked.add(_delivery("a", "a1"))
    parked.add(_delivery("a", "a2"))
    head = _next(parked)
    assert not parked.failed(head)
    clock.now += 60
    assert _next(parked) is head
    assert parked.failed(head)

    follower = _next(parked)
    assert follower.delivery.key == "a2"
    assert not parked.failed(follower)
    clock.now += 60
    assert parked.failed(_next(parked))
    assert len(parked) == 0


def test_an_outcome_delivered_again_keeps_its_place_and_its_tries(
    parked: ParkedOutcomes, clock: _Clock
) -> None:
    parked.add(_delivery("a", "same"))
    entry = _next(parked)
    parked.failed(entry)
    again = _delivery("a", "same")
    parked.add(again)

    assert len(parked) == 1
    assert entry.delivery is again
    assert (entry.tries, parked.next()) == (1, None)


def test_deliveries_that_name_no_key_are_never_taken_for_one_another(
    parked: ParkedOutcomes,
) -> None:
    parked.add(_delivery("a"))
    parked.add(_delivery("a"))

    assert len(parked) == 2


def test_nothing_parked_has_no_next_try(parked: ParkedOutcomes) -> None:
    assert parked.next() is None
    assert parked.due_in() is None
