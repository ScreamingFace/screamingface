"""A cancelled dispatch lets go of the request it was sending (OME-2102, review of #2215).

FEATURE: the gateway's memory under large requests (OME-1970, OME-2102). The accounting
collector holds a send's request while the send is open, and the collector outlives the call by
seconds to minutes (see `_PendingSend.request_ref`).

STORY: a call is cancelled while the provider is still answering (the server shuts down, or the
caller's task is cancelled). No response hook ever fires for that send, and a cancellation is not
an ``Exception``, so none of the chat route's failure arms closed it: the request, body included,
stayed in memory until the collector died.
INVARIANT under test: when a dispatch is cancelled, its open send is closed as failed, nothing in
the collector refers to the request any more, and the cancellation itself still reaches the
caller.
"""

from __future__ import annotations

import asyncio
import gc
import weakref
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest
from fastapi import Request

from aigateway.config import Settings
from aigateway.plugins.taxonomy.collector import RequestAccountingCollector
from aigateway.plugins.taxonomy.session import AccountingSession
from aigateway.routes.chat import _dispatch_and_finalize_accounting

PROVIDER: str = "openrouter"
MODEL: str = "openrouter/anthropic/claude-haiku-4.5"
UPSTREAM_URL: str = "https://openrouter.invalid/api/v1/chat/completions"


def _request() -> Request:
    """A chat request whose caller never disconnects, on an app with default settings."""

    async def receive() -> dict[str, Any]:
        """The caller never leaves, so only the test's own cancel ends the call."""
        await asyncio.Event().wait()
        return {"type": "http.disconnect"}

    app = SimpleNamespace(state=SimpleNamespace(settings=Settings()))
    return Request({"type": "http", "headers": [], "app": app}, receive)


@pytest.mark.asyncio
async def test_a_cancelled_dispatch_closes_its_open_send_and_frees_the_request() -> None:
    collector = RequestAccountingCollector(PROVIDER, MODEL, "litellm_async_http")
    session = AccountingSession(PROVIDER, True, collector, collector.gateway_call_id, False)
    sent: list[weakref.ref[httpx.Request]] = []
    provider_is_answering = asyncio.Event()

    def admit_send() -> None:
        """What the request hook does before a send: hand the request to the collector.

        Its own function so that no frame of the cancelled call keeps the request: after it
        returns, the collector's reference is the only one.
        """
        request = httpx.Request("POST", UPSTREAM_URL, content=b"x" * 4096)
        sent.append(weakref.ref(request))
        collector.on_send_admitted(request)

    async def provider_that_never_answers(_body: dict[str, Any]) -> Any:
        """Stands in for the provider call: the send goes out, and no response ever comes."""
        admit_send()
        provider_is_answering.set()
        await asyncio.Event().wait()

    call: asyncio.Task[Any] = asyncio.create_task(
        _dispatch_and_finalize_accounting(
            _request(),
            plugin=SimpleNamespace(chat_completion=provider_that_never_answers),
            provider=PROVIDER,
            body={"model": MODEL},
            accounting=session,
            account_id="account-1",
            target=cast(Any, None),
        )
    )
    await asyncio.wait_for(provider_is_answering.wait(), timeout=2)

    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    # The finished task keeps its exception, whose traceback is not what this test is about.
    del call
    gc.collect()

    # The collector is still here, as in the running gateway, and no longer holds the request.
    assert len(sent) == 1
    assert sent[0]() is None, "the collector still holds a cancelled call's request"
    (record,) = collector.records()
    assert record.outcome == "transport_error"
