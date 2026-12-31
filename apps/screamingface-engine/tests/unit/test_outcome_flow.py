"""When a pull of the outcome stream has gone dead, and only then (OME-1785, E5 P1 spec R4).

FEATURE: first-class Runs. Outcomes wait on the broker while the App's pull never returns them.
INVARIANT: only a pull that is bound, holds nothing and is not paused is called dead. A writer
waiting for its database holds deliveries, and a new pull would hand them out a second time.
"""

from __future__ import annotations

import pytest

from screamingface_engine.outcome_flow import OutcomeBacklog, OutcomeFlow

ACK_WAIT_S = 30.0
PENDING = OutcomeBacklog(pending=1, delivered=5, ack_floor=5)
ORPHANED = OutcomeBacklog(ack_pending=2, delivered=5, ack_floor=3)
EMPTY = OutcomeBacklog(delivered=5, ack_floor=5)


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> _Clock:
    return _Clock()


@pytest.fixture
def flow(clock: _Clock) -> OutcomeFlow:
    """A pull that is bound and has already waited out one empty window."""
    flow = OutcomeFlow(ack_wait_s=ACK_WAIT_S, clock=clock)
    flow.binding()
    flow.bound()
    flow.fetched([])
    clock.now += 15
    return flow


def _probe(flow: OutcomeFlow, clock: _Clock, backlog: OutcomeBacklog, *, after: float = 5) -> None:
    flow.probed(backlog, clock.now)
    clock.now += after


def test_an_outcome_left_waiting_across_two_probes_is_a_dead_pull(
    flow: OutcomeFlow, clock: _Clock
) -> None:
    _probe(flow, clock, PENDING)
    assert not flow.rebind_wanted

    _probe(flow, clock, PENDING)

    assert flow.rebind_wanted
    assert flow.wedged


def test_a_pull_that_still_delivers_is_alive(flow: OutcomeFlow, clock: _Clock) -> None:
    for delivered in range(5, 25):
        _probe(flow, clock, OutcomeBacklog(pending=9, delivered=delivered, ack_floor=5))

    assert not flow.rebind_wanted
    assert not flow.wedged


def test_a_quiet_stream_is_never_a_dead_pull(flow: OutcomeFlow, clock: _Clock) -> None:
    for _ in range(1000):
        _probe(flow, clock, EMPTY)

    assert not flow.rebind_wanted


@pytest.mark.parametrize("backlog", [PENDING, ORPHANED])
def test_a_writer_that_holds_deliveries_keeps_its_pull(
    flow: OutcomeFlow, clock: _Clock, backlog: OutcomeBacklog
) -> None:
    flow.fetched(["reply-1", "reply-2"])
    flow.settled("reply-1")
    assert flow.held == 1

    for _ in range(20):
        _probe(flow, clock, backlog)

    assert not flow.rebind_wanted
    assert not flow.wedged


def test_a_paused_writer_keeps_its_pull(flow: OutcomeFlow, clock: _Clock) -> None:
    flow.pause(True)

    for _ in range(20):
        _probe(flow, clock, PENDING)

    assert not flow.rebind_wanted


def test_a_pull_that_just_delivered_gets_a_whole_empty_window_first(
    flow: OutcomeFlow, clock: _Clock
) -> None:
    flow.fetched(["reply-1"])
    flow.settled("reply-1")

    for _ in range(4):  # 0, 5, 10 s: too soon; 15 s: the first probe that counts
        _probe(flow, clock, PENDING)
    assert not flow.rebind_wanted

    _probe(flow, clock, PENDING)
    assert flow.rebind_wanted


def test_unacked_outcomes_get_the_brokers_own_redelivery_time_first(
    flow: OutcomeFlow, clock: _Clock
) -> None:
    started = clock.now
    while not flow.rebind_wanted:
        _probe(flow, clock, ORPHANED)
        assert clock.now - started <= ACK_WAIT_S + 5

    assert clock.now - started >= ACK_WAIT_S


def test_the_brokers_redelivery_time_is_never_cut_short(clock: _Clock) -> None:
    """INVARIANT: no new pull before a whole `ack_wait`, though probes come a little apart."""
    flow = OutcomeFlow(ack_wait_s=ACK_WAIT_S, clock=clock)
    flow.binding()
    flow.bound()
    flow.fetched([])
    clock.now += 15.25
    _probe(flow, clock, ORPHANED, after=4.75)
    for _ in range(5):
        _probe(flow, clock, ORPHANED)
    _probe(flow, clock, ORPHANED)  # 29.75 s after the first
    assert not flow.rebind_wanted

    _probe(flow, clock, ORPHANED)
    assert flow.rebind_wanted


def test_a_pull_is_given_its_whole_empty_window(clock: _Clock) -> None:
    flow = OutcomeFlow(ack_wait_s=ACK_WAIT_S, clock=clock)
    flow.binding()
    flow.bound()
    flow.fetched([])
    clock.now += 14.9
    _probe(flow, clock, PENDING, after=5)
    _probe(flow, clock, PENDING)
    assert not flow.rebind_wanted

    _probe(flow, clock, PENDING)
    assert flow.rebind_wanted


def test_a_message_that_arrives_late_starts_its_own_clock(flow: OutcomeFlow, clock: _Clock) -> None:
    """Two probes that saw an unacked outcome say nothing about one published after them."""
    _probe(flow, clock, ORPHANED)
    _probe(flow, clock, ORPHANED)
    both = OutcomeBacklog(pending=1, ack_pending=2, delivered=5, ack_floor=3)

    _probe(flow, clock, both)
    assert not flow.rebind_wanted

    _probe(flow, clock, both)
    assert flow.rebind_wanted


def test_a_failed_probe_between_two_equal_ones_proves_nothing(
    flow: OutcomeFlow, clock: _Clock
) -> None:
    """The link was down in between, so no pull could have delivered."""
    _probe(flow, clock, PENDING)
    flow.probe_failed(clock.now, linked=False)
    clock.now += 5

    _probe(flow, clock, PENDING)

    assert not flow.rebind_wanted


def test_a_missing_consumer_is_bound_again_at_once(flow: OutcomeFlow, clock: _Clock) -> None:
    flow.probe_failed(clock.now, missing=True)

    assert flow.rebind_wanted


def test_a_missing_consumer_waits_for_what_the_writer_holds(
    flow: OutcomeFlow, clock: _Clock
) -> None:
    flow.fetched(["reply-1"])
    flow.probe_failed(clock.now, missing=True)
    assert not flow.rebind_wanted

    flow.settled("reply-1")
    flow.probe_failed(clock.now, missing=True)
    assert flow.rebind_wanted


def test_probes_that_time_out_on_a_live_link_bind_again_a_dropped_link_does_not(
    flow: OutcomeFlow, clock: _Clock
) -> None:
    """While the link is down nats-py is already restoring the subscription."""
    for _ in range(10):
        flow.probe_failed(clock.now, linked=False)
    assert not flow.rebind_wanted

    flow.probe_failed(clock.now)
    assert not flow.rebind_wanted
    flow.probe_failed(clock.now)
    assert flow.rebind_wanted
    assert flow.probe_errors == 12


def test_a_failing_probe_dates_from_the_first_failure_until_one_succeeds(
    flow: OutcomeFlow, clock: _Clock
) -> None:
    first = clock.now
    flow.probe_failed(clock.now)
    clock.now += 5
    flow.probe_failed(clock.now)
    assert flow.failing_since == first

    _probe(flow, clock, EMPTY)
    assert flow.failing_since is None


def test_a_new_pull_starts_over(flow: OutcomeFlow, clock: _Clock) -> None:
    """Zero tight loop: a pull that is dead for good is bound again once per window."""
    _probe(flow, clock, PENDING)
    _probe(flow, clock, PENDING)

    flow.bound()

    assert not flow.rebind_wanted
    assert flow.wedged, "nothing was delivered yet, so the stall still stands"
    for _ in range(4):
        _probe(flow, clock, PENDING)
    assert not flow.rebind_wanted


def test_a_delivery_ends_the_stall(flow: OutcomeFlow, clock: _Clock) -> None:
    _probe(flow, clock, PENDING)
    _probe(flow, clock, PENDING)

    flow.fetched(["reply-1"])

    assert not flow.wedged
    assert not flow.rebind_wanted


def test_an_ended_consumer_holds_nothing_and_a_late_ack_changes_nothing(
    flow: OutcomeFlow, clock: _Clock
) -> None:
    flow.fetched(["reply-1", "reply-2"])

    flow.released()
    flow.settled("reply-1")

    assert flow.held == 0
    assert flow.unbound_since == clock.now
    _probe(flow, clock, PENDING)
    _probe(flow, clock, PENDING)
    assert not flow.rebind_wanted, "no pull is bound, so there is none to bind again"


def test_a_pull_counts_as_working_only_after_its_first_whole_fetch(clock: _Clock) -> None:
    flow = OutcomeFlow(ack_wait_s=ACK_WAIT_S, clock=clock)
    flow.binding()
    started = clock.now
    clock.now += 7

    flow.binding()
    flow.bound()
    assert flow.unbound_since == started

    flow.fetched([])
    assert flow.unbound_since is None


def test_a_dead_pull_is_found_once_the_writer_holds_nothing_and_pulls_again(
    flow: OutcomeFlow, clock: _Clock
) -> None:
    """What waited while the writer was busy counts from the first probe after, not before."""
    flow.fetched(["reply-1"])
    flow.pause(True)
    for _ in range(4):
        _probe(flow, clock, PENDING)
    flow.settled("reply-1")
    flow.pause(False)

    _probe(flow, clock, PENDING)
    assert not flow.rebind_wanted
    _probe(flow, clock, PENDING)
    assert flow.rebind_wanted
