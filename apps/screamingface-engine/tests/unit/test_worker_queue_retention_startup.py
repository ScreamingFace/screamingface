"""The runner pool applies the run queue's retention at its startup, and still starts when the
queue cannot be declared (docs/spec/2026-11-30-detached-candidate-deadline.md C7, section 8).

FEATURE: a detached Run's Candidate runs until the Run's deadline (up to 7 days).

WHY the pool must start: before this change the worker met a queue it could not declare on its
first pull, and the claim loop logged it and tried again. The startup call must not turn that
into a pod that cannot start.
"""

import logging

import pytest

from screamingface_engine.worker.loop import apply_queue_retention

pytestmark = pytest.mark.asyncio


class _Queue:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[bool] = []
        self._error = error

    async def ensure_stream(self, *, update: bool = False) -> None:
        self.calls.append(update)
        if self._error is not None:
            raise self._error


async def test_the_pool_declares_the_queue_as_the_owner_of_its_retention() -> None:
    queue = _Queue()

    await apply_queue_retention(queue)

    assert queue.calls == [True]


async def test_a_queue_that_cannot_be_declared_does_not_stop_the_pool(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """INVARIANT: the failure is logged and not raised. The claim loop meets the same failure
    on its first pull and retries, as it did before the startup call existed."""
    queue = _Queue(RuntimeError("stream name already in use with a different configuration"))

    with caplog.at_level(logging.WARNING, logger="screamingface_engine.worker.loop"):
        await apply_queue_retention(queue)

    assert queue.calls == [True]
    assert "already in use with a different configuration" in caplog.text
