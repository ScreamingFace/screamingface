"""The real Client against the real local Engine, with only the Gateway faked (not a test module).

What is real: ``sf.Client``, the Recipe compiler, the run registration and its event stream, the
local Engine App with its run registry, runner, executor and report assembly, and the saved
results. What is simulated: the network, by routing the Client's HTTP and WebSocket calls into the
App in this process, and the Gateway, by answering the Engine's own HTTP calls from
``FakeGateway``. Any other address, and any socket connection, fails the test.

WHY not ``harness.stack.EngineProcess``: these checks turn on Engine capabilities that are off by
default. Here only the App of one test has them, and no container is needed.
"""

from __future__ import annotations

import os
import socket
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import urlsplit

import httpx
import pytest
from _multi_router_benchmark import BENCHMARK_ID, toy_benchmark, write_assets
from _multi_router_gateway import WAIT_S, FakeGateway
from harness._gating import E2E_ENV

import screamingface as sf
from screamingface._engine import run_client

ENGINE_URL = "http://localhost:9108"
GATEWAY_URL = "http://gateway.test"
ROUTER_CAPABILITIES = ("router-v1", "router-placement-v1")

Record = Callable[[str, object], None]


def require_e2e_lane() -> None:
    """Skip outside the e2e lane, which alone installs the Engine's dependencies.

    INVARIANT: inside the lane nothing here skips. A missing dependency is an import error, so a
    green lane means that these checks ran.
    """

    if os.environ.get(E2E_ENV) != "1":
        pytest.skip(f"{E2E_ENV}=1 not set (the e2e lane is opt-in and needs the runtime extra)")


@dataclass(frozen=True)
class Stack:
    """A Client on a running Engine, with the log of the requests the Client sent it."""

    client: sf.Client
    gateway: FakeGateway
    requests: list[tuple[str, str]]
    record: Record
    reports: list[sf.Report] = field(default_factory=list)

    def evaluate(self, recipe: sf.Recipe) -> sf.CaseResult:
        """The one Case of ``recipe``'s evaluation; its IDs go into the test report."""

        report = self.client.evaluate(recipe, benchmark=BENCHMARK_ID, progress=False)
        self.reports.append(report)
        [candidate] = report.candidates
        [case] = candidate.cases
        self.record("run_id", report.run_id)
        self.record("attempt_id", candidate.attempt_id)
        self.record("case_id", case.case_id)
        return case

    def engine_run(self, run_id: str) -> dict[str, Any]:
        """The Engine's own record of the Run, read without the Client's decoder."""

        with httpx.Client(base_url=ENGINE_URL) as reader:
            answer = reader.get(f"/runs/{run_id}")
        assert answer.status_code == 200, answer.text
        return answer.json()


@contextmanager
def running_stack(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record: Record,
    gateway: FakeGateway,
    *,
    capabilities: tuple[str, ...] = ROUTER_CAPABILITIES,
) -> Iterator[Stack]:
    """Start the local Engine App in this process and yield a Client on it.

    ``capabilities`` is what this one App advertises. The Engine advertises none by default.
    """

    require_e2e_lane()
    testclient = import_module("starlette.testclient")
    config = import_module("screamingface_engine.config")
    local = import_module("screamingface_engine.local")
    registry = import_module("screamingface_engine.benchmarks.registry")
    assets = tmp_path / "assets"
    write_assets(assets)
    settings = config.Settings(
        jwt_secret="offline-test-secret-offline-test-secret",
        aigateway_base_url=GATEWAY_URL,
        advertised_capabilities=list(capabilities),
        database_url=f"sqlite://{tmp_path / 'engine.sqlite3'}",
        artifacts_dir=str(tmp_path / "artifacts"),
        blobs_dir=str(tmp_path / "blobs"),
        run_results_dir=str(tmp_path / "results"),
    )
    # The App reads the Gateway's address from its settings, and each run from its environment.
    env = {registry.BENCHMARK_ASSETS_ENV: str(assets), "AIGATEWAY_BASE_URL": GATEWAY_URL}
    benchmarks = registry.BenchmarkRegistry([toy_benchmark()])
    requests: list[tuple[str, str]] = []
    _deny_sockets(monkeypatch)
    _route_gateway(monkeypatch, gateway)
    app = _FinishedSockets(local.create_local_app(settings, env=env, benchmarks=benchmarks))
    with testclient.TestClient(app, base_url=ENGINE_URL) as engine:
        _route_engine(monkeypatch, engine, app, requests)
        client = sf.Client(engine_url=ENGINE_URL, save_results=True)
        try:
            yield Stack(client, gateway, requests, record)
        finally:
            client.close()


def _deny_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(_socket: socket.socket, address: object) -> NoReturn:
        raise AssertionError(f"a test tried to connect to {address!r}")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)


def _route_gateway(monkeypatch: pytest.MonkeyPatch, gateway: FakeGateway) -> None:
    async def handle(_transport: object, request: httpx.Request) -> httpx.Response:
        if request.url.host != urlsplit(GATEWAY_URL).hostname:
            raise AssertionError(f"unexpected request to {request.url.host}")
        return await gateway.respond(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)


class _FinishedSockets:
    """The App, counting the WebSocket handlers that have returned.

    WHY: a server tells a handler that its peer left and lets it finish. The test client cancels
    it instead, which can end it inside a database transaction and leave the local database
    locked. So a closed connection first waits here for its handler.
    """

    def __init__(self, app: Any) -> None:
        self._app = app
        self._returned = threading.Semaphore(0)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await self._app(scope, receive, send)
        finally:
            if scope["type"] == "websocket":
                self._returned.release()

    def wait_for_one(self) -> None:
        if not self._returned.acquire(timeout=WAIT_S):
            raise AssertionError("the Engine's event handler did not end after its peer left")


def _route_engine(
    monkeypatch: pytest.MonkeyPatch,
    engine: Any,
    app: _FinishedSockets,
    requests: list[tuple[str, str]],
) -> None:
    into_app: Callable[[httpx.Request], httpx.Response] = engine._transport.handle_request

    def handle(_transport: object, request: httpx.Request) -> httpx.Response:
        if request.url.host != urlsplit(ENGINE_URL).hostname:
            raise AssertionError(f"unexpected request to {request.url.host}")
        requests.append((request.method, request.url.path))
        return into_app(request)

    def connect(url: str, *, additional_headers: Mapping[str, str], **_options: object) -> Any:
        parts = urlsplit(url)
        target = f"{parts.path}?{parts.query}" if parts.query else parts.path
        return _events(engine, app, target, additional_headers)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    monkeypatch.setattr(run_client.sync_ws, "connect", connect)


@contextmanager
def _events(
    engine: Any, app: _FinishedSockets, target: str, headers: Mapping[str, str]
) -> Iterator[_EventSocket]:
    with engine.websocket_connect(target, headers=dict(headers)) as session:
        try:
            yield _EventSocket(session)
        finally:
            session.close()
            app.wait_for_one()


class _EventSocket:
    """The one method of a WebSocket connection that the Client's follow loop reads."""

    def __init__(self, session: Any) -> None:
        self._session = session

    def recv(self, timeout: float | None = None) -> str:
        del timeout
        return self._session.receive_text()
