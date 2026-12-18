"""The embedding client cuts a slow reply body at the attempt limit (OME-2183 unit 3, SC-16).

STORY: an embedding server that sends its reply body slowly cannot hold a Case longer than the
time that the Run has left. Each attempt has one limit for the whole attempt, not one limit for
each read. The replies come from an ``httpx.MockTransport``: no network.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator

import httpx
import pytest
from similarity_stub_server import BASE_URL, MODEL, TEST_KEY, RecordingSleep

from screamingface_engine.world import embedding_client
from screamingface_engine.world.embedding_client import (
    EMBEDDING_UNAVAILABLE,
    RETRY_DELAY_S,
    EmbeddingCallError,
    OpenAIEmbeddingClient,
)

TEXTS = ("a", "b")


class _SlowBody(httpx.AsyncByteStream):
    """A 200 body that sends one byte each 0.05 s: about 5 s in total, so a run never hangs."""

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for _ in range(100):
            await asyncio.sleep(0.05)
            yield b" "


def _slow_client() -> tuple[OpenAIEmbeddingClient, RecordingSleep]:
    sleep = RecordingSleep()
    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=_SlowBody()))
    return OpenAIEmbeddingClient(BASE_URL, TEST_KEY, transport=transport, sleep=sleep), sleep


@pytest.mark.asyncio
async def test_a_slow_body_is_cut_at_the_deadline() -> None:
    client, _ = _slow_client()
    started = time.monotonic()
    with pytest.raises(EmbeddingCallError) as caught:
        await client.embed(MODEL, TEXTS, deadline=time.monotonic() + 0.3)
    elapsed = time.monotonic() - started
    assert caught.value.code == EMBEDDING_UNAVAILABLE
    assert caught.value.permanent is False
    assert elapsed < 2.0


@pytest.mark.asyncio
async def test_with_no_deadline_each_attempt_is_cut_at_the_attempt_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(embedding_client, "ATTEMPT_TIMEOUT_S", 0.2)
    client, sleep = _slow_client()
    started = time.monotonic()
    with pytest.raises(EmbeddingCallError) as caught:
        await client.embed(MODEL, TEXTS, deadline=None)
    elapsed = time.monotonic() - started
    assert caught.value.code == EMBEDDING_UNAVAILABLE
    assert caught.value.permanent is False
    assert sleep.delays == [RETRY_DELAY_S]
    assert elapsed < 2.0
