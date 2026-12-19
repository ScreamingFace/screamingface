"""A prepared run keeps every run contract of its inline run.

FEATURE: Router Recipe extension, Unit 6 prepared question. The pair runs under the same replay
check, run scope, key-refusal stop, remote-node refusal and result limits as the inline root, so
each contract ends a prepared run exactly as it ends the same inline run.
STORY: as an SDK caller replaying a captured run, or one stopped by a refused key, a remote node or
a result limit, my prepared run ends with the inline run's result, error, frames and summary; a
replay the copy refuses never reads my question.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
import router_support
from frozen_copy_support import CHAT, COPY, OPEN
from router_block_support import SCOPE, world
from router_support import ROUTER, fixed_definition, router_gateway
from routing_support import CLASSIFICATIONS_PATH, Gateway, _model
from test_router_capture_guard_integration import _Copies
from test_router_prepared_executor import (
    _DEFINITION_REF,
    _SPEC,
    _body,
    _inline,
    _kinds,
    _prepared,
    _Run,
    _watched,
)
from test_router_prepared_run import _Opener

from screamingface_engine.benchmarks import picture_admission
from screamingface_engine.capture_outcomes import (
    CASE_KEY_HEADER,
    REPLAY_FIELD,
    REPLAY_MISS,
    replay_chat_path,
    replay_classification_path,
)
from screamingface_engine.operation_calls import capture_operation_calls
from screamingface_engine.request_scope import RequestScope, request_scope
from screamingface_engine.router_definition import definition_revision
from screamingface_engine.runner.executor import Url4Executor
from screamingface_engine.world import connector, refused_key_stop
from url4.core.errors import ResolutionError
from url4.streaming.interfaces import ExecStep, Traced
from url4.streaming.protocol import CostUsageData, LogData

_VERSION = "9.9.9"
_REPLAY = dataclasses.replace(SCOPE, replay_frozen_copy=COPY)
_PROVENANCE = f"{OPEN}/{COPY}/provenance"
_INTENTS = pytest.mark.parametrize(
    "intent", [_SPEC, _DEFINITION_REF], ids=["inline-d", "prepared-d"]
)


def _manifest(revision: str) -> dict[str, Any]:
    return {"engine_version": _VERSION, "routers": [{"binding": ROUTER, "revision": revision}]}


async def _executed(
    gateway: Gateway,
    expression: str,
    opener: _Opener | None = None,
    *,
    scope: RequestScope = SCOPE,
    limits: tuple[int, int] | None = None,
) -> _Run:
    frames: list[ExecStep] = []
    error: BaseException | None = None
    async with world(gateway) as node:
        runner = Url4Executor(io=node, prepared_inputs=opener)
        if limits is not None:
            runner = Url4Executor(
                io=node, prepared_inputs=opener, result_cap=limits[0], hard_cap=limits[1]
            )
        with request_scope(scope), capture_operation_calls():
            try:
                async for frame in runner.execute(expression):
                    frames.append(frame)
            except Exception as exc:  # noqa: BLE001 - parity compares whichever error ended the run
                error = exc
    return _Run(frames, error, runner.last_summary())


def _ending(run: _Run) -> tuple[object, ...]:
    """How a run ended: its error's type, code, permanence and text, or its result and cost."""
    if run.error is not None:
        error = run.error
        return (
            type(error).__name__,
            getattr(error, "code", None),
            getattr(error, "permanent", None),
            str(error),
        )
    return "completed", run.completed.result, run.completed.subtree_cost


def _run_logs(run: _Run) -> list[object]:
    """The run's own log and cost frames: everything it states but its node spans."""
    return [
        f.payload
        for f in run.frames
        if isinstance(f, Traced) and isinstance(f.payload, LogData | CostUsageData)
    ]


def _summary(run: _Run) -> tuple[object, ...]:
    assert run.summary is not None
    return run.summary.outcome, run.summary.error_code, run.summary.cost_usd


# --- capture/replay: `_evaluate_in_copy` and `check_replay_manifest` --------------------------

# The copy's routes for a replayed call, and the live route whose answer the copy stored.
_STORED = {
    replay_classification_path(COPY): CLASSIFICATIONS_PATH,
    replay_chat_path(COPY): CHAT,
}


@dataclass
class _Replays(_Copies):
    """The capture tests' Gateway, whose copy also serves each replayed call the live answer."""

    async def handle(self, request: httpx.Request) -> httpx.Response:
        live = _STORED.get(request.url.path)
        if live is None:
            return await super().handle(request)
        self.copies.append((request.method, request.url.path, _model(request)))
        stored = httpx.Request("POST", request.url.copy_with(path=live), content=request.content)
        response = await Gateway.handle(self, stored)
        response.headers[REPLAY_FIELD] = "hit"
        return response


@pytest.mark.asyncio
@_INTENTS
async def test_a_prepared_run_replays_a_copy_exactly_as_its_inline_run(
    monkeypatch: pytest.MonkeyPatch, intent: str
) -> None:
    monkeypatch.setattr(connector, "engine_version", lambda: _VERSION)
    captured = _manifest(definition_revision(fixed_definition()))
    inline_gateway, prepared_gateway = _Replays(provenance=captured), _Replays(provenance=captured)
    authority, opener = _watched(prepared_gateway)

    inline = await _executed(inline_gateway, _inline(_body()), scope=_REPLAY)
    prepared = await _executed(prepared_gateway, _prepared(_body(intent)), opener, scope=_REPLAY)

    # INVARIANT: the same result, cost, run frames, copy reads, calls and summary.
    assert prepared.document()["status"] == "answered"
    assert _ending(prepared) == _ending(inline)
    assert _run_logs(prepared) == _run_logs(inline) != []
    assert prepared_gateway.copies == inline_gateway.copies
    assert [path for _, path, _ in prepared_gateway.copies] == [_PROVENANCE, *_STORED]
    assert prepared_gateway.calls() == inline_gateway.calls() != []
    assert all(CASE_KEY_HEADER not in r.headers for r in prepared_gateway.requests)
    assert _summary(prepared) == _summary(inline)
    # The question is read once, after the copy's manifest was checked (its one GET).
    assert authority.at_question_read == [(1, True)]


@pytest.mark.asyncio
@_INTENTS
async def test_a_replay_the_copy_refuses_ends_both_runs_alike_and_never_reads_the_question(
    monkeypatch: pytest.MonkeyPatch, intent: str
) -> None:
    monkeypatch.setattr(connector, "engine_version", lambda: _VERSION)
    other = _manifest("sha256:" + "1" * 64)
    inline_gateway, prepared_gateway = _Copies(provenance=other), _Copies(provenance=other)
    authority, opener = _watched(prepared_gateway)

    inline = await _executed(inline_gateway, _inline(_body()), scope=_REPLAY)
    prepared = await _executed(prepared_gateway, _prepared(_body(intent)), opener, scope=_REPLAY)

    assert isinstance(prepared.error, ResolutionError)
    assert (prepared.error.code, prepared.error.permanent) == (REPLAY_MISS, True)
    assert _ending(prepared) == _ending(inline)
    assert prepared.frames == inline.frames
    assert _summary(prepared) == _summary(inline)
    assert prepared_gateway.copies == inline_gateway.copies == [("GET", _PROVENANCE, None)]
    assert prepared_gateway.requests == inline_gateway.requests == []
    # INVARIANT: the refusal precedes the question reader; only the definition was read.
    definitions = [["definition"]] if intent == _DEFINITION_REF else []
    assert (_kinds(authority), len(authority.reads)) == (definitions, len(definitions))
    assert authority.at_question_read == []
    assert (opener.entered, opener.exited) == (1, 1)


# --- `run_expression_scope`: one run, its own root, one admission holder ----------------------


@dataclass
class _Scoped(Gateway):
    """The Router world's Gateway, noting the run expression and holder each call ran under."""

    seen: list[tuple[str | None, object]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.script.update(router_support.router_gateway().script)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        state = picture_admission._RUN_EXPRESSION.get(), picture_admission._RUN_ADMISSION.get()
        self.seen.append(state)
        return await super().handle(request)


@pytest.mark.asyncio
@_INTENTS
async def test_a_prepared_run_is_scoped_by_its_own_root_like_its_inline_run(intent: str) -> None:
    inline_gateway, prepared_gateway = _Scoped(), _Scoped()
    inline_text, prepared_text = _inline(_body()), _prepared(_body(intent))
    _, opener = _watched()

    inline = await _executed(inline_gateway, inline_text)
    prepared = await _executed(prepared_gateway, prepared_text, opener)

    assert _ending(prepared) == _ending(inline)
    for gateway, text in ((inline_gateway, inline_text), (prepared_gateway, prepared_text)):
        assert {expression for expression, _ in gateway.seen} == {text}
        assert len({id(holder) for _, holder in gateway.seen}) == 1
        assert all(holder is not None for _, holder in gateway.seen)
    assert len(prepared_gateway.seen) == len(inline_gateway.seen) > 0


# --- `key_refusal_as_url4_error` and `refused_key_scope` ---------------------------------------


_STOP = "the run's key was refused"


@dataclass
class _Stopping(Gateway):
    """The Router world's Gateway, which stops the run's refused-key holder at every call.

    WHY a stop set from a call: a refused key stops only a Benchmark Case, which a prepared root
    never runs; the holder each call sees, and its stop, are what the root shows of both scopes.
    """

    holders: list[object] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.script.update(router_support.router_gateway().script)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        holder = refused_key_stop._RUN_REFUSALS.get()
        self.holders.append(holder)
        if holder is not None:
            holder.stop_message = _STOP
        return await super().handle(request)


@pytest.mark.asyncio
@_INTENTS
async def test_a_refused_key_stop_ends_a_prepared_run_as_it_ends_its_inline_run(
    intent: str,
) -> None:
    inline_gateway, prepared_gateway = _Stopping(), _Stopping()
    authority, opener = _watched()

    inline = await _executed(inline_gateway, _inline(_body()))
    prepared = await _executed(prepared_gateway, _prepared(_body(intent)), opener)

    # INVARIANT: one refused-key holder per run, whose stop ends the run as url4's
    # permanent run-stopped error, never as the Engine's own `KeyRefused`.
    assert isinstance(prepared.error, ResolutionError)
    stopped = (prepared.error.code, prepared.error.permanent, str(prepared.error))
    assert stopped == (refused_key_stop.STOP_CODE, True, _STOP)
    assert _ending(prepared) == _ending(inline)
    assert _summary(prepared) == _summary(inline)
    assert prepared_gateway.calls() == inline_gateway.calls() != []
    for gateway in (inline_gateway, prepared_gateway):
        assert len({id(holder) for holder in gateway.holders}) == 1
        assert all(holder is not None for holder in gateway.holders)
    assert len(authority.at_question_read) == 1


# --- `refuse_remote_nodes` and the result limits ---------------------------------------------


def _with_remote(body: str) -> str:
    """``body`` with a url4:// remote member the block's output also reads."""
    assert body.startswith("(") and body.endswith("!'$router_1'")
    remote = "remote_1:0.0:url4://n2.example/v1(a)!'i', "
    return "(" + remote + body[1:].removesuffix("!'$router_1'") + "!'$router_1$remote_1'"


@pytest.mark.asyncio
@_INTENTS
async def test_a_remote_node_in_the_block_is_refused_alike_before_any_io(intent: str) -> None:
    inline_gateway, prepared_gateway = router_gateway(), router_gateway()
    _, opener = _watched()

    inline = await _executed(inline_gateway, _inline(_with_remote(_body())))
    prepared = await _executed(prepared_gateway, _prepared(_with_remote(_body(intent))), opener)

    assert isinstance(prepared.error, ResolutionError)
    assert prepared.error.code == "x.remote_node_unsupported" and prepared.error.permanent
    assert _ending(prepared) == _ending(inline)
    assert _summary(prepared) == _summary(inline)
    assert prepared_gateway.calls() == inline_gateway.calls()


@pytest.mark.asyncio
@_INTENTS
@pytest.mark.parametrize(
    "limits",
    [
        pytest.param((8, 8), id="hard-cap"),
        pytest.param((8, 1 << 20), id="inline-cap-no-store"),
    ],
)
async def test_a_result_over_its_limit_fails_both_runs_alike(
    intent: str, limits: tuple[int, int]
) -> None:
    inline_gateway, prepared_gateway = router_gateway(), router_gateway()
    _, opener = _watched()

    inline = await _executed(inline_gateway, _inline(_body()), limits=limits)
    prepared = await _executed(prepared_gateway, _prepared(_body(intent)), opener, limits=limits)

    assert isinstance(prepared.error, ResolutionError)
    assert (prepared.error.code, prepared.error.permanent) == ("result_too_large", True)
    assert _ending(prepared) == _ending(inline)
    assert _run_logs(prepared) == _run_logs(inline)
    assert _summary(prepared) == _summary(inline)
    assert prepared_gateway.calls() == inline_gateway.calls() != []
