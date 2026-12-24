"""The queue message of a prepared root GET's run (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. The App marks the run of an admitted prepared GET with its
admission id, so the worker sends the start to begin and never runs it without a grant.
INVARIANT: only an admitted run carries the key; every other message stays byte for byte what an
old worker reads.
"""

from __future__ import annotations

from uuid import UUID

from screamingface_engine import job_env
from screamingface_engine.runner_queue import decode_message, encode_message

_ADMISSION = UUID("0f2c3a4e-5b6d-4e7f-8a9b-0c1d2e3f4a5b")


def test_an_admitted_run_names_its_admission_and_is_a_prepared_run() -> None:
    env = decode_message(encode_message("topic-a", "'hi'", 60, prepared_admission=_ADMISSION))

    assert env[job_env.PREPARED_ADMISSION] == str(_ADMISSION)
    assert job_env.prepared_from_env(env)


def test_any_other_run_has_no_key_and_keeps_its_bytes() -> None:
    base = encode_message("topic-a", "'hi'", 60)

    assert encode_message("topic-a", "'hi'", 60, prepared_admission=None) == base
    assert job_env.PREPARED_ADMISSION not in decode_message(base)
    assert not job_env.prepared_from_env(decode_message(base))


def test_the_admission_adds_only_its_own_key() -> None:
    base = decode_message(encode_message("topic-a", "'hi'", 60))
    marked = decode_message(encode_message("topic-a", "'hi'", 60, prepared_admission=_ADMISSION))

    assert set(marked) - set(base) == {job_env.PREPARED_ADMISSION}
    assert {key: marked[key] for key in base} == base


def test_the_key_is_one_a_run_reads() -> None:
    # WHY: a key the App writes that is not in its per-run subset reaches nothing.
    assert job_env.PREPARED_ADMISSION in job_env.WRITTEN_BY_APP
