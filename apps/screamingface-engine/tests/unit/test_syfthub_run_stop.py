"""A SyftHub credential error stops a benchmark run at the first Case
(SyftHub route, plan unit U8, PD29, tests SB-14 to SB-17; spec D16.6).

FEATURE: a SyftHub credential refusal (``syfthub_credential_missing`` or
``syfthub_credential_refused``) ends a benchmark run at the first Case that fails with it.
WHY: the same token fails every Case, so the run stops instead of failing every Case.
Each other ``syfthub_*`` code stays an error row of its Case.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from _syfthub_benchmark import (
    ANSWER_WORD,
    SOURCE_PIPELINE,
    TOKEN,
    BenchmarkGateway,
    BenchmarkRun,
    benchmark_url4,
    fake_hub,
    hub_queries,
    install_benchmark_routes,
    run_benchmark,
    syfthub_world,
)
from run_driver_support import SETTINGS
from run_registry_support import (
    DATABASES,
    Registry,
    open_registry,
    postgres_server,  # noqa: F401  (a fixture the Postgres parameter requests)
)
from syfthub.testing import FakeHub
from test_runs_routes import ALICE, _Engine

from screamingface_engine.adapters.inprocess import InProcessJobRunner
from screamingface_engine.adapters.memory import InMemoryEventStream
from screamingface_engine.error_text import ENGINE_ERROR_CODES
from screamingface_engine.logs import APP_LOGGER
from screamingface_engine.runner.executor import Url4Executor
from screamingface_engine.runner.main import request_scope_from_env
from screamingface_engine.runs.driver import RunDrivers
from screamingface_engine.source_credentials import SyftHubCredentialCode
from screamingface_engine.world import connector, syfthub_source
from screamingface_engine.world import refused_key_stop as stop
from screamingface_engine.world.config import SyftHubSettings
from screamingface_engine.world.connector import key_refusal_as_url4_error
from screamingface_engine.world.syfthub_source import (
    CREDENTIAL_MISSING,
    CREDENTIAL_REFUSED,
    FROZEN_COPY_UNSUPPORTED,
    REQUEST_INVALID,
    SOURCE_UNAVAILABLE,
    UNAVAILABLE,
    UNCONFIGURED,
)
from url4.core.errors import ResolutionError
from url4.peer.server import Request, Url4Node
from url4.streaming.interfaces import Completed, Executor

# --- the stop rule, unit level (PD29) ---


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [CREDENTIAL_MISSING, CREDENTIAL_REFUSED])
async def test_a_source_credential_refusal_stops_the_run_with_the_route_code(
    code: SyftHubCredentialCode,
) -> None:
    """A Case whose source call met a credential refusal stops the run, with the route's own code.

    WHY the route's code: the stop names the cause (a missing or refused SyftHub credential), not
    the provider key, so an operator reads the right fix.
    """
    node = Url4Node("n1")
    calls: list[str] = []

    @node.endpoint("/candidate")
    def candidate(request: object) -> str:
        # Stands in for the Candidate adapter with a source call: its Case watch is open, and the
        # source call is refused for its credential, as the route reports it.
        with key_refusal_as_url4_error(), stop.watch_case_refusals(None):
            calls.append("sent")
            stop.note_source_refusal(code)
            raise ResolutionError("refused", code=code, permanent=True)

    # Three rows, each error collected into a row, the way a Benchmark runs its Cases.
    expression = '["a","b","c"]*(/candidate($item)!"i";on_error=collect)!"per"'
    steps: list[object] = []
    with pytest.raises(ResolutionError) as caught:
        async for step in Url4Executor(node).execute(expression):
            steps.append(step)

    assert (caught.value.code, caught.value.permanent) == (code, True)
    assert "stopped at the first Case" in str(caught.value)
    assert not any(isinstance(step, Completed) for step in steps)
    assert calls == ["sent"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "code",
    [
        "syfthub_source_unavailable",
        "syfthub_unavailable",
        "syfthub_request_invalid",
        "syfthub_unconfigured",
        "syfthub_frozen_copy_unsupported",
    ],
)
async def test_another_syfthub_code_does_not_stop_the_run(code: str) -> None:
    """Each other route failure is an error row of its Case, and the run walks on to the next Case.

    The route records only the two credential codes (PD29), so a Case that fails with another
    code does not stop the run.
    """
    node = Url4Node("n1")
    calls: list[str] = []

    @node.endpoint("/candidate")
    def candidate(request: object) -> str:
        with key_refusal_as_url4_error(), stop.watch_case_refusals(None):
            calls.append("sent")
            raise ResolutionError("refused", code=code)

    expression = '["a","b","c"]*(/candidate($item)!"i";on_error=collect)!"per"'
    steps: list[object] = []
    async for step in Url4Executor(node).execute(expression):
        steps.append(step)

    assert calls == ["sent"] * 3
    assert any(isinstance(step, Completed) for step in steps)


@pytest.mark.asyncio
async def test_a_case_that_answers_after_a_source_refusal_does_not_stop() -> None:
    """A refused source call that the Case still answers past leaves the run going."""
    node = Url4Node("n1")
    calls: list[tuple[str, str]] = []

    @node.endpoint("/candidate")
    def candidate(request: Request) -> str:
        with key_refusal_as_url4_error(), stop.watch_case_refusals(None):
            calls.append((request.context, request.intent))
            stop.note_source_refusal(CREDENTIAL_MISSING)
            return "an answer"

    expression = '["a","b","c"]*(/candidate($item)!"i";on_error=collect)!"per"'
    steps: list[object] = []
    async for step in Url4Executor(node).execute(expression):
        steps.append(step)

    # One call per row with the row's item as its context. WHY the other three: the trailing
    # `!"per"` is the per-row intent, which url4 sends to the row's route once for each ANSWERED
    # row, with an empty context and the row answer in the intent (a failed row gets none).
    assert sorted(context for context, _ in calls if context) == ["a", "b", "c"]
    per_row = [intent for context, intent in calls if not context]
    assert len(per_row) == 3
    assert all('"per"' in intent for intent in per_row)
    # The Completed step is what proves the run did not stop.
    assert any(isinstance(step, Completed) for step in steps)


@pytest.mark.asyncio
async def test_a_case_that_fails_for_another_reason_after_a_source_refusal_does_not_stop() -> None:
    """Review round of 2026-12-15: a recipe can tolerate a failed source, and the Case can then
    fail on a model. The token did not cause that failure, so the run does not stop with the
    credential message: the Case keeps its own error row."""
    node = Url4Node("n1")
    calls: list[str] = []

    @node.endpoint("/candidate")
    def candidate(request: object) -> str:
        with key_refusal_as_url4_error(), stop.watch_case_refusals(None):
            calls.append("sent")
            stop.note_source_refusal(CREDENTIAL_REFUSED)
            raise ResolutionError("the model did not answer in time", code="upstream_timeout")

    expression = '["a","b","c"]*(/candidate($item)!"i";on_error=collect)!"per"'
    steps: list[object] = []
    async for step in Url4Executor(node).execute(expression):
        steps.append(step)

    assert calls == ["sent"] * 3
    assert any(isinstance(step, Completed) for step in steps)


def test_outside_a_case_a_source_refusal_is_a_no_op() -> None:
    """Outside a Case (a chat run, the run route) nothing happens, and no error is raised."""
    assert stop.note_source_refusal(CREDENTIAL_MISSING) is None
    with stop.refused_key_scope():
        assert stop.note_source_refusal(CREDENTIAL_MISSING) is None


def test_the_stop_codes_are_the_routes_own() -> None:
    """The stop codes are the route's two credential codes, and both are engine-reserved codes."""
    assert stop.SOURCE_STOP_CODES == frozenset({CREDENTIAL_MISSING, CREDENTIAL_REFUSED})
    assert CREDENTIAL_MISSING in ENGINE_ERROR_CODES
    assert CREDENTIAL_REFUSED in ENGINE_ERROR_CODES


def test_a_key_refused_error_keeps_the_provider_code_by_default() -> None:
    """WHY the default: a provider-key stop keeps its own code, so that rule is unchanged."""
    assert stop.KeyRefused("m").code == stop.STOP_CODE


# --- SB-14 to SB-17: a benchmark run (plan U8) ---
#
# Each test runs the Candidate as a Benchmark runs it: the Candidate adapter, one Case at a time,
# and the judge step, through the run executor (`_syfthub_benchmark.run_benchmark`). Offline: the
# Hub and the Space are one `FakeHub`, aigateway is a mock transport.

#: The Candidate of SB-1 (the pipeline form of PD34): the source step, then a model that reads it.
SOURCE_CANDIDATE = SOURCE_PIPELINE
CASES = ("first question", "second question", "third question", "fourth question")
_SOURCE_PATH = "/api/v1/endpoints/public/alice/notes"


def _route_calls(monkeypatch: pytest.MonkeyPatch, hub: FakeHub) -> list[int]:
    """Count each call that reaches the `/syfthub` route, in a list the route fills.

    Each entry is the number of Hub and Space requests that `hub` had got when the call
    reached the route, so a test can show which Case each request belongs to.
    """
    reached: list[int] = []
    real = syfthub_source.SyftHubEndpoint.__call__

    async def counted(
        self: syfthub_source.SyftHubEndpoint,
        context: str,
        intent: str,
        params: Mapping[str, str],
    ) -> str:
        reached.append(len(hub.calls))
        return await real(self, context, intent, params)

    monkeypatch.setattr(syfthub_source.SyftHubEndpoint, "__call__", counted)
    return reached


def _token_shown(run: BenchmarkRun, caplog: pytest.LogCaptureFixture) -> bool:
    """True when the token is in a log record or in the run error.

    WHY a bool: a failed `assert TOKEN not in ...` would print the text that holds the token.
    """
    texts = [caplog.text, *(record.getMessage() for record in caplog.records), str(run.error)]
    return any(TOKEN in text for text in texts)


def _capture_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.DEBUG, logger=APP_LOGGER)


@pytest.mark.asyncio
async def test_a_missing_credential_stops_the_run_at_the_first_case(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """SB-14: with no token, the run fails at the first Case with `syfthub_credential_missing`.

    The Hub gets no request, the answer step gets no call, and no later Case reaches the route.
    """
    _capture_logs(caplog)
    hub = fake_hub()
    reached = _route_calls(monkeypatch, hub)

    run = await run_benchmark(SOURCE_CANDIDATE, case_inputs=CASES, credentials={}, hub=hub)

    assert run.error is not None, "the run was not stopped"
    assert (run.error.code, run.error.permanent) == (CREDENTIAL_MISSING, True)
    assert "stopped at the first Case" in str(run.error)
    assert run.body is None
    assert hub.calls == []
    assert run.gateway.bodies_with(ANSWER_WORD) == []
    assert reached == [0]
    assert not _token_shown(run, caplog)


def _refusing_hub() -> FakeHub:
    """A Hub that knows only the user `alice` with the password `pw`, so it refuses the token
    of the run (the `_refused_fake` of `test_syfthub_route.py`)."""
    hub = FakeHub(users={"alice": "pw"})
    hub.add_source("alice", "notes")
    hub.space("alice").reply("notes", documents=[{"content": "x"}])
    return hub


@pytest.mark.asyncio
async def test_a_refused_credential_stops_the_run_the_same_way(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """SB-15: a token that the Hub refuses stops the run at the first Case with
    `syfthub_credential_refused`; only the first Case sends requests to the Hub."""
    _capture_logs(caplog)
    hub = _refusing_hub()
    reached = _route_calls(monkeypatch, hub)

    run = await run_benchmark(SOURCE_CANDIDATE, case_inputs=CASES, hub=hub)

    assert run.error is not None, "the run was not stopped"
    assert (run.error.code, run.error.permanent) == (CREDENTIAL_REFUSED, True)
    assert "stopped at the first Case" in str(run.error)
    assert run.body is None
    # Only the first Case reached the route, before any Hub request; every Hub request is its.
    assert reached == [0]
    assert len(hub.calls) > 0
    assert hub_queries(hub) == []
    assert run.gateway.bodies_with(ANSWER_WORD) == []
    assert not _token_shown(run, caplog)


class _FailingHub(FakeHub):
    """The Hub of `fake_hub`, except that its read of `alice/notes` answers 500 (the
    `_hub_500` of `test_syfthub_route.py`)."""

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == _SOURCE_PATH:
            return httpx.Response(500, json={"detail": "down"})
        return super().handle(request)


def _space_403(monkeypatch: pytest.MonkeyPatch) -> tuple[FakeHub, str]:
    hub = fake_hub()
    hub.space("alice").reject("notes", status=403, outcome="access_denied")
    return hub, SOURCE_CANDIDATE


def _hub_500(monkeypatch: pytest.MonkeyPatch) -> tuple[FakeHub, str]:
    hub = _FailingHub()
    hub.add_source("alice", "notes")
    return hub, SOURCE_CANDIDATE


def _no_space(monkeypatch: pytest.MonkeyPatch) -> tuple[FakeHub, str]:
    # WHY the connector's builder: a world with no Space setting builds no SyftHub client (PD14).
    def no_client(
        settings: SyftHubSettings, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> httpx.AsyncClient | None:
        del settings, transport
        return None

    monkeypatch.setattr(connector, "build_syfthub_client", no_client)
    return fake_hub(), SOURCE_CANDIDATE


def _bad_limit(monkeypatch: pytest.MonkeyPatch) -> tuple[FakeHub, str]:
    return fake_hub(), SOURCE_CANDIDATE.replace(";limit=5", ";limit=99")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "setup"),
    [
        (SOURCE_UNAVAILABLE, _space_403),
        (UNAVAILABLE, _hub_500),
        (UNCONFIGURED, _no_space),
        (REQUEST_INVALID, _bad_limit),
    ],
    ids=["space-403", "hub-500", "no-space-setting", "invalid-limit"],
)
async def test_each_other_syfthub_code_does_not_stop_the_run(
    monkeypatch: pytest.MonkeyPatch,
    code: str,
    setup: Callable[[pytest.MonkeyPatch], tuple[FakeHub, str]],
) -> None:
    """SB-16: each other route failure is an error row of its Case, and the run walks on."""
    hub, candidate = setup(monkeypatch)
    reached = _route_calls(monkeypatch, hub)

    run = await run_benchmark(candidate, case_inputs=CASES, hub=hub)

    assert run.error is None, run.error.code if run.error is not None else None
    rows = run.rows()
    assert [row["error"]["code"] for row in rows] == [code] * len(CASES)
    assert len(reached) == len(CASES)
    assert run.gateway.bodies_with(ANSWER_WORD) == []


@pytest.mark.asyncio
async def test_a_capture_run_gives_frozen_copy_unsupported_rows_and_walks_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SB-16 for `syfthub_frozen_copy_unsupported` (a capture run): each Case is an error row
    with the route code, and the run walks on."""
    hub = fake_hub()
    reached = _route_calls(monkeypatch, hub)

    run = await run_benchmark(SOURCE_CANDIDATE, case_inputs=CASES, hub=hub, capture=True)

    assert run.error is None, run.error.code if run.error is not None else None
    rows = run.rows()
    assert [row["error"]["code"] for row in rows] == [FROZEN_COPY_UNSUPPORTED] * len(CASES)
    assert len(reached) == len(CASES)
    assert run.gateway.bodies_with(ANSWER_WORD) == []


# --- SB-17: POST /runs gives the Candidate the token of the Run row ---


def _credential_header() -> str:
    """A well-formed URL4-Auth-Token value for the FakeHub host, carrying TOKEN."""
    payload = {
        "target_identity": "hub.test",
        "target_type": "http_source",
        "credential_type": "Bearer",
        "credential_value": TOKEN,
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"hub.test:{encoded}"


@pytest_asyncio.fixture(params=DATABASES)
async def registry(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Registry]:
    async for opened in open_registry(request, tmp_path):
        yield opened


async def _ended(runner: InProcessJobRunner) -> None:
    """Wait until no run of `runner` is in flight (at most 20 s)."""
    async with asyncio.timeout(20):
        while runner.active_count() > 0:
            await asyncio.sleep(0.01)


async def _drive_the_run(
    registry: Registry, run_id: str, inputs: Sequence[str], hub: FakeHub, gateway: BenchmarkGateway
) -> None:
    """Start the Candidates of `run_id` with the real driver and the in-process runner, on the
    gateway world with the route, and wait until their runs end.

    The executor reads the run scope from the run env only (`request_scope_from_env`), as
    `build_executor` does, so the token reaches the route only through the Run row.
    """
    async with syfthub_world(hub, gateway) as node:
        install_benchmark_routes(node, inputs)

        def executor(env: Mapping[str, str]) -> Executor:
            return Url4Executor(node, request_scope_factory=lambda: request_scope_from_env(env))

        runner = InProcessJobRunner(InMemoryEventStream(), executor, base_env={})
        driver = RunDrivers(
            registry.store,
            runner,
            stream=InMemoryEventStream(),
            settings=SETTINGS,
            clock=registry.clock,
        )
        try:
            await driver.drive_once(run_id)
            await _ended(runner)
        finally:
            await runner.aclose()


@pytest.mark.asyncio
async def test_post_runs_gives_the_candidate_the_token_of_the_run_row(registry: Registry) -> None:
    """SB-17: POST /runs with the URL4-Auth-Token header keeps the token in the Run row; the
    driver starts the Candidate with it, the run reads it from its env, and the Candidate answers.
    """
    inputs = CASES[:2]
    engine = _Engine(registry)
    created = await engine.create(
        headers={**ALICE, "URL4-Auth-Token": _credential_header()},
        case_count=len(inputs),
        candidates=[{"name": "alpha", "url4": benchmark_url4(SOURCE_CANDIDATE, len(inputs))}],
    )
    assert created.status_code == 201
    hub = fake_hub()
    gateway = BenchmarkGateway()

    await _drive_the_run(registry, created.json()["id"], inputs, hub, gateway)

    answers = gateway.bodies_with(ANSWER_WORD)
    assert len(answers) == len(inputs)
    assert all("Doc text" in json.dumps(body["messages"]) for body in answers)
    assert [query["messages"] for query in hub_queries(hub)] == list(inputs)
    # WHY a bool: a failed assert must not print the token.
    leaked = TOKEN in json.dumps(gateway.bodies)
    assert not leaked
