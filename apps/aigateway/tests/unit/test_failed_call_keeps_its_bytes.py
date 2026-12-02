"""A failed reference call keeps its budget bytes until its resolved body is collectable.

FEATURE: Case files by blob reference (OME-1970, PR 6, review of #2164). A reference call holds
its resolved size in the gateway-wide byte budget. When the provider fails, the provider's
exception still holds the resolved body: its traceback frames (`_in_slot`, `_attempt`, the
plugin's own) hold the body dict, and a LiteLLM or httpx exception's ``request`` holds the body
encoded as bytes.

STORY: the budget used to give the bytes back as soon as the dispatch raised, before the chat
route classified the failure and recorded it. A slow failure handler then let a second
full-budget call in while the first body was still alive: two bodies in memory, one in the books.
INVARIANT under test: while the failure is being handled the bytes are still held, and a second
call needing the whole budget is granted only once the first call's body can be collected
(checked with the garbage collector off, so only reference counting frees it).
"""

from __future__ import annotations

import asyncio
import gc
import json
import weakref
from collections.abc import Awaitable, Callable, Hashable, Iterator
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest
from fastapi import HTTPException, Request
from litellm.exceptions import APIError

from aigateway.config import Settings
from aigateway.core.dispatch_budget import DispatchByteBudget
from aigateway.routes import chat

PROVIDER: str = "openrouter"
MODEL: str = "openrouter/anthropic/claude-haiku-4.5"
# One call at the resolved-size cap fills the budget: no second one fits beside it.
BUDGET: int = 30_000_000
UPSTREAM_URL: str = "https://openrouter.invalid/api/v1/chat/completions"


class _ResolvedBody(dict[str, Any]):
    """The provider request after the swap; a dict subclass only so a test can weakly track it."""


class _OneCallFiles:
    """Stands in for `RunFiles`: one call resolving to the whole budget, its body trackable.

    The real `RunFiles.inline` returns a plain dict, which cannot be weakly referenced; this
    returns the same shape as a `_ResolvedBody`.
    """

    resolved_bytes: int = BUDGET

    def inline(self, body: dict[str, Any]) -> dict[str, Any]:
        """The body with its Case file swapped in (a stand-in ``data:`` URI)."""
        return _ResolvedBody(body, file_data="data:application/pdf;base64," + "A" * 4096)

    def stored_keys(self) -> frozenset[Hashable]:
        """No store behind this stand-in, so nothing to keep."""
        return frozenset()

    def release_leases(self) -> None:
        """No store behind this stand-in, so no leases."""


def _request(budget: DispatchByteBudget) -> Request:
    """A chat request on an app with ``budget``, two provider slots and no retry delay."""
    settings = Settings(
        provider_max_concurrency=2, retry_backoff_base_seconds=0.0, retry_jitter_seconds=0.0
    )
    app = SimpleNamespace(
        state=SimpleNamespace(
            settings=settings, blob_dispatch_budget=budget, provider_access=SimpleNamespace()
        )
    )

    async def receive() -> dict[str, Any]:
        """The caller never leaves."""
        await asyncio.Event().wait()
        return {"type": "http.disconnect"}

    return Request({"type": "http", "app": app, "headers": []}, receive)


def _failing_provider(kind: str, tracked: list[weakref.ref[Any]]) -> Callable[..., Awaitable[Any]]:
    """A provider call that weakly tracks the body it got, and what holds it, then fails.

    ``generic``: a plain exception; only its traceback frames hold the body.
    ``litellm``: LiteLLM's ``APIError`` carrying the ``httpx.Request`` whose content is the body.
    ``timeout``: an httpx timeout, which the dispatch layer turns into the gateway's own 504
    inside an except block, so that 504's context and traceback hold the body.
    """

    async def provider(sent: dict[str, Any]) -> Any:
        """Fail like the named provider error, after noting the body and its request."""
        tracked.append(weakref.ref(sent))
        if kind == "generic":
            raise RuntimeError("the provider broke")
        request = httpx.Request("POST", UPSTREAM_URL, content=json.dumps(sent).encode())
        tracked.append(weakref.ref(request))
        if kind == "litellm":
            raise APIError(500, "the provider broke", PROVIDER, MODEL, request=request)
        raise httpx.ReadTimeout("the provider is slow", request=request)

    return provider


@pytest.fixture
def no_gc() -> Iterator[None]:
    """The collector off, so a body counts as collectable only once nothing references it."""
    gc.disable()
    try:
        yield
    finally:
        gc.enable()


@pytest.mark.parametrize(("kind", "status"), [("generic", 502), ("litellm", 500), ("timeout", 504)])
@pytest.mark.asyncio
async def test_a_second_full_budget_call_waits_until_the_failed_body_is_collectable(
    kind: str, status: int, monkeypatch: pytest.MonkeyPatch, no_gc: None
) -> None:
    # WHY: the failure handler can await (outcome persistence, a credential mark); while it does,
    # the first body is alive, so its bytes must still be held.
    budget = DispatchByteBudget(max_bytes=BUDGET)
    tracked: list[weakref.ref[Any]] = []
    plugin = SimpleNamespace(chat_completion=_failing_provider(kind, tracked))
    in_handler = asyncio.Event()
    let_go = asyncio.Event()
    handle_failure = chat._safe_dispatch_failure_response

    async def blocked_handler(*args: Any, **kwargs: Any) -> HTTPException:
        """The real failure handler, held open until the test lets it go."""
        in_handler.set()
        await let_go.wait()
        return await handle_failure(*args, **kwargs)

    monkeypatch.setattr(chat, "_safe_dispatch_failure_response", blocked_handler)
    first_alive_when_second_entered: list[bool] = []

    async def second_call() -> None:
        """Another call at the cap: note whether the first body still lived when it got in."""
        async with budget.hold(BUDGET):
            first_alive_when_second_entered.append(any(ref() is not None for ref in tracked))

    first = asyncio.create_task(
        chat._dispatch_and_finalize_accounting(
            _request(budget),
            plugin=plugin,
            provider=PROVIDER,
            body={"model": MODEL, "messages": [{"role": "user", "content": "read the PDF"}]},
            accounting=None,
            account_id="account-1",
            target=cast(Any, None),
            files=cast(Any, _OneCallFiles()),
        )
    )
    await asyncio.wait_for(in_handler.wait(), timeout=2)

    assert budget.held_bytes == BUDGET, "the failed call's bytes are held while it is handled"
    second = asyncio.create_task(second_call())
    for _ in range(50):
        await asyncio.sleep(0)
    assert first_alive_when_second_entered == [], "no second full-budget call while it is handled"
    assert budget.waiting == 1

    let_go.set()
    with pytest.raises(HTTPException) as raised:
        await asyncio.wait_for(first, timeout=2)
    await asyncio.wait_for(second, timeout=2)

    assert raised.value.status_code == status
    assert first_alive_when_second_entered == [False], "the first body was collectable first"
    assert raised.value.__context__ is None and raised.value.__cause__ is None
    assert budget.held_bytes == 0
