"""The Run registry's settings (OME-1785, E5 P1 spec D2, R6, R7)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from screamingface_engine.config import Settings


def test_the_defaults_are_the_specs() -> None:
    settings = Settings()

    assert settings.database_url == ""
    assert settings.run_retention_s == 30 * 86_400
    assert settings.run_lost_after_s == 48 * 3600


def test_the_database_url_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("URL4_CLOUD_DATABASE_URL", "postgres://engine@db:5432/engine")

    assert Settings().database_url == "postgres://engine@db:5432/engine"


@pytest.mark.parametrize("field", ["run_retention_s", "run_lost_after_s"])
def test_a_non_positive_window_is_refused(field: str) -> None:
    with pytest.raises(ValidationError):
        Settings(**{field: 0})


@pytest.mark.parametrize("field", ["run_retention_s", "run_lost_after_s"])
@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_a_window_that_is_not_finite_is_refused(field: str, value: float) -> None:
    with pytest.raises(ValueError):
        Settings(**{field: value})


@pytest.mark.parametrize("lost_after", [1.0, 86_400.0])
def test_lost_after_within_the_streams_retention_is_refused(lost_after: float) -> None:
    # INVARIANT (spec R6): reconcile settles `lost` only once no outcome can still arrive.
    with pytest.raises(ValueError, match="run_lost_after_s"):
        Settings(run_lost_after_s=lost_after)


def test_the_run_queue_keeps_a_message_longer_than_the_longest_detached_run() -> None:
    """INVARIANT (OME-2085 C7): the broker deletes a held message at the queue's `max_age`."""
    settings = Settings()

    assert settings.run_queue_max_age_s == 8 * 86_400
    assert settings.run_queue_max_age_s > settings.run_detached_deadline_max_s


@pytest.mark.parametrize("max_age", [86_400.0, 7 * 86_400.0, 7 * 86_400.0 + 3599.0])
def test_a_run_queue_retention_within_the_longest_detached_run_is_refused(max_age: float) -> None:
    """The 1 h margin: a Candidate ends a short time after its Run's deadline (the driver's
    backstop, then the worker's teardown), and the broker reports a lost worker one `ack_wait`
    after that."""
    with pytest.raises(ValueError, match="run_queue_max_age_s"):
        Settings(run_queue_max_age_s=max_age)


def test_a_run_queue_retention_one_hour_past_the_longest_detached_run_is_accepted() -> None:
    settings = Settings(run_queue_max_age_s=7 * 86_400.0 + 3600.0)

    assert settings.run_queue_max_age_s == 7 * 86_400.0 + 3600.0


def test_a_longer_detached_deadline_needs_a_longer_run_queue() -> None:
    with pytest.raises(ValueError, match="run_queue_max_age_s"):
        Settings(run_detached_deadline_max_s=10 * 86_400)

    settings = Settings(run_detached_deadline_max_s=10 * 86_400, run_queue_max_age_s=11 * 86_400)
    assert settings.run_queue_max_age_s == 11 * 86_400


def test_lost_after_must_outlast_two_job_deadlines() -> None:
    """A queued run starts inside its start window (one job deadline) and then runs at most one
    job deadline, so reconcile waits longer than two (OME-2085 section 4.4)."""
    with pytest.raises(ValueError, match="run_lost_after_s"):
        Settings(job_deadline_s=86_400, events_max_age_s=90_000)

    # WHY 176_400: two job deadlines (172 800 s) plus the 1 h margin for the worker's teardown.
    with pytest.raises(ValueError, match="run_lost_after_s"):
        Settings(job_deadline_s=86_400, events_max_age_s=90_000, run_lost_after_s=176_400)

    settings = Settings(job_deadline_s=86_400, events_max_age_s=90_000, run_lost_after_s=176_401)
    assert settings.run_lost_after_s == 176_401


def test_lost_after_no_longer_follows_the_run_queue_retention() -> None:
    assert Settings(run_queue_max_age_s=30 * 86_400).run_lost_after_s == 48 * 3600
