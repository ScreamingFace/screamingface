"""A prepared root GET's run is a claimed start that stores no result (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. STORY: as the Engine, I queue a prepared root GET as a
claimed start, so the worker that runs it holds a claim it can prove at its begin; its child still
writes no Candidate result and folds no record, since only a Run's Candidate has a result prefix.

INVARIANT: a claimed start (exclusive, version 3) never means result storage: that follows the
result prefix alone.
INVARIANT: an ordinary GET's message stays what it was: version 2, not claimed.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from screamingface_engine import job_env
from screamingface_engine.artifacts.wiring import result_sink_from_env
from screamingface_engine.runner.main import params_from_env, record_fold
from screamingface_engine.runner_queue import decode_message, encode_message

TOPIC = "prepared-get-topic"
ADMISSION = UUID("00000000-0000-4000-8000-0000000000a1")


def _env(**options: Any) -> dict[str, str]:
    return decode_message(encode_message(TOPIC, "'hi'", 60, **options))


def test_a_prepared_get_is_a_claimed_version_3_start_with_no_result_prefix() -> None:
    env = _env(exclusive=True, prepared_admission=ADMISSION)

    assert env[job_env.PREPARED_ADMISSION] == str(ADMISSION)
    assert (env[job_env.EXCLUSIVE], env[job_env.SPEC_VERSION]) == ("1", job_env.DRIVER_SPEC_VERSION)
    assert job_env.RESULT_PREFIX not in env


def test_its_child_writes_no_result_and_folds_no_record() -> None:
    env = _env(exclusive=True, prepared_admission=ADMISSION)

    assert result_sink_from_env(env) is None
    assert record_fold(params_from_env(env), None) is None


def test_a_runs_candidate_still_folds_its_record() -> None:
    env = _env(exclusive=True, result_prefix="runs/r1/c1", prepared_admission=ADMISSION)

    assert record_fold(params_from_env(env), None) is not None


def test_an_ordinary_get_is_an_unclaimed_version_2_start() -> None:
    env = _env()

    assert env[job_env.SPEC_VERSION] == job_env.CURRENT_SPEC_VERSION
    assert {job_env.EXCLUSIVE, job_env.RESULT_PREFIX, job_env.PREPARED_ADMISSION}.isdisjoint(env)
