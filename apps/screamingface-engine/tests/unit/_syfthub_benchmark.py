"""A benchmark run of a Candidate that can read the SyftHub route, for the SB tests.

FEATURE: SyftHub route, plan unit U8, tests SB-1 to SB-19
(spec docs/spec/2026-12-03-syfthub-search-route.md, D16.2 and D16.6).

WHY one shared module: each SB test must run the expression through the same code as a
Benchmark run, and not through a short path that only looks like one. `run_benchmark` builds
the gateway world with `build_world` (so the SyftHub route, the combine route and the branch
routes are the ones of production), installs the Candidate adapter, a Cases route and an
aggregate route, and builds the protocol with the Benchmark builders
(`build_evaluation_protocol`, `preserve_candidate_outcome`, `candidate_call`,
`link_candidate`). So the judge step reads the Candidate Invocation of its Case exactly as the
grading step of a real Benchmark does (`$candidate_invocation`).

WHY the run executor (`Url4Executor`) and not a bare `url4_run`: the executor is the code that
runs a Benchmark run. It binds the request scope of the run, the run expression scope, the
refused-key rule (`key_refusal_as_url4_error`, `refused_key_scope`) and the remote-node guard
around the DAG, and it raises a run-level stop error instead of a finished Report. It runs
offline: it gets the world node as its io, and the test closes the world.

Offline throughout: the Hub and the Space are one `FakeHub`, and aigateway is a mock transport
that records each chat body. A test finds a call by a word in its intent.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx
from syfthub.testing import FakeHub

from screamingface_engine import job_env
from screamingface_engine.benchmarks.case_selection import install_cases
from screamingface_engine.benchmarks.definition import candidate_call, link_candidate
from screamingface_engine.benchmarks.protocol import (
    build_evaluation_protocol,
    preserve_candidate_outcome,
)
from screamingface_engine.request_scope import RequestScope
from screamingface_engine.runner.executor import Url4Executor
from screamingface_engine.runner.summary import RunSummary
from screamingface_engine.world.accounting import OPENROUTER_CREDIT_UNIT
from screamingface_engine.world.candidate_adapter import install_candidate_invocation
from screamingface_engine.world.config import parse_config
from screamingface_engine.world.factory import build_world
from screamingface_engine.world.models.registry import EMPTY_MODEL_WORLD
from url4 import Node, RelExpr, Text
from url4.core.errors import Url4Error
from url4.core.parser import build
from url4.peer.server import Request, Url4Node
from url4.streaming.interfaces import Completed
from url4.streaming.protocol import CachePolicy

__all__ = [
    "ANSWER_WORD",
    "CALL_PRICE_USD",
    "JUDGE_WORD",
    "OFF",
    "SOURCE_PIPELINE",
    "SPACE",
    "TOKEN",
    "BenchmarkGateway",
    "BenchmarkRun",
    "benchmark_url4",
    "fake_hub",
    "hub_queries",
    "install_benchmark_routes",
    "judge",
    "run_benchmark",
    "syfthub_world",
]

TOKEN = "syfthub-pat-SECRET-7f3a"
SPACE = "https://alice.space.test"
OFF = {"use-cache": False}
#: The word in the intent of the model step of the Candidate that writes the answer.
ANSWER_WORD = "answer-word"
#: The word in the intent of the judge step of the Benchmark.
JUDGE_WORD = "judge-word"
#: The USD price of each priced gateway reply (`run_benchmark(priced=True)`).
CALL_PRICE_USD = "0.001"
#: Pipeline form (PD34): the source step, then a model that reads its documents.
SOURCE_PIPELINE = (
    "(source_1:0.0:/syfthub(alice/notes)!'$input';limit=5, "
    f"model_1:0.0:/m($source_1)!'{ANSWER_WORD}')!'$model_1'"
)

_WORLD = '[aigateway]\ndefault_route = "/m"\nmodels = ["m"]\n'
_CASES_ROUTE = "/sb/cases"
_AGGREGATE_ROUTE = "/sb/aggregate"
_MODEL_LIST_PATH = "/v1/models"
_UPLOAD_PATH_PREFIX = "/v1/blobs/sha256/"
_SEEING_MODEL: dict[str, Any] = {"id": "m", "input_modalities": ["text", "image", "pdf"]}
_DOCUMENTS: list[dict[str, Any]] = [
    {"content": "Doc text", "score": 0.9, "metadata": {"title": "Doc"}}
]


def _answer(content: str, *, priced: bool = False) -> dict[str, Any]:
    """A gateway reply with usage, the shape of `_ANSWER` in `test_syfthub_request_cache.py`.

    `priced` adds the cost evidence of a priced cache miss (the shape of `_priced_chat` in
    `test_routing_run_cost.py`): one succeeded attempt with a complete subtotal of
    `CALL_PRICE_USD`. With no cost evidence a call is unpriced, so the run total is too.
    """
    body: dict[str, Any] = {
        "choices": [{"message": {"content": content}}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }
    if priced:
        body["_aigw"] = {
            "usage_accounting": {
                "capture_status": "complete",
                "omitted_attempts": 0,
                "cache": {"status": "miss", "reference": None},
                "attempts": [
                    {
                        "provider": "openrouter",
                        "response_model": "m",
                        "outcome": "succeeded",
                        "usage": {"input": {"total": 1}, "output": {"total": 1}},
                    }
                ],
            },
            "request_economics": {
                "direct_cost_status": "complete",
                "known_direct_cost_subtotals": [
                    {
                        "amount": CALL_PRICE_USD,
                        "unit": OPENROUTER_CREDIT_UNIT,
                        "source": "openrouter",
                    }
                ],
            },
        }
    return body


class BenchmarkGateway:
    """A mock aigateway: records each chat body, and answers each call with a fixed reply.

    `replies` maps a word to the content of the reply for a call whose messages have that word.
    Each other call gets "ok". `priced` gives each reply the cost evidence of a priced call.
    `refusals` maps a word to an HTTP status: the gateway refuses a call whose messages have that
    word with that status (SB-19).
    """

    def __init__(
        self,
        replies: Mapping[str, str] | None = None,
        *,
        priced: bool = False,
        refusals: Mapping[str, int] | None = None,
    ) -> None:
        self.bodies: list[dict[str, Any]] = []
        self._replies: dict[str, str] = dict(replies or {})
        self._priced = priced
        self._refusals: dict[str, int] = dict(refusals or {})
        #: The path of each Case file upload, in call order.
        self.uploads: list[str] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        """Answer one gateway request: the model list, a Case file upload, or a chat call.

        WHY the model list: a Case with a picture makes the Cases route read `/v1/models` before
        any call (`world/connector.py::_GatewayModelSight`). The one model `m` takes pictures.
        """
        if request.method == "GET" and request.url.path == _MODEL_LIST_PATH:
            return httpx.Response(200, json={"data": [_SEEING_MODEL]})
        if request.url.path.startswith(_UPLOAD_PATH_PREFIX):
            return self._upload(request)
        return self._chat(request)

    def _chat(self, request: httpx.Request) -> httpx.Response:
        """Record one chat body and answer it, or refuse it when it has a word of `refusals`."""
        body: dict[str, Any] = json.loads(request.content)
        self.bodies.append(body)
        messages = json.dumps(body.get("messages"))
        status = next((code for word, code in self._refusals.items() if word in messages), None)
        if status is not None:
            refusal = {"message": "refused by the test gateway", "type": "invalid_request_error"}
            return httpx.Response(status, json={"error": refusal})
        content = next((text for word, text in self._replies.items() if word in messages), "ok")
        return httpx.Response(200, json=_answer(content, priced=self._priced))

    def _upload(self, request: httpx.Request) -> httpx.Response:
        """Store one Case file as aigateway's upload route does (`case_file_gateway_support`).

        WHY: the connector sends each picture of a Case to the upload route before the chat call
        and names the stored file in the chat body.
        """
        self.uploads.append(request.url.path)
        digest = request.url.path.rsplit("/", 1)[1]
        stored = {"ref": f"blob:sha256/{digest}", "size_bytes": len(request.content)}
        return httpx.Response(201, json={**stored, "media_type": "image/png"})

    def bodies_with(self, word: str) -> list[dict[str, Any]]:
        """Each chat body whose messages have `word`, in call order."""
        return [body for body in self.bodies if word in json.dumps(body["messages"])]

    def body_with(self, word: str) -> dict[str, Any]:
        """The one chat body whose messages have `word`."""
        found = self.bodies_with(word)
        assert len(found) == 1, (word, len(found))
        return found[0]


def fake_hub(
    *sources: tuple[str, str],
    reject: Sequence[tuple[str, str]] = (),
    configured: tuple[str, str] | None = None,
) -> FakeHub:
    """A `FakeHub` with the source `alice/notes`, and each other `(owner, slug)` of `sources`.

    Each source answers with one document, "Doc text". Each `(owner, slug)` of `reject` is a
    source whose Space refuses the query (403 `access_denied`).

    `configured` is one `(owner, slug)` that the configured Space `SPACE` serves. The route
    refuses a source on another Space (`syfthub_source_unavailable`), and `alice` holds `SPACE`,
    so with `configured` the Hub has no `alice/notes` and no `sources`. Use it alone.
    """
    fake = FakeHub()
    if configured is not None:
        if sources or reject:
            raise ValueError("fake_hub: use configured= alone, with no sources and no reject")
        owner, slug = configured
        fake.space(owner, origin=SPACE)
        fake.add_source(owner, slug)
        fake.space(owner).reply(slug, documents=_DOCUMENTS)
        return fake
    for owner, slug in (("alice", "notes"), *sources):
        fake.add_source(owner, slug)
        fake.space(owner).reply(slug, documents=_DOCUMENTS)
    for owner, slug in reject:
        if f"{owner}/{slug}" not in fake.sources:
            fake.add_source(owner, slug)
        fake.space(owner).reject(slug)
    return fake


def hub_queries(fake: FakeHub) -> list[Any]:
    """The JSON body of each `/query` call that the Spaces of `fake` got, in call order."""
    return [call.json_body for call in fake.calls if call.path.endswith("/query")]


def judge(intent: str = f"{JUDGE_WORD}: grade the answer") -> Node:
    """The judge of the Benchmark: one model call on `/m` whose context is the Candidate
    Invocation of the Case, as the grading step of a real Benchmark reads it."""
    return RelExpr(path="/m", context="$candidate_invocation", intent=Text(intent))


@dataclass(slots=True)
class BenchmarkRun:
    """What one benchmark run gave: the mocks, and the final body or the run-level error."""

    gateway: BenchmarkGateway
    hub: FakeHub
    body: str | None = None
    error: Url4Error | None = None
    steps: list[object] = field(default_factory=list[object])
    #: The process-level summary of the run (`Url4Executor.last_summary`): outcome and cost.
    summary: RunSummary | None = None

    def rows(self) -> list[Any]:
        """The Case rows that the aggregate route got (one per Case, in Case order)."""
        assert self.body is not None, self.error
        rows: Any = json.loads(self.body)
        assert isinstance(rows, list)
        return [json.loads(row) if isinstance(row, str) else row for row in rows]  # pyright: ignore[reportUnknownVariableType]


@asynccontextmanager
async def syfthub_world(
    hub: FakeHub,
    gateway: BenchmarkGateway,
    *,
    space: str = SPACE,
    hub_handler: Callable[[httpx.Request], httpx.Response] | None = None,
) -> AsyncIterator[Url4Node]:
    """The gateway world with the route, offline: built with `build_world` as production builds it.

    `hub` is the Hub and the Space (`space` is the configured Space origin); `gateway` answers
    each aigateway call. `hub_handler` answers each Hub and Space request in place of
    `hub.handle`. The world is closed when the block ends.
    """
    config = parse_config(
        tomllib.loads(_WORLD),
        {job_env.SYFTHUB_URL: hub.url, job_env.SYFTHUB_SPACE_URL: space},
        registry=EMPTY_MODEL_WORLD,
    )
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(gateway.handle), base_url="http://aigateway.test"
    )
    async with client:
        node, aclose = await build_world(
            env={},
            config=config,
            client=client,
            syfthub_transport=httpx.MockTransport(
                hub_handler if hub_handler is not None else hub.handle
            ),
        )
        assert aclose is not None
        try:
            assert isinstance(node, Url4Node)
            yield node
        finally:
            await aclose()


def install_benchmark_routes(node: Url4Node, case_inputs: Sequence[str]) -> None:
    """The routes that a Benchmark world adds: the Candidate adapter, its Cases (one per input,
    with the ids `case-1`, `case-2`, ...), its aggregate."""
    rows = [{"id": f"case-{n}", "input": text} for n, text in enumerate(case_inputs, start=1)]
    install_candidate_invocation(node)
    install_cases(node, _CASES_ROUTE, lambda: json.dumps(rows))

    @node.endpoint(_AGGREGATE_ROUTE)
    def aggregate(request: Request) -> str:  # pyright: ignore[reportUnusedFunction]
        return request.context


def benchmark_url4(candidate: str, case_count: int, grading: Node | str | None = None) -> str:
    """The run expression of a Benchmark with `case_count` Cases and `candidate` linked in, with
    `grading` (the `judge` by default)."""
    return link_candidate(candidate, _protocol(case_count, grading))


async def run_benchmark(
    candidate_expression: str,
    *,
    case_inputs: Sequence[str] = ("what happened",),
    grading: Node | str | None = None,
    cache: CachePolicy | None = None,
    credentials: Mapping[str, str] | None = None,
    hub: FakeHub | None = None,
    replies: Mapping[str, str] | None = None,
    priced: bool = False,
    hub_handler: Callable[[httpx.Request], httpx.Response] | None = None,
    capture: bool = False,
    refusals: Mapping[str, int] | None = None,
) -> BenchmarkRun:
    """Run `candidate_expression` as the Candidate of a Benchmark run with one Case per input.

    Each Case runs the Candidate (the Candidate adapter, a nested run with `$input` bound to the
    Case input), then `grading` (the `judge` by default) with the Candidate Invocation as its
    `$candidate_invocation`, then the graded-answer route. `credentials` are the source
    credentials of the run (`{"hub.test": TOKEN}` by default); `cache` is its cache policy.
    `priced` makes each gateway reply a priced call. `hub_handler` answers each Hub and Space
    request in place of `hub.handle` (it can hand a request on to `hub.handle`). `capture`
    makes the run a frozen-copy capture run (the `capture` of its request scope). `refusals`
    maps a word to the HTTP status with which the gateway refuses a call that has that word.
    """
    fake = hub if hub is not None else fake_hub()
    gateway = BenchmarkGateway(replies, priced=priced, refusals=refusals)
    expression = benchmark_url4(candidate_expression, len(case_inputs), grading)
    scope = RequestScope(
        origin="run",
        source_credentials=dict(credentials) if credentials is not None else {"hub.test": TOKEN},
        cache=cache if cache is not None else CachePolicy(),
        capture=capture,
    )
    run = BenchmarkRun(gateway=gateway, hub=fake)
    async with syfthub_world(fake, gateway, hub_handler=hub_handler) as node:
        install_benchmark_routes(node, case_inputs)
        executor = Url4Executor(node, request_scope_factory=_constant(scope))
        try:
            async for step in executor.execute(expression):
                run.steps.append(step)
                if isinstance(step, Completed):
                    run.body = step.result.body
        except Url4Error as exc:
            run.error = exc
        run.summary = executor.last_summary()
    return run


def _protocol(case_count: int, grading: Node | str | None) -> Node:
    """The protocol of the Benchmark run, built as a Benchmark builds it, with `grading`."""
    grading_node = (
        judge() if grading is None else build(grading) if isinstance(grading, str) else grading
    )
    return build_evaluation_protocol(
        cases_route=_CASES_ROUTE,
        case_evaluation=preserve_candidate_outcome(
            candidate_invocation=candidate_call(
                "$item.input", case_id="$item.id", web_search=False
            ),
            grading=grading_node,
            case_id="$item.id",
        ),
        selected_case_count=case_count,
        available_case_count=case_count,
        aggregate_route=_AGGREGATE_ROUTE,
    )


def _constant(scope: RequestScope) -> Callable[[], RequestScope]:
    return lambda: scope
