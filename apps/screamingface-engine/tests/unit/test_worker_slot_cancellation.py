"""The claim loop's slot wait under cancellation (OME-2094): a cancel of the CALLER that lands
while `_await_free_slot` joins its drain waiter is not the waiter's own cancel."""

import asyncio
from collections.abc import Callable
from typing import Any, cast

import pytest

from screamingface_engine.worker import loop as loop_module
from screamingface_engine.worker.loop import Worker

pytestmark = pytest.mark.asyncio
_BOUND_S = 1.0


class _Fakes:
    """The warm pool and the queue in one: counts the wakes and pulls the claim loop asks for."""

    wakes = pulls = 0

    def wake(self) -> None:
        self.wakes += 1

    async def pull(self, batch: int, timeout_s: float) -> list[Any]:
        self.pulls += 1
        await asyncio.sleep(timeout_s)
        return []


class _ForcedRace:
    """`asyncio` as `worker/loop.py` sees it. When the first slot race returns, `hook` runs before
    the slot wait resumes, so its effect lands while the slot wait joins its drain waiter."""

    def __init__(self, hook: Callable[[], object]) -> None:
        self.hook, self.created = hook, list[asyncio.Task[Any]]()

    def __getattr__(self, name: str) -> Any:
        return getattr(asyncio, name)

    def create_task(self, coro: Any) -> asyncio.Task[Any]:
        self.created.append(asyncio.create_task(coro))
        return self.created[-1]

    async def wait(self, fs: Any, **kwargs: Any) -> Any:
        result = await asyncio.wait(fs, **kwargs)
        hook, self.hook = self.hook, lambda: None
        hook()
        return result


async def _until(event: asyncio.Event, fails: bool = False) -> None:
    await event.wait()
    if fails:
        raise RuntimeError("failed")


def _worker(mp: pytest.MonkeyPatch, hook: Callable[[], object]) -> tuple[Worker, Any, Any]:
    f, race = cast(Any, _Fakes()), _ForcedRace(hook)
    worker = Worker(queue=f, publisher=f, slots=1, drain_grace_s=0, io_capacity=1, spawn=f,
                    memory_budget_bytes=2**30, pull_timeout_s=0.01)  # fmt: skip
    mp.setattr(worker, "_pool", f)
    mp.setattr(loop_module, "asyncio", race)
    return worker, f, race


@pytest.mark.parametrize("case", ["supervisor", "drain", "cancel", "waiter_error", "late_cancel"])
async def test_the_slot_wait_follows_its_race(monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    owner: list[asyncio.Task[None]] = []

    def late_cancel() -> None:  # the one-shot cancel lands in the drain waiter join
        if case == "late_cancel":
            asyncio.get_running_loop().call_soon(owner[0].cancel)

    worker, fakes, race = _worker(monkeypatch, late_cancel)
    release = asyncio.Event()
    busy = asyncio.create_task(_until(release))
    worker._active.add(busy)
    if case == "waiter_error":
        # the waiter fails as the supervisor finishes, so the error is all the join can report
        monkeypatch.setattr(worker._draining, "wait", lambda: _until(release, fails=True))
    owner.append(asyncio.create_task(worker._await_free_slot()))
    await asyncio.sleep(0)
    {"drain": worker._draining.set, "cancel": owner[0].cancel}.get(case, release.set)()
    await asyncio.wait(owner, timeout=_BOUND_S)
    # INVARIANT: the drain waiter is always joined, and no supervisor is ever cancelled here.
    assert owner[0].done() and all(task.done() for task in race.created)
    assert not busy.cancelled()
    if case in ("supervisor", "drain"):
        assert owner[0].result() is None and fakes.wakes == 1
        assert (busy in worker._active) is (case == "drain")
    else:
        # INVARIANT: a cancelled or failed slot wait reaps no slot and wakes no pool.
        assert fakes.wakes == 0 and busy in worker._active, "the caller's cancel was swallowed"
        error = None if owner[0].cancelled() else owner[0].exception()
        assert isinstance(error, RuntimeError) if case == "waiter_error" else owner[0].cancelled()
    busy.cancel()


async def test_a_sibling_crash_in_the_join_ends_the_group(monkeypatch: pytest.MonkeyPatch) -> None:
    crash, release = asyncio.Event(), asyncio.Event()
    worker, fakes, _ = _worker(monkeypatch, crash.set)

    async def group() -> None:
        async with asyncio.TaskGroup() as tg:
            worker._active.add(tg.create_task(_until(release)))
            tg.create_task(worker._claim_loop(tg))
            tg.create_task(_until(crash, fails=True))  # a sibling fails inside the join
            release.set()

    runner = asyncio.create_task(group())
    try:
        # WHY a bound: a TaskGroup cancels a member once; a swallowed abort pulls on forever.
        await asyncio.wait({runner}, timeout=_BOUND_S)
        assert runner.done(), f"the TaskGroup did not exit ({fakes.pulls} pulls after the abort)"
        error = runner.exception()
        assert isinstance(error, ExceptionGroup) and error.subgroup(RuntimeError) is not None
        assert fakes.pulls == 0 and fakes.wakes == 0
    finally:
        runner.cancel()
