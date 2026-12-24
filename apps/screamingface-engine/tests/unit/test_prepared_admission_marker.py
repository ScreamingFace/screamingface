"""The App's prepared-run marker routes a start to its begin, and authorizes nothing.

FEATURE: Unit 6 prepared Router inputs (C14). The App writes `URL4_PREPARED_ADMISSION` with a
prepared run's admission id onto its message; a worker that sees it asks the App for the run's
grant before any child exists.
INVARIANT: the marker is per-run, so a warm child never starts with one and no run inherits
another's.
INVARIANT: a run without the marker is a message byte for byte what it was.
"""

from __future__ import annotations

from screamingface_engine import job_env
from screamingface_engine.worker.warm_pool import deploy_env

ADMISSION = "0b8f8f3e-8d3c-4a53-9d2c-6a0f3c1e7b21"


def test_the_marker_is_written_per_run_by_the_app() -> None:
    assert job_env.PREPARED_ADMISSION in job_env.WRITTEN_BY_APP
    assert job_env.PREPARED_ADMISSION not in job_env.DEPLOY_TIME


def test_a_warm_child_never_starts_with_a_marker() -> None:
    environ = {job_env.PREPARED_ADMISSION: ADMISSION, "PATH": "/bin"}

    assert deploy_env(environ) == {"PATH": "/bin"}


def test_a_marked_run_is_a_prepared_one() -> None:
    assert job_env.prepared_from_env({job_env.PREPARED_ADMISSION: ADMISSION})


def test_an_unmarked_run_is_not() -> None:
    assert not job_env.prepared_from_env({job_env.TOPIC: "t"})


def test_an_empty_marker_still_routes_to_the_begin() -> None:
    """WHY presence, not value: a marked run that cannot name its admission must fail closed at
    its begin, never run as an ordinary one."""
    assert job_env.prepared_from_env({job_env.PREPARED_ADMISSION: ""})


def test_a_driver_start_carries_no_marker_of_its_own() -> None:
    assert job_env.PREPARED_ADMISSION not in job_env.driver_start_env("runs/r/0", exclusive=True)
