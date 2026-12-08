"""OME-2133 spec D2 wiring: the worker feeds the slot-report publisher from its busy slot count,
reports at start, after a claim, and through the drain, sends `gone` at exit, and never lets a
failing publish change a run.

asyncio is strict here, so every async test carries its own `@pytest.mark.asyncio`.
"""

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from screamingface_engine import job_env
from screamingface_engine.runner_slots import SlotReport, decode_report
from screamingface_engine.worker.loop import Worker
from screamingface_engine.worker.metrics import WorkerMetrics, build_worker_metrics
from screamingface_engine.worker.slot_report import SlotReportPublisher


class _FakeMsg:
    def __init__(self, data: bytes, *, num_delivered: int = 1) -> None:
        self.data = data
        self.metadata = SimpleNamespace(timestamp=datetime.now(UTC), num_delivered=num_delivered)
        self.acked = False

    async def ack(self) -> None:
        self.acked = True

    async def in_progress(self) -> None:
        pass


class _FakePublisher:
    def __init__(self) -> None:
        self.published: list[Any] = []

    async def last_frame(self, topic: str) -> None:
        return None

    async def ensure_stream(self, topic: str) -> None:
        pass

    async def publish(self, topic: str, event: Any) -> None:
        self.published.append(event)

    async def flush(self) -> None:
        pass


class _FakeProcess:
    def __init__(self, exit_code: int) -> None:
        self.returncode: int | None = exit_code
        self.stdout = None
        self.stderr = None

    async def wait(self) -> int:
        return self.returncode or 0

    def terminate(self) -> None:
        pass

    def kill(self) -> None:
        pass


class _HangingProcess(_FakeProcess):
    """A child that stays alive until released."""

    def __init__(self) -> None:
        super().__init__(exit_code=0)
        self._released = asyncio.Event()

    async def wait(self) -> int:
        await self._released.wait()
        return self.returncode or 0

    def release(self) -> None:
        self._released.set()


class _FakeQueue:
    """A queue that returns the given batches, then empty batches."""

    def __init__(self, batches: list[list[_FakeMsg]] | None = None) -> None:
        self._batches = list(batches or [])

    async def release_held(self) -> int:
        return 0

    async def pull(self, batch: int, timeout_s: float) -> list[_FakeMsg]:
        if self._batches:
            return self._batches.pop(0)
        await asyncio.sleep(timeout_s)
        return []


class _FakeNats:
    """Records each publish as a decoded report; can fail every publish."""

    def __init__(self) -> None:
        self.fail = False
        self.calls = 0
        self.sent: list[SlotReport] = []

    async def publish(self, subject: str, payload: bytes) -> None:
        self.calls += 1
        if self.fail:
            raise RuntimeError("no route to the broker")
        report = decode_report(subject, payload)
        assert report is not None
        self.sent.append(report)


def _message(topic: str) -> bytes:
    return json.dumps(
        {
            job_env.TOPIC: topic,
            job_env.EXPRESSION: "'hi'",
            job_env.JOB_DEADLINE_S: "60",
            job_env.STREAM_GRACE_S: "60",
        }
    ).encode()


async def _wait_until(predicate: Any, timeout_s: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


def _async_spawn(proc: _FakeProcess) -> Any:
    """A spawn callable that returns a fixed fake process."""

    async def _spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        return proc

    return _spawn


def _slot_report(
    nats: _FakeNats, metrics: WorkerMetrics, *, retry_s: float = 0.02
) -> SlotReportPublisher:
    return SlotReportPublisher(
        nats.publish,
        runner_id="runner-1",
        slots=2,
        writes=metrics.slot_report_writes,
        interval_s=0.1,
        min_interval_s=0.01,
        retry_s=retry_s,
    )


def _worker(
    queue: _FakeQueue,
    metrics: WorkerMetrics,
    spawn: Any,
    slot_report: SlotReportPublisher | None = None,
) -> Worker:
    return Worker(
        queue=queue,
        publisher=_FakePublisher(),
        slots=2,
        drain_grace_s=0.05,
        io_capacity=4,
        memory_budget_bytes=1024**3,
        pull_timeout_s=0.05,
        spawn=spawn,
        metrics=metrics,
        slot_report=slot_report,
    )


@pytest.mark.asyncio
async def test_a_worker_without_a_slot_report_runs_as_before() -> None:
    metrics = build_worker_metrics()
    msg = _FakeMsg(_message("t-no-slot-report"))
    worker = _worker(_FakeQueue(batches=[[msg]]), metrics, _async_spawn(_FakeProcess(exit_code=1)))

    task = asyncio.create_task(worker.run())
    await _wait_until(lambda: msg.acked)
    await _wait_until(lambda: not worker._active)  # noqa: SLF001
    worker._draining.set()  # noqa: SLF001
    await asyncio.wait_for(task, timeout=5.0)

    assert msg.acked
    assert metrics.registry.get_sample_value("screamingface_engine_worker_slots_busy") == 0.0


@pytest.mark.asyncio
async def test_the_worker_reports_its_busy_count_at_start_and_after_a_claim() -> None:
    metrics = build_worker_metrics()
    nats = _FakeNats()
    proc = _HangingProcess()
    worker = _worker(
        _FakeQueue(batches=[[_FakeMsg(_message("t-slot-busy"))]]),
        metrics,
        _async_spawn(proc),
        _slot_report(nats, metrics),
    )

    task = asyncio.create_task(worker.run())
    await _wait_until(lambda: any(r.busy == 1 for r in nats.sent))
    busies = [r.busy for r in nats.sent]
    assert busies[0] == 0
    assert 1 in busies

    proc.release()
    await _wait_until(lambda: nats.sent[-1].busy == 0)
    worker._draining.set()  # noqa: SLF001
    await asyncio.wait_for(task, timeout=5.0)


@pytest.mark.asyncio
async def test_after_the_drain_signal_the_worker_reports_draining_and_gone_at_exit() -> None:
    metrics = build_worker_metrics()
    nats = _FakeNats()
    proc = _HangingProcess()
    worker = _worker(
        _FakeQueue(batches=[[_FakeMsg(_message("t-slot-drain"))]]),
        metrics,
        _async_spawn(proc),
        _slot_report(nats, metrics),
    )

    task = asyncio.create_task(worker.run())
    await _wait_until(lambda: bool(worker._supervisor._children))  # noqa: SLF001
    worker._draining.set()  # noqa: SLF001
    await _wait_until(lambda: any(r.draining and not r.gone for r in nats.sent))
    proc.release()
    await asyncio.wait_for(task, timeout=5.0)

    assert nats.sent[-1].gone is True
    assert nats.sent[-1].draining is True


@pytest.mark.asyncio
async def test_a_run_that_ends_during_the_drain_is_still_reported() -> None:
    metrics = build_worker_metrics()
    nats = _FakeNats()
    proc = _HangingProcess()
    worker = _worker(
        _FakeQueue(batches=[[_FakeMsg(_message("t-slot-drain-end"))]]),
        metrics,
        _async_spawn(proc),
        _slot_report(nats, metrics),
    )

    task = asyncio.create_task(worker.run())
    await _wait_until(lambda: any(r.busy == 1 for r in nats.sent))
    worker._draining.set()  # noqa: SLF001
    await _wait_until(lambda: any(r.draining and not r.gone for r in nats.sent))
    proc.release()
    await _wait_until(lambda: any(r.draining and r.busy == 0 and not r.gone for r in nats.sent))
    await asyncio.wait_for(task, timeout=5.0)


@pytest.mark.asyncio
async def test_a_publish_that_always_raises_does_not_fail_or_delay_the_run() -> None:
    metrics = build_worker_metrics()
    nats = _FakeNats()
    nats.fail = True
    msg = _FakeMsg(_message("t-slot-fail"))
    worker = _worker(
        _FakeQueue(batches=[[msg]]),
        metrics,
        _async_spawn(_FakeProcess(exit_code=1)),
        _slot_report(nats, metrics, retry_s=0.01),
    )

    task = asyncio.create_task(worker.run())
    await _wait_until(lambda: msg.acked)
    await _wait_until(lambda: not worker._active)  # noqa: SLF001
    worker._draining.set()  # noqa: SLF001
    await asyncio.wait_for(task, timeout=5.0)

    assert msg.acked
    assert nats.calls >= 1
    error_writes = metrics.registry.get_sample_value(
        "screamingface_engine_worker_slot_report_writes_total", {"outcome": "error"}
    )
    assert (error_writes or 0.0) >= 1.0
