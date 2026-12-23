"""A stop request for a child that already exited (the control subject, OME-1090).

A finished child stays in the worker's registries until its terminal frame is published and its
queue message acked (`Supervisor._release_child`). A stop request that lands in that window finds
a process asyncio has already reaped, and `terminate()` on one raises `ProcessLookupError`. The
control loop runs inside the worker's shared task group, so that error used to cancel every
co-located supervisor and kill each sibling's live child.

INVARIANT: an exited child is answered `ok` with no signal and no cancel mark, so its own exit
keeps its classification; a live child is marked, then terminated, as before.
"""

import asyncio
import sys
from typing import Any, cast

import pytest
from test_worker_claim import (
    _FakeControl,
    _FakeControlMessage,
    _FakeMsg,
    _FakeProcess,
    _FakePublisher,
    _FakeQueue,
    _wait_until,
    _worker,
)

from screamingface_engine.runner_queue import encode_message
from screamingface_engine.worker.supervisor import CANCELLED, KILLED

pytestmark = pytest.mark.asyncio


class _ReapedProcess(_FakeProcess):
    """A child whose `terminate()` behaves as asyncio's does once the process is reaped: it
    raises `ProcessLookupError` (`BaseSubprocessTransport._check_proc`)."""

    def terminate(self) -> None:
        self.terminate_calls += 1
        if self.returncode is not None:
            raise ProcessLookupError("process attached to the transport no longer exists")
        self.release(-15)


class _VanishingProcess(_FakeProcess):
    """A live child reaped in the window before its exit is observed: `returncode` is still
    None, and `terminate()` already finds no process."""

    def terminate(self) -> None:
        self.terminate_calls += 1
        raise ProcessLookupError("process attached to the transport no longer exists")


class _SilentStream:
    """A child's stdout that never ends: the supervisor waits out its output settle window
    before it classifies a failed exit, which is the window a stop request lands in here."""

    def __init__(self) -> None:
        self._never = asyncio.Event()

    async def readline(self) -> bytes:
        await self._never.wait()
        return b""


class _HeldAckMsg(_FakeMsg):
    """A claimed message whose ack waits until released: the supervisor releases its child
    only after the ack, so the exited child stays registered while a stop for it arrives."""

    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.holding = asyncio.Event()
        self.release = asyncio.Event()

    async def ack(self) -> None:
        self.holding.set()
        await self.release.wait()
        await super().ack()


def _spawning(procs: list[_FakeProcess]) -> Any:
    async def spawn(*args: Any, **kwargs: Any) -> _FakeProcess:
        return procs.pop(0)

    return spawn


async def test_a_stop_for_an_exited_child_is_answered_and_spares_the_sibling() -> None:
    """The stop lands after the child exited and before it was released: `ok`, no signal, no
    cancel mark, the control loop keeps serving, and the sibling's live child is untouched."""
    done_msg = _HeldAckMsg(encode_message("t-done", "'hi'", 60))
    sib_msg = _FakeMsg(encode_message("t-sib", "'hi'", 60))
    done, sib = _ReapedProcess(exit_code=0), _FakeProcess(hang=True)
    control = _FakeControl()
    worker = _worker(
        _FakeQueue([[done_msg], [sib_msg]]),
        _FakePublisher(),
        slots=2,
        spawn=_spawning([done, sib]),
        control=control,
    )
    async with asyncio.TaskGroup() as tg:
        claim = tg.create_task(worker._claim_loop(tg))
        ctl = tg.create_task(worker._control_loop(tg))
        await _wait_until(lambda: done_msg.holding.is_set() and sib in worker._children)
        assert done.returncode == 0 and worker._children_by_topic.get("t-done") is done

        stop = _FakeControlMessage("url4.runctl.t-done")
        control.feed(stop)
        await _wait_until(lambda: bool(stop.replied))

        assert stop.replied == [b"ok"]
        assert done.terminate_calls == 0, "an exited child is never signalled"
        assert "t-done" not in worker._cancelled, "the stop did not cause this exit"
        assert not ctl.done(), "the control loop keeps serving"
        done_msg.release.set()
        await _wait_until(lambda: done_msg.acked)
        assert (sib.terminate_calls, sib.kill_calls) == (0, 0), "the sibling's child survives"
        sib.release(0)
        await _wait_until(lambda: sib_msg.acked)
        claim.cancel()
        ctl.cancel()


async def test_a_stop_after_a_signal_death_keeps_the_exits_own_classification() -> None:
    """A child killed by a signal it was not sent by this stop: the stop lands after the exit
    and before the classification, and the frame still says `killed`, never `cancelled`."""
    proc = _ReapedProcess(exit_code=-9)
    cast(Any, proc).stdout = _SilentStream()
    publisher = _FakePublisher()
    control = _FakeControl()
    worker = _worker(
        _FakeQueue([[_FakeMsg(encode_message("t-killed", "'hi'", 60))]]),
        publisher,
        slots=1,
        spawn=_spawning([proc]),
        control=control,
    )
    async with asyncio.TaskGroup() as tg:
        claim = tg.create_task(worker._claim_loop(tg))
        ctl = tg.create_task(worker._control_loop(tg))
        await _wait_until(lambda: proc.returncode == -9)

        stop = _FakeControlMessage("url4.runctl.t-killed")
        control.feed(stop)
        await _wait_until(lambda: bool(stop.replied))
        assert not publisher.published, "the stop landed before the classification"

        await _wait_until(lambda: bool(publisher.published))
        frame = publisher.published[-1]
        assert (frame.data.status, frame.data.error.code) == ("failed", KILLED)
        assert (stop.replied, proc.terminate_calls) == ([b"ok"], 0)
        claim.cancel()
        ctl.cancel()


async def test_a_live_child_reaped_under_the_stop_is_still_stopped() -> None:
    """A terminate that races the reap (`returncode` still None) is suppressed: the stop is
    marked and answered, and the death is classified as the cancel it was asked to be."""
    proc = _VanishingProcess(hang=True)
    publisher = _FakePublisher()
    control = _FakeControl()
    worker = _worker(
        _FakeQueue([[_FakeMsg(encode_message("t-race", "'hi'", 60))]]),
        publisher,
        slots=1,
        spawn=_spawning([proc]),
        control=control,
    )
    async with asyncio.TaskGroup() as tg:
        claim = tg.create_task(worker._claim_loop(tg))
        ctl = tg.create_task(worker._control_loop(tg))
        await _wait_until(lambda: worker._children_by_topic.get("t-race") is proc)

        stop = _FakeControlMessage("url4.runctl.t-race")
        control.feed(stop)
        await _wait_until(lambda: bool(stop.replied))
        assert (stop.replied, proc.terminate_calls) == ([b"ok"], 1)
        assert "t-race" in worker._cancelled and not ctl.done()

        proc.release(-15)
        await _wait_until(lambda: bool(publisher.published))
        frame = publisher.published[-1]
        assert (frame.data.status, frame.data.error.code) == ("stopped", CANCELLED)
        claim.cancel()
        ctl.cancel()


async def test_a_real_reaped_child_does_not_break_the_control_handler() -> None:
    """The real asyncio transport: once `wait()` returned, `terminate()` raises (the cause),
    and the control handler answers the stop for that child instead of raising."""
    proc = await asyncio.create_subprocess_exec(sys.executable, "-c", "pass")
    assert await proc.wait() == 0
    with pytest.raises(ProcessLookupError):
        proc.terminate()
    worker = _worker(_FakeQueue([]), _FakePublisher(), slots=1)
    worker._children_by_topic["t-real"] = proc
    stop = _FakeControlMessage("url4.runctl.t-real")

    await worker._handle_control(stop)

    assert stop.replied == [b"ok"]
    assert "t-real" not in worker._cancelled
