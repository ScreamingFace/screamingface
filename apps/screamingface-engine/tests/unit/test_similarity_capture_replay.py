"""Capture and replay of a similarity call through the frozen-copy tool lane (OME-2183, unit 4).

FEATURE: OME-2183 unit 4 (PRD similarity-call section 7: SC-3, SC-4, SC-5, SC-6, SC-17, SC-27, the
cancel part of SC-16, and SC-29). Capture stores the SIMILARITY_RESULT text as one tool entry; a
replay reads it back and makes no embedding call (contracts C5, plan P2).
STORY: as an operator who replays a captured Run, I get the same similarity matrix with no paid
call.
INVARIANT: no network. The aigateway is a `httpx.MockTransport` fake, and the embedding server is a
fake of the EmbeddingClient port or a stub transport.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from decimal import Decimal
from typing import Any, Literal

import httpx
import pytest
from combine_similarity_support import SIMILARITY_MODEL, similarity_intent
from combine_support import context_text
from frozen_copy_support import (
    COPY,
    TOOL_LOOKUP,
    TOOL_RESULTS,
    Gateway,
    capture_scope,
    replay_scope,
)
from similarity_stub_server import (
    BASE_URL,
    BINDING,
    OUTPUTS,
    TEST_KEY,
    ScriptedEmbeddingClient,
    StubEmbeddingServer,
    capture_usage,
    similarity_endpoint,
    stub_vector,
)

from screamingface_engine.capture_outcomes import (
    CALL_OCCURRENCE_HEADER,
    CaptureOutcome,
    CaptureTally,
    capture_outcomes,
)
from screamingface_engine.combine.similarity import parse_similarity_result
from screamingface_engine.operation_calls import OperationCall, capture_operation_calls
from screamingface_engine.request_scope import RequestScope, request_scope
from screamingface_engine.world.embedding_client import (
    EMBEDDING_UNAVAILABLE,
    EmbeddingCallError,
    EmbeddingClient,
    EmbeddingReply,
    OpenAIEmbeddingClient,
)
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.similarity import SimilarityEndpoint, similarity_description
from screamingface_engine.world.similarity_matrix import (
    distinct_texts,
    result_text,
    similarity_rows,
)

Mode = Literal["capture", "replay"]


def _endpoint(http: httpx.AsyncClient, client: EmbeddingClient) -> SimilarityEndpoint:
    return similarity_endpoint(client, gateway_client=http)


@contextmanager
def _frozen(mode: Mode) -> Iterator[tuple[CaptureTally, list[OperationCall]]]:
    """A run scope in capture or replay mode, with the tally mode set as the executor sets it."""
    scope = capture_scope() if mode == "capture" else replay_scope()
    with request_scope(scope), capture_outcomes() as tally, capture_operation_calls() as calls:
        tally.mode, tally.frozen_copy_id = mode, COPY
        yield tally, calls


async def _call(endpoint: SimilarityEndpoint, outputs: Sequence[str] = OUTPUTS) -> str:
    return await endpoint(context_text(list(outputs)), similarity_intent(len(outputs)), BINDING)


def _stored(
    outputs: Sequence[str] = OUTPUTS, *, model: str = SIMILARITY_MODEL, members: int | None = None
) -> str:
    """The SIMILARITY_RESULT text a capture run stored for these voter values."""
    texts = distinct_texts(outputs)
    count = len(outputs) if members is None else members
    return result_text(
        model=model,
        dimensions=8,
        members=[f"member_{index}" for index in range(1, count + 1)],
        values=outputs,
        rows=similarity_rows(outputs, texts, [stub_vector(text) for text in texts]),
        input_tokens=12,
        cost_usd="0.00001",
    )


def _answering(text: str) -> Gateway:
    return Gateway(tool_lookup=lambda _r: httpx.Response(200, json={"result": text}))


def _tool_outcomes(tally: CaptureTally) -> list[CaptureOutcome]:
    return [outcome for outcome in tally.outcomes if outcome.lane == "tool"]


@pytest.fixture
def usage(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    # WHY a local fixture: ruff F811 flags an imported fixture used as a parameter.
    return capture_usage(monkeypatch)


# --- SC-3, SC-4: a replay reads the stored result and calls no server -----------------------------


@pytest.mark.asyncio
async def test_a_replay_returns_the_stored_result_and_makes_no_embedding_call(
    usage: list[dict[str, Any]],
) -> None:
    """SC-S9, P2: the stored text verbatim; cost "0", one cache hit, the stored token count."""
    stored = _stored()
    gateway = _answering(stored)
    client = ScriptedEmbeddingClient()

    async with gateway.client() as http:
        with _frozen("replay") as (tally, calls):
            result = await _call(_endpoint(http, client))

    assert result == stored
    assert client.calls == []
    [(headers, body)] = gateway.calls(TOOL_LOOKUP)
    assert body == {"description": similarity_description(SIMILARITY_MODEL, OUTPUTS)}
    assert headers[CALL_OCCURRENCE_HEADER] == "0"
    assert gateway.calls(TOOL_RESULTS) == []
    [call] = calls
    assert call.accounting is not None
    assert call.accounting.usage.cost_usd == "0"
    assert call.accounting.usage.input_tokens == 12
    assert (call.accounting.cache.hits, call.accounting.cache.bypasses) == (1, 0)
    # WHY the original numbers: a Budget is charged as a replayed chat call charges it.
    assert call.signal_accounting is not None
    assert call.signal_accounting.cost_usd == pytest.approx(0.00001)
    assert [(record["cost_usd"], record["input_tokens"]) for record in usage] == [(Decimal(0), 0)]
    assert tally.outcomes == []


@pytest.mark.asyncio
async def test_a_replay_miss_is_frozen_copy_miss_and_computes_nothing() -> None:
    """SC-S9: the lookup error passes through; nothing is invented."""
    gateway = Gateway(tool_lookup=lambda _r: httpx.Response(404, json={}))
    client = ScriptedEmbeddingClient()

    async with gateway.client() as http:
        with _frozen("replay") as (_tally, calls), pytest.raises(RunnerRequestError) as caught:
            await _call(_endpoint(http, client))

    assert (caught.value.code, caught.value.permanent) == ("frozen_copy_miss", True)
    assert client.calls == []
    assert calls == []


@pytest.mark.parametrize(
    "stored",
    [
        pytest.param(_stored(("Paris", "It is Paris", "Nice")), id="other-texts"),
        pytest.param(_stored(model="openai/text-embedding-3-small"), id="other-model"),
        pytest.param("not json", id="not-a-result"),
    ],
)
@pytest.mark.asyncio
async def test_a_stored_result_that_does_not_match_the_step_is_similarity_mismatch(
    stored: str,
) -> None:
    """SC-S9: the replay checks INV-S1..S3 and the model of the step."""
    client = ScriptedEmbeddingClient()

    async with _answering(stored).client() as http:
        with _frozen("replay"), pytest.raises(RunnerRequestError) as caught:
            await _call(_endpoint(http, client))

    assert (caught.value.code, caught.value.permanent) == ("similarity_mismatch", True)
    assert client.calls == []


@pytest.mark.asyncio
async def test_a_replay_with_no_tally_bound_fails_loudly() -> None:
    """INVARIANT: with no tally, each call would send occurrence 0."""
    gateway = _answering(_stored())

    async with gateway.client() as http:
        with request_scope(replay_scope()), pytest.raises(RuntimeError, match="tally"):
            await _call(_endpoint(http, ScriptedEmbeddingClient()))

    assert gateway.requests == []


# --- SC-5, SC-6: capture stores one tool entry ---------------------------------------------------


@pytest.mark.asyncio
async def test_a_capture_stores_one_tool_entry_with_the_similarity_description() -> None:
    """SC-S8, contracts C5: one entry, one occurrence on the lane tool."""
    gateway = Gateway()
    client = ScriptedEmbeddingClient()

    async with gateway.client() as http:
        with _frozen("capture") as (tally, _calls):
            result = await _call(_endpoint(http, client))

    assert len(client.calls) == 1
    [(headers, body)] = gateway.calls(TOOL_RESULTS)
    description = similarity_description(SIMILARITY_MODEL, OUTPUTS)
    assert body == {"description": description, "result": result}
    assert description["arguments"] == {
        "model": SIMILARITY_MODEL,
        "digests": list(parse_similarity_result(result).digests),
    }
    assert headers[CALL_OCCURRENCE_HEADER] == "0"
    [outcome] = _tool_outcomes(tally)
    assert (outcome.status, outcome.occurrence, outcome.answered) == ("stored", 0, True)
    assert gateway.calls(TOOL_LOOKUP) == []


@pytest.mark.asyncio
async def test_a_failed_store_is_a_failed_outcome_and_the_answer_does_not_change() -> None:
    """SC-S8: the capture is partial; the route still returns the matrix."""
    gateway = Gateway(tool_store=lambda _r: httpx.Response(500))

    async with gateway.client() as http:
        endpoint = _endpoint(http, ScriptedEmbeddingClient())
        with _frozen("capture") as (tally, _calls):
            result = await _call(endpoint)
        with request_scope(RequestScope(origin="run")), capture_operation_calls():
            plain = await _call(endpoint)

    assert result == plain
    [outcome] = _tool_outcomes(tally)
    assert (outcome.status, outcome.occurrence) == ("failed", 0)


# --- SC-17: no call, no entry, no occurrence ----------------------------------------------------


@pytest.mark.parametrize("mode", ["capture", "replay"])
@pytest.mark.asyncio
async def test_no_call_necessary_stores_nothing_and_takes_no_occurrence(mode: Mode) -> None:
    """SC-S10: equal texts need no call, so the copy is not used in capture or in replay."""
    gateway = Gateway()
    client = ScriptedEmbeddingClient()

    async with gateway.client() as http:
        with _frozen(mode) as (tally, _calls):
            result = await _call(_endpoint(http, client), ("Paris", "Paris"))

    assert parse_similarity_result(result).matrix == ((1.0, 1.0), (1.0, 1.0))
    assert gateway.requests == []
    assert client.calls == []
    assert tally.occurrences == {}
    assert tally.outcomes == []


# --- SC-27: a retry of the source takes the next occurrence --------------------------------------


@pytest.mark.asyncio
async def test_a_retry_after_a_transient_failure_takes_the_next_occurrence() -> None:
    """SC-S17: the failed attempt keeps occurrence 0; the second attempt stores at 1."""
    failure = EmbeddingCallError("down", code=EMBEDDING_UNAVAILABLE, permanent=False, status=503)
    gateway = Gateway()

    async with gateway.client() as http:
        with _frozen("capture") as (tally, _calls):
            with pytest.raises(EmbeddingCallError):
                await _call(_endpoint(http, ScriptedEmbeddingClient(failure)))
            await _call(_endpoint(http, ScriptedEmbeddingClient()))

    first, second = _tool_outcomes(tally)
    assert (first.status, first.answered, first.occurrence) == ("error", False, 0)
    assert (second.status, second.answered, second.occurrence) == ("stored", True, 1)
    [(headers, _body)] = gateway.calls(TOOL_RESULTS)
    assert headers[CALL_OCCURRENCE_HEADER] == "1"


# --- SC-16: a cancel stores nothing --------------------------------------------------------------


class _HangingClient:
    """An embedding client whose call never ends; `called` is set when the call starts."""

    def __init__(self) -> None:
        self.called = asyncio.Event()

    async def embed(
        self, model: str, texts: Sequence[str], *, deadline: float | None
    ) -> EmbeddingReply:
        self.called.set()
        await asyncio.Event().wait()
        raise AssertionError("the hanging call ended")


@pytest.mark.asyncio
async def test_a_cancelled_call_stores_nothing_and_records_an_error_outcome() -> None:
    """SC-S16: the call is cancelled, no entry is posted, the occurrence is not answered."""
    gateway = Gateway()
    client = _HangingClient()

    async with gateway.client() as http:
        with _frozen("capture") as (tally, _calls):
            task = asyncio.create_task(_call(_endpoint(http, client)))
            await client.called.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    assert gateway.calls(TOOL_RESULTS) == []
    [outcome] = _tool_outcomes(tally)
    assert (outcome.status, outcome.answered, outcome.occurrence) == ("error", False, 0)


# --- SC-29: the key is in no stored entry --------------------------------------------------------


@pytest.mark.asyncio
async def test_the_key_is_in_no_stored_entry_result_log_or_accounting(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """SC-S22: the real adapter sends the key to the embedding server only."""
    server = StubEmbeddingServer()
    client = OpenAIEmbeddingClient(BASE_URL, TEST_KEY, transport=server.transport())
    gateway = Gateway()
    caplog.set_level(logging.DEBUG)

    async with gateway.client() as http:
        with _frozen("capture") as (_tally, calls):
            result = await _call(_endpoint(http, client))

    [request] = server.requests
    assert request.headers["authorization"] == f"Bearer {TEST_KEY}"
    [(headers, body)] = gateway.calls(TOOL_RESULTS)
    assert TEST_KEY not in json.dumps(body)
    assert TEST_KEY not in json.dumps(dict(headers))
    assert TEST_KEY not in result
    assert TEST_KEY not in caplog.text
    [call] = calls
    assert call.accounting is not None
    assert TEST_KEY not in call.accounting.model_dump_json()


# --- a normal run does not use the frozen copy --------------------------------------------------


@pytest.mark.parametrize("bind_tally", [True, False])
@pytest.mark.asyncio
async def test_a_normal_run_sends_no_request_to_the_frozen_copy(bind_tally: bool) -> None:
    gateway = Gateway()
    client = ScriptedEmbeddingClient()

    async with gateway.client() as http:
        endpoint = _endpoint(http, client)
        with request_scope(RequestScope(origin="run")), capture_operation_calls():
            if bind_tally:
                with capture_outcomes():
                    await _call(endpoint)
            else:
                await _call(endpoint)

    assert len(client.calls) == 1
    assert gateway.requests == []
