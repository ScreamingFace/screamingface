"""A preparation's PUT owns only the HTTP transport it creates; it never closes the Client's.

FEATURE: Unit 6 prepared Router inputs (C14). Each preparation sends its one logical PUT through a
short-lived client whose send count of three wraps either a fresh HTTP transport (a Client built
without ``http_transport``) or the Client's own transport, lent for that one request; each call
gets a retry layer over what is left of the three.
INVARIANT: the fresh transport is closed with the preparation; the lent one stays open, because
its owner is the Client. Offline: the retry layer is replaced, so no socket is ever opened.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest
from _prepared_input_fixtures import PUT_QUESTION, Inputs
from _router_capability_fixtures import ENGINE_URL

from screamingface._engine import router_inputs

QUESTION = b"Which integral?"


class _Owned(httpx.MockTransport):
    """A Client transport that records whether anyone closed it."""

    def __init__(self, engine: Inputs) -> None:
        super().__init__(engine)
        self.closed = False

    def close(self) -> None:
        self.closed = True

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.parametrize("lent", [False, True], ids=["fresh", "lent"])
def test_the_put_closes_only_the_transport_it_created(
    monkeypatch: pytest.MonkeyPatch, lent: bool
) -> None:
    engine = Inputs()
    answer = httpx.MockTransport(engine)
    inners: list[httpx.BaseTransport] = []
    budgets: list[int] = []
    closed: list[httpx.HTTPTransport] = []

    class Retrying(httpx.BaseTransport):
        def __init__(self, inner: httpx.BaseTransport, *, attempts: int) -> None:
            inners.append(inner)
            budgets.append(attempts)

        def handle_request(self, request: httpx.Request) -> httpx.Response:
            return answer.handle_request(request)

    def record(transport: httpx.HTTPTransport) -> None:
        closed.append(transport)

    monkeypatch.setattr(router_inputs, "RetryingTransport", Retrying)
    monkeypatch.setattr(httpx.HTTPTransport, "close", record)
    own = _Owned(engine) if lent else None
    port = router_inputs.InputsPort(ENGINE_URL, httpx.Auth(), own)

    receipt = router_inputs.put_input(port, "question", QUESTION)

    assert receipt.size_bytes == len(QUESTION)
    assert engine.log == [PUT_QUESTION]
    (sends,) = inners
    assert isinstance(sends, router_inputs._Counted)
    assert budgets == [3]
    inner = sends.inner
    if own is None:
        assert type(inner) is httpx.HTTPTransport
        assert [transport for transport in closed if transport is inner] == [inner]
    else:
        assert type(inner) is not httpx.HTTPTransport
        assert own.closed is False


@pytest.mark.parametrize("lent", [False, True], ids=["fresh", "lent"])
def test_the_async_put_closes_only_the_transport_it_created(
    monkeypatch: pytest.MonkeyPatch, lent: bool
) -> None:
    engine = Inputs()
    answer = httpx.MockTransport(engine)
    inners: list[httpx.AsyncBaseTransport] = []
    budgets: list[int] = []
    closed: list[httpx.AsyncHTTPTransport] = []

    class Retrying(httpx.AsyncBaseTransport):
        def __init__(self, inner: httpx.AsyncBaseTransport, *, attempts: int) -> None:
            inners.append(inner)
            budgets.append(attempts)

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return await answer.handle_async_request(request)

    async def record(transport: httpx.AsyncHTTPTransport) -> None:
        closed.append(transport)

    monkeypatch.setattr(router_inputs, "RetryingAsyncTransport", Retrying)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "aclose", record)
    own = _Owned(engine) if lent else None
    port = router_inputs.AsyncInputsPort(ENGINE_URL, httpx.Auth(), own)

    receipt = asyncio.run(router_inputs.put_input_async(port, "question", QUESTION))

    assert receipt.size_bytes == len(QUESTION)
    assert engine.log == [PUT_QUESTION]
    (sends,) = inners
    assert isinstance(sends, router_inputs._AsyncCounted)
    assert budgets == [3]
    inner = sends.inner
    if own is None:
        assert type(inner) is httpx.AsyncHTTPTransport
        assert [transport for transport in closed if transport is inner] == [inner]
    else:
        assert type(inner) is not httpx.AsyncHTTPTransport
        assert own.closed is False
