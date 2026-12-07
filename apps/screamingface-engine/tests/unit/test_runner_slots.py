"""The runner slot reports: the wire codec and the App's in-memory table (OME-2133 spec D1, D3)."""

import json

import pytest

from screamingface_engine.runner_slots import (
    REPORT_EXPIRY_S,
    WARMUP_S,
    SlotCounts,
    SlotReport,
    SlotReportTable,
    decode_report,
    encode_report,
)
from screamingface_engine.subjects import SLOT_REPORT_SUBJECT_PREFIX, slot_report_subject_for


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _warm_table(clock: _Clock) -> SlotReportTable:
    table = SlotReportTable(clock=clock)
    table.started()
    clock.now += WARMUP_S
    return table


def test_the_subject_carries_the_runner_id() -> None:
    assert slot_report_subject_for("abc") == f"{SLOT_REPORT_SUBJECT_PREFIX}.abc"


@pytest.mark.parametrize(
    "report",
    [
        SlotReport("r1", busy=0, slots=4),
        SlotReport("r1", busy=4, slots=4, draining=True),
        SlotReport("r1", busy=0, slots=4, draining=True, gone=True),
    ],
)
def test_a_report_survives_the_wire(report: SlotReport) -> None:
    assert decode_report(slot_report_subject_for(report.runner_id), encode_report(report)) == report


def test_the_payload_does_not_repeat_the_runner_id() -> None:
    # INVARIANT: the id is in the subject only, so the two can never disagree.
    assert set(json.loads(encode_report(SlotReport("r1", busy=1, slots=4)))) == {
        "busy",
        "slots",
        "draining",
        "gone",
    }


def test_missing_flags_read_as_false() -> None:
    report = decode_report(slot_report_subject_for("r1"), b'{"busy": 2, "slots": 4}')

    assert report == SlotReport("r1", busy=2, slots=4, draining=False, gone=False)


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"not json",
        b"\xff\xfe",
        b"[1, 2]",
        b'{"slots": 4}',
        b'{"busy": 1}',
        b'{"busy": -1, "slots": 4}',
        b'{"busy": 1, "slots": -4}',
        b'{"busy": "1", "slots": 4}',
        b'{"busy": 1.5, "slots": 4}',
        b'{"busy": true, "slots": 4}',
        b'{"busy": 1, "slots": 4, "draining": "yes"}',
        b'{"busy": 1, "slots": 4, "gone": 1}',
    ],
)
def test_a_malformed_payload_reads_as_no_report(payload: bytes) -> None:
    assert decode_report(slot_report_subject_for("r1"), payload) is None


@pytest.mark.parametrize(
    "subject",
    [SLOT_REPORT_SUBJECT_PREFIX, f"{SLOT_REPORT_SUBJECT_PREFIX}.", "other.r1", "url4.runslots.a.b"],
)
def test_a_subject_without_one_runner_id_reads_as_no_report(subject: str) -> None:
    assert decode_report(subject, encode_report(SlotReport("r1", busy=1, slots=4))) is None


def test_a_table_that_never_started_gives_no_counts() -> None:
    table = SlotReportTable(clock=_Clock())
    table.record(SlotReport("r1", busy=4, slots=4))

    assert table.counts() is None


def test_the_warm_up_gives_no_counts() -> None:
    # INVARIANT (spec D3): for up to one report interval the table holds only a part of the
    # runners, and a partial sum would scale a loaded pool down.
    clock = _Clock()
    table = SlotReportTable(clock=clock)
    table.started()
    table.record(SlotReport("r1", busy=4, slots=4))

    clock.now += WARMUP_S - 0.001
    assert table.counts() is None

    clock.now += 0.001
    assert table.counts() == SlotCounts(
        live_busy=4, draining_busy=0, live_runners=1, draining_runners=0
    )


def test_a_warm_table_with_no_reports_gives_zero_counts() -> None:
    assert _warm_table(_Clock()).counts() == SlotCounts(0, 0, 0, 0)


def test_live_and_draining_runners_are_summed_apart() -> None:
    table = _warm_table(_Clock())
    table.record(SlotReport("a", busy=4, slots=4))
    table.record(SlotReport("b", busy=3, slots=4))
    table.record(SlotReport("c", busy=2, slots=4, draining=True))
    table.record(SlotReport("d", busy=1, slots=4, draining=True))

    assert table.counts() == SlotCounts(
        live_busy=7, draining_busy=3, live_runners=2, draining_runners=2
    )


def test_the_latest_report_of_a_runner_replaces_the_older_one() -> None:
    table = _warm_table(_Clock())
    table.record(SlotReport("a", busy=4, slots=4))
    table.record(SlotReport("a", busy=1, slots=4))

    assert table.counts() == SlotCounts(1, 0, 1, 0)


def test_a_runner_that_starts_to_drain_leaves_the_live_sum() -> None:
    table = _warm_table(_Clock())
    table.record(SlotReport("a", busy=3, slots=4))
    table.record(SlotReport("a", busy=3, slots=4, draining=True))

    assert table.counts() == SlotCounts(
        live_busy=0, draining_busy=3, live_runners=0, draining_runners=1
    )


def test_a_report_expires_after_the_expiry() -> None:
    clock = _Clock()
    table = _warm_table(clock)
    table.record(SlotReport("a", busy=4, slots=4))

    clock.now += REPORT_EXPIRY_S
    assert table.counts() == SlotCounts(4, 0, 1, 0)

    clock.now += 0.001
    assert table.counts() == SlotCounts(0, 0, 0, 0)


def test_a_refresh_renews_the_report() -> None:
    clock = _Clock()
    table = _warm_table(clock)
    table.record(SlotReport("a", busy=4, slots=4))
    clock.now += REPORT_EXPIRY_S - 1
    table.record(SlotReport("a", busy=4, slots=4))
    clock.now += REPORT_EXPIRY_S - 1

    assert table.counts() == SlotCounts(4, 0, 1, 0)


def test_a_gone_report_removes_the_runner_at_once() -> None:
    table = _warm_table(_Clock())
    table.record(SlotReport("a", busy=2, slots=4, draining=True))
    table.record(SlotReport("a", busy=0, slots=4, draining=True, gone=True))

    assert table.counts() == SlotCounts(0, 0, 0, 0)


def test_a_gone_report_of_an_unknown_runner_is_ignored() -> None:
    table = _warm_table(_Clock())
    table.record(SlotReport("never-seen", busy=0, slots=4, gone=True))

    assert table.counts() == SlotCounts(0, 0, 0, 0)


def test_a_lost_subscription_clears_the_table_and_restarts_the_warm_up() -> None:
    clock = _Clock()
    table = _warm_table(clock)
    table.record(SlotReport("a", busy=4, slots=4))

    table.stopped()
    assert table.counts() is None

    table.started()
    assert table.counts() is None
    clock.now += WARMUP_S
    # The old report is gone: a runner must report again after the subscription came back.
    assert table.counts() == SlotCounts(0, 0, 0, 0)


def test_the_expiry_covers_three_report_intervals() -> None:
    from screamingface_engine.runner_slots import REPORT_INTERVAL_S

    # INVARIANT (spec section 5): two lost reports in a row do not drop a runner.
    assert REPORT_EXPIRY_S >= 3 * REPORT_INTERVAL_S
    # INVARIANT (spec D3): the warm-up outlasts one report interval.
    assert WARMUP_S > REPORT_INTERVAL_S


def test_the_warm_up_covers_a_lost_first_report() -> None:
    from screamingface_engine.runner_slots import REPORT_INTERVAL_S

    # INVARIANT (spec D3): a runner whose first report after the subscribe is lost or late still
    # reports once more inside the warm-up.
    assert WARMUP_S > 2 * REPORT_INTERVAL_S
