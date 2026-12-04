"""Each model call's request body is freed the moment the call returns (OME-2004).

# STORY: as the gateway's on-call engineer, I want a 45 MB picture request to leave memory when
# its call returns, so the pod's 512 Mi limit is not filled by the bodies of finished calls.
# WHY the cyclic GC is switched off: httpx makes every `Response` and its `BoundAsyncStream` point
# at each other (`httpx/_client.py`, `_send_single_request`), and the `Request` with its encoded
# body hangs off that loop. Reference counting cannot free a loop; only CPython's cyclic GC can,
# and the production gateway rarely reaches a full collection. With the GC off, a `Request` still
# alive after the call returned can only be held by such a loop, so a dead weakref proves plain
# reference counting freed it.
# INVARIANT: no test here calls `gc.collect()` between the call and the assertion.
# INVARIANT: each send path is driven as production builds it; only the network is replaced.
"""

from __future__ import annotations

import asyncio
import gc
import json
import weakref
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import httpx
import pytest
from fastapi import HTTPException
from litellm.types.utils import ModelResponse

from aigateway.core.parameter_discovery import RawResponse
from aigateway.core.response_release import release_request_body
from aigateway.core.usage_accounting.hooks import build_accounting_handler, build_attempt_handler
from aigateway.core.usage_accounting.signals import bound_collector
from aigateway.plugins.anthropic_provider.plugin import AnthropicProviderPlugin
from aigateway.plugins.antigravity_provider.auth import ANTIGRAVITY_PROFILE_HEADER
from aigateway.plugins.antigravity_provider.chat_handler import AntigravityCustomLLM
from aigateway.plugins.antigravity_provider.settings import AntigravityPluginSettings
from aigateway.plugins.codex_provider.chat_handler import CodexCustomLLM
from aigateway.plugins.gemini_provider.auth import GEMINI_PROFILE_HEADER
from aigateway.plugins.gemini_provider.chat_handler import GeminiCustomLLM
from aigateway.plugins.local_provider.plugin import LocalProviderPlugin
from aigateway.plugins.local_provider.settings import LocalPluginSettings
from aigateway.plugins.openrouter_provider.plugin import OpenRouterProviderPlugin
from aigateway.plugins.remote_endpoint.transport import post_json
from aigateway.plugins.taxonomy import TRANSPORT_LITELLM_ASYNC_HTTP
from aigateway.plugins.taxonomy.collector import RequestAccountingCollector

from .upstream_attempts.litellm_seam import (
    ANTHROPIC_MESSAGE,
    OPENAI_COMPLETION,
    install_fake_transport,
    quiet_litellm,
)

Responder = Callable[[httpx.Request], httpx.Response]

# WHY 2 MB of text: it plays the base64 picture of a real Case; big enough that a leak is
# unmistakable, small enough that the test stays fast.
_PICTURE_TEXT: str = "A" * 2_000_000

# WHY 100: a half-read SSE answer leaves httpx's nested generators (`aiter_lines` → `aiter_text`
# → `aiter_bytes` → `aiter_raw`) to be closed one loop callback at a time; Codex needs 8 turns.
# 100 is far above that and still instant. No number of turns can free a reference loop.
_LOOP_TURNS: int = 100

_LITELLM_PROVIDERS: dict[str, tuple[type[Any], str, dict[str, Any]]] = {
    "openrouter": (OpenRouterProviderPlugin, "openrouter/openai/gpt-4o-mini", OPENAI_COMPLETION),
    "anthropic": (AnthropicProviderPlugin, "anthropic/claude-3-haiku-20240307", ANTHROPIC_MESSAGE),
}


class _NetworkBody(httpx.AsyncByteStream):
    """An answer body that arrives in chunks, unread until someone reads it, as over a socket."""

    def __init__(self, raw: bytes) -> None:
        """Serve ``raw`` in two chunks."""
        self._raw: bytes = raw

    async def __aiter__(self) -> AsyncIterator[bytes]:
        """Yield the body in two halves."""
        half: int = len(self._raw) // 2
        yield self._raw[:half]
        yield self._raw[half:]


def _network_answer(status: int, raw: bytes, content_type: str) -> httpx.Response:
    """An upstream answer whose body is still open, like a real one.

    # WHY: `httpx.Response(json=...)` reads its own bytes at construction, so it arrives already
    # closed; only an open stream proves a send path frees the body after IT reads or closes it.
    """
    return httpx.Response(status, headers={"content-type": content_type}, stream=_NetworkBody(raw))


def _json_answer(status: int, payload: dict[str, Any]) -> httpx.Response:
    """An open JSON upstream answer."""
    return _network_answer(status, json.dumps(payload).encode(), "application/json")


class SentRequests:
    """Weak references to every request a fake upstream received; holds no request alive."""

    def __init__(self, respond: Responder) -> None:
        """Answer each request with ``respond`` and keep only a weakref to it."""
        self.refs: list[weakref.ref[httpx.Request]] = []
        self._respond: Responder = respond

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Record one request weakly, then answer it."""
        self.refs.append(weakref.ref(request))
        return self._respond(request)

    def alive(self) -> int:
        """How many of the received requests are still in memory."""
        return sum(1 for ref in self.refs if ref() is not None)


@pytest.fixture
def cyclic_gc_off() -> Iterator[None]:
    """Run the test with CPython's cyclic GC off, so only reference counting frees anything."""
    was_enabled: bool = gc.isenabled()
    gc.collect()
    gc.disable()
    try:
        yield
    finally:
        if was_enabled:
            gc.enable()


@pytest.fixture
def default_transport(monkeypatch: pytest.MonkeyPatch) -> dict[str, Responder]:
    """Every client built with httpx's default transport sends to ``slot["respond"]``."""
    slot: dict[str, Responder] = {"respond": lambda _request: httpx.Response(500)}

    async def handle_async_request(
        transport: httpx.AsyncHTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        """Read the body like a real server would, then answer from the slot."""
        del transport
        await request.aread()
        return slot["respond"](request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle_async_request)
    quiet_litellm(monkeypatch)
    return slot


async def _event_loop_settled() -> None:
    """Let the loop finish the work a call leaves behind: forgotten tasks and generator closes."""
    # WHY: LiteLLM fires logging tasks and forgets them; they copy the request's context, which
    # holds the accounting collector, which holds each send's request until the gateway request
    # ends. And a half-read `aiter_lines()` generator is closed by callbacks the loop runs on its
    # next turns. Both finish moments after the call in production; the body must be free once
    # they have, not only at the next full GC. Neither can free a reference loop, so waiting for
    # them does not hide the bug this file pins.
    current: asyncio.Task[Any] | None = asyncio.current_task()
    others: set[asyncio.Task[Any]] = {task for task in asyncio.all_tasks() if task is not current}
    await asyncio.gather(*others, return_exceptions=True)
    for _turn in range(_LOOP_TURNS):
        await asyncio.sleep(0)


def _picture_messages() -> list[dict[str, Any]]:
    """One user turn whose text is as large as a picture Case's base64."""
    return [{"role": "user", "content": _PICTURE_TEXT}]


def _custom_llm_call(**overrides: Any) -> dict[str, Any]:
    """The keyword arguments LiteLLM passes a custom provider's ``acompletion``."""
    call: dict[str, Any] = {
        "messages": _picture_messages(),
        "api_base": None,
        "custom_prompt_dict": {},
        "model_response": ModelResponse(),
        "print_verbose": lambda *_args, **_kwargs: None,
        "encoding": None,
        "logging_obj": None,
        "optional_params": {},
    }
    return {**call, **overrides}


def _gemini_answer() -> dict[str, Any]:
    """A minimal successful Gemini generateContent answer."""
    return {
        "candidates": [{"content": {"parts": [{"text": "B"}], "role": "model"}}],
        "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1, "totalTokenCount": 2},
    }


def _code_assist(answer: dict[str, Any], sent: list[SentRequests]) -> Responder:
    """Answer project setup directly; route each inference send through ``sent[0]``."""

    def respond(request: httpx.Request) -> httpx.Response:
        """Setup gets a project id; the inference send gets ``answer``."""
        if request.url.path.endswith(":loadCodeAssist"):
            return _json_answer(200, {"cloudaicompanionProject": "project-1"})
        return sent[0](request)

    sent.append(SentRequests(lambda _request: _json_answer(200, answer)))
    return respond


def _codex_sse() -> httpx.Response:
    """A complete Codex Responses SSE answer."""
    completed: dict[str, Any] = {
        "type": "response.completed",
        "response": {
            "id": "resp_1",
            "created_at": 1,
            "model": "gpt-5.4-mini",
            "output": [
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "B"}],
                }
            ],
            "usage": {"input_tokens": 1, "output_tokens": 1},
        },
    }
    sse: str = f"event: response.completed\ndata: {json.dumps(completed)}\n\ndata: [DONE]\n\n"
    return _network_answer(200, sse.encode(), "text/event-stream")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "factory", [build_accounting_handler, build_attempt_handler], ids=["accounting", "attempt"]
)
@pytest.mark.parametrize("provider", _LITELLM_PROVIDERS)
async def test_a_litellm_call_frees_its_request_body_when_it_returns(
    cyclic_gc_off: None, monkeypatch: pytest.MonkeyPatch, provider: str, factory: Any
) -> None:
    # FEATURE: the production OOM path (OME-2004): every LiteLLM provider sends through the
    # gateway's app-lifetime handler, which outlives every call it carries.
    plugin_cls, model, payload = _LITELLM_PROVIDERS[provider]
    fake = install_fake_transport(monkeypatch)
    quiet_litellm(monkeypatch)
    sent = SentRequests(lambda _request: _json_answer(200, payload))
    fake.respond = sent
    handler = factory()
    plugin = plugin_cls()
    body: dict[str, Any] = plugin.prepare_chat_body(
        {"model": model, "messages": _picture_messages(), "max_tokens": 1}
    )
    body.setdefault("api_base", "https://provider.example/v1")
    collector = RequestAccountingCollector(
        provider=provider, requested_model=model, transport=TRANSPORT_LITELLM_ASYNC_HTTP
    )
    try:
        with bound_collector(collector):
            await plugin.chat_completion({**body, "api_key": "test-key", "client": handler})
        del collector, body
        fake.sent.clear()  # the fake's own strong list; production keeps none
        await _event_loop_settled()

        assert len(sent.refs) == 1
        assert sent.alive() == 0, "the request body outlived its call (httpx response loop)"
    finally:
        await handler.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [200, 500], ids=["answered", "upstream-error"])
async def test_a_local_provider_call_frees_its_request_body(
    cyclic_gc_off: None, default_transport: dict[str, Responder], status: int
) -> None:
    # WHY the error case too: a refused 45 MB request holds as much memory as an answered one.
    sent = SentRequests(lambda _request: _json_answer(status, OPENAI_COMPLETION))
    default_transport["respond"] = sent

    class Discovery:
        """The local server's model list, without a network call."""

        async def get(self, url: str, *, timeout_s: float, max_bytes: int) -> RawResponse:
            """One model, ``fixture:model``."""
            del url, timeout_s, max_bytes
            listing: str = json.dumps({"object": "list", "data": [{"id": "fixture:model"}]})
            return RawResponse(status=200, content_type="application/json", body=listing)

    plugin = LocalProviderPlugin(LocalPluginSettings(enabled=True))
    await plugin.discover_live_models(client=Discovery())
    body: dict[str, Any] = plugin.prepare_chat_body(
        {"model": "local/fixture:model", "messages": _picture_messages()}
    )
    if status == 200:
        await plugin.chat_completion(body)
    else:
        with pytest.raises(HTTPException) as refused:
            await plugin.chat_completion(body)
        # WHY: the caught exception's traceback holds the call's frames; drop it, as the
        # gateway's error handler does once it has answered.
        del refused
    del body
    await _event_loop_settled()

    assert len(sent.refs) == 1
    assert sent.alive() == 0, "the request body outlived its call (httpx response loop)"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [200, 500], ids=["answered", "upstream-error"])
async def test_a_remote_endpoint_call_frees_its_request_body(
    cyclic_gc_off: None, status: int
) -> None:
    # INVARIANT: the endpoint client is shared and outlives the call, as in production.
    sent = SentRequests(lambda _request: _json_answer(status, OPENAI_COMPLETION))
    async with httpx.AsyncClient(transport=httpx.MockTransport(sent)) as client:

        async def send() -> None:
            """One chat post through the shared endpoint client."""
            await post_json(
                "https://endpoint.example/v1/chat/completions",
                {"model": "m", "messages": _picture_messages()},
                api_key="test-key",
                client=client,
                decode=lambda _content_type, raw: raw,
            )

        if status == 200:
            await send()
        else:
            with pytest.raises(HTTPException) as refused:
                await send()
            # WHY: the caught exception's traceback holds the call's frames; drop it, as the
            # gateway's error handler does once it has answered.
            del refused
        await _event_loop_settled()

        assert len(sent.refs) == 1
        assert sent.alive() == 0, "the request body outlived its call (httpx response loop)"


@pytest.mark.asyncio
async def test_a_codex_call_on_its_own_client_frees_its_request_body(
    cyclic_gc_off: None, default_transport: dict[str, Responder]
) -> None:
    sent = SentRequests(lambda _request: _codex_sse())
    default_transport["respond"] = sent

    await CodexCustomLLM().acompletion(
        **_custom_llm_call(model="codex/gpt-5.4-mini", api_key="oauth-token")
    )
    await _event_loop_settled()

    assert len(sent.refs) == 1
    assert sent.alive() == 0, "the request body outlived its call (httpx response loop)"


@pytest.mark.asyncio
async def test_a_codex_call_on_an_injected_handler_frees_its_request_body(
    cyclic_gc_off: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # WHY: an accounted Codex dispatch streams through the injected LiteLLM handler, which reads
    # nothing itself (`stream=True`); the body is read and closed inside the Codex handler.
    fake = install_fake_transport(monkeypatch)
    quiet_litellm(monkeypatch)
    sent = SentRequests(lambda _request: _codex_sse())
    fake.respond = sent
    handler = build_attempt_handler()
    try:
        await CodexCustomLLM().acompletion(
            **_custom_llm_call(model="codex/gpt-5.4-mini", api_key="oauth-token", client=handler)
        )
        fake.sent.clear()  # the fake's own strong list; production keeps none
        await _event_loop_settled()

        assert len(sent.refs) == 1
        assert sent.alive() == 0, "the request body outlived its call (httpx response loop)"
    finally:
        await handler.close()


@pytest.mark.asyncio
async def test_a_gemini_api_key_call_frees_its_request_body(
    cyclic_gc_off: None, default_transport: dict[str, Responder], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "env-key")
    sent = SentRequests(lambda _request: _json_answer(200, _gemini_answer()))
    default_transport["respond"] = sent

    await GeminiCustomLLM().acompletion(
        **_custom_llm_call(model="gemini-cli/gemini-2.5-flash", api_key=None)
    )
    await _event_loop_settled()

    assert len(sent.refs) == 1
    assert sent.alive() == 0, "the request body outlived its call (httpx response loop)"


@pytest.mark.asyncio
async def test_a_gemini_oauth_call_frees_its_request_body(
    cyclic_gc_off: None, default_transport: dict[str, Responder], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    inference: list[SentRequests] = []
    default_transport["respond"] = _code_assist({"response": _gemini_answer()}, inference)

    await GeminiCustomLLM().acompletion(
        **_custom_llm_call(
            model="gemini-cli/gemini-2.5-flash",
            api_key="ya29.oauth",
            headers={GEMINI_PROFILE_HEADER: "acct:default"},
        )
    )
    await _event_loop_settled()

    assert len(inference[0].refs) == 1
    assert inference[0].alive() == 0, "the request body outlived its call (httpx response loop)"


@pytest.mark.asyncio
async def test_an_antigravity_call_frees_its_request_body(
    cyclic_gc_off: None, default_transport: dict[str, Responder]
) -> None:
    inference: list[SentRequests] = []
    default_transport["respond"] = _code_assist({"response": _gemini_answer()}, inference)

    await AntigravityCustomLLM(settings=AntigravityPluginSettings()).acompletion(
        **_custom_llm_call(
            model="antigravity/gemini-3-flash",
            api_key="ya29.oauth",
            headers={ANTIGRAVITY_PROFILE_HEADER: "acct:default"},
        )
    )
    await _event_loop_settled()

    assert len(inference[0].refs) == 1
    assert inference[0].alive() == 0, "the request body outlived its call (httpx response loop)"


@pytest.mark.asyncio
async def test_an_open_streaming_response_keeps_its_stream() -> None:
    # INVARIANT: before a response is closed its stream IS the body the caller has yet to read;
    # replacing it then would hand the caller an empty answer and leak the real connection.
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _request: _network_answer(200, b"data: B\n\n", "text/event-stream")
        )
    ) as client:
        request: httpx.Request = client.build_request("POST", "https://provider.example/v1")
        response: httpx.Response = await client.send(request, stream=True)
        release_request_body(response)

        assert await response.aread() == b"data: B\n\n"
        await response.aclose()


@pytest.mark.asyncio
async def test_two_concurrent_calls_each_get_their_own_answer_and_free_their_own_body(
    cyclic_gc_off: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # WHY: releasing replaces only the closed response's stream; the answer the caller reads is
    # the body already cached on that same response, and httpx pairs each response with the
    # request it sent. Two calls in flight at once must each still get their own answer, and
    # both bodies must go.
    # INVARIANT: the stub answers each request by what it carries, so a swapped answer fails.
    fake = install_fake_transport(monkeypatch)
    quiet_litellm(monkeypatch)

    def answer_by_sender(request: httpx.Request) -> httpx.Response:
        """Answer "A" to the call that says "call A", "B" to the one that says "call B"."""
        text: str = json.loads(request.content)["messages"][0]["content"]
        name: str = text.split(":", 1)[0].removeprefix("call ")
        choice: dict[str, Any] = {
            **OPENAI_COMPLETION["choices"][0],
            "message": {"role": "assistant", "content": name},
        }
        return _json_answer(200, {**OPENAI_COMPLETION, "choices": [choice]})

    sent = SentRequests(answer_by_sender)
    fake.respond = sent
    handler = build_accounting_handler()
    plugin = OpenRouterProviderPlugin()
    model: str = "openrouter/openai/gpt-4o-mini"

    async def ask(name: str) -> str:
        """One call whose 2 MB message names ``name``; returns the answer's text."""
        body: dict[str, Any] = plugin.prepare_chat_body(
            {
                "model": model,
                "messages": [{"role": "user", "content": f"call {name}: {_PICTURE_TEXT}"}],
                "max_tokens": 1,
            }
        )
        body.setdefault("api_base", "https://provider.example/v1")
        collector = RequestAccountingCollector(
            provider="openrouter", requested_model=model, transport=TRANSPORT_LITELLM_ASYNC_HTTP
        )
        with bound_collector(collector):
            reply: dict[str, Any] = await plugin.chat_completion(
                {**body, "api_key": "test-key", "client": handler}
            )
        return str(reply["choices"][0]["message"]["content"])

    try:
        answers: list[str] = list(await asyncio.gather(ask("A"), ask("B")))
        fake.sent.clear()  # the fake's own strong list; production keeps none
        await _event_loop_settled()

        assert answers == ["A", "B"]
        assert len(sent.refs) == 2
        assert sent.alive() == 0, "a request body outlived its call (httpx response loop)"
    finally:
        await handler.close()


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason=(
        "OME-2004 known limitation: LiteLLM raises a refused call's error before the handler's "
        "post can release the response, and the error chain keeps the response loop alive; the "
        "follow-up that breaks httpx's response/stream loop at its source flips this to a pass"
    ),
)
@pytest.mark.parametrize(
    "factory", [build_accounting_handler, build_attempt_handler], ids=["accounting", "attempt"]
)
@pytest.mark.parametrize("provider", _LITELLM_PROVIDERS)
@pytest.mark.parametrize("status", [400, 413, 429, 500])
async def test_a_refused_litellm_call_frees_its_request_body(
    cyclic_gc_off: None, monkeypatch: pytest.MonkeyPatch, provider: str, factory: Any, status: int
) -> None:
    # STORY: a 45 MB picture request the provider refuses (400/413/429/5xx) should leave memory
    # too; refusals come in bursts, and each Engine retry is a fresh body.
    # AIDEV-NOTE: strict xfail on purpose. When this starts passing, pytest fails the run, so
    # whoever fixes the refused path must drop the marker and the Known limitations bullet.
    plugin_cls, model, _payload = _LITELLM_PROVIDERS[provider]
    fake = install_fake_transport(monkeypatch)
    quiet_litellm(monkeypatch)
    sent = SentRequests(
        lambda _request: _json_answer(status, {"error": {"message": "refused", "type": "x"}})
    )
    fake.respond = sent
    handler = factory()
    plugin = plugin_cls()
    body: dict[str, Any] = plugin.prepare_chat_body(
        {"model": model, "messages": _picture_messages(), "max_tokens": 1}
    )
    body.setdefault("api_base", "https://provider.example/v1")
    collector = RequestAccountingCollector(
        provider=provider, requested_model=model, transport=TRANSPORT_LITELLM_ASYNC_HTTP
    )
    try:
        with bound_collector(collector), pytest.raises(Exception) as refused:  # noqa: PT011
            await plugin.chat_completion({**body, "api_key": "test-key", "client": handler})
        # WHY: the caught error's traceback holds the call's frames; drop it, as the gateway's
        # error handler does once it has answered.
        del refused, collector, body
        fake.sent.clear()  # the fake's own strong list; production keeps none
        await _event_loop_settled()

        assert sent.refs, "the provider was never called"
        assert sent.alive() == 0, "a refused call's request body outlived its call"
    finally:
        await handler.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", _LITELLM_PROVIDERS)
async def test_a_litellm_call_frees_its_request_body_while_its_collector_lives_on(
    cyclic_gc_off: None, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    # FEATURE: the gateway's memory under large requests (OME-1970, OME-2004).
    # WHY the collector is kept this time: the tests above drop it, as if it died with the
    # gateway request. In the running gateway it does not. The pooled provider connection,
    # LiteLLM's logging worker and the inbound keep-alive connection each keep the context it is
    # bound in, so it outlives the call by seconds to minutes. Measured 2 Dec 2026 in the
    # gateway's image: two finished 29 MB request bodies were alive beside the call in flight,
    # held only through the collector.
    # INVARIANT: a send that got its response no longer holds its request, so the body is freed
    # by reference counting even with the collector alive.
    plugin_cls, model, payload = _LITELLM_PROVIDERS[provider]
    fake = install_fake_transport(monkeypatch)
    quiet_litellm(monkeypatch)
    sent = SentRequests(lambda _request: _json_answer(200, payload))
    fake.respond = sent
    handler = build_accounting_handler()
    plugin = plugin_cls()
    body: dict[str, Any] = plugin.prepare_chat_body(
        {"model": model, "messages": _picture_messages(), "max_tokens": 1}
    )
    body.setdefault("api_base", "https://provider.example/v1")
    collector = RequestAccountingCollector(
        provider=provider, requested_model=model, transport=TRANSPORT_LITELLM_ASYNC_HTTP
    )
    try:
        with bound_collector(collector):
            await plugin.chat_completion({**body, "api_key": "test-key", "client": handler})
        del body
        fake.sent.clear()  # the fake's own strong list; production keeps none
        await _event_loop_settled()

        assert len(sent.refs) == 1
        assert sent.alive() == 0, "the accounting collector still holds a finished call's request"
        # The collector is still here, and still has the send's record.
        assert [record.outcome for record in collector.records()] == ["succeeded"]
    finally:
        await handler.close()
