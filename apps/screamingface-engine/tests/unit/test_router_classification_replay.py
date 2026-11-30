"""C9 Engine reader: a Router scoring replay uses only the retained Gateway classification."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import asynccontextmanager, contextmanager, nullcontext
from dataclasses import dataclass, field
from typing import Any, cast

import httpx
import pytest
from router_support import (
    ROUTER,
    accepted,
    admit_step,
    fixed_definition,
    router_gateway,
    spec_text,
    step,
)
from routing_support import CALLER, CLASSIFIER, world_config

from screamingface_engine.benchmarks.case_context import case_attempt_scope, case_scope
from screamingface_engine.capture_outcomes import (
    CALL_OCCURRENCE_HEADER,
    CASE_KEY_HEADER,
    CLASSIFY_ATTEMPT_HEADER,
    CLASSIFY_BINDING_HEADER,
    CaptureTally,
    call_key_for_classification,
    capture_outcomes,
    case_key_for,
    classification_request_digest,
)
from screamingface_engine.error_text import CONTROL_PLANE_TERMINAL_CODES
from screamingface_engine.operation_accounting import SignalAccounting
from screamingface_engine.operation_calls import (
    AttemptFact,
    capture_operation_calls,
    current_attempt_facts,
)
from screamingface_engine.request_scope import RequestScope, request_scope
from screamingface_engine.world import gateway_transport
from screamingface_engine.world.classification import ClassificationEndpoint
from screamingface_engine.world.connector import AigatewayConfig
from screamingface_engine.world.factory import build_world
from screamingface_engine.world.router_steps import ROUTER_CLASSIFY_ROUTE
from url4.core.errors import ResolutionError
from url4.peer.server import Url4Node
from url4.wire.subrequest import encode_subrequest

pytestmark = pytest.mark.no_default_scope

_COPY = "6f1c2b0e-4c0a-4d7e-9a53-2f4f0f3a9b11"
_REPLAY_PATH = f"/v1/frozen-copies/{_COPY}/classifications"
_BODY = {"model": CLASSIFIER, "input": "Which route fits?"}
_SCORES = [
    {"label": "general", "score": 0.05},
    {"label": "code", "score": 0.9},
    {"label": "math", "score": 0.05},
]


def _aigw(amount: str | None = "0.004") -> dict[str, Any]:
    reference = None
    if amount is not None:
        reference = {
            "kind": "cached_final_response",
            "coverage": "final_successful_response_only",
            "incurred_in_current_request": False,
            "usage": {
                "status": "complete",
                "source": "cached_converted_response",
                "input": {"total": 200, "uncached": 200},
                "output": {"total": 50},
            },
            "direct_cost": {"status": "reported", "amount": amount, "unit": "usd", "source": "x"},
            "latency": {"provider_latency_ms": 90},
        }
    return {
        "usage_accounting": {
            "capture_status": "complete",
            "omitted_attempts": 0,
            "attempts": [],
            "cache": {"status": "hit", "reference": reference},
        },
        "request_economics": {"direct_cost_status": "not_applicable"},
        "frozen_copy_replay": True,
    }


def _success(aigw: object = None) -> httpx.Response:
    body: dict[str, Any] = {
        "object": "classification",
        "model": CLASSIFIER,
        "contract": "classification-scores-v1",
        "scores": _SCORES,
    }
    if aigw is not None:
        body["_aigw"] = aigw
    return httpx.Response(
        200,
        headers={"X-AIGW-Replay": "hit", "X-AIGW-Upstream-Attempts": "0"},
        json=body,
    )


@dataclass
class Gateway:
    steps: list[httpx.Response | BaseException] = field(default_factory=lambda: [_success(_aigw())])
    requests: list[httpx.Request] = field(default_factory=list)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path != _REPLAY_PATH:
            raise AssertionError(f"live Gateway path reached: {request.url.path}")
        step = self.steps[min(len(self.requests) - 1, len(self.steps) - 1)]
        if isinstance(step, BaseException):
            raise step
        return step

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(self.handle), base_url="http://aigateway.test"
        )


def _scope() -> RequestScope:
    return RequestScope(origin="run", identity_headers=CALLER, replay_frozen_copy=_COPY)


@contextmanager
def _attempt(number: int | None) -> Iterator[None]:
    if number is None:
        with nullcontext():
            yield
    else:
        with case_attempt_scope(number):
            yield


async def _endpoint_calls(
    gateway: Gateway, calls: list[tuple[str, str, int | None]]
) -> tuple[list[tuple[str, SignalAccounting | None]], CaptureTally]:
    answers: list[tuple[str, SignalAccounting | None]] = []
    async with gateway.client() as client:
        endpoint = ClassificationEndpoint(client, AigatewayConfig())
        with request_scope(_scope()), capture_outcomes() as tally:
            tally.mode, tally.frozen_copy_id = "replay", _COPY
            for case_id, binding, attempt in calls:
                with case_scope(case_id), _attempt(attempt):
                    answers.append(
                        await endpoint.router_classify(CLASSIFIER, _BODY["input"], binding)
                    )
    return answers, tally


def test_classify_identity_is_the_exact_gateway_preimage_and_headers() -> None:
    digest = classification_request_digest(_BODY, ROUTER, None)

    assert digest == gateway_transport.request_digest(
        {"kind": "classify", "request": _BODY, "binding": ROUTER}
    )
    assert call_key_for_classification("a" * 32, 3, ROUTER, None) == {
        CASE_KEY_HEADER: "a" * 32,
        CALL_OCCURRENCE_HEADER: "3",
        CLASSIFY_BINDING_HEADER: ROUTER,
    }
    assert call_key_for_classification("", 0, ROUTER, 2) == {
        CALL_OCCURRENCE_HEADER: "0",
        CLASSIFY_BINDING_HEADER: ROUTER,
        CLASSIFY_ATTEMPT_HEADER: "2",
    }


@pytest.mark.parametrize("binding", ["router_0", "router_01", "router_+1", "router_ 1", "router_١"])
def test_classify_identity_refuses_every_noncanonical_binding(binding: str) -> None:
    with pytest.raises(ValueError, match="binding"):
        classification_request_digest(_BODY, binding, None)


def test_replay_admit_runs_metadata_preflight_and_no_live_classification() -> None:
    gateway = router_gateway()

    document = json.loads(admit_step(gateway, spec_text(fixed_definition()), scope=_scope()))

    assert set(document) == {"input", "spec"}
    assert gateway.calls()
    assert all(method == "GET" for method, _path, _model in gateway.calls())


@pytest.mark.asyncio
async def test_replay_sends_only_the_exact_gateway_wire_and_decodes_accounting(monkeypatch) -> None:
    gateway = Gateway()
    usage: list[dict[str, Any]] = []
    monkeypatch.setattr(
        gateway_transport, "current_usage_sink", lambda: lambda **row: usage.append(row)
    )

    (answer,), _ = await _endpoint_calls(gateway, [("case-a", ROUTER, None)])

    document, signal = answer
    assert json.loads(document) == {
        "object": "classification",
        "model": CLASSIFIER,
        "contract": "classification-scores-v1",
        "scores": _SCORES,
    }
    assert signal == SignalAccounting(
        cost_usd=0.004, latency_ms=90.0, tokens_in=200.0, tokens_out=50.0
    )
    (request,) = gateway.requests
    assert request.url.path == _REPLAY_PATH
    assert json.loads(request.content) == _BODY
    assert request.headers[CLASSIFY_BINDING_HEADER] == ROUTER
    assert request.headers[CALL_OCCURRENCE_HEADER] == "0"
    assert request.headers[CASE_KEY_HEADER] == case_key_for("case-a", 1)
    assert CLASSIFY_ATTEMPT_HEADER not in request.headers
    assert request.headers["X-User-Email"] == CALLER["X-User-Email"]
    assert usage == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("aigw", "expected"),
    [
        (None, SignalAccounting()),
        ({"usage_accounting": "malformed"}, SignalAccounting()),
        (
            _aigw("0"),
            SignalAccounting(cost_usd=0.0, latency_ms=90.0, tokens_in=200.0, tokens_out=50.0),
        ),
        (
            _aigw("0.004"),
            SignalAccounting(cost_usd=0.004, latency_ms=90.0, tokens_in=200.0, tokens_out=50.0),
        ),
    ],
    ids=["missing", "malformed", "measured-zero", "positive"],
)
async def test_replay_accounting_is_fail_open_and_keeps_captured_price_parity(
    aigw: object, expected: SignalAccounting
) -> None:
    (answer,), _ = await _endpoint_calls(
        Gateway(steps=[_success(aigw)]), [("case-a", ROUTER, None)]
    )

    assert answer[1] == expected


@pytest.mark.asyncio
async def test_binding_occurrence_and_case_attempt_each_keep_their_own_identity() -> None:
    gateway = Gateway(steps=[_success(_aigw())])
    calls = [
        ("case-a", "router_1", None),
        ("case-a", "router_2", None),
        ("case-a", "router_1", None),
        ("case-a", "router_1", 2),
        ("case-a", "router_1", 2),
        ("case-b", "router_1", None),
    ]

    await _endpoint_calls(gateway, calls)

    headers = [request.headers for request in gateway.requests]
    assert [h[CLASSIFY_BINDING_HEADER] for h in headers] == [c[1] for c in calls]
    assert [h[CALL_OCCURRENCE_HEADER] for h in headers] == ["0", "0", "1", "0", "1", "0"]
    assert [h.get(CLASSIFY_ATTEMPT_HEADER) for h in headers] == [None, None, None, "2", "2", None]
    assert [h.get(CASE_KEY_HEADER) for h in headers] == [
        case_key_for("case-a", 1),
        case_key_for("case-a", 1),
        case_key_for("case-a", 1),
        case_key_for("case-a", 2),
        case_key_for("case-a", 2),
        case_key_for("case-b", 1),
    ]


@pytest.mark.asyncio
async def test_transport_retry_reuses_the_already_allocated_complete_key(monkeypatch) -> None:
    request = httpx.Request("POST", _REPLAY_PATH)
    gateway = Gateway(steps=[httpx.ConnectError("lost", request=request), _success(_aigw())])

    async def no_wait(_attempt: int, _delay: float) -> None:
        return None

    monkeypatch.setattr(gateway_transport, "_wait_to_retry", no_wait)
    await _endpoint_calls(gateway, [("case-a", ROUTER, 2)])

    assert len(gateway.requests) == 2
    first, second = gateway.requests
    names = (
        CASE_KEY_HEADER,
        CALL_OCCURRENCE_HEADER,
        CLASSIFY_BINDING_HEADER,
        CLASSIFY_ATTEMPT_HEADER,
    )
    assert {name: first.headers.get(name) for name in names} == {
        name: second.headers.get(name) for name in names
    }


@pytest.mark.asyncio
async def test_exhausted_transport_is_one_permanent_unavailable_call_with_no_live_fallback(
    monkeypatch,
) -> None:
    request = httpx.Request("POST", _REPLAY_PATH)
    gateway = Gateway(
        steps=[
            httpx.ConnectError("first", request=request),
            httpx.ConnectError("last", request=request),
        ]
    )
    usage: list[dict[str, Any]] = []

    async def no_wait(_attempt: int, _delay: float) -> None:
        return None

    monkeypatch.setattr(gateway_transport, "_wait_to_retry", no_wait)
    monkeypatch.setattr(
        gateway_transport, "current_usage_sink", lambda: lambda **row: usage.append(row)
    )
    async with gateway.client() as client:
        endpoint = ClassificationEndpoint(client, AigatewayConfig())
        with request_scope(_scope()), capture_outcomes() as tally, case_scope("case-a"):
            tally.mode, tally.frozen_copy_id = "replay", _COPY
            with pytest.raises(ResolutionError) as raised:
                await endpoint.router_classify(CLASSIFIER, _BODY["input"], ROUTER)

    assert (raised.value.code, raised.value.permanent) == ("frozen_copy_unavailable", True)
    assert len(gateway.requests) == 2
    names = (CASE_KEY_HEADER, CALL_OCCURRENCE_HEADER, CLASSIFY_BINDING_HEADER)
    assert {name: gateway.requests[0].headers.get(name) for name in names} == {
        name: gateway.requests[1].headers.get(name) for name in names
    }
    assert list(tally.occurrences.values()) == [1]
    assert usage == []


@pytest.mark.parametrize(
    ("response", "code"),
    [
        (
            httpx.Response(404, json={"detail": {"code": "frozen_copy_miss", "message": "x"}}),
            "frozen_copy_miss",
        ),
        (
            httpx.Response(
                404, json={"detail": {"code": "frozen_copy_unavailable", "message": "x"}}
            ),
            "frozen_copy_unavailable",
        ),
        (httpx.Response(404, json={"detail": "Not Found"}), "frozen_copy_unavailable"),
        (
            httpx.Response(502, json={"detail": {"code": "provider_error"}}),
            "frozen_copy_unavailable",
        ),
    ],
)
@pytest.mark.asyncio
async def test_replay_refusals_are_fixed_permanent_and_never_fall_back_live(
    response: httpx.Response, code: str
) -> None:
    with pytest.raises(ResolutionError) as raised:
        await _endpoint_calls(Gateway(steps=[response]), [("case-a", ROUTER, None)])

    assert raised.value.code == code
    assert raised.value.permanent is True


@asynccontextmanager
async def _world(gateway: Gateway):
    async with gateway.client() as client:
        world, aclose = await build_world(env={}, config=world_config(), client=client)
        try:
            yield cast(Url4Node, world)
        finally:
            if aclose is not None:
                await aclose()


async def _router_call(gateway: Gateway) -> tuple[object, list[Any], list[AttemptFact]]:
    admit = accepted(fixed_definition())
    target = encode_subrequest(ROUTER_CLASSIFY_ROUTE, admit, None, ())
    async with _world(gateway) as node:
        with (
            request_scope(_scope()),
            capture_outcomes() as tally,
            capture_operation_calls() as calls,
        ):
            tally.mode, tally.frozen_copy_id = "replay", _COPY
            step("admit", admit)
            with case_scope("case-a"):
                try:
                    value: object = await node.fetch(target, relative=True)
                except ResolutionError as exc:
                    value = exc
            facts = list(current_attempt_facts() or ())
    return value, list(calls), facts


@pytest.mark.asyncio
async def test_router_classify_records_replay_signal_and_zero_upstream_attempts() -> None:
    gateway = Gateway()
    value, calls, facts = await _router_call(gateway)

    assert isinstance(value, str)
    assert json.loads(value)["scores"] == _SCORES
    assert len(calls) == 1
    assert calls[0].signal_accounting == SignalAccounting(
        cost_usd=0.004, latency_ms=90.0, tokens_in=200.0, tokens_out=50.0
    )
    assert facts == [AttemptFact(ROUTER, "answered", None, 1, 0, False)]
    assert [request.url.path for request in gateway.requests] == [_REPLAY_PATH]


@pytest.mark.asyncio
async def test_recorded_error_keeps_status_origin_and_zero_upstream_attempts() -> None:
    response = httpx.Response(
        503,
        headers={"X-AIGW-Replay": "error", "X-AIGW-Upstream-Attempts": "0"},
        json={"detail": {"code": "provider_error", "message": "recorded text"}},
    )

    value, calls, facts = await _router_call(Gateway(steps=[response]))

    assert isinstance(value, str)
    assert json.loads(value) == {"failed": {"code": "aigateway_http_503", "permanent": False}}
    assert len(calls) == 1 and calls[0].signal_accounting is None
    assert facts == [AttemptFact(ROUTER, "failed", "aigateway_http_503", 1, 0, False)]


@pytest.mark.asyncio
@pytest.mark.parametrize("code", sorted(CONTROL_PLANE_TERMINAL_CODES))
async def test_control_plane_terminal_propagates_unchanged_without_an_operation_call(
    code: str,
) -> None:
    ending = ResolutionError("private control-plane text", code=code, permanent=True)

    value, calls, facts = await _router_call(Gateway(steps=[ending]))

    assert value is ending
    assert calls == []
    assert facts == []
