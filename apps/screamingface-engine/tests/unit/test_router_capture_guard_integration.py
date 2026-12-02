"""Router scoring capture, its seal, Case-file cleanup and replay, through the real executor."""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import inspect
import json
import threading
from collections.abc import Callable, Mapping
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any, cast
from unittest.mock import Mock

import httpx
import pytest
import router_support
from frozen_copy_support import COPY, OPEN, SEAL
from router_block_support import PNG, QUESTION, SCOPE, block
from router_support import admit_step, choice_definition, fixed_definition, spec_text
from routing_support import CLASSIFICATIONS_PATH, DETAILS_PATH, WORLD_TOML, Gateway, world_config

from screamingface_engine import capture_outcomes as outcomes
from screamingface_engine import error_text
from screamingface_engine.operation_calls import capture_operation_calls
from screamingface_engine.request_scope import RequestScope, request_scope
from screamingface_engine.runner import executor as executor_module
from screamingface_engine.world import connector, router_admit
from screamingface_engine.world import router_definition_set as rds
from screamingface_engine.world.case_file_refs import RunCaseFiles, current_run_files
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.factory import build_world
from screamingface_engine.world.router_spec import DEFINITION_INVALID, parse_router_spec
from screamingface_engine.world.router_steps import ROUTER_ADMIT_ROUTE, ROUTER_ANSWER_ROUTE
from url4 import Attachment
from url4.core.errors import ResolutionError
from url4.dag.attachments import bind_run_files
from url4.peer.server import Url4Node
from url4.streaming.interfaces import Completed
from url4.wire.subrequest import quote_prompt as quote

_CAPTURE = replace(SCOPE, capture=True)
_SPEC = parse_router_spec(spec_text(fixed_definition()))
_ROUTER, _VERSION, _UNSUPPORTED = _SPEC.router, "9.9.9", "router_unsupported"
# WHY file references on in every run: a run that reaches its evaluation could upload a file.
_FILES_TOML = WORLD_TOML.replace("[aigateway]\n", "[aigateway]\nblob_refs = true\n", 1)
_DIGEST = "sha256:" + hashlib.sha256(PNG).hexdigest()
_PRIMARY = ValueError("primary evaluation failure")
_WAIT_S = 5.0


@dataclass
class _Copies(Gateway):
    """The Router world's Gateway, which stores every call, plus the frozen-copy routes."""

    opened: httpx.Response = field(default_factory=lambda: httpx.Response(201, json={"id": COPY}))
    provenance: object = None
    copies: list[tuple[str, str, Any]] = field(default_factory=list)
    # The context each Gateway call arrived in (a child of the run), and the run's own tally.
    contexts: list[contextvars.Context] = field(default_factory=list)
    tally: Any = None

    def __post_init__(self) -> None:
        self.script.update(router_support.router_gateway().script)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if not path.startswith(OPEN):
            self.contexts.append(contextvars.copy_context())
            response = await super().handle(request)
            response.headers[outcomes.CAPTURE_FIELD] = "stored"
            return response
        self.tally = outcomes.current_capture_tally()
        self.copies.append((request.method, path, json.loads(request.content or b"null")))
        if request.method == "GET":
            return httpx.Response(200, json=self.provenance)
        return self.opened if path == OPEN else httpx.Response(200, json={"status": "sealed"})

    def classified(self) -> list[str | None]:
        found = [r for r in self.requests if r.url.path == CLASSIFICATIONS_PATH]
        return [request.headers.get(outcomes.FROZEN_COPY_HEADER) for request in found]


async def _run(
    monkeypatch: pytest.MonkeyPatch,
    gateway: Gateway,
    expression: str,
    *,
    scope: RequestScope = _CAPTURE,
    files: tuple[Attachment, ...] = (),
    endpoints: Mapping[str, Callable[..., Any]] = MappingProxyType({}),
) -> tuple[bool, BaseException | None]:
    """Execute ``expression`` under ``scope`` with ``files`` bound: (completed, failure)."""
    monkeypatch.setattr(connector, "engine_version", lambda: _VERSION)
    completed, failure = False, None
    async with gateway.client() as client:
        node, aclose = await build_world(env={}, config=world_config(_FILES_TOML), client=client)
        assert isinstance(node, Url4Node)
        for path, handler in endpoints.items():
            node.endpoint(path)(handler)
        try:
            with request_scope(scope), capture_operation_calls(), bind_run_files(files):
                async for frame in executor_module.Url4Executor(io=node).execute(expression):
                    completed = completed or isinstance(frame, Completed)
        except (ResolutionError, ValueError, asyncio.CancelledError) as exc:
            failure = exc
        finally:
            if aclose is not None:
                await aclose()
    return completed, failure


def _sealed(definition: dict[str, Any]) -> tuple[str, str, Any]:
    revision = parse_router_spec(spec_text(definition)).revision
    routers = [{"binding": _ROUTER, "revision": revision}]
    return ("POST", SEAL, {"provenance": {"engine_version": _VERSION, "routers": routers}})


def _answer_entry(definition: dict[str, Any]) -> str:
    """The Router-answer entry over the same static Router, reading its input from the call."""
    body = block(definition).replace(f"question:0.0:'{QUESTION}', ", "")
    body = body.replace("q=({input: '$question'})", "q=($input)")
    return f"{ROUTER_ANSWER_ROUTE}({{input: {quote(QUESTION)}}})!{quote(body)}"


@pytest.mark.parametrize(
    ("entry", "definition", "fault"),
    [
        pytest.param(block, fixed_definition(), None, id="fixed"),
        pytest.param(block, choice_definition(), None, id="choice"),
        pytest.param(_answer_entry, fixed_definition(), None, id="router-answer"),
        pytest.param(block, fixed_definition(), "unopened", id="unopened-copy"),
        pytest.param(block, fixed_definition(), "impostor", id="equal-impostor-lease"),
    ],
)
@pytest.mark.asyncio
async def test_scoring_capture_classifies_into_the_copy_and_seals_only_the_scanned_manifest(
    monkeypatch: pytest.MonkeyPatch,
    entry: Callable[[dict[str, Any]], str],
    definition: dict[str, Any],
    fault: str | None,
) -> None:
    gateway = _Copies(opened=httpx.Response(503)) if fault == "unopened" else _Copies()
    bind = executor_module.bind_declarations
    if fault == "impostor":
        # WHY an equal copy: the seal expects the very set the run scanned, not an equal stand-in.
        monkeypatch.setattr(
            executor_module, "bind_declarations", lambda found, **kw: bind(replace(found), **kw)
        )

    completed, failure = await _run(monkeypatch, gateway, entry(definition))

    tally, sealed = gateway.tally, [] if fault else [_sealed(definition)]
    assert completed and failure is None and gateway.copies == [("POST", OPEN, None), *sealed]
    assert gateway.classified() == [None if fault == "unopened" else COPY]
    lanes = [outcome.lane for outcome in tally.outcomes]
    assert (lanes == []) if fault == "unopened" else (lanes.count("classify") == 1)
    assert (tally.sealed, tally.open_failed) == (not fault, fault == "unopened")
    assert tally.status() == ("partial" if fault else "complete")


@pytest.mark.parametrize(
    ("binding", "revision", "mode", "expected"),
    [
        pytest.param(_ROUTER, _SPEC.revision, "capture", "admitted", id="exact"),
        pytest.param(None, _SPEC.revision, "capture", _UNSUPPORTED, id="unleased"),
        pytest.param(_ROUTER, _SPEC.revision, "none", _UNSUPPORTED, id="no-tally"),
        pytest.param(_ROUTER, _SPEC.revision, None, _UNSUPPORTED, id="normal-tally"),
        pytest.param(_ROUTER, _SPEC.revision, "replay", _UNSUPPORTED, id="replay-tally"),
        pytest.param("router_2", _SPEC.revision, "capture", DEFINITION_INVALID, id="missing"),
        pytest.param(_ROUTER, None, "capture", _UNSUPPORTED, id="intent-only"),
        pytest.param(_ROUTER, "sha256:" + "1" * 64, "capture", _UNSUPPORTED, id="mismatch"),
    ],
)
def test_scoring_capture_at_admit_needs_an_exact_live_declaration_and_a_capture_tally(
    binding: str | None, revision: str | None, mode: Any, expected: str
) -> None:
    # The revoked lease is the stopped run's late child, below.
    intent, gateway, leased = spec_text(fixed_definition()), _Copies(), None
    if binding is not None:
        declared = rds.Declaration(binding, intent.encode("utf-8"), None, revision)
        leased = rds.DefinitionSet(MappingProxyType({binding: declared}), ())
    with outcomes.capture_outcomes() if mode != "none" else nullcontext() as tally:
        if tally is not None:
            tally.mode = cast("outcomes.Mode | None", mode)
        with capture_operation_calls(), rds.bind_declarations(leased):
            try:
                document = json.loads(admit_step(gateway, intent, scope=_CAPTURE))
                found = document["refused"]["code"] if "refused" in document else "admitted"
            except RunnerRequestError as exc:
                found = exc.code

    assert found == expected
    methods = {method for method, _path, _model in gateway.calls()}
    assert methods == ({"GET"} if expected == "admitted" else set())


@pytest.mark.asyncio
async def test_an_absorbed_undeclared_call_lets_a_later_exact_call_capture_and_fails_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec, asked = quote(spec_text(choice_definition())), quote(QUESTION)
    undeclared = quote(f"{ROUTER_ADMIT_ROUTE}?binding={_ROUTER}&q=({{input: {asked}}})!{spec}")
    guarded = f"text:0.0:{undeclared}, done:0.0:/v1($text)!'$1';optional, "
    # WHY `/after($done)`: the exact Router's input waits until the undeclared call has failed.
    exact = block(fixed_definition()).replace(f":'{QUESTION}'", ":/after($done)!''")
    gateway = _Copies()

    completed, failure = await _run(
        monkeypatch, gateway, "(" + guarded + exact[1:], endpoints={"/after": lambda _: QUESTION}
    )

    assert getattr(failure, "code", None) == DEFINITION_INVALID and not completed
    assert [path for _method, path, _model in gateway.calls()].count(DETAILS_PATH) == 1
    assert gateway.classified() == [COPY]
    assert gateway.copies == [("POST", OPEN, None), _sealed(fixed_definition())]


def test_a_run_stopped_during_admit_never_classifies_or_seals_and_its_late_children_refuse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway, remembered = _Copies(hold=DETAILS_PATH), Mock(wraps=router_admit.remember)
    monkeypatch.setattr(router_admit, "remember", remembered)

    async def stopped() -> tuple[bool, BaseException | None]:
        running = asyncio.ensure_future(_run(monkeypatch, gateway, block(fixed_definition())))
        await asyncio.wait_for(gateway.held.wait(), _WAIT_S)
        running.cancel()
        return await running

    completed, failure = asyncio.run(stopped())

    assert isinstance(failure, asyncio.CancelledError) and gateway.cancelled.is_set()
    assert not completed and gateway.copies == [("POST", OPEN, None)]
    assert gateway.classified() == [] and remembered.call_count == 0
    late, fresh = gateway.contexts[0], _Copies()
    monkeypatch.setattr(connector, "_gateway_client", lambda _node: fresh.client())
    assert late.run(rds.current_declarations) is None
    assert late.run(asyncio.run, connector.seal_frozen_copy(object(), COPY)) is False
    with pytest.raises(RunnerRequestError) as refused:
        late.run(admit_step, fresh, spec_text(fixed_definition()), scope=_CAPTURE)
    assert refused.value.code == DEFINITION_INVALID
    assert fresh.copies == [] and fresh.requests == []


@dataclass
class _HeldUpload:
    """An evaluation that starts one Case-file upload, held in its decode, then ends as asked."""

    ending: str
    started: threading.Event = field(default_factory=threading.Event)
    release: threading.Event = field(default_factory=threading.Event)
    decoded: threading.Event = field(default_factory=threading.Event)
    uploads: list[str] = field(default_factory=list)
    seen: list[object] = field(default_factory=list)
    # The run's Case files, its upload in flight, a late child's context, and the run's node.
    work: tuple[Any, ...] = ()

    def decode(self) -> bytes:
        self.started.set()
        self.release.wait(_WAIT_S)
        self.decoded.set()
        return PNG

    async def upload(self, digest: str, data: bytes) -> str | None:
        self.uploads.append(digest)
        return "image/png"

    async def evaluate(self, runner: executor_module.Url4Executor) -> object:
        files = current_run_files()
        assert files is not None
        pending = asyncio.ensure_future(files.stored_type(_DIGEST, self.decode, self))
        self.work = (files, pending, contextvars.copy_context(), runner._node)
        await asyncio.to_thread(self.started.wait, _WAIT_S)
        if self.ending == "latch":
            with pytest.raises(RunnerRequestError):
                rds.require_member("router_9", "changed intent")
        if self.ending in ("error", "cancel"):
            raise _PRIMARY if self.ending == "error" else asyncio.CancelledError
        return executor_module._EvalResult(body="ok")

    async def aclose(self, files: RunCaseFiles, real: Callable[[RunCaseFiles], Any]) -> None:
        late, node = self.work[2:]
        # The barrier: the lease is already revoked, for the run and for a late child.
        self.seen.append((rds.current_declarations(), late.run(rds.current_declarations)))
        # WHY later: the run must wait for the decode it started, not find it already done.
        asyncio.get_running_loop().call_later(0.05, self.release.set)
        await real(files)
        seal = connector.seal_frozen_copy(node, COPY)
        self.seen.append(await asyncio.get_running_loop().create_task(seal, context=late))


@pytest.mark.parametrize("ending", ["normal", "error", "latch", "cancel"])
@pytest.mark.asyncio
async def test_the_lease_revokes_before_owned_file_cleanup_and_late_children_refuse(
    monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    held, real = _HeldUpload(ending), RunCaseFiles.aclose
    monkeypatch.setattr(
        executor_module.Url4Executor, "_evaluate", lambda runner, *_: held.evaluate(runner)
    )
    monkeypatch.setattr(RunCaseFiles, "aclose", lambda files: held.aclose(files, real))
    gateway = _Copies()

    completed, failure = await _run(monkeypatch, gateway, block(fixed_definition()))

    ended = {
        "normal": failure is None,
        "error": failure is _PRIMARY,
        "latch": getattr(failure, "code", None) == DEFINITION_INVALID,
        "cancel": isinstance(failure, asyncio.CancelledError),
    }
    assert ended[ending] and completed == (ending == "normal")
    files, pending = held.work[:2]
    assert held.seen == [(None, None), False] and held.decoded.is_set()
    assert pending.cancelled() and held.uploads == []
    with pytest.raises(asyncio.CancelledError):
        await files.stored_type(_DIGEST, held.decode, held)
    # INVARIANT: a failed run seals inside its live lease; a cancelled one never seals.
    sealed = [path for _method, path, _body in gateway.copies]
    assert sealed == ([OPEN] if ending == "cancel" else [OPEN, SEAL])


@pytest.mark.asyncio
async def test_a_replay_miss_with_run_files_makes_only_the_provenance_get(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = [{"binding": _ROUTER, "revision": "sha256:" + "1" * 64}]
    gateway = _Copies(provenance={"engine_version": None, "routers": captured})
    replay, picture = replace(SCOPE, replay_frozen_copy=COPY), Attachment(_DIGEST, "image/png", PNG)

    completed, failure = await _run(
        monkeypatch, gateway, block(fixed_definition()), scope=replay, files=(picture,)
    )

    assert getattr(failure, "code", None) == outcomes.REPLAY_MISS and not completed
    assert gateway.copies == [("GET", f"{OPEN}/{COPY}/provenance", None)]
    assert gateway.requests == []


def test_one_shared_declaration_helper_and_a_named_replay_manifest_raise_site() -> None:
    executor, errors = inspect.getsource(executor_module), inspect.getsource(error_text)

    assert "def _run_declarations(" not in executor
    assert "declarations = run_declarations(url4, self._run_shape)" in executor
    assert "world/router_replay_manifest.py::" in errors and "check_replay_manifest" in errors
