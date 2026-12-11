"""The credential lane, part 2: the port carries the caller's source credential into the queue
message and the in-process run env (SyftHub route, plan U2, PD9, SC-3, SC-4)."""

from collections.abc import AsyncIterator, Mapping
from typing import Any

import pytest
from _fakes import RecordingJobRunner
from test_queue_admission import _FakeQueue, _runner

from screamingface_engine import job_env
from screamingface_engine.adapters.inprocess import InProcessJobRunner
from screamingface_engine.runner_queue import decode_message, encode_message
from screamingface_engine.scheduling import schedule_run
from screamingface_engine.testing import InMemoryEventStream
from url4.streaming.interfaces import ExecStep, Executor, TraceContext
from url4.streaming.protocol import CachePolicy

TOKEN = "syfthub-pat-SECRET-7f3a"
CREDS: Mapping[str, str] = {"hub.test": TOKEN}
COMPACT = '{"hub.test":"syfthub-pat-SECRET-7f3a"}'


class _NeverExecutor(Executor):
    """Never executed: these tests assert the env the runner BUILDS, not what it then runs."""

    async def execute(  # type: ignore[override]
        self, url4: str, *, trace: TraceContext | None = None
    ) -> AsyncIterator[ExecStep]:  # pragma: no cover - the run is never started
        raise NotImplementedError
        yield  # pragma: no cover - unreachable; makes this an async generator


def _inprocess_env(
    *,
    base: Mapping[str, str] | None = None,
    source_credentials: Mapping[str, str] | None = None,
) -> dict[str, str]:
    runner = InProcessJobRunner(
        stream=InMemoryEventStream(),
        executor_factory=lambda env: _NeverExecutor(),
        base_env=base,
    )
    return runner._env(  # noqa: SLF001
        "topic-a", "'hi'!'go'", 60, None, None, None, source_credentials=source_credentials
    )


class _Recording(RecordingJobRunner):
    """Records the credential each schedule call carries, beside the base recording."""

    def __init__(self) -> None:
        super().__init__()
        self.credentials: list[Mapping[str, str] | None] = []

    async def schedule(self, topic: str, url4: str, deadline_s: int, **kwargs: Any) -> str:
        self.credentials.append(kwargs.get("source_credentials"))
        return await super().schedule(topic, url4, deadline_s, **kwargs)


# SC-3: the queue message carries the credential as plain text, and only when there is one.


def test_the_queue_message_carries_the_source_credential() -> None:
    """SC-3: the queue message holds the caller's credential in the compact JSON form."""
    message = encode_message("t", "'hi'", 60, source_credentials=CREDS)
    assert decode_message(message)[job_env.SOURCE_CREDENTIALS] == COMPACT


@pytest.mark.parametrize("creds", [None, {}])
def test_a_message_without_a_credential_has_no_key(creds: Mapping[str, str] | None) -> None:
    """SC-3: a run with no credential writes no credential key into its message."""
    message = encode_message("t", "'hi'", 60, source_credentials=creds)
    assert job_env.SOURCE_CREDENTIALS not in decode_message(message)


# SC-4: the in-process env carries THIS run's credential, never an ambient one.


def test_the_inprocess_env_carries_the_credential_of_this_run() -> None:
    """SC-4: the in-process run env carries the credential its own run was given."""
    assert _inprocess_env(source_credentials=CREDS)[job_env.SOURCE_CREDENTIALS] == COMPACT


def test_the_inprocess_env_drops_an_ambient_credential_when_the_run_has_none() -> None:
    """SC-4: an ambient credential in the base env never reaches a run that has none of its own."""
    env = _inprocess_env(base={job_env.SOURCE_CREDENTIALS: '{"hub.test":"ambient"}'})
    assert job_env.SOURCE_CREDENTIALS not in env


def test_the_inprocess_env_replaces_an_ambient_credential() -> None:
    """SC-4: this run's credential replaces the ambient one in the base env."""
    env = _inprocess_env(
        base={job_env.SOURCE_CREDENTIALS: '{"hub.test":"ambient"}'}, source_credentials=CREDS
    )
    assert env[job_env.SOURCE_CREDENTIALS] == COMPACT


# PD9: the credential rides the same path as identity, from the scheduling call to the queue.


@pytest.mark.asyncio
async def test_schedule_run_passes_the_credential_to_the_job_runner() -> None:
    """PD9: schedule_run hands the caller's credential to the job runner, and None when absent."""
    runner = _Recording()
    await schedule_run(runner, None, "t", "'hi'", 60, cache=CachePolicy(), source_credentials=CREDS)
    await schedule_run(runner, None, "t", "'hi'", 60, cache=CachePolicy())
    assert runner.credentials == [CREDS, None]


@pytest.mark.asyncio
async def test_the_queue_runner_publishes_the_credential_in_its_message() -> None:
    """PD9: the queue runner writes the caller's credential into the message it publishes."""
    queue = _FakeQueue()
    await _runner(queue).schedule("t", "'hi'", 60, source_credentials=CREDS)
    message, _ = queue.published[0]
    assert decode_message(message)[job_env.SOURCE_CREDENTIALS] == COMPACT
