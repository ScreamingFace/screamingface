"""A prepared Router run through the real executor: its authority, its pair and its failures.

FEATURE: Router Recipe extension, Unit 6 prepared inputs (C2, C3, C14). The executor
recognizes the sole prepared root with no I/O, opens the run's authority only when the run names a
prepared input, freezes every prepared definition before anything is scheduled, and runs the
question pair through the same url4 run, scopes and copy as the inline run.
STORY: as an SDK caller with a prepared question and definition, my run answers byte-equal to the
same inline run; a question it cannot read fails my Router at input with no provider call; a
definition it cannot verify fails the run before any work; a question in any other shape reads
nothing.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from frozen_copy_support import COPY, OPEN
from router_block_support import QUESTION, SCOPE, block, world
from router_support import ROUTER, fixed_definition, router_gateway
from routing_support import Gateway
from test_router_capture_guard_integration import _Copies
from test_router_input_authority import _Authority
from test_router_prepared_freeze import _inline_intent, _ref_intent
from test_router_prepared_run import _Opener

from screamingface_engine.capture_outcomes import CASE_KEY_HEADER
from screamingface_engine.operation_calls import capture_operation_calls
from screamingface_engine.request_scope import RequestScope, request_scope
from screamingface_engine.router_decision import RouterDecision
from screamingface_engine.runner import executor as executor_module
from screamingface_engine.runner.executor import ResultSink, Url4Executor
from screamingface_engine.runner.summary import RunSummary
from screamingface_engine.world import connector, router_join
from screamingface_engine.world.router_prepared_input import (
    INPUT_INVALID,
    INPUT_UNAVAILABLE,
    BoundSource,
    SourceBinding,
)
from screamingface_engine.world.router_steps import ROUTER_ANSWER_ROUTE, ROUTER_QUESTION_ROUTE
from url4.core.errors import ResolutionError
from url4.streaming.interfaces import Completed, ExecStep, TraceContext, Traced
from url4.streaming.protocol import CostUsageData, SpanData
from url4.wire.subrequest import quote_prompt as quote

_TRACE = TraceContext(trace_id="0af7651916cd43dd8448eb211c80319c", root_span_id="b7ad6b7169203331")
_SPEC = _inline_intent(fixed_definition(), ROUTER)
_DEFINITION_REF = _ref_intent(fixed_definition(), ROUTER)


def _body(intent: str = _SPEC) -> str:
    """The C13 block: ADMIT reads the bound `$input` document, its definition inline or by ref."""
    text = block(fixed_definition()).replace(f"question:0.0:'{QUESTION}', ", "")
    text = text.replace("q=({input: '$question'})", "q=($input)")
    assert _SPEC in text
    return text.replace(_SPEC, intent)


def _question_ref(data: bytes = QUESTION.encode()) -> str:
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    ref = {"contract": "router-input-ref-v1", "kind": "question", "sha256": digest}
    return quote(json.dumps(ref, separators=(",", ":")))


def _prepared(body: str, data: bytes = QUESTION.encode()) -> str:
    return f"{ROUTER_ANSWER_ROUTE}({ROUTER_QUESTION_ROUTE}()!{_question_ref(data)})!{quote(body)}"


def _inline(body: str) -> str:
    return f"{ROUTER_ANSWER_ROUTE}({{input: {quote(QUESTION)}}})!{quote(body)}"


def _stored(*questions: bytes) -> _Authority:
    """An authority holding the Router's definition and each question's bytes."""
    authority = _Authority()
    authority.put(fixed_definition())
    for data in questions or (QUESTION.encode(),):
        authority.rows[hashlib.sha256(data).hexdigest()] = data
    return authority


def _kinds(authority: _Authority) -> list[list[str]]:
    return [[ref.kind for ref in refs] for refs in authority.authorized]


@dataclass
class _Run:
    frames: list[ExecStep]
    error: BaseException | None
    summary: RunSummary | None

    @property
    def completed(self) -> Completed:
        assert self.error is None, self.error
        last = self.frames[-1]
        assert isinstance(last, Completed)
        return last

    def document(self) -> dict[str, Any]:
        body = self.completed.result.body
        assert body is not None
        document = json.loads(body)
        assert document["contract"] == "router-answer.v1"
        return document

    def traced(self, payload: type[Any]) -> list[Traced]:
        return [f for f in self.frames if isinstance(f, Traced) and isinstance(f.payload, payload)]

    def span(self, name: str) -> Traced:
        spans = self.traced(SpanData)
        [found] = [f for f in spans if isinstance(f.payload, SpanData) and f.payload.name == name]
        return found


async def _execute(
    gateway: Gateway,
    expression: str,
    opener: _Opener | None = None,
    *,
    trace: TraceContext | None = None,
    scope: RequestScope = SCOPE,
    sink: ResultSink | None = None,
) -> _Run:
    frames: list[ExecStep] = []
    error: BaseException | None = None
    async with world(gateway) as node:
        runner = Url4Executor(io=node, prepared_inputs=opener, result_sink=sink)
        # WHY an outer operation capture: the composition root's executor runs inside one, and a
        # bare C4 block's ADMIT refuses where its record would be lost.
        with request_scope(scope), capture_operation_calls():
            try:
                async for frame in runner.execute(expression, trace=trace):
                    frames.append(frame)
            except ResolutionError as exc:
                error = exc
    return _Run(frames, error, runner.last_summary())


@pytest.fixture
def joins(monkeypatch: pytest.MonkeyPatch) -> list[RouterDecision]:
    """Every record JOIN publishes, through the module-level name JOIN calls."""
    seen: list[RouterDecision] = []
    publish = router_join.record_router_call

    def spy(path: str, params: Mapping[str, str], output: str, record: RouterDecision) -> None:
        seen.append(record)
        publish(path, params, output, record)

    monkeypatch.setattr(router_join, "record_router_call", spy)
    return seen


# --- a prepared run is the inline run ---------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("trace", [None, _TRACE], ids=["untraced", "traced"])
@pytest.mark.parametrize("intent", [_SPEC, _DEFINITION_REF], ids=["inline-d", "prepared-d"])
async def test_a_prepared_run_answers_byte_equal_to_its_inline_run(
    intent: str, trace: TraceContext | None, joins: list[RouterDecision]
) -> None:
    inline_gateway, prepared_gateway = router_gateway(), router_gateway()
    authority, opener = _watched()

    inline = await _execute(inline_gateway, _inline(_body()), trace=trace)
    prepared = await _execute(prepared_gateway, _prepared(_body(intent)), opener, trace=trace)

    # INVARIANT: the same accepted document, C5 record, calls, cost and summary.
    assert prepared.completed.result == inline.completed.result
    assert prepared.document()["status"] == "answered"
    assert prepared.completed.subtree_cost == inline.completed.subtree_cost
    assert prepared_gateway.calls() == inline_gateway.calls() != []
    assert len(joins) == 2 and joins[0].document() == joins[1].document()
    costs = prepared.traced(CostUsageData)
    assert [f.payload for f in costs] == [f.payload for f in inline.traced(CostUsageData)] != []
    assert prepared.summary is not None and inline.summary is not None
    assert (prepared.summary.outcome, prepared.summary.cost_usd) == (
        "succeeded",
        inline.summary.cost_usd,
    )
    # INVARIANT (C3): the answer is the run's root node and the question its only child; every
    # model call the block makes is accounted on the answer's span.
    answer, question = prepared.span(ROUTER_ANSWER_ROUTE), prepared.span(ROUTER_QUESTION_ROUTE)
    assert answer.span is not None and question.span is not None
    assert question.span.parent_span_id == answer.span.span_id
    if trace is not None:
        assert answer.span.parent_span_id == trace.root_span_id
    assert {frame.span for frame in costs} == {answer.span}
    # One question authorized and read, after every prepared definition, while the run's one
    # authority is open; it is closed once the run ends.
    definitions = [["definition"]] if intent == _DEFINITION_REF else []
    assert _kinds(authority) == [*definitions, ["question"]]
    assert len(authority.reads) == len(definitions) + 1
    assert authority.at_question_read == [(0, True)]
    assert (opener.entered, opener.exited) == (1, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("intent", [_SPEC, _DEFINITION_REF], ids=["inline-d", "prepared-d"])
async def test_a_capture_run_reads_its_question_inside_the_copy_and_seals_the_inline_manifest(
    monkeypatch: pytest.MonkeyPatch, intent: str
) -> None:
    # FEATURE: OME-1307. The prepared run opens and seals its frozen copy exactly as the inline run,
    # reads its question only once the copy is open, and sends no Case key (no Case is in scope).
    monkeypatch.setattr(connector, "engine_version", lambda: "9.9.9")
    capture = dataclasses.replace(SCOPE, capture=True)
    inline_gateway, prepared_gateway = _Copies(), _Copies()
    authority, opener = _watched(prepared_gateway)

    inline = await _execute(inline_gateway, _inline(_body()), scope=capture)
    prepared = await _execute(prepared_gateway, _prepared(_body(intent)), opener, scope=capture)

    assert prepared.completed.result == inline.completed.result
    assert prepared_gateway.copies == inline_gateway.copies
    assert [method for method, _, _ in prepared_gateway.copies][:1] == ["POST"]
    assert prepared_gateway.copies[0][1] == OPEN
    assert prepared_gateway.classified() == inline_gateway.classified() == [COPY]
    # The question is read once the copy is open (one copy call so far) and before its seal.
    assert authority.at_question_read == [(1, True)]
    assert all(CASE_KEY_HEADER not in r.headers for r in prepared_gateway.requests)


@dataclass
class _WatchedAuthority(_Authority):
    """An authority noting, at each question read, the copy calls so far and if it is open."""

    gateway: _Copies | None = None
    opener: _Opener | None = None
    at_question_read: list[tuple[int, bool]] = field(default_factory=list)

    async def read_verified(self, group: tuple[BoundSource, ...]) -> bytes | None:
        if group[0].source.kind == "question":
            copies = 0 if self.gateway is None else len(self.gateway.copies)
            opened = self.opener is not None and self.opener.entered > self.opener.exited
            self.at_question_read.append((copies, opened))
        return await super().read_verified(group)


def _watched(gateway: _Copies | None = None) -> tuple[_WatchedAuthority, _Opener]:
    authority = _WatchedAuthority(rows=dict(_stored().rows), gateway=gateway)
    authority.opener = _Opener(authority)
    return authority, authority.opener


# --- B4-B6: a question the run cannot read fails its Router at input --------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fault", "code"),
    [
        pytest.param("missing", INPUT_UNAVAILABLE, id="missing"),
        pytest.param("denied", INPUT_UNAVAILABLE, id="denied"),
        pytest.param("outage", INPUT_UNAVAILABLE, id="outage"),
        pytest.param("undecodable", INPUT_INVALID, id="undecodable"),
    ],
)
async def test_a_question_the_run_cannot_read_fails_its_router_at_input_with_no_provider_call(
    fault: str, code: str, joins: list[RouterDecision]
) -> None:
    gateway, data = router_gateway(), b"\xff" if fault == "undecodable" else QUESTION.encode()
    authority = _Authority() if fault == "missing" else _stored(data)
    if fault == "denied":
        authority.denied.add("question")
    if fault == "outage":
        authority.outage = "read"

    run = await _execute(gateway, _prepared(_body(), data), _Opener(authority))

    # INVARIANT: the run succeeds with the Router's failed document; nothing billed.
    document = run.document()
    failure = {"phase": "input", "code": code}
    assert (document["status"], document["answer"]) == ("failed", None)
    assert document["failure"] == {**failure, "may_have_billed": False}
    assert document["decision"]["failure"] == failure
    assert [record.document() for record in joins] == [document["decision"]]
    assert gateway.calls() == []
    assert run.summary is not None and run.summary.outcome == "succeeded"


# --- B1-B3: a definition the run cannot verify fails the run before it schedules anything -----


@pytest.mark.asyncio
@pytest.mark.parametrize("root", ["prepared", "inline"], ids=["prepared-q", "inline-q"])
@pytest.mark.parametrize(
    ("fault", "code", "permanent"),
    [
        pytest.param("missing", INPUT_UNAVAILABLE, True, id="missing"),
        pytest.param("denied", INPUT_UNAVAILABLE, True, id="denied"),
        pytest.param("outage", INPUT_UNAVAILABLE, False, id="outage"),
        pytest.param("corrupt", INPUT_INVALID, True, id="corrupt"),
    ],
)
async def test_a_definition_the_run_cannot_verify_fails_the_run_before_any_work(
    monkeypatch: pytest.MonkeyPatch, root: str, fault: str, code: str, permanent: bool
) -> None:
    sink_check = AsyncMock()
    monkeypatch.setattr(executor_module, "_check_sink", sink_check)
    gateway, authority = router_gateway(), _stored()
    # WHY a second put: it returns the stored definition's digest and stores the same bytes.
    definition = authority.put(fixed_definition()).removeprefix("sha256:")
    if fault == "missing":
        del authority.rows[definition]
    if fault == "denied":
        authority.denied.add(ROUTER)
    if fault == "outage":
        authority.outage = "authorize"
    if fault == "corrupt":
        authority.rows[definition] = b"{}"
    opener = _Opener(authority)
    body = _body(_DEFINITION_REF)
    expression = _prepared(body) if root == "prepared" else _inline(body)

    run = await _execute(gateway, expression, opener, sink=cast(ResultSink, object()))

    # INVARIANT (C2): the run fails with the input's code and permanence before the sink, the
    # world, the copy or any question read; its summary records it; the authority is closed.
    assert isinstance(run.error, ResolutionError)
    assert (run.error.code, run.error.permanent) == (code, permanent)
    assert run.frames == []
    assert run.summary is not None
    assert (run.summary.outcome, run.summary.error_code) == ("failed", code)
    assert gateway.calls() == []
    assert _kinds(authority) == [["definition"]]
    sink_check.assert_not_awaited()
    assert (opener.entered, opener.exited) == (1, 1)


@pytest.mark.asyncio
async def test_an_authority_that_cannot_open_fails_the_run_with_its_code() -> None:
    gateway, opener = router_gateway(), _Opener(_stored(), fail=True)

    run = await _execute(gateway, _prepared(_body()), opener)

    assert isinstance(run.error, ResolutionError)
    assert (run.error.code, run.error.permanent) == (INPUT_UNAVAILABLE, True)
    assert run.summary is not None and run.summary.error_code == INPUT_UNAVAILABLE
    assert gateway.calls() == [] and opener.authority.authorized == []


# --- no other shape reads a question; an ordinary run never opens the authority ---------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "expression",
    [
        pytest.param(f"{ROUTER_QUESTION_ROUTE}()!{_question_ref()}", id="question-alone"),
        pytest.param(f"/m({ROUTER_QUESTION_ROUTE}()!{_question_ref()})!'x'", id="model-input"),
        pytest.param(f"(q:0.0:{ROUTER_QUESTION_ROUTE}()!{_question_ref()})!'$q'", id="in-block"),
    ],
)
async def test_a_question_in_any_other_shape_is_refused_before_the_authority_opens(
    expression: str,
) -> None:
    gateway, opener = router_gateway(), _Opener(_stored())

    run = await _execute(gateway, expression, opener)

    assert isinstance(run.error, ResolutionError)
    assert (run.error.code, run.error.permanent) == ("endpoint_not_found", True)
    assert run.summary is not None and run.summary.error_code == "endpoint_not_found"
    assert (opener.entered, gateway.calls()) == (0, [])


@pytest.mark.asyncio
async def test_a_prepared_root_with_no_authority_is_refused_before_anything_runs() -> None:
    gateway = router_gateway()

    run = await _execute(gateway, _prepared(_body()))

    assert isinstance(run.error, ResolutionError)
    assert (run.error.code, run.error.permanent) == ("endpoint_not_found", True)
    assert run.frames == [] and gateway.calls() == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "expression",
    [
        pytest.param(_inline(_body()), id="inline-answer"),
        pytest.param(block(fixed_definition()), id="c4-block"),
    ],
)
async def test_an_ordinary_run_never_opens_the_authority(expression: str) -> None:
    gateway, opener = router_gateway(), _Opener(_stored())

    run = await _execute(gateway, expression, opener)

    assert run.completed.result.body is not None
    assert (opener.entered, opener.authority.authorized) == (0, [])


# --- a stopped run revokes its question and closes its authority ------------------------------


@dataclass
class _HeldAuthority(_Authority):
    """An authority whose authorization of ``held`` waits until the run is stopped."""

    held: str = "question"
    reached: asyncio.Event = field(default_factory=asyncio.Event)

    async def authorize(self, refs: tuple[SourceBinding, ...]) -> tuple[BoundSource, ...]:
        if refs[0].kind == self.held:
            self.reached.set()
            self.gate = asyncio.Event()
        return await super().authorize(refs)


@pytest.mark.asyncio
@pytest.mark.parametrize("held", ["definition", "question"])
async def test_a_stopped_run_records_stopped_and_closes_its_authority(held: str) -> None:
    gateway, authority = router_gateway(), _HeldAuthority(held=held)
    authority.put(fixed_definition())
    authority.rows[hashlib.sha256(QUESTION.encode()).hexdigest()] = QUESTION.encode()
    opener = _Opener(authority)

    async with world(gateway) as node:
        runner = Url4Executor(io=node, prepared_inputs=opener)

        async def consume() -> None:
            with request_scope(SCOPE), capture_operation_calls():
                async for _ in runner.execute(_prepared(_body(_DEFINITION_REF))):
                    pass

        task = asyncio.ensure_future(consume())
        await asyncio.wait_for(authority.reached.wait(), timeout=5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    summary = runner.last_summary()
    assert summary is not None and summary.outcome == "stopped"
    assert (opener.entered, opener.exited) == (1, 1)
    assert gateway.calls() == []
    assert len(authority.reads) == (1 if held == "question" else 0)
