"""Shared fakes of the prepared Router input tests (C14, C12, C16, C17): the Engine with its
``PUT /v1/router-inputs/{kind}/sha256/{hex}``, receipts, sized Routers and quiet retries.

FEATURE: Unit 6 prepared Router inputs. ``client.prepare_router_definition(router)`` and
``client.prepare_router_question(text)`` store one input on the Engine and return the typed value
its receipt proves; a Router bound to a prepared definition, or a prepared question, is then sent
by reference.

- ``Inputs`` is the inline Router Engine fake (``Root``) plus the PUT and ``GET /v1/operators``;
  it logs ``PUT definition`` / ``PUT question`` and keeps each PUT request.
- ``receipt`` writes the Engine's closed five-key receipt for the bytes a PUT sent.
- ``quiet_retries`` replaces the retry pacing with a recorder, so a test reads the delays.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import json
from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx
import pytest
from _combine_contract import ENGINE_OPERATOR_NAMES, operators_wire
from _inline_router_fixtures import Answer, Root
from _router_capability_fixtures import ROUTER_ID, document
from url4 import RelExpr, Source, Text, build

import screamingface as sf
from screamingface._core.retry import RetryingAsyncTransport, RetryingTransport
from screamingface._engine import router_inputs
from screamingface._evaluation.candidate import compile_candidate

INPUT_REF_ID = "router-input-ref-v1"
FROZEN_ID = "classify-frozen-copy-v1"
EXPIRES = "2026-12-20T18:30:00Z"
PUT_DEFINITION = "PUT definition"
PUT_QUESTION = "PUT question"
OPERATORS = "GET /v1/operators"
INPUTS_PREFIX = "/v1/router-inputs/"
# A receipt for the bytes the PUT sent; any other ``puts`` entry is answered as given.
RECEIPT = object()


def hexdigest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def receipt_body(kind: str, raw: bytes, /, **changes: object) -> dict[str, object]:
    """The closed receipt for ``raw``; a change set to ``None`` drops that key."""

    body: dict[str, object] = {
        "contract": INPUT_REF_ID,
        "kind": kind,
        "sha256": f"sha256:{hexdigest(raw)}",
        "size_bytes": len(raw),
        "expires_at": EXPIRES,
    }
    body.update(changes)
    return {key: value for key, value in body.items() if value is not None}


def receipt(kind: str, raw: bytes, /, **changes: object) -> httpx.Response:
    return raw_receipt(json.dumps(receipt_body(kind, raw, **changes)))


def raw_receipt(text: str, status: int = 200, **headers: str) -> httpx.Response:
    """A ``200`` (or ``status``) whose body is ``text`` exactly, with the receipt's headers."""

    return httpx.Response(
        status,
        content=text.encode(),
        headers={
            "content-type": "application/json",
            "cache-control": "private, no-store",
            "vary": "X-User-Email",
            **headers,
        },
    )


def problem(status: int, code: str | None = None, **headers: str) -> httpx.Response:
    """An Engine RFC 9457 answer; ``code`` left out is a code-less capacity answer."""

    body: dict[str, object] = {"type": "about:blank", "title": "Problem", "status": status}
    if code is not None:
        body["code"] = code
    return httpx.Response(
        status,
        content=json.dumps(body).encode(),
        headers={"content-type": "application/problem+json", **headers},
    )


class _CutBody(httpx.SyncByteStream, httpx.AsyncByteStream):
    """A ``200`` body that dies after its first bytes, as a dropped connection does."""

    def __iter__(self) -> Iterator[bytes]:
        yield b'{"contract":'
        raise httpx.ReadError("connection closed mid-body")

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b'{"contract":'
        raise httpx.ReadError("connection closed mid-body")


def cut() -> httpx.Response:
    """A ``200`` whose headers arrived and whose body was cut."""

    return httpx.Response(200, headers={"content-type": "application/json"}, stream=_CutBody())


def lost() -> httpx.ConnectError:
    """A pre-response transport loss: nothing came back."""

    return httpx.ConnectError("connection lost before any response")


class Inputs(Root):
    """The inline Router Engine fake with the C14 PUT and the operator catalog.

    ``puts`` answers each PUT in turn (``RECEIPT``, the default, writes the receipt for the sent
    bytes); ``operators`` answers each ``GET /v1/operators`` in turn. Capabilities default to four
    reads advertising ``router-v1`` and ``router-input-ref-v1``.
    """

    def __init__(
        self,
        rows: object = (),
        *roots: Answer,
        puts: tuple[object, ...] = (),
        operators: tuple[Answer, ...] = (),
        capabilities: tuple[Answer, ...] = (),
        token: Answer | None = None,
    ) -> None:
        advertised = capabilities or (document(ROUTER_ID, INPUT_REF_ID),) * 4
        super().__init__(rows, *roots, capabilities=advertised, token=token)
        self.puts = list(puts)
        self.operators = list(operators)
        self.sent: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "PUT" and path.startswith(INPUTS_PREFIX):
            return self._put(request, path.removeprefix(INPUTS_PREFIX).split("/")[0])
        if path != "/v1/operators":
            return super().__call__(request)
        self.requests.append(request)
        self.log.append(OPERATORS)
        return _given(self.operators.pop(0))

    def _put(self, request: httpx.Request, kind: str) -> httpx.Response:
        self.requests.append(request)
        self.sent.append(request)
        self.log.append(f"PUT {kind}")
        answer = self.puts.pop(0) if self.puts else RECEIPT
        return receipt(kind, request.content) if answer is RECEIPT else _given(answer)


def _given(answer: object) -> httpx.Response:
    """A scripted answer: a response as it is, an exception raised as the transport raises it."""

    if isinstance(answer, Exception):
        raise answer
    assert isinstance(answer, httpx.Response)
    return answer


def quiet_retries(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record the retry pacing instead of sleeping; jitter is zero so backoff is exact."""

    delays: list[float] = []

    async def record(seconds: float) -> None:
        delays.append(seconds)

    monkeypatch.setattr(
        router_inputs,
        "RetryingTransport",
        functools.partial(RetryingTransport, sleep=delays.append, jitter=lambda: 0.0),
    )
    monkeypatch.setattr(
        router_inputs,
        "RetryingAsyncTransport",
        functools.partial(RetryingAsyncTransport, sleep=record, jitter=lambda: 0.0),
    )
    return delays


def client(engine: Inputs, **options: Any) -> sf.Client:
    from _router_capability_fixtures import ENGINE_URL, Port

    return sf.Client(
        engine_url=ENGINE_URL,
        http_transport=httpx.MockTransport(engine),
        run_transport=Port(engine.log),
        **options,
    )


def async_client(engine: Inputs) -> sf.AsyncClient:
    from _router_capability_fixtures import ENGINE_URL, Port
    from _run_transport import AsyncPlaying

    return sf.AsyncClient(
        engine_url=ENGINE_URL,
        http_transport=httpx.MockTransport(engine),
        run_transport=AsyncPlaying(Port(engine.log)),
    )


def prompted_router(
    prompt: str, *, name: str = "sized", code_prompt: str | None = None
) -> sf.Router:
    """Two candidates whose Models carry ``prompt`` (``code_prompt`` for the second when given):
    the bulk of ``D`` and ``R``."""

    return sf.Router(
        classifier=sf.LLMClassifier("provider/selector", labels=["general", "code"]),
        policy=sf.RoutingPolicy(match="exact"),
        select="one",
        candidates={
            "general": {"model": sf.Model("provider/general", prompt=prompt)},
            "code": {
                "model": sf.Model(
                    "provider/code", prompt=prompt if code_prompt is None else code_prompt
                )
            },
        },
        name=name,
    )


def operator_catalog(status: int = 200, etag: str = '"v1"') -> httpx.Response:
    """``GET /v1/operators``: the Engine's catalog (fresh for 300 s), or a bare ``304``."""

    headers = {"ETag": etag, "Cache-Control": "public, max-age=300, must-revalidate"}
    if status == 304:
        return httpx.Response(304, headers=headers)
    return httpx.Response(200, json=operators_wire(ENGINE_OPERATOR_NAMES), headers=headers)


def prepare(engine: Inputs, mode: str, method: str, *values: object) -> Any:
    """The last value a sync or async preparation of each of ``values`` returns, on one Client,
    or the error it raised."""

    async def run_async() -> Any:
        async with async_client(engine) as session:
            result = None
            for value in values:
                result = await getattr(session, method)(value)
            return result

    try:
        if mode == "async":
            return asyncio.run(run_async())
        with client(engine) as session:
            result = None
            for value in values:
                result = getattr(session, method)(value)
            return result
    except Exception as raised:  # noqa: BLE001 - the tests read what was raised
        return raised


MODES = pytest.mark.parametrize("mode", ["sync", "async"])


def admit_text(url4: str) -> str:
    """The literal intent of the one Router ADMIT in a compiled url4: the bytes ADMIT reads."""

    found: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, RelExpr) and node.path.endswith("/admit"):
            assert isinstance(node.intent, Text)
            found.append(node.intent.value)
        for child in getattr(node, "sources", ()):
            walk(child)
        if isinstance(node, Source):
            walk(node.value)

    walk(build(url4))
    (text,) = found
    return text


def measured(router: sf.Router) -> tuple[int, int]:
    """``(D, R)`` bytes: D from its canonical C3 JSON, R from the compiled inline ADMIT intent."""

    from screamingface._evaluation.router_ir import definition

    text = admit_text(compile_candidate(router).url4)
    value = definition(router, None)
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return len(raw.encode()), len(text.encode("utf-8"))
