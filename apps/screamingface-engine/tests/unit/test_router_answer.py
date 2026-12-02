"""The inline Router entry `/ensemble/router/v1/answer({input: Q})!'<block>'` (C13, Unit 6).

FEATURE: Router Recipe extension, inline result: one compiled C4 block returns the closed
`router-answer.v1` document beside the C5 record its JOIN published.
STORY: as an SDK caller, I read one Router's typed outcome; a malformed call or an ambient
Benchmark Case is refused before any request.
WHY `router_block_support.block`: the public compiler is not part of this unit; the inline form
reads the bound `$input` document instead of a bound question.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import tomllib
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext
from functools import cache, partial
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import httpx
import pytest
from router_block_support import PNG, QUESTION, SCOPE, block, chats, selector_reply, world
from router_decision_support import EXACT_ALL, attempts, llm_evidence, record_document
from router_support import (
    ROUTER,
    fixed_definition,
    llm_definition,
    model,
    regex_definition,
    router_gateway,
    subset_definition,
)
from routing_support import CHAT_PATH, CLASSIFICATIONS_PATH, CLASSIFIER, MODELS, PUBLIC, Gateway

from screamingface_engine.benchmarks.case_context import case_attempt_scope, case_scope
from screamingface_engine.benchmarks.picture_admission import run_expression_scope
from screamingface_engine.capture_outcomes import capture_outcomes
from screamingface_engine.grading_call_scope import grading_call_scope
from screamingface_engine.operation_calls import (
    capture_operation_calls,
    capture_request_accounting,
    record_router_call,
)
from screamingface_engine.request_scope import RequestScope, request_scope
from screamingface_engine.router_decision import RouterDecision, parse_router_decision
from screamingface_engine.world import gateway_endpoints, router_join
from screamingface_engine.world.config import WorldConfigError, parse_config
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.factory import build_world, direct_mount_paths
from screamingface_engine.world.router_answer import Evaluated, Failed, answer
from screamingface_engine.world.router_steps import (
    MAX_ROUTER_CONTEXT_BYTES,
    ROUTER_ANSWER_ROUTE,
    ROUTER_JOIN_ROUTE,
    ROUTER_PREFIX,
    StepCall,
    compact_json,
)
from url4 import Attachment
from url4.core.errors import ParseError, ResolutionError, Url4Error
from url4.dag import run as url4_run
from url4.dag.attachments import bind_run_files
from url4.peer.server import Request, Url4Node
from url4.wire.subrequest import encode_subrequest, quote_prompt


def _inline(definition: dict[str, Any], tail: str = "!'$router_1'") -> str:
    """The C13 form of a C4 block: ADMIT reads the bound `$input` document."""
    text = block(definition).replace(f"question:0.0:'{QUESTION}', ", "")
    return text.replace("q=({input: '$question'})", "q=($input)").replace("!'$router_1'", tail)


_Published = list[tuple[str, str, dict[str, Any], str]]
_CONTEXT = compact_json({"input": QUESTION})
_FIXED = _inline(fixed_definition())
_CODE = f"answer from {MODELS['code']}"
_CP, _GEN = (CLASSIFICATIONS_PATH, CLASSIFIER), (CHAT_PATH, MODELS["code"])
_SELECTS_CODE = {(CHAT_PATH, MODELS["general"]): selector_reply("code")}
_ERROR = ResolutionError("ended", code="aigateway_http_503", permanent=False)
_F503 = Failed("aigateway_http_503", _ERROR)
_J, _BCE, _403 = ROUTER_JOIN_ROUTE, "benchmark_contract_error", "aigateway_http_403"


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


async def _settled(run: Awaitable[object]) -> object:
    """The run's value, or the url4 error that ended it."""
    try:
        return await run
    except Url4Error as exc:
        return exc


def _answer(
    gateway: Gateway, intent: str = _FIXED, context: str = _CONTEXT, *,
    params: tuple[tuple[str, str], ...] = (), scope: RequestScope = SCOPE,
    ambient: Callable[[], AbstractContextManager[object]] = nullcontext, form: str = "subrequest",
) -> tuple[Any, list[Any], list[Any]]:  # fmt: skip
    """The route on a fresh world under an outer operation capture, ``ambient`` entered last, as
    an exact subrequest, the C13 source shape on url4, or that shape with a run-time split block."""
    target = encode_subrequest(ROUTER_ANSWER_ROUTE, context, intent, params)
    question = "" if form == "subrequest" else quote_prompt(json.loads(context)["input"])
    call, half = f"{ROUTER_ANSWER_ROUTE}({{input: {question}}})", len(intent) // 2
    parts = f"p1:0.0:{quote_prompt(intent[:half])}, p2:0.0:{quote_prompt(intent[half:])}"
    expression = {"subrequest": target, "source": f"{call}!{quote_prompt(intent)}",
                  "split": f"({parts}, a:0.0:{call}!'$p1$p2')!'$a'"}[form]  # fmt: skip

    async def scenario() -> tuple[Any, list[Any], list[Any]]:
        async with world(gateway) as node:
            with (request_scope(scope), capture_request_accounting() as accounting,
                  run_expression_scope(expression), capture_operation_calls() as outer,
                  ambient()):  # fmt: skip
                direct = form == "subrequest"
                run = node.fetch(target, relative=True) if direct else url4_run(expression, io=node)
                value = await _settled(run)
            return value, list(accounting), list(outer)

    return asyncio.run(scenario())


def _envelope(value: object) -> dict[str, Any]:
    """The closed C13 document: six keys in order, under its contract name."""
    assert isinstance(value, str), value
    document = json.loads(value)
    keys = ["contract", "status", "answer", "abstain_reason", "failure", "decision"]
    assert (list(document), document["contract"]) == (keys, "router-answer.v1")
    return document


def _refused(value: object, code: str = _BCE) -> None:
    assert isinstance(value, ResolutionError), value
    assert (value.code, value.permanent) == (code, True)


def test_the_answer_route_is_served_beside_the_steps_and_a_declared_mount_there_fails() -> None:
    async def scenario() -> tuple[frozenset[str], frozenset[str]]:
        async with world(Gateway()) as node:
            return frozenset(node.processor_routes()), direct_mount_paths(node)

    served, direct = asyncio.run(scenario())
    steps = ("admit", "classify", "decide", "open", "join", "answer")
    assert {f"{ROUTER_PREFIX}/{step}" for step in steps} <= served
    assert ROUTER_ANSWER_ROUTE not in direct
    taken = f'[aigateway]\ndefault_route = "/{PUBLIC}"\nmodels = ["{PUBLIC}"]\n[data]\n'
    taken += f'"{ROUTER_ANSWER_ROUTE}" = {{ value = "shadow" }}\n'
    with pytest.raises(WorldConfigError, match=ROUTER_ANSWER_ROUTE):
        asyncio.run(build_world(env={}, config=parse_config(tomllib.loads(taken), {})))


@pytest.mark.parametrize("form", ["subrequest", "source"], ids=["subrequest", "c13-source"])
@pytest.mark.parametrize(("definition", "question", "script", "expected"), [
    pytest.param(fixed_definition(), QUESTION, {},
        ("answered", _CODE, None, "selected", None, ["code"]), id="fixed"),
    pytest.param(llm_definition(), QUESTION, _SELECTS_CODE,
        ("answered", _CODE, None, "selected", None, ["general", "code"]), id="llm"),
    pytest.param(regex_definition(default=model(PUBLIC)), "hello there", {},
        ("answered", f"answer from {PUBLIC}", None, "default", None, [PUBLIC]), id="regex-default"),
    pytest.param(regex_definition(), "hello there", {},
        ("abstained", None, "no_selection", "no_selection", None, []), id="regex-no-selection"),
    pytest.param(fixed_definition(), QUESTION, {_GEN: selector_reply("")},
        ("answered", "", None, "selected", None, ["code"]), id="answered-empty"),
    pytest.param(fixed_definition(candidates=[]), QUESTION, {},
        ("failed", None, None, "failed", ("admit", "router_definition_invalid", False), []),
        id="admit-failed"),
    pytest.param(fixed_definition(default=model(PUBLIC)), QUESTION,
        {_CP: httpx.Response(403, json={})},
        ("failed", None, None, "failed", ("classify", _403, True), []), id="classify-failed"),
    pytest.param(fixed_definition(), QUESTION, {_GEN: httpx.Response(403, json={})},
        ("failed", None, None, "selected", ("generate", _403, True), ["code"]),
        id="generate-failed"),
])  # fmt: skip
def test_an_answer_carries_the_routers_typed_outcome_from_its_own_capture(
    definition: Any, question: str, script: Any, expected: Any, form: str, joins: list[Any]
) -> None:
    # INVARIANT (C13): abstention is the record's, never inferred from an empty answer; only the
    # selected model chats; the isolated capture hides the record from an outer recorder while
    # run accounting still counts the calls (no `suspend_request_accounting`).
    gateway = router_gateway()
    gateway.script.update(script)
    context = compact_json({"input": question})
    value, accounting, outer = _answer(gateway, _inline(definition), context, form=form)
    document = _envelope(value)
    *head, outcome, failed, chatted = expected
    assert [document[key] for key in ("status", "answer", "abstain_reason")] == head
    phase_code = failed and {"phase": failed[0], "code": failed[1]}
    decision = document["decision"]
    assert (decision["outcome"], decision["failure"]) == (outcome, phase_code)
    assert document["failure"] == (phase_code and {**phase_code, "may_have_billed": failed[2]})
    assert [decision] == [record.document() for record in joins]
    assert chats(gateway) == [MODELS.get(name, name) for name in chatted]
    assert outer == []
    accounted = [entry.accounting.request_model for entry in accounting if entry.accounting]
    assert document["status"] != "answered" or chats(gateway)[-1] in accounted


def test_a_scoring_router_under_a_capture_scope_fails_at_admit_with_no_request() -> None:
    # WHY: a scoring Router has no reviewed capture writer, so ADMIT refuses it before any read.
    gateway, scope = router_gateway(), dataclasses.replace(SCOPE, capture=True)

    @contextmanager
    def capturing() -> Iterator[None]:
        with capture_outcomes() as tally:  # as the executor binds it for a capture run
            tally.mode, tally.frozen_copy_id = "capture", "6f1c2b0e-4c0a-4d7e-9a53-2f4f0f3a9b11"
            yield

    value, _, _ = _answer(gateway, scope=scope, ambient=capturing)
    document = _envelope(value)
    failure = {"phase": "admit", "code": "router_unsupported"}
    assert (document["status"], document["answer"]) == ("failed", None)
    assert document["failure"] == {**failure, "may_have_billed": False}
    assert document["decision"]["failure"] == failure
    assert gateway.requests == []


@pytest.mark.parametrize(("context", "intent", "params", "ambient"), [
    pytest.param("not json", _FIXED, (), nullcontext, id="not-json"),
    pytest.param('["Q"]', _FIXED, (), nullcontext, id="array"),
    pytest.param('{"input":"Q","input":"R"}', _FIXED, (), nullcontext, id="duplicate-key"),
    pytest.param('{"input":"Q","x":1}', _FIXED, (), nullcontext, id="extra-key"),
    pytest.param('{"input":1}', _FIXED, (), nullcontext, id="not-a-string"),
    pytest.param('{"failed":{"code":"router_input_missing","permanent":true}}', _FIXED, (),
        nullcontext, id="inline-failed"),
    pytest.param(compact_json({"input": "x" * MAX_ROUTER_CONTEXT_BYTES}), _FIXED, (),
        nullcontext, id="oversize"),
    pytest.param(_CONTEXT, _FIXED, (("binding", ROUTER),), nullcontext, id="param"),
    pytest.param(_CONTEXT, " ", (), nullcontext, id="blank-intent"),
    pytest.param(_CONTEXT, _FIXED, (), lambda: case_scope("c1"), id="case"),
    pytest.param(_CONTEXT, _FIXED, (), lambda: grading_call_scope("g"), id="grading-case"),
    pytest.param(_CONTEXT, _FIXED, (), lambda: case_attempt_scope(2), id="attempt"),
])  # fmt: skip
def test_a_malformed_call_or_an_ambient_case_is_refused_before_any_request(
    context: str, intent: str, params: tuple[tuple[str, str], ...], ambient: Any
) -> None:
    # INVARIANT (C13): refuse rather than mask; `case_scope(None)` masks no Attempt or grading Case.
    gateway = router_gateway()
    value, _, _ = _answer(gateway, intent, context, params=params, ambient=ambient)
    _refused(value)
    assert gateway.requests == []


@pytest.mark.parametrize(("kinds", "expected"), ids=["text-only", "vision"], argvalues=[
    (["text"], ((ResolutionError, "intent_error", True), {"GET"}, [], False, 1, 0)),
    (["text", "image"], ("answered", {"GET", "POST"}, [True], True, 1, 3))])  # fmt: skip
@pytest.mark.parametrize(("definition", "script"), [
    (fixed_definition(), {}), (llm_definition(), _SELECTS_CODE), (regex_definition(), {}),
], ids=["fixed", "llm", "regex"])  # fmt: skip
def test_a_run_file_is_admitted_alike_in_every_entry_form(
    definition: Any, script: Any, kinds: list[str], expected: Any, joins: list[RouterDecision]
) -> None:
    # INVARIANT (C13 on ADMIT's run-file admission): the source shape, an exact subrequest whose
    # block is percent-encoded and a block composed at run time read the model list once and end
    # alike; a PNG no chat Model takes is refused before any POST, accounting or JOIN record.
    picture = Attachment("sha256:" + hashlib.sha256(PNG).hexdigest(), "image/png", PNG)
    listed = [{"id": name, "input_modalities": kinds} for name in (*MODELS.values(), PUBLIC)]
    *per_form, records = expected  # end, methods, last POST's picture, accounting, list reads
    seen: list[tuple[Any, ...]] = []
    for form in ("source", "subrequest", "split"):
        gateway = router_gateway()
        gateway.script[("/v1/models", "")] = lambda _request: {"object": "list", "data": listed}
        gateway.script.update(script)
        bound = partial(bind_run_files, (picture,))
        v, accounting, _ = _answer(gateway, _inline(definition), ambient=bound, form=form)
        methods = {method for method, _, _ in gateway.calls()}
        posts = [b"image_url" in r.content for r in gateway.requests if r.method == "POST"]
        reads = [call for call in gateway.calls() if call[1] == "/v1/models"]
        ended = _envelope(v)["status"] if isinstance(v, str) else (type(v), v.code, v.permanent)
        seen.append((type(v), str(v), ended, methods, posts[-1:], bool(accounting), len(reads)))
    # WHY to the byte: one admission ends all three forms, not three ends that share a code.
    assert seen == [(*seen[0][:2], *per_form)] * 3
    assert len(joins) == records


def test_a_subset_keeps_opens_refusal_after_one_selector_call(joins: list[RouterDecision]) -> None:
    # WHY pinned: no record is not no I/O; the selector was already paid when OPEN refused.
    gateway = router_gateway()
    gateway.script.update(_SELECTS_CODE)
    value, accounting, _ = _answer(gateway, _inline(subset_definition()))
    _refused(value)
    assert "router open: a selected subset's panel is not run here" in str(value)
    assert [c for c in gateway.calls() if c[0] != "GET"] == [("POST", CHAT_PATH, MODELS["general"])]
    accounted = [entry.accounting and entry.accounting.request_model for entry in accounting]
    assert (accounted, joins) == ([MODELS["general"]], [])


@pytest.mark.parametrize(("intent", "key", "code"), [
    pytest.param(_inline(fixed_definition(), "!'X$router_1'"), None, _BCE, id="text-differs"),
    pytest.param(_inline(fixed_definition(), "!'$router_1_admit'"), None, _BCE, id="returns-admit"),
    pytest.param("(a:0.0:'x')!'$a'", None, _BCE, id="no-router"),
    pytest.param(_FIXED, _CP, "deadline_exceeded", id="deadline-at-classify"),
    pytest.param(_FIXED, _CP, "cancelled", id="cancelled-at-classify"),
    pytest.param(_FIXED, _GEN, "deadline_exceeded", id="deadline-at-generate"),
    pytest.param(_FIXED, _GEN, "cancelled", id="cancelled-at-generate"),
])  # fmt: skip
def test_a_foreign_result_is_refused_and_a_control_plane_ending_propagates(
    intent: str, key: Any, code: str
) -> None:
    gateway = router_gateway()
    gateway.script.update({key: ResolutionError("ended", code=code, permanent=True)} if key else {})
    value, _, _ = _answer(gateway, intent)
    _refused(value, code)


@pytest.mark.parametrize("form", ["subrequest", "source", "split"])
def test_a_later_error_with_the_joins_code_ends_the_call(form: str, joins: list[Any]) -> None:
    # INVARIANT (C13): only the error its JOIN raised is the Router's failure, never an equal code.
    gateway, later = router_gateway(), ResolutionError("later", code=_403, permanent=False)
    gateway.script.update({_CP: httpx.Response(403, json={}), (CHAT_PATH, PUBLIC): later})
    intent = f"(r:0.0:{_FIXED};optional, later:0.0:/{PUBLIC}('$r')!'')!'$later'"
    value, _, _ = _answer(gateway, intent, form=form)
    assert (value is later, chats(gateway)) == (True, [PUBLIC]), value
    assert [r.document()["failure"] for r in joins] == [{"phase": "classify", "code": _403}]


@cache
def _raised_at(route: str, code: str) -> object:
    """The one error the Router steps' conversion seam raises for a Runner failure at ``route``."""
    fail = AsyncMock(side_effect=RunnerRequestError("failed", code=code, permanent=True))
    return asyncio.run(_settled(gateway_endpoints._converted(route, fail)(cast(Request, None))))


@pytest.mark.parametrize("error", [
    ResolutionError("x", code="deadline_exceeded"), ResolutionError("x", code="cancelled"),
    ParseError("bad block"), _raised_at(_J, _403), ResolutionError("x", code=_403, permanent=True),
    _raised_at(ROUTER_ANSWER_ROUTE, _403),
], ids=["deadline", "cancelled", "parse", "router-failure", "unmarked", "other-route"])  # fmt: skip
def test_the_port_keeps_only_a_router_failure_as_data(error: Url4Error) -> None:
    node = cast(Url4Node, SimpleNamespace(evaluate=AsyncMock(side_effect=error)))
    port = gateway_endpoints._evaluate_port(node)
    settled = asyncio.run(_settled(port("block", {})))
    # WHY ==: a dataclass compares its error by ==, which is identity for an exception.
    assert settled == (Failed(_403, error) if error is _raised_at(_J, _403) else error)


def _pure(published: _Published, outcome: Evaluated | Failed) -> tuple[object, list[Any]]:
    """The adapter over a fake block that publishes ``published`` the way JOIN does."""
    envs: list[dict[str, str]] = []

    async def evaluate(expression: str, env: Mapping[str, str]) -> Evaluated | Failed:
        envs.append(dict(env))
        for path, output, document, binding in published:
            decision = parse_router_decision(compact_json(document))
            record_router_call(path, {"binding": binding}, output, decision)
        return outcome

    call = StepCall('{ "input" : "Q" }', "(block)!'$router_1'", {})
    return asyncio.run(_settled(answer(call, evaluate))), envs


def _failed(phase: str, code: str, **changes: Any) -> dict[str, Any]:
    """A record that failed before any branch ran; input and admit carry no identity."""
    identity = {"revision": None, "revision_scheme": None, "policy": None, "classifier_call": None}
    return record_document(**(identity if phase in ("input", "admit") else {}), evidence=None,
        outcome="failed", reason=None, selected=[], unknown_labels=[], branches=[], status="failed",
        failure={"phase": phase, "code": code}, **changes)  # fmt: skip


def _subset(synthesis: dict[str, Any]) -> _Published:
    """JOIN's publication of a selected subset (exact, all) whose two members answered unbilled."""
    failed = synthesis["status"] == "failed"
    members = [(1, "math", "acme/math"), (0, "code", "acme/coder")]
    return [(_J, "", record_document(
        policy=EXACT_ALL, evidence=llm_evidence(["math", "code"], [], "ok"), reason="exact",
        selected=[{"index": i, "label": label, "model": name} for i, label, name in members],
        unknown_labels=[], classifier_call={"binding": "selector_1", "cost": 0.0001, **_UNBILLED},
        branches=[{"role": "candidate", "index": i, "label": label, "model": name,
                   "status": "answered", "code": None, **_UNBILLED} for i, label, name in members],
        quorum={"floor": 1, "selected": 2, "answered": 2}, synthesis=synthesis,
        status=synthesis["status"],
        failure={"phase": "synthesize", "code": synthesis["code"]} if failed else None,
    ), ROUTER)]  # fmt: skip


_UNBILLED = attempts(upstream=0, billed=False)
_ROUTER_CALL = {"binding": ROUTER, "cost": None, **_UNBILLED}
_CLASSIFY = _failed("classify", "aigateway_http_503", classifier_call=_ROUTER_CALL)
_BRANCH = record_document(
    classifier_call=_ROUTER_CALL,
    branches=[{"role": "candidate", "index": 0, "label": "code", "model": "acme/coder",
               "status": "failed", "code": "aigateway_http_503", **attempts()}],
    status="failed", failure={"phase": "generate", "code": "aigateway_http_503"},
)  # fmt: skip
_SYNTH = {"kind": "model", "status": "failed", "reason": None, "code": "aigateway_http_503"}
_NO_VOTES = {"status": "abstained", "reason": "no_votes", "code": None}
_OK = [(_J, "A", record_document(), ROUTER)]


@pytest.mark.parametrize(("published", "outcome", "expected"), [
    pytest.param(_OK, Evaluated("A"), ("A", None, None), id="answered"),
    pytest.param([(_J, "", _failed("input", "router_input_missing"), ROUTER)],
        Failed("router_input_missing", _ERROR), (None, None, False), id="input"),
    pytest.param([(_J, "", _failed("admit", "router_definition_invalid"), ROUTER)],
        Failed("router_definition_invalid", _ERROR), (None, None, False), id="admit"),
    pytest.param([(_J, "", _CLASSIFY, ROUTER)], _F503, (None, None, False), id="classify"),
    pytest.param([(_J, "", _BRANCH, ROUTER)], _F503, (None, None, True), id="branch-billed"),
    pytest.param(_subset({**_SYNTH, **attempts()}), _F503, (None, None, True),
        id="synthesize-billed"),
    pytest.param(_subset({**_SYNTH, **_UNBILLED}), _F503, (None, None, False),
        id="synthesize-unbilled"),
    pytest.param(_subset({"kind": "vote", **_NO_VOTES}), Evaluated(""),
        (None, "no_votes", None), id="vote-abstained"),
    pytest.param(_subset({"kind": "model", **_NO_VOTES, **_UNBILLED}), Evaluated(""),
        (None, "no_votes", None), id="model-abstained"),
    pytest.param([], _F503, _ERROR, id="failed-no-record"),
    pytest.param([(_J, "", _CLASSIFY, ROUTER)], Failed("aigateway_http_404", _ERROR), _BCE,
        id="failed-code-differs"),
    pytest.param(_OK, _F503, _BCE, id="failed-answered-record"),
    pytest.param([(_J, "", _CLASSIFY, ROUTER)] * 2, _F503, _BCE, id="failed-two-records"),
    pytest.param([(_J, "", _CLASSIFY, "router_2")], _F503, _BCE, id="failed-other-binding"),
    pytest.param(_OK * 2, Evaluated("A"), _BCE, id="two-records"),
    pytest.param([("/x", "A", record_document(), ROUTER)], Evaluated("A"), _BCE, id="other-path"),
    pytest.param([(_J, "A", record_document(), "router_2")], Evaluated("A"), _BCE,
        id="other-binding"),
    pytest.param([(_J, "", _CLASSIFY, ROUTER)], Evaluated(""), _BCE, id="failed-record"),
    pytest.param(_OK, Evaluated("B"), _BCE, id="text-differs"),
])  # fmt: skip
def test_the_adapter_projects_the_one_record_its_join_published_or_refuses(
    published: _Published, outcome: Evaluated | Failed, expected: Any
) -> None:
    # INVARIANT (C13): the block reads the question rebound as the compact input document; a
    # failure with no record is raised as the same error; the abstain reason is C15's, never the
    # C5 evidence `reason` ("exact").
    value, envs = _pure(published, outcome)
    assert envs == [{"input": '{"input":"Q"}'}]
    if expected == _BCE:
        _refused(value)
    elif expected is _ERROR:
        assert value is _ERROR
    else:
        (_, _, document, _), (text, reason, billed) = published[0], expected
        failure = document["failure"] and {**document["failure"], "may_have_billed": billed}
        decision = parse_router_decision(compact_json(document)).document()
        envelope = [document["status"], text, reason, failure, decision]
        assert list(_envelope(value).values())[1:] == envelope
