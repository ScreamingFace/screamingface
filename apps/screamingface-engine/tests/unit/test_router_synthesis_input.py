"""One-use checked input and receipt for the real Model endpoint's Router guard."""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import replace

import pytest
from router_support import (
    QUESTION,
    ROUTES,
    ClassifierPort,
    envelope,
    model,
    router_gateway,
    subset_definition,
    text,
)
from routing_support import PUBLIC
from test_aigateway_connector import _MODEL, _MockAigateway

from screamingface_engine.operation_calls import capture_operation_calls
from screamingface_engine.operation_provenance import (
    CallOutcome,
    SynthesisReservation,
    call_outcome,
    record_call_outcome,
    record_step,
    synthesis_receipt,
)
from screamingface_engine.world import connector
from screamingface_engine.world.config import routes_for
from screamingface_engine.world.connector import AigatewayConfig, _ModelEndpoint
from screamingface_engine.world.router_admit import RouterPorts, admit, canonical_models
from screamingface_engine.world.router_floor import FloorProof
from screamingface_engine.world.router_spec import parse_router_spec
from screamingface_engine.world.router_steps import Accepted, StepCall, compact_json
from screamingface_engine.world.router_synthesis import (
    MAX_SYNTHESIS_CONTEXT_BYTES,
    ROUTER_FLOOR_PARAM,
    check_model_synthesis,
    finish_model_synthesis,
    require_live_synthesis,
)
from url4.core.errors import ResolutionError
from url4.peer.server import Request

ROUTER = "router_1"
BINDING = "synthesis_1"
PANEL = "member_2: 4"


def _request(
    *, path: str = "/" + PUBLIC, input_text: str = QUESTION, outputs: str = PANEL
) -> Request:
    return Request(
        path,
        compact_json({"input": input_text, "outputs": outputs}),
        "",
        {"binding": BINDING, ROUTER_FLOOR_PARAM: ROUTER},
    )


def _check(request: Request):
    return check_model_synthesis(
        request.path, request.context, request.intent, request.params, tuple(request.attachments)
    )


def _evidence(
    *, floor: bool = True, panel: str = PANEL, question: str = QUESTION, synth_model: str = PUBLIC
) -> FloorProof:
    definition = subset_definition(default=None)
    definition["synthesizer"] = {"kind": "model", "model": model(synth_model)}
    spec = parse_router_spec(text(envelope(definition)))
    admission = Accepted(question, spec)
    reservation = SynthesisReservation(ROUTER, BINDING, "model", synth_model)
    record_step(
        "admit",
        ROUTER,
        {"input": question, "spec": envelope(definition)},
        admission,
        reservation=reservation,
    )
    encoded = panel.encode()
    proof = FloorProof(1, 1, 1, len(encoded), hashlib.sha256(encoded).hexdigest())
    if floor:
        record_step("floor", ROUTER, proof.document(), proof)
    return proof


def test_checked_synthesis_is_claimed_once_and_receipt_keeps_outcome_identity() -> None:
    with capture_operation_calls():
        proof = _evidence()
        checked = _check(_request())
        assert checked is not None and checked.claim.proof is proof
        assert ROUTER_FLOOR_PARAM not in checked.egress_params
        with pytest.raises(ResolutionError, match="claimed twice"):
            _check(_request())
        outcome = CallOutcome(
            BINDING, "/" + PUBLIC, "answered", "written", engine_entered_attempt=True
        )
        record_call_outcome(outcome)
        finish_model_synthesis(checked, outcome)
        receipt = synthesis_receipt(ROUTER)
        assert receipt is not None and receipt.outcome is outcome and receipt.claim.proof is proof


def test_equal_but_distinct_outcome_cannot_mint_a_receipt() -> None:
    with capture_operation_calls(), pytest.raises(ResolutionError, match="recorded outcome"):
        _evidence()
        checked = _check(_request())
        assert checked is not None
        outcome = CallOutcome(
            BINDING, "/" + PUBLIC, "answered", "written", engine_entered_attempt=True
        )
        record_call_outcome(outcome)
        finish_model_synthesis(checked, replace(outcome))


@pytest.mark.parametrize(
    "candidate_request",
    [
        _request(path="/" + PUBLIC + "-foreign"),
        _request(outputs="changed"),
    ],
)
def test_foreign_route_or_changed_panel_refuses_before_claim(candidate_request: Request) -> None:
    with capture_operation_calls(), pytest.raises(ResolutionError):
        _evidence()
        _check(candidate_request)


@pytest.mark.parametrize(
    "context",
    [
        '{"input":"x","input":"x","outputs":"member_2: 4"}',
        '{"input":"x","outputs":"member_2: 4","extra":"x"}',
        '{"input":"x","outputs":1}',
    ],
)
def test_duplicate_extra_or_non_string_context_refuses(context: str) -> None:
    candidate_request = Request(
        "/" + PUBLIC,
        context,
        "",
        {"binding": BINDING, ROUTER_FLOOR_PARAM: ROUTER},
    )
    with capture_operation_calls(), pytest.raises(ResolutionError):
        _evidence()
        _check(candidate_request)


def test_ordinary_unreserved_model_call_is_not_claimed() -> None:
    request = Request("/" + PUBLIC, "ordinary", "", {"binding": "writer_1"})
    with capture_operation_calls():
        assert _check(request) is None


def test_parallel_claim_has_exactly_one_winner() -> None:
    async def scenario() -> tuple[object, object]:
        async def claim() -> object:
            await asyncio.sleep(0)
            try:
                return _check(_request())
            except ResolutionError as exc:
                return exc

        with capture_operation_calls():
            _evidence()
            return await asyncio.gather(claim(), claim())

    results = asyncio.run(scenario())
    assert sum(not isinstance(result, ResolutionError) for result in results) == 1
    assert sum(isinstance(result, ResolutionError) for result in results) == 1


def _handler(gateway: _MockAigateway, client) -> _ModelEndpoint:
    cfg = AigatewayConfig(models=gateway.models, default_model=_MODEL)
    return _ModelEndpoint(
        http_client=client,
        cfg=cfg,
        routes=routes_for(gateway.models),
        tavily_http=None,
        tavily_api_key=None,
    )


def test_real_model_endpoint_parallel_claim_dispatches_once() -> None:
    async def scenario() -> tuple[tuple[object, object], int]:
        gateway = _MockAigateway((_MODEL,), responses={_MODEL: "42"}, web_search=False)
        async with gateway.client() as client:
            handler = _handler(gateway, client)
            with capture_operation_calls():
                _evidence(synth_model=_MODEL)
                results = await asyncio.gather(
                    handler(_request(path="/" + _MODEL)),
                    handler(_request(path="/" + _MODEL)),
                    return_exceptions=True,
                )
        return results, len(gateway.posts_to(_MODEL))

    results, posts = asyncio.run(scenario())
    assert sum(result == "42" for result in results) == 1
    assert sum(isinstance(result, ResolutionError) for result in results) == 1
    assert posts == 1


def test_real_model_endpoint_refuses_when_scope_ends_during_preparation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    held, release = asyncio.Event(), asyncio.Event()

    async def parked(_request):
        held.set()
        await release.wait()
        return []

    monkeypatch.setattr(connector, "_attachment_parts", parked)

    async def scenario() -> tuple[object, int]:
        gateway = _MockAigateway((_MODEL,), responses={_MODEL: "42"}, web_search=False)
        async with gateway.client() as client:
            handler = _handler(gateway, client)
            scope = capture_operation_calls()
            scope.__enter__()
            _evidence(synth_model=_MODEL)
            task = asyncio.create_task(handler(_request(path="/" + _MODEL)))
            await held.wait()
            scope.__exit__(None, None, None)
            release.set()
            [result] = await asyncio.gather(task, return_exceptions=True)
        return result, len(gateway.posts_to(_MODEL))

    result, posts = asyncio.run(scenario())
    assert isinstance(result, ResolutionError) and "scope ended" in str(result)
    assert posts == 0


@pytest.mark.parametrize("nested", [False, True])
def test_checked_native_picture_keeps_outputs_byte_exact(nested: bool) -> None:
    picture = json.dumps(
        {
            "schema": "screamingface.candidate-input.v2",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "What is shown?"},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": "data:image/png;base64,iVBORw0KGgo=",
                                "detail": "low",
                            },
                        },
                    ],
                }
            ],
        },
        separators=(",", ":"),
    )
    if nested:
        picture = json.dumps({"input": picture, "outputs": "inner"})

    async def scenario() -> list[dict[str, object]]:
        gateway = _MockAigateway((_MODEL,), responses={_MODEL: "42"}, web_search=False)
        async with gateway.client() as client:
            handler = _handler(gateway, client)
            with capture_operation_calls():
                _evidence(question=picture, synth_model=_MODEL)
                assert await handler(_request(path="/" + _MODEL, input_text=picture)) == "42"
        [post] = gateway.posts_to(_MODEL)
        return json.loads(post.content)["messages"]

    messages = asyncio.run(scenario())
    user = messages[-1]["content"]
    assert isinstance(user, list)
    assert isinstance(user[0], dict) and isinstance(user[-1], dict)
    assert user[0]["type"] == "image_url"
    text_part = user[-1]["text"]
    assert isinstance(text_part, str) and json.loads(text_part)["outputs"] == PANEL


def test_missing_floor_and_ended_scope_refuse() -> None:
    with capture_operation_calls(), pytest.raises(ResolutionError, match="no successful FLOOR"):
        _evidence(floor=False)
        _check(_request())

    with capture_operation_calls():
        _evidence()
        checked = _check(_request())
        assert checked is not None
    with pytest.raises(ResolutionError, match="scope ended"):
        require_live_synthesis(checked)


@pytest.mark.parametrize("unit", ["a", "é", "\\"])
def test_synthesis_context_byte_cap_is_inclusive(unit: str) -> None:
    empty = compact_json({"input": QUESTION, "outputs": ""})
    remaining = MAX_SYNTHESIS_CONTEXT_BYTES - len(empty.encode())
    unit_bytes = len(compact_json({"input": QUESTION, "outputs": unit}).encode()) - len(
        empty.encode()
    )
    count, remainder = divmod(remaining, unit_bytes)
    panel = unit * count + "a" * remainder
    at_limit = _request(outputs=panel)
    assert len(at_limit.context.encode()) == MAX_SYNTHESIS_CONTEXT_BYTES

    with capture_operation_calls():
        _evidence(panel=panel)
        assert _check(at_limit) is not None

    over_limit = _request(outputs=panel + "a")
    with capture_operation_calls(), pytest.raises(ResolutionError, match="exceeds"):
        _evidence(panel=panel + "a")
        _check(over_limit)


def test_real_admit_invalid_question_is_a_typed_guard_refusal() -> None:
    definition = subset_definition(default=None)
    definition["synthesizer"] = {"kind": "model", "model": model(PUBLIC)}
    intent = text(envelope(definition))
    gateway = router_gateway()

    async def scenario() -> None:
        async with gateway.client() as client:
            ports = RouterPorts(client, canonical_models(ROUTES), ClassifierPort())
            call = StepCall(json.dumps({"input": "\ud800"}), intent, {"binding": ROUTER})

            async def no_files() -> None:
                return None

            with capture_operation_calls():
                await admit(ports, call, no_files)
                panel = PANEL.encode()
                proof = FloorProof(1, 1, 1, len(panel), hashlib.sha256(panel).hexdigest())
                record_step("floor", ROUTER, proof.document(), proof)
                with pytest.raises(ResolutionError, match="strict UTF-8"):
                    _check(_request())
                assert call_outcome(BINDING) is None and synthesis_receipt(ROUTER) is None

    asyncio.run(scenario())


def test_real_admit_refuses_two_routers_sharing_one_synthesis_binding() -> None:
    definition = subset_definition(default=None)
    definition["synthesizer"] = {"kind": "model", "model": model(PUBLIC)}
    gateway = router_gateway()

    async def scenario() -> None:
        async with gateway.client() as client:
            ports = RouterPorts(client, canonical_models(ROUTES), ClassifierPort())

            async def no_files() -> None:
                return None

            with capture_operation_calls():
                first = StepCall(
                    compact_json({"input": QUESTION}),
                    text(envelope(definition, router="router_1")),
                    {"binding": "router_1"},
                )
                second = StepCall(
                    compact_json({"input": QUESTION}),
                    text(envelope(definition, router="router_2")),
                    {"binding": "router_2"},
                )
                await admit(ports, first, no_files)
                with pytest.raises(ResolutionError, match="admit ran twice"):
                    await admit(ports, second, no_files)

    asyncio.run(scenario())
