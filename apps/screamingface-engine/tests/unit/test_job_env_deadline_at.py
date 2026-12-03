"""OME-2085 spec C3, C4: a detached Run's Candidate carries the Run's deadline as a per-run key.

FEATURE: a detached Run's Candidates end at the Run's deadline (OME-2085). The worker reads the
key with one total reader; a message without it keeps today's `JOB_DEADLINE_S`.
"""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from screamingface_engine import job_env

D = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def test_the_key_is_a_per_run_key_the_app_writes() -> None:
    assert job_env.JOB_DEADLINE_AT == "URL4_CLOUD_JOB_DEADLINE_AT"
    assert job_env.JOB_DEADLINE_AT in job_env.WRITTEN_BY_APP
    assert job_env.JOB_DEADLINE_AT not in job_env.DEPLOY_TIME
    assert job_env.MIN_DEADLINE_LEFT_S == 1


def test_no_deadline_renders_nothing() -> None:
    assert job_env.deadline_at_to_env(None) == {}


def test_a_deadline_renders_in_utc() -> None:
    plus_two = datetime(2026, 12, 10, 12, 0, tzinfo=timezone(timedelta(hours=2)))

    assert job_env.deadline_at_to_env(plus_two) == {
        job_env.JOB_DEADLINE_AT: "2026-12-10T10:00:00+00:00"
    }


def test_a_naive_deadline_is_refused_before_it_is_written() -> None:
    """INVARIANT: the App gives an aware time; a naive one fails here, before the publish."""
    with pytest.raises(ValueError, match="timezone-aware"):
        job_env.deadline_at_to_env(datetime(2026, 12, 10, 12, 0))


def test_the_reader_reads_the_rendered_value_back() -> None:
    assert job_env.deadline_at_from_env(job_env.deadline_at_to_env(D)) == D


def test_a_naive_value_reads_as_utc() -> None:
    env = {job_env.JOB_DEADLINE_AT: "2026-12-10T12:00:00"}

    assert job_env.deadline_at_from_env(env) == D


@pytest.mark.parametrize("raw", ["", "soon", "2026-13-40T00:00:00"])
def test_an_unreadable_value_reads_as_absent(raw: str) -> None:
    assert job_env.deadline_at_from_env({job_env.JOB_DEADLINE_AT: raw}) is None
    assert job_env.deadline_at_from_env({}) is None


def test_the_time_left_comes_from_the_deadline_first() -> None:
    env = {job_env.JOB_DEADLINE_AT: D.isoformat(), job_env.JOB_DEADLINE_S: "57600"}

    assert job_env.deadline_left_s(env, D - timedelta(hours=2)) == 7200.0
    assert job_env.deadline_left_s(env, D + timedelta(seconds=5)) == -5.0


def test_a_message_without_a_readable_deadline_has_no_time_left_to_report() -> None:
    """The run then keeps the `JOB_DEADLINE_S` of its message; the reader does not restate it."""
    assert job_env.deadline_left_s({}, D) is None
    assert job_env.deadline_left_s({job_env.JOB_DEADLINE_S: "57600"}, D) is None
    unreadable = {job_env.JOB_DEADLINE_AT: "soon", job_env.JOB_DEADLINE_S: "57600"}
    assert job_env.deadline_left_s(unreadable, D) is None


@pytest.mark.parametrize(
    ("left_s", "limit"),
    [(7200.0, 7200), (7199.2, 7200), (1.0, 1), (0.4, 1), (0.0, 1), (-30.0, 1)],
)
def test_a_child_gets_whole_seconds_rounded_up_and_never_less_than_the_floor(
    left_s: float, limit: int
) -> None:
    assert job_env.child_deadline_s(left_s) == limit
