"""The byte budget on the dispatch path: bytes first, then the provider slot (OME-1970, PR 6).

FEATURE: Case files by blob reference (OME-1970, PR 6, decision 6). A reference call holds its
resolved size in the gateway-wide byte budget before it takes its provider slot, for its whole
dispatch, retries included.

STORY: prod runs 50 OpenRouter slots per pod. When the byte budget is full, a big call waiting for
bytes must not sit on one of those slots, or the text-only calls of every other run queue behind
memory they do not use.
INVARIANT under test: a call waiting for bytes holds no provider slot; a text-only call never waits
on bytes; the bytes are held across retries and come back after an upstream error, a client
disconnect (while waiting, or while dispatching) and a queue timeout; a wait longer than the
queue budget is the retryable 503 ``provider_queue_timeout``, with nothing sent upstream.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import HTTPException, Request

from aigateway.config import Settings
from aigateway.core.concurrency import provider_slot
from aigateway.core.dispatch_budget import DispatchByteBudget, DispatchHold
from aigateway.routes.chat_dispatch import _dispatch_with_backpressure

PROVIDER: str = "openrouter"
# GDP.pdf resolved: one request carrying 18,346,668 bytes of base64.
PDF_CALL: int = 18_346_668
# Room for one such call, not two.
BUDGET: int = 30_000_000
BODY: dict[str, Any] = {"model": "openrouter/anthropic/claude-haiku-4.5", "messages": []}


def _request(
    budget: DispatchByteBudget, *, slots: int = 2, queue_s: float | None = None
) -> tuple[Request, asyncio.Event]:
    """A chat request on an app with ``slots`` provider slots and ``budget``; and its disconnect."""
    settings = Settings(
        provider_max_concurrency=slots,
        provider_queue_timeout_s=queue_s,
        retry_backoff_base_seconds=0.0,
        retry_jitter_seconds=0.0,
    )
    app = SimpleNamespace(state=SimpleNamespace(settings=settings, blob_dispatch_budget=budget))
    gone = asyncio.Event()

    async def receive() -> dict[str, Any]:
        """The caller stays connected until ``gone`` is set."""
        await gone.wait()
        return {"type": "http.disconnect"}

    return Request({"type": "http", "app": app, "headers": []}, receive), gone


def _plugin(provider_call: Callable[[dict[str, Any]], Awaitable[Any]]) -> Any:
    """A provider plugin whose only behaviour is ``provider_call``."""
    return SimpleNamespace(chat_completion=provider_call)


async def _dispatch(request: Request, plugin: Any, hold_bytes: int) -> Any:
    """One chat dispatch, as `_dispatch_and_finalize_accounting` makes it."""
    hold: DispatchHold | None = DispatchHold(hold_bytes) if hold_bytes else None
    return await _dispatch_with_backpressure(request, plugin, PROVIDER, dict(BODY), hold=hold)


def _free_slots(request: Request) -> int:
    """How many of the provider's slots are free right now."""
    semaphores: dict[str, asyncio.Semaphore] = request.app.state.provider_semaphores
    return cast(int, semaphores[PROVIDER]._value)  # noqa: SLF001 - the slot count under test


async def _until(condition: Callable[[], bool]) -> None:
    """Let the loop run until ``condition`` holds."""
    for _ in range(1_000):
        if condition():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition never held")


@pytest.mark.asyncio
async def test_a_call_waiting_for_bytes_holds_no_slot_so_a_text_call_goes_ahead() -> None:
    # WHY (decision 6): two slots, one taken by a PDF call holding 18,346,668 of the 30,000,000
    # bytes. A second PDF call waits for bytes; if it had taken the other slot first, the
    # text-only call below would wait behind memory it does not use.
    budget = DispatchByteBudget(max_bytes=BUDGET)
    request, _ = _request(budget, slots=2)
    finish_first = asyncio.Event()
    most_held: int = 0

    async def provider(body: dict[str, Any]) -> str:
        nonlocal most_held
        most_held = max(most_held, budget.held_bytes)
        if body.get("tag") == "first":
            await finish_first.wait()
        return "answer"

    plugin = _plugin(provider)
    first = asyncio.create_task(
        _dispatch_with_backpressure(
            request, plugin, PROVIDER, {**BODY, "tag": "first"}, hold=DispatchHold(PDF_CALL)
        )
    )
    await _until(lambda: budget.held_bytes == PDF_CALL)
    second = asyncio.create_task(_dispatch(request, plugin, PDF_CALL))
    await _until(lambda: budget.waiting == 1)
    assert _free_slots(request) == 1, "the waiting call holds no slot"

    text_answer = await asyncio.wait_for(_dispatch(request, plugin, 0), timeout=1)

    assert text_answer == "answer"
    assert not second.done(), "the second PDF call still waits for bytes"
    finish_first.set()
    assert await first == "answer"
    assert await second == "answer"
    assert most_held <= BUDGET
    assert budget.held_bytes == 0


@pytest.mark.asyncio
async def test_bytes_are_held_across_overload_retries() -> None:
    budget = DispatchByteBudget(max_bytes=BUDGET)
    request, _ = _request(budget)
    seen: list[int] = []

    class Overloaded(Exception):
        """A provider 503, which the gateway retries."""

        status_code: int = 503

    async def provider(body: dict[str, Any]) -> str:
        seen.append(budget.held_bytes)
        if len(seen) == 1:
            raise Overloaded()
        return "answer"

    assert await _dispatch(request, _plugin(provider), PDF_CALL) == "answer"
    assert seen == [PDF_CALL, PDF_CALL]
    assert budget.held_bytes == 0


@pytest.mark.asyncio
async def test_bytes_come_back_after_an_upstream_error() -> None:
    budget = DispatchByteBudget(max_bytes=BUDGET)
    request, _ = _request(budget)

    async def provider(body: dict[str, Any]) -> str:
        raise RuntimeError("the provider broke")

    with pytest.raises(RuntimeError):
        await _dispatch(request, _plugin(provider), PDF_CALL)
    assert budget.held_bytes == 0


@pytest.mark.asyncio
async def test_a_client_that_leaves_while_waiting_for_bytes_never_dispatches() -> None:
    budget = DispatchByteBudget(max_bytes=BUDGET)
    request, gone = _request(budget)
    calls: list[dict[str, Any]] = []

    async def provider(body: dict[str, Any]) -> str:
        calls.append(body)
        return "answer"

    async with budget.hold(BUDGET):
        waiting = asyncio.create_task(_dispatch(request, _plugin(provider), PDF_CALL))
        await _until(lambda: budget.waiting == 1)
        gone.set()
        with pytest.raises(HTTPException) as left:
            await waiting
        assert left.value.status_code == 499
        assert budget.waiting == 0
        assert budget.held_bytes == BUDGET
    assert calls == []
    assert budget.held_bytes == 0


@pytest.mark.asyncio
async def test_a_client_that_leaves_while_dispatching_gives_its_bytes_back() -> None:
    budget = DispatchByteBudget(max_bytes=BUDGET)
    request, gone = _request(budget)
    started = asyncio.Event()

    async def provider(body: dict[str, Any]) -> str:
        started.set()
        await asyncio.Event().wait()
        return "never"

    call = asyncio.create_task(_dispatch(request, _plugin(provider), PDF_CALL))
    await asyncio.wait_for(started.wait(), timeout=1)
    assert budget.held_bytes == PDF_CALL
    gone.set()
    with pytest.raises(HTTPException) as left:
        await call
    assert left.value.status_code == 499
    assert budget.held_bytes == 0


@pytest.mark.asyncio
async def test_a_byte_wait_past_the_queue_budget_is_the_retryable_503() -> None:
    # WHY: the wait for bytes is part of admission, under the same queue budget as the slot wait
    # (by default the execution timeout, 1800 s in prod); the Engine retries a 503.
    budget = DispatchByteBudget(max_bytes=BUDGET)
    request, _ = _request(budget, queue_s=0.02)
    calls: list[dict[str, Any]] = []

    async def provider(body: dict[str, Any]) -> str:
        calls.append(body)
        return "answer"

    async with budget.hold(BUDGET):
        with pytest.raises(HTTPException) as refused:
            await _dispatch(request, _plugin(provider), PDF_CALL)
        assert budget.waiting == 0
    assert refused.value.status_code == 503
    assert cast(dict[str, str], refused.value.detail)["code"] == "provider_queue_timeout"
    assert calls == []
    assert budget.held_bytes == 0


@pytest.mark.asyncio
async def test_the_byte_wait_and_the_slot_wait_share_one_queue_deadline() -> None:
    # WHY (#2164 review): bytes and slot are both admission, under ONE queue budget. The budget
    # is full for the first 0.2 s of a 0.4 s queue budget, then every slot is. The 503 must come
    # at 0.4 s; a slot wait given a fresh budget would answer at 0.6 s (2 x 1800 s in prod).
    queue_s: float = 0.4
    budget = DispatchByteBudget(max_bytes=BUDGET)
    request, _ = _request(budget, slots=1, queue_s=queue_s)
    calls: list[dict[str, Any]] = []

    async def provider(body: dict[str, Any]) -> str:
        calls.append(body)
        return "answer"

    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    async with provider_slot(request.app, PROVIDER, 1):
        bytes_freed = asyncio.Event()

        async def fill_the_budget_for_a_while() -> None:
            """Hold every byte for the first half of the queue budget."""
            async with budget.hold(BUDGET):
                await asyncio.sleep(queue_s / 2)
            bytes_freed.set()

        filler = asyncio.create_task(fill_the_budget_for_a_while())
        await _until(lambda: budget.held_bytes == BUDGET)
        started: float = loop.time()
        with pytest.raises(HTTPException) as refused:
            await _dispatch(request, _plugin(provider), PDF_CALL)
        waited: float = loop.time() - started
        await filler

    assert bytes_freed.is_set(), "the call got its bytes, then waited for the slot"
    assert refused.value.status_code == 503
    assert cast(dict[str, str], refused.value.detail)["code"] == "provider_queue_timeout"
    assert waited < queue_s * 1.25, f"admission waited {waited:.2f} s for a {queue_s} s budget"
    assert calls == []
    assert budget.held_bytes == 0
