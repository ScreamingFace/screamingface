"""Independent provider admission and execution budgets (OME-886).

Engine declares budgets in headers, never provider parameters. Callers can shorten
operator limits, not raise them. Logs inherit the existing call/trace scope.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any, cast

from fastapi import HTTPException, Request

from .concurrency import effective_provider_limit, provider_slot
from .dispatch_budget import DispatchByteBudget, DispatchHold

logger = logging.getLogger(__name__)
EXECUTION_HEADER = "x-aigw-execution-timeout-s"
QUEUE_HEADER = "x-aigw-queue-timeout-s"
REMAINING_HEADER = "x-aigw-remaining-timeout-s"


class ProviderExecutionTimeout(HTTPException):
    """Safe wire error retaining timeout identity for attempt accounting."""

    def __init__(self) -> None:
        # Accounting classifies transport failures by exception type. A plain
        # HTTPException would erase timeout evidence before the route finalizes it.
        super().__init__(
            status_code=504,
            detail={
                "code": "provider_execution_timeout",
                "message": "Provider execution timed out.",
            },
        )


def _budget(request: Request, header: str, maximum: float) -> float:
    raw = request.headers.get(header)
    if raw is None:
        return maximum
    try:
        value = float(raw)
    except ValueError:
        value = float("nan")
    if not math.isfinite(value) or value <= 0:
        raise HTTPException(
            400,
            detail={
                "code": "invalid_timeout_budget",
                "message": "Timeout budgets must be finite and positive.",
            },
        )
    return min(value, maximum)


def _timeout(code: str, message: str) -> HTTPException:
    return HTTPException(
        503 if code == "provider_queue_timeout" else 504,
        detail={"code": code, "message": message},
        headers={"Retry-After": "1"} if code == "provider_queue_timeout" else None,
    )


def _check_caller_deadline(overall: asyncio.Timeout) -> None:
    # WHY: acquiring capacity can beat an overdue timer callback. The caller's
    # deadline must still prevent dispatch and classify an expired waiter correctly.
    deadline = overall.when()
    if deadline is not None and asyncio.get_running_loop().time() >= deadline:
        raise _timeout("caller_deadline_exceeded", "The caller's request budget expired.")


@asynccontextmanager
async def _admitted(
    app: Any, provider: str, limit: int, *, queue_s: float, hold: DispatchHold | None
) -> AsyncIterator[None]:
    """Admit one call: its bytes in the byte budget (reference calls only), then its provider slot.

    FEATURE (OME-1970, PR 6, decision 6): a call with Case files by reference holds its resolved
    size in the gateway-wide `DispatchByteBudget` (``app.state.blob_dispatch_budget``) for the
    whole block. A call with no ``hold`` (text-only or inline) is admitted exactly as before: the
    slot alone, never the budget.

    Stages, in execution order, stages 1 and 2 under ONE ``asyncio.timeout(queue_s)``:

    1. Bytes. Wait in line for ``hold.nbytes`` of the budget (reference calls only).
    2. Slot. Wait for the provider slot.
    3. Refuse an admission that finished past the deadline (a wakeup can run before the
       overdue timeout callback), giving back what it took.
    3b. Tell the byte budget the call has its slot (``building``): the real-memory guard counts
       the call's charge from its bytes until `RAMP_SECONDS` after this, because its body is
       built only now (`routes/chat_dispatch.py`, the blob-reference swap and the first encode),
       and a call of 10 MB or more is measured from here (OME-2004 PR 4, review of #2231).
    4. The block runs holding both, outside the admission deadline; on any exit the slot is
       given back, then the bytes, unless ``hold.release_with`` owns them: then its owner (the
       chat route) gives them back once the call's failure has become the gateway's own error
       and the resolved body is collectable (review of #2164).

    WHY bytes before the slot: prod runs 50 OpenRouter slots per pod, so the byte budget is the
    real limit. A big call waiting for bytes while holding a slot would keep other runs' text-only
    calls out. WHY one timeout around both waits, and none passed to either: both waits are
    admission, and the caller's queue budget (by default the execution timeout, 1800 s in prod)
    bounds them together. With a timeout per wait, the second had to be recomputed from the
    first by hand, and handing it a fresh ``queue_s`` let a call wait 2 x 1800 s (#2164 review).

    Example, budget 60,000,000 and 50 slots: calls of 18,346,668 and 30,000,000 are in flight
    (48,346,668 held). A third of 18,346,668 waits at stage 1 holding no slot; a text-only call
    goes straight to stage 2 and takes slot 3 of 50.

    Raises:
        TimeoutError: ``queue_s`` ran out at stage 1 or 2; nothing is held (bytes owned by
            ``hold.release_with`` are given back when it closes).
    """
    async with AsyncExitStack() as held:
        # INVARIANT: the only admission deadline. Neither wait below takes a timeout of its own.
        async with asyncio.timeout(queue_s) as admission:
            building: Callable[[], None] | None = None
            if hold is not None and hold.nbytes > 0:
                # Stage 1 — bytes, entered on the stack that will give them back.
                budget: DispatchByteBudget = app.state.blob_dispatch_budget
                owner: AsyncExitStack = held if hold.release_with is None else hold.release_with
                building = await owner.enter_async_context(budget.hold(hold.nbytes, keep=hold.keep))
            # Stage 2 — the slot.
            await held.enter_async_context(provider_slot(app, provider, limit))
        # Stage 3 — refuse a late admission; the exit stack gives back the slot, then the bytes.
        deadline: float | None = admission.when()
        if deadline is not None and asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError
        # Stage 3b — the call builds its body from here.
        # AIDEV-NOTE: once only. An overload retry (`core/retry.py`, 0.5 s backoff and up) encodes
        # the body again inside the same slot, after this ramp is usually over: its spike is not
        # counted as pending, nor measured; the call's bytes and estimate stay held throughout.
        if building is not None:
            building()
        # Stage 4 — the call.
        yield


async def _dispatch(
    request: Request,
    provider: str,
    call: Callable[[], Awaitable[Any]],
    *,
    hold: DispatchHold | None = None,
) -> Any:
    settings = request.app.state.settings
    execution = _budget(request, EXECUTION_HEADER, settings.provider_execution_timeout_s)
    queue = _budget(request, QUEUE_HEADER, settings.provider_queue_timeout_s or execution)
    # Only an explicit caller deadline wraps both phases. Otherwise their independent
    # timers determine the error, even when admission consumes its entire allowance.
    remaining = (
        _budget(request, REMAINING_HEADER, queue + execution)
        if REMAINING_HEADER in request.headers
        else None
    )
    limit = effective_provider_limit(settings, provider)
    started = time.monotonic()
    admitted: float | None = None
    outcome = "error"
    try:
        async with asyncio.timeout(remaining) as overall:
            try:
                async with _admitted(request.app, provider, limit, queue_s=queue, hold=hold):
                    _check_caller_deadline(overall)
                    admitted = time.monotonic()
                    async with asyncio.timeout(execution):
                        result = await call()
                    outcome = "success"
                    return result
            except TimeoutError:
                if overall.expired():
                    raise
                _check_caller_deadline(overall)
                if admitted is None:
                    raise _timeout(
                        "provider_queue_timeout", "Timed out waiting for provider capacity."
                    ) from None
                raise ProviderExecutionTimeout() from None
    except TimeoutError:
        outcome = "caller_deadline_exceeded"
        raise _timeout(outcome, "The caller's request budget expired.") from None
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict) and detail.get("code") in {
            "provider_queue_timeout",
            "provider_execution_timeout",
            "caller_deadline_exceeded",
        }:
            outcome = cast(dict[str, str], detail)["code"]
        raise
    except asyncio.CancelledError:
        outcome = "cancelled"
        raise
    finally:
        ended = time.monotonic()
        queue_ms = ((admitted if admitted is not None else ended) - started) * 1000
        execution_ms = (ended - admitted) * 1000 if admitted is not None else 0.0
        logger.info(
            "provider call finished provider=%s limit=%d queue_wait_ms=%.3f "
            "provider_execution_ms=%.3f outcome=%s",
            provider,
            limit,
            queue_ms,
            execution_ms,
            outcome,
            extra={
                "provider": provider,
                "provider_concurrency_limit": limit,
                "queue_wait_ms": queue_ms,
                "provider_execution_ms": execution_ms,
                "outcome": outcome,
            },
        )


async def dispatch_with_budgets(
    request: Request,
    provider: str,
    call: Callable[[], Awaitable[Any]],
    *,
    hold: DispatchHold | None = None,
) -> Any:
    """Cancel on disconnect; ASGI does not automatically cancel request handlers.

    The non-streaming route has consumed the complete request body before dispatch.
    ``hold`` (OME-1970): a reference call's resolved size (and who gives it back), held in the
    byte budget before the provider slot is taken (`_admitted`); ``None`` for every other call.
    """

    work = asyncio.current_task()
    assert work is not None
    request.state.provider_disconnect_cancelled = False

    async def disconnected() -> None:
        while True:
            message = await request.receive()
            if message["type"] == "http.disconnect":
                # INVARIANT: cancel at observation, before a queued semaphore
                # wakeup can dispatch. A separate coordinating task is too late.
                request.state.provider_disconnect_cancelled = True
                work.cancel()
                return

    disconnect = asyncio.create_task(disconnected())
    try:
        # WHY: dispatch in the request task so caller cancellation reaches
        # semaphore.acquire directly, without a child-task scheduling gap.
        return await _dispatch(request, provider, call, hold=hold)
    finally:
        disconnect.cancel()
        await asyncio.gather(disconnect, return_exceptions=True)
