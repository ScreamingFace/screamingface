"""Shared helpers of the SyftHub source connection tests (spec D17.1; plan U14).

The token and its header value, the mock Engine wiring and the body builders that the three
source connection test files share. A helper whose body differs between the files stays in its
own file.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

import httpx
from _router_capability_fixtures import Engine
from _run_engine import RunEngine
from test_evaluation_outcome import valid_body

import screamingface as sf
from screamingface._engine.transport import AsyncUrl4CloudTransport, Url4CloudTransport
from screamingface._inference.source_auth import source_auth

HOST = "syfthub.openmined.org"
TOKEN = "syfthub-pat-SECRET-7f3a"
VALUE = source_auth(HOST, TOKEN)


def _secrets() -> tuple[str, str]:
    """The token and its encoded form: neither can be in a text that the SDK shows."""

    return TOKEN, VALUE.rpartition(":")[2]


def _no_secret(text: str) -> None:
    for secret in _secrets():
        assert secret not in text


def _decoded(value: str) -> tuple[str, dict[str, Any]]:
    """The host and the JSON payload of a header value, read as the Engine reads it."""

    host, _, encoded = value.rpartition(":")
    padded = encoded + "=" * (-len(encoded) % 4)
    return host, json.loads(base64.b64decode(padded, altchars=b"-_", validate=True))


def _plain_recipe() -> sf.Recipe:
    return sf.Model("provider/general")


def _lower(headers: list[dict[str, str]]) -> list[dict[str, str]]:
    return [{key.lower(): value for key, value in each.items()} for each in headers]


def _files(root: Path) -> list[Path]:
    return [path for path in root.rglob("*") if path.is_file()]


def _source_body() -> bytes:
    """A valid result of the Candidate on the fixture Benchmark of the mock Engine."""

    body = json.loads(valid_body())
    body["benchmark_id"] = "fixture"
    return json.dumps(body).encode()


def _recording(engine: Engine, seen: list[httpx.Request]) -> httpx.MockTransport:
    """The mock Engine of the reads (catalog, capabilities), and each request it got."""

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return engine(request)

    return httpx.MockTransport(answer)


@contextmanager
def _wired(
    stub: RunEngine,
    engine: Engine,
    seen: list[httpx.Request],
    *,
    save_results: bool = False,
    connected: bool = False,
) -> Iterator[sf.Client]:
    """A sf.Client whose runs go through the real transport and runs.create_sync to the stub.

    With `connected=True`, the client is connected to SyftHub with TOKEN before the caller gets it.
    """

    transport = Url4CloudTransport(stub.url, save_results=save_results, reconnect_budget_s=0)
    with sf.Client(
        engine_url=stub.url,
        http_transport=_recording(engine, seen),
        run_transport=cast(Any, transport),
    ) as wired:
        if connected:
            wired.connect("syfthub", api_key=TOKEN)
        yield wired


def _async_wired(stub: RunEngine, engine: Engine, seen: list[httpx.Request]) -> sf.AsyncClient:
    """The async twin of _wired: the real async transport and runs.create_async."""

    transport = AsyncUrl4CloudTransport(stub.url, save_results=False, reconnect_budget_s=0)
    return sf.AsyncClient(
        engine_url=stub.url,
        http_transport=_recording(engine, seen),
        run_transport=cast(Any, transport),
    )
