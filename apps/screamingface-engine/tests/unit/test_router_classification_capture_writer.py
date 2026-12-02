from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from contextvars import copy_context
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from frozen_copy_support import COPY, capture_scope

from screamingface_engine.benchmarks.case_context import case_attempt_scope, case_scope
from screamingface_engine.capture_outcomes import (
    CALL_OCCURRENCE_HEADER,
    CAPTURE_FIELD,
    CASE_KEY_HEADER,
    CLASSIFY_ATTEMPT_HEADER,
    CLASSIFY_BINDING_HEADER,
    FROZEN_COPY_HEADER,
    CaptureOutcome,
    CaptureTally,
    Lane,
    Status,
    capture_outcomes,
    case_key_for,
    classification_request_digest,
)
from screamingface_engine.request_scope import request_scope
from screamingface_engine.world import gateway_transport
from screamingface_engine.world.classification import (
    CLASSIFICATIONS_PATH,
    RESULT_CONTRACT,
    ClassificationEndpoint,
)
from screamingface_engine.world.connector import AigatewayConfig
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.router_definition_set import (
    Declaration,
    DefinitionSet,
    bind_declarations,
)

pytestmark = pytest.mark.asyncio

_MODEL = "provider/scoring"
_BODY = {"model": _MODEL, "input": "question"}
_CASE_KEY = case_key_for("case", 2)
_LIVE = DefinitionSet({k: Declaration(k, b"", None, None) for k in ("router_1", "router_2")}, ())
_DOCUMENT = {
    "object": "classification",
    "model": _MODEL,
    "contract": RESULT_CONTRACT,
    "scores": [{"label": "yes", "score": 1}],
}


@contextmanager
def _capture(*, opened: bool = True, deadline: float | None = None) -> Iterator[CaptureTally]:
    with (
        request_scope(replace(capture_scope(), deadline=deadline)),
        capture_outcomes() as tally,
        case_scope("case"),
        case_attempt_scope(2),
    ):
        tally.mode = "capture"
        tally.frozen_copy_id = COPY if opened else None
        tally.open_failed = not opened
        tally.sealed = opened
        yield tally


@asynccontextmanager
async def _endpoint(
    handle: Callable[[httpx.Request], httpx.Response],
) -> AsyncIterator[ClassificationEndpoint]:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), base_url="http://gateway.test"
    ) as client:
        yield ClassificationEndpoint(client, AigatewayConfig())


async def _classify(endpoint: ClassificationEndpoint, binding: str = "router_1") -> str:
    result, _ = await endpoint.router_classify(_MODEL, "question", binding)
    return result


@pytest.mark.parametrize("header", ["stored", "failed", "refused", None])
async def test_live_response_records_one_classification_outcome(header: str | None) -> None:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        headers = {CAPTURE_FIELD: header} if header else {}
        return httpx.Response(200, json=_DOCUMENT, headers=headers)

    async with _endpoint(handle) as endpoint:
        with _capture() as tally, bind_declarations(_LIVE):
            assert json.loads(await _classify(endpoint)) == _DOCUMENT
    (request,) = requests
    assert (request.method, request.url.path, json.loads(request.content)) == (
        "POST",
        CLASSIFICATIONS_PATH,
        _BODY,
    )
    assert request.headers[FROZEN_COPY_HEADER] == COPY
    assert request.headers[CASE_KEY_HEADER] == _CASE_KEY
    assert request.headers[CLASSIFY_BINDING_HEADER] == "router_1"
    assert request.headers[CLASSIFY_ATTEMPT_HEADER] == "2"
    assert request.headers[CALL_OCCURRENCE_HEADER] == "0"
    (outcome,) = tally.outcomes
    assert (outcome.lane, outcome.status, outcome.answered) == (
        "classify",
        header or "missing",
        True,
    )
    assert (outcome.case_id, outcome.case_key, outcome.occurrence) == ("case", _CASE_KEY, 0)
    assert outcome.digest == classification_request_digest(_BODY, "router_1", 2)
    assert tally.status() == ("complete" if header == "stored" else "partial")


async def test_failed_open_leaves_the_live_request_untagged() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == CLASSIFICATIONS_PATH
        assert all(
            name not in request.headers
            for name in (FROZEN_COPY_HEADER, CALL_OCCURRENCE_HEADER, CLASSIFY_BINDING_HEADER)
        )
        return httpx.Response(200, json=_DOCUMENT)

    async with _endpoint(handle) as endpoint:
        with _capture(opened=False) as tally, bind_declarations(_LIVE):
            assert json.loads(await _classify(endpoint)) == _DOCUMENT
    assert tally.outcomes == [] and tally.occurrences == {}
    assert tally.attributes()["capture.partial.open"] == 1


async def test_invalid_model_precedes_capture_accounting(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected(*_: object) -> Any:
        pytest.fail("invalid model entered transport or accounting")

    monkeypatch.setattr(gateway_transport, "_report_unpriced_call", unexpected)
    async with _endpoint(unexpected) as endpoint:
        with (
            _capture() as tally,
            bind_declarations(_LIVE),
            pytest.raises(RunnerRequestError) as caught,
        ):
            await endpoint.router_classify("unqualified", "question", "router_1")
    assert caught.value.code == "classifier_not_found"
    assert tally.outcomes == [] and tally.occurrences == {}


async def test_missing_revoked_or_undeclared_binding_has_no_capture_effect() -> None:
    def unexpected(_: httpx.Request) -> httpx.Response:
        pytest.fail("a refused classification started HTTP")

    async with _endpoint(unexpected) as endpoint:
        with _capture() as tally:
            with pytest.raises(RunnerRequestError) as missing:
                await _classify(endpoint)
            assert missing.value.code == "router_definition_invalid"
            with bind_declarations(_LIVE):
                late = copy_context()
                with pytest.raises(RunnerRequestError) as undeclared:
                    await _classify(endpoint, "router_3")
                assert undeclared.value.code == "router_definition_invalid"
            with pytest.raises(RunnerRequestError) as revoked:
                await asyncio.create_task(_classify(endpoint), context=late)
            assert revoked.value.code == "router_definition_invalid"
    assert tally.outcomes == [] and tally.occurrences == {}


async def test_absorbed_refusal_does_not_stop_later_member_but_ends_the_lease() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.headers[CLASSIFY_BINDING_HEADER] == "router_1"
        assert request.headers[CALL_OCCURRENCE_HEADER] == "0"
        return httpx.Response(200, json=_DOCUMENT, headers={CAPTURE_FIELD: "stored"})

    async with _endpoint(handle) as endpoint:
        with _capture() as tally, pytest.raises(RunnerRequestError) as terminal:
            with bind_declarations(_LIVE, terminal=True):
                with pytest.raises(RunnerRequestError):
                    await _classify(endpoint, "router_3")
                assert tally.outcomes == [] and tally.occurrences == {}
                assert json.loads(await _classify(endpoint)) == _DOCUMENT
    assert terminal.value.code == "router_definition_invalid"
    assert len(tally.outcomes) == len(tally.occurrences) == 1


@pytest.mark.parametrize(
    ("failures", "deadline_bound", "status"),
    [
        ([httpx.ConnectError] * 8, False, "error"),
        ([httpx.ReadError] + [httpx.ConnectError] * 7, False, "ambiguous"),
        ([httpx.RemoteProtocolError] * 8, False, "ambiguous"),
        ([httpx.ConnectTimeout], True, "error"),
        ([httpx.PoolTimeout], True, "error"),
        ([httpx.ReadTimeout], True, "ambiguous"),
        ([httpx.WriteTimeout], True, "ambiguous"),
        ([httpx.ReadError, httpx.ConnectTimeout], True, "ambiguous"),
        ([asyncio.CancelledError], False, "error"),
        ([httpx.ReadError, asyncio.CancelledError], False, "ambiguous"),
    ],
)
async def test_transport_ending_records_one_outcome_and_propagates_exact_error(
    monkeypatch: pytest.MonkeyPatch,
    failures: list[type[BaseException]],
    deadline_bound: bool,
    status: Status,
) -> None:
    script = iter(failures)
    requests: list[httpx.Request] = []
    raised: list[BaseException] = []
    original = gateway_transport._post_completion

    async def observe(*args: Any, **kwargs: Any) -> tuple[httpx.Response, bool]:
        try:
            return await original(*args, **kwargs)
        except BaseException as exc:
            raised.append(exc)
            raise

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        raise next(script)("transport ended")

    # Keep the real attempt loop and timeout classification, without backoff wall time.
    monkeypatch.setattr(gateway_transport, "_retry_transport", AsyncMock())
    monkeypatch.setattr(gateway_transport, "_post_completion", observe)
    deadline = time.monotonic() + 10 if deadline_bound else None
    async with _endpoint(handle) as endpoint:
        with (
            _capture(deadline=deadline) as tally,
            bind_declarations(_LIVE),
            pytest.raises((gateway_transport.ResolutionError, asyncio.CancelledError)) as caught,
        ):
            await _classify(endpoint)
    assert raised == [caught.value] and raised[0] is caught.value
    if isinstance(caught.value, gateway_transport.ResolutionError):
        assert caught.value.code == (
            "aigateway_deadline_exceeded" if deadline_bound else "aigateway_transport_error"
        )
    (outcome,) = tally.outcomes
    assert (outcome.lane, outcome.status, outcome.answered) == ("classify", status, False)
    assert outcome.case_id == "case" and outcome.occurrence == 0
    assert len(requests) == min(len(failures), gateway_transport._TRANSPORT_RETRIES + 1)
    assert {request.headers[CALL_OCCURRENCE_HEADER] for request in requests} == {"0"}


async def test_retry_reuses_occurrence_and_each_binding_has_its_own_digest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    keys: list[tuple[str, str]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        headers = request.headers
        keys.append((headers[CLASSIFY_BINDING_HEADER], headers[CALL_OCCURRENCE_HEADER]))
        if len(keys) == 1:
            raise httpx.ReadError("reply gone", request=request)
        return httpx.Response(200, json=_DOCUMENT, headers={CAPTURE_FIELD: "stored"})

    monkeypatch.setattr(gateway_transport, "_retry_transport", AsyncMock())
    async with _endpoint(handle) as endpoint:
        with _capture() as tally, bind_declarations(_LIVE):
            await _classify(endpoint)
            await _classify(endpoint, "router_2")
            await _classify(endpoint)
    assert keys == [("router_1", "0"), ("router_1", "0"), ("router_2", "0"), ("router_1", "1")]
    first, sibling, repeat = tally.outcomes
    assert (first.status, first.answered) == ("ambiguous", True)
    assert sibling.status == repeat.status == "stored"
    assert first.digest == repeat.digest and first.digest != sibling.digest


@pytest.mark.parametrize("status", [200, 400])
async def test_projection_refusal_does_not_record_a_second_outcome(status: int) -> None:
    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status, json={"detail": "unknown provider: provider"}, headers={CAPTURE_FIELD: "stored"}
        )

    async with _endpoint(handle) as endpoint:
        with _capture() as tally, bind_declarations(_LIVE), pytest.raises(RunnerRequestError):
            await _classify(endpoint)
    (outcome,) = tally.outcomes
    assert (outcome.status, outcome.answered) == ("stored", True)


@pytest.mark.parametrize(
    ("lane", "status", "final"),
    [
        ("chat", "error", "complete"),
        ("tool", "error", "complete"),
        ("classify", "stored", "complete"),
        ("classify", "missing", "partial"),
        ("classify", "failed", "partial"),
        ("classify", "refused", "partial"),
        ("classify", "error", "partial"),
        ("classify", "ambiguous", "partial"),
    ],
)
async def test_failed_case_forgives_chat_and_tools_but_not_classify(
    lane: Lane, status: Status, final: str
) -> None:
    with _capture() as tally:
        tally.case_results["case"] = False
        tally.outcomes.extend(
            [
                CaptureOutcome(
                    "chat",
                    "stored",
                    "proof",
                    "case",
                    _CASE_KEY,
                    0,
                    replay_failure="model_token_cap",
                ),
                CaptureOutcome(lane, status, "call", "case", _CASE_KEY, 0, answered=False),
            ]
        )
    assert tally.status() == final
