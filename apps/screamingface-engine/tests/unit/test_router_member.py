"""The Router member read `/ensemble/router/v1/member?binding=router_N` (C18 member slot, Unit 7).

FEATURE: Router Recipe extension, placement. A placed Router's member slot reads the completed C5
record its occurrence's JOIN published in the same live capture, and projects it as a member list.
STORY: as a Fusion or Cascade author, a Router member contributes its exact answer, nothing when it
abstains and its recorded failure code when it failed; a malformed or foreign read is refused.
WHY `router_block_support.block`: the public compiler is not part of this unit; the placed form is
the one `contracts-placement.md` renders, `$router_N_block` read by an empty-intent member call.
"""

from __future__ import annotations

import asyncio
import dataclasses
import tomllib
from collections.abc import Awaitable, Iterator, Mapping
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from router_block_support import QUESTION, SCOPE, block, chats, run_block, selector_reply, world
from router_decision_support import EXACT_ALL, SCORING, attempts, llm_evidence, record_document
from router_decision_support import draft_document as _draft
from router_support import ROUTER, fixed_definition, llm_definition, model, regex_definition
from router_support import router_gateway as _gateway
from routing_support import CHAT_PATH, CLASSIFICATIONS_PATH, CLASSIFIER, MODELS, PUBLIC, Gateway

from screamingface_engine import operation_provenance
from screamingface_engine.benchmarks.picture_admission import run_expression_scope
from screamingface_engine.operation_calls import (
    AttemptFact,
    OperationCall,
    capture_operation_calls,
    capture_request_accounting,
    current_attempt_facts,
    current_operation_calls,
    current_request_accounting,
)
from screamingface_engine.operation_provenance import CallOutcome
from screamingface_engine.request_scope import request_scope
from screamingface_engine.router_decision import RouterDecision, RouterDraft, parse_router_decision
from screamingface_engine.world.config import WorldConfigError, parse_config
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.factory import build_world, direct_mount_paths
from screamingface_engine.world.router_member import member
from screamingface_engine.world.router_steps import (
    MAX_ROUTER_CONTEXT_BYTES,
    ROUTER_JOIN_ROUTE,
    ROUTER_MEMBER_ROUTE,
    StepCall,
    compact_json,
)
from url4.core.errors import ResolutionError, Url4Error
from url4.dag import run as url4_run
from url4.wire.subrequest import encode_subrequest

_J, _BCE = ROUTER_JOIN_ROUTE, "benchmark_contract_error"
_403, _503 = "aigateway_http_403", "aigateway_http_503"
_BOUND = (("binding", ROUTER),)
_CODE = f"answer from {MODELS['code']}"
_GEN, _CP = (CHAT_PATH, MODELS["code"]), (CLASSIFICATIONS_PATH, CLASSIFIER)
_EVIDENCE: Any = object()  # WHY any value: the reader refuses an evidence field's presence
_Real = tuple[object, object, tuple[object, ...], tuple[object, ...]]


def _record(**changes: Any) -> RouterDecision:
    """A completed C5 record through the real reader (answered, scoring, best/one by default)."""
    return parse_router_decision(compact_json(record_document(**changes)))


_ANSWERED = _record()
_OTHER = _record(
    router="router_2", classifier_call={"binding": "router_2", "cost": None, **attempts()}
)


def _join(output: str, record: Any = _ANSWERED, *, path: str = _J,
          params: tuple[tuple[str, str], ...] = _BOUND) -> OperationCall:  # fmt: skip
    """One call as JOIN publishes it (`record_router_call`): no accounting, kind fields unset."""
    return OperationCall(path, params, output, "stop", None, router=record)


@contextmanager
def _scope(*rows: OperationCall, isolated: bool = False) -> Iterator[list[OperationCall]]:
    """A live operation capture that already holds ``rows``."""
    with capture_operation_calls(isolated=isolated) as calls:
        calls.extend(rows)
        yield calls


def _read(context: str, params: Mapping[str, str] | None = None, intent: str = "") -> object:
    """The member read's value, or the error it raised."""
    try:
        return member(StepCall(context, intent, dict(_BOUND) if params is None else params))
    except (ResolutionError, RunnerRequestError) as exc:
        return exc


def _refused(value: object) -> None:
    assert isinstance(value, ResolutionError), value
    assert (value.code, value.permanent) == (_BCE, True)


def _raised(value: object, code: str) -> None:
    # INVARIANT: a C5 failure stores no permanence; the re-raise is url4's transient default.
    assert isinstance(value, RunnerRequestError | ResolutionError), value
    assert (value.code, value.permanent) == (code, False)


def _sinks(gateway: Gateway | None = None) -> tuple[object, ...]:
    """Every sink a read could write: requests, calls, facts, run accounting, provenance."""
    # WHY the private channel: no public reader lists a scope's call outcomes, steps or claims.
    channels = operation_provenance.live_scopes(operation_provenance._channels.get())
    channel = channels[-1] if channels else None
    provenance = channel and (tuple(channel.facts), dict(channel.calls), set(channel.ambiguous),
                              dict(channel.steps), set(channel.claimed))  # fmt: skip
    requests = None if gateway is None else len(gateway.requests)
    accounting = tuple(current_request_accounting() or ())
    return requests, current_operation_calls(), current_attempt_facts(), accounting, provenance


async def _settled(run: Awaitable[object]) -> object:
    try:
        return await run
    except Url4Error as exc:
        return exc


def _placed(definition: dict[str, Any], question: str = QUESTION) -> str:
    """A Router block and its member read, in the rendered C18 member-slot form."""
    read = f"router_1_member:0.0:{ROUTER_MEMBER_ROUTE}?binding={ROUTER}&q=($router_1_block)!''"
    return f"(router_1_block:0.0:{block(definition, question)}, {read})!'$router_1_member'"


def _real(gateway: Gateway, expression: str, context: str | None = None) -> _Real:
    """Run ``expression`` on a real world, then fetch the member route in the same capture over
    ``context`` (the run's own value when None), between two sink snapshots."""

    async def scenario() -> _Real:
        async with world(gateway) as node:
            with (request_scope(SCOPE), capture_request_accounting(), capture_operation_calls(),
                  run_expression_scope(expression)):  # fmt: skip
                value = await _settled(url4_run(expression, io=node))
                read = context if context is not None else value
                assert isinstance(read, str), read
                before = _sinks(gateway)
                target = encode_subrequest(ROUTER_MEMBER_ROUTE, read, "", _BOUND, quote=True)
                fetched = await _settled(node.fetch(target, relative=True))
                return value, fetched, before, _sinks(gateway)

    return asyncio.run(scenario())


# --- the route ------------------------------------------------------------------------------------
def test_the_member_route_is_served_once_and_a_declared_mount_there_fails() -> None:
    async def scenario() -> tuple[list[str], frozenset[str]]:
        async with world(Gateway()) as node:
            return node.processor_routes(), direct_mount_paths(node)

    served, direct = asyncio.run(scenario())
    assert served.count(ROUTER_MEMBER_ROUTE) == 1 and ROUTER_JOIN_ROUTE in served
    assert ROUTER_MEMBER_ROUTE not in direct
    taken = f'[aigateway]\ndefault_route = "/{PUBLIC}"\nmodels = ["{PUBLIC}"]\n[data]\n'
    taken += f'"{ROUTER_MEMBER_ROUTE}" = {{ value = "shadow" }}\n'
    with pytest.raises(WorldConfigError, match=ROUTER_MEMBER_ROUTE):
        asyncio.run(build_world(env={}, config=parse_config(tomllib.loads(taken), {})))


# --- real C4 blocks on the url4 executor ----------------------------------------------------------
_SELECTS_CODE = {(CHAT_PATH, MODELS["general"]): selector_reply("code")}


@pytest.mark.parametrize(("definition", "question", "script", "expected"), [
    pytest.param(fixed_definition(), QUESTION, {}, [_CODE], id="scoring-fixed"),
    pytest.param(regex_definition(), QUESTION, {}, [f"answer from {MODELS['math']}"],
        id="regex-select-one"),
    pytest.param(regex_definition(default=model(PUBLIC)), "hello there", {},
        [f"answer from {PUBLIC}"], id="regex-default"),
    pytest.param(regex_definition(), "hello there", {}, [], id="regex-no-selection"),
    pytest.param(llm_definition(), QUESTION, _SELECTS_CODE, [_CODE], id="llm-select-one"),
    pytest.param(fixed_definition(), QUESTION, {_GEN: selector_reply("")}, [""],
        id="answered-empty"),
])  # fmt: skip
def test_a_real_router_block_is_read_as_its_answer_list_with_no_effect(
    definition: dict[str, Any], question: str, script: Any, expected: list[str]
) -> None:
    gateway = _gateway()
    gateway.script.update(script)
    value, fetched, before, after = _real(gateway, block(definition, question))
    assert fetched == compact_json(expected) and value == (expected or [""])[0]
    assert before == after
    calls = before[1]
    assert isinstance(calls, tuple) and any(call.path == _J for call in calls)
    if definition["classifier"]["source"] == "scoring":
        # INVARIANT: the scoring CLASSIFY call also carries `binding=router_1`; only JOIN's
        # path makes a call the member's.
        assert any(call.params == _BOUND and call.path != _J for call in calls)


@pytest.mark.parametrize(("definition", "question", "expected"), [
    pytest.param(fixed_definition(), QUESTION, [_CODE], id="answered"),
    pytest.param(regex_definition(), "hello there", [], id="no-selection"),
])  # fmt: skip
def test_the_placed_member_reads_its_block_and_adds_no_request_or_call(
    definition: dict[str, Any], question: str, expected: list[str]
) -> None:
    alone, placed = _gateway(), _gateway()
    _, calls_alone = asyncio.run(run_block(alone, block(definition, question)))
    value, calls_placed = asyncio.run(run_block(placed, _placed(definition, question)))
    assert value == compact_json(expected)
    assert [(r.method, r.url.path, r.content) for r in placed.requests] == [
        (r.method, r.url.path, r.content) for r in alone.requests
    ]
    assert [(c.path, c.params, c.output) for c in calls_placed] == [
        (c.path, c.params, c.output) for c in calls_alone
    ]


@pytest.mark.parametrize(("script", "phase", "chatted"), [
    pytest.param({_CP: httpx.Response(403, json={"detail": "no"})}, "classify", [], id="classify"),
    pytest.param({_GEN: httpx.Response(403, json={"detail": "no"})}, "generate", [MODELS["code"]],
        id="generate"),
])  # fmt: skip
def test_a_failed_join_propagates_first_and_its_record_re_raises_its_code_as_transient(
    script: Any, phase: str, chatted: list[str]
) -> None:
    placed = _gateway()
    placed.script.update(script)
    value, recorded = asyncio.run(run_block(placed, _placed(fixed_definition())))
    # WHY permanent: this is JOIN's own failure, before the dependent read ever ran.
    assert isinstance(value, ResolutionError) and (value.code, value.permanent) == (_403, True)
    records = [call.router.document() for call in recorded if call.router is not None]
    assert [record["failure"] for record in records] == [{"phase": phase, "code": _403}]
    assert chats(placed) == chatted
    gateway = _gateway()
    gateway.script.update(script)
    _, fetched, before, after = _real(gateway, block(fixed_definition()), context="")
    _raised(fetched, _403)
    assert before == after


# --- completed C5 records -------------------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "Paris", "", " ", '{"answer":[1,"x"]}', "line one\nline two", "é ü 😀 $1 (a) !b",
    "x" * (MAX_ROUTER_CONTEXT_BYTES + 1024),
], ids=["paris", "empty", "space", "json", "newline", "unicode", "over-1-mib"])  # fmt: skip
def test_an_answered_record_is_its_exact_answer_as_one_member(text: str) -> None:
    with _scope(_join(text)):
        assert _read(text) == compact_json([text])


def _subset(synthesis: dict[str, Any]) -> dict[str, Any]:
    """A selected subset (exact, all) whose two members answered unbilled, then ``synthesis``."""
    members = [(1, "math", "acme/math"), (0, "code", "acme/coder")]
    unbilled = attempts(upstream=0, billed=False)
    failed = synthesis["status"] == "failed"
    return dict(policy=EXACT_ALL, evidence=llm_evidence(["math", "code"], [], "ok"), reason="exact",
        selected=[{"index": i, "label": label, "model": name} for i, label, name in members],
        unknown_labels=[], classifier_call={"binding": "selector_1", "cost": 0.0001, **unbilled},
        branches=[{"role": "candidate", "index": i, "label": label, "model": name,
                   "status": "answered", "code": None, **unbilled} for i, label, name in members],
        quorum={"floor": 1, "selected": 2, "answered": 2}, synthesis=synthesis,
        status=synthesis["status"],
        failure={"phase": "synthesize", "code": _503} if failed else None)  # fmt: skip


_TIE = {**SCORING, "scores": [{"label": "code", "score": 0.5}, {"label": "chit", "score": 0.5}]}
_ABSTAINED = {
    "no-selection": dict(evidence=_TIE, outcome="no_selection", reason="tie", selected=[],
                         branches=[], status="abstained"),
    "subset-vote": _subset({"kind": "vote", "status": "abstained", "reason": "no_votes",
                            "code": None}),
}  # fmt: skip


@pytest.mark.parametrize("changes", _ABSTAINED.values(), ids=_ABSTAINED.keys())
def test_an_abstained_record_is_no_member(changes: dict[str, Any]) -> None:
    with _scope(_join("", _record(**changes))):
        assert _read("") == "[]"


def _before_branch(phase: str) -> dict[str, Any]:
    """A failed outcome: no policy result; input and admit carry no definition or call."""
    undefined = {"revision": None, "revision_scheme": None, "policy": None, "classifier_call": None}
    return dict(**(undefined if phase in ("input", "admit") else {}), evidence=None,
        outcome="failed", reason=None, selected=[], unknown_labels=[], branches=[],
        status="failed", failure={"phase": phase, "code": _503})  # fmt: skip


_FAILED_ROW = {"status": "failed", "code": _503, **attempts()}
_UNKNOWN = {**SCORING, "scores": [{"label": "code", "score": 0.1}, {"label": "chit", "score": 0.8}]}
_FAILED = {
    **{phase: _before_branch(phase) for phase in ("input", "admit", "classify", "decide")},
    "generate": dict(branches=[{"role": "candidate", "index": 0, "label": "code",
        "model": "acme/coder", **_FAILED_ROW}], status="failed",
        failure={"phase": "generate", "code": _503}),
    "default": dict(evidence=_UNKNOWN, outcome="default", reason="unknown_selected", selected=[],
        branches=[{"role": "default", "index": None, "label": None, "model": "acme/general",
                   **_FAILED_ROW}], status="failed", failure={"phase": "default", "code": _503}),
    "synthesize": _subset({"kind": "model", "status": "failed", "reason": None, "code": _503,
                           **attempts()}),
}  # fmt: skip


@pytest.mark.parametrize("changes", _FAILED.values(), ids=_FAILED.keys())
def test_a_failed_record_re_raises_its_recorded_code_as_a_transient_failure(
    changes: dict[str, Any],
) -> None:
    with _scope(_join("", _record(**changes))):
        _raised(_read(""), _503)


# --- refusals -------------------------------------------------------------------------------------
@pytest.mark.parametrize(("params", "intent"), [
    *[({"binding": name}, "") for name in ("router_0", "router_01", "router_", "model_1",
                                           "ROUTER_1", "", "router_1 ")],
    ({}, ""), ({"binding": ROUTER, "q": "x"}, ""), ({"router": ROUTER}, ""),
    (dict(_BOUND), "go"), (dict(_BOUND), " "),
])  # fmt: skip
def test_an_invalid_invocation_is_refused_before_any_record_is_read(
    params: dict[str, str], intent: str
) -> None:
    with _scope(_OK):
        _refused(_read("Paris", params, intent))


def test_a_read_outside_or_after_every_scope_is_refused() -> None:
    async def scenario() -> list[object]:
        release = asyncio.Event()

        async def late() -> object:
            await release.wait()
            return _read("Paris")

        with _scope(_OK):
            with _scope(_OK):
                task = asyncio.create_task(late())
            release.set()
            pending = await task
        return [pending, _read("Paris")]

    for value in [_read("Paris"), *asyncio.run(scenario())]:
        _refused(value)


_OK, _WRONG_PATH = _join("Paris"), _join("Paris", path="/ensemble/router/v1/decide")
_EXTRA, _TWICE = (*_BOUND, ("x", "1")), (*_BOUND, ("binding", "router_2"))
# WHY each: a draft has no status, a mapping and an object no attributes, a look-alike both.
_MALFORMED = {"draft": RouterDraft.model_validate_json(compact_json(_draft())), "object": object(),
              "mapping": {"router": ROUTER, "status": "answered"},
              "look-alike": SimpleNamespace(router=ROUTER, status="answered")}  # fmt: skip


@pytest.mark.parametrize("rows", [
    pytest.param([], id="no-record"),
    pytest.param([_join("Paris", _OTHER, params=(("binding", "router_2"),))], id="other-router"),
    pytest.param([_OK, _OK], id="two-joins"),
    pytest.param([_OK, _join("Lyon")], id="two-joins-latest-differs"),
    pytest.param([_OK, _WRONG_PATH], id="beside-wrong-path-record"),
    pytest.param([_OK, _join("Paris", None, params=_EXTRA)], id="beside-extra-param-join"),
    pytest.param([_OK, _join("Paris", None)], id="beside-join-without-record"),
    pytest.param([_OK, _join("Paris", _OTHER)], id="beside-join-naming-another-router"),
    pytest.param([_WRONG_PATH], id="wrong-path"),
    pytest.param([_join("Paris", params=_EXTRA)], id="extra-params"),
    pytest.param([_join("Paris", None)], id="join-without-record"),
    pytest.param([_join("Paris", _OTHER)], id="record-names-another-router"),
    pytest.param([_join("Paris", params=(("binding", "router_2"),))], id="params-name-another"),
    *[pytest.param([_join("Paris", bad)], id=f"{key}-join") for key, bad in _MALFORMED.items()],
    *[pytest.param([_OK, _join("x", bad, path="/other", params=())], id=f"{key}-beside")
      for key, bad in _MALFORMED.items()],
    pytest.param([_OK, _join("Paris", None, params=_TWICE)], id="beside-repeated-binding"),
    pytest.param([_join("Paris", params=(*_BOUND, *_BOUND))], id="repeated-binding"),
])  # fmt: skip
def test_a_missing_ambiguous_or_foreign_record_is_refused(rows: list[OperationCall]) -> None:
    with _scope(*rows):
        _refused(_read("Paris"))


@pytest.mark.parametrize("field", ["accounting", "signal_accounting", "reply_logprobs", "combine",
                                   "decision", "pending"])  # fmt: skip
def test_a_record_beside_any_other_evidence_is_refused(field: str) -> None:
    with _scope(dataclasses.replace(_OK, **{field: _EVIDENCE})):
        _refused(_read("Paris"))


_NO_SELECTION = _record(**_ABSTAINED["no-selection"])
_CLASSIFY_FAILED = _record(**_FAILED["classify"])


@pytest.mark.parametrize(("row", "context"), [
    pytest.param(_join("Paris"), "Lyon", id="lyon-for-paris"),
    pytest.param(_join("Paris"), "", id="empty-for-paris"),
    pytest.param(_join(""), " ", id="space-for-empty"),
    pytest.param(_join("x", _NO_SELECTION), "x", id="nonempty-abstention"),
    pytest.param(_join("x", _CLASSIFY_FAILED), "x", id="nonempty-failure"),
    pytest.param(_join("", _ANSWERED.model_copy(update={"status": "failed"})), "",
        id="failed-without-failure"),
    pytest.param(_join("", _CLASSIFY_FAILED.model_copy(update={"status": "bogus"})), "",
        id="unknown-status"),
])  # fmt: skip
def test_a_context_or_output_that_breaks_the_record_is_refused(
    row: OperationCall, context: str
) -> None:
    with _scope(row):
        _refused(_read(context))


# --- scope and effects ----------------------------------------------------------------------------
@pytest.mark.parametrize("isolated", [True, False], ids=["isolated", "nested"])
def test_an_outer_record_is_invisible_from_a_nested_scope(isolated: bool) -> None:
    with _scope(_OK):
        with _scope(isolated=isolated):
            _refused(_read("Paris"))
        assert _read("Paris") == '["Paris"]'


def test_concurrent_reads_each_see_only_their_own_record() -> None:
    async def one(text: str) -> object:
        with _scope(_join(text)):
            await asyncio.sleep(0)
            return _read(text)

    async def both() -> list[object]:
        return list(await asyncio.gather(one("Alpha"), one("Beta")))

    assert asyncio.run(both()) == ['["Alpha"]', '["Beta"]']


@pytest.mark.parametrize(("rows", "context"), [
    pytest.param([_OK], "Paris", id="answered"),
    pytest.param([_join("", _NO_SELECTION)], "", id="abstained"),
    pytest.param([_join("", _CLASSIFY_FAILED)], "", id="failed"),
    pytest.param([_OK, _OK], "Paris", id="refused"),
])  # fmt: skip
def test_a_read_writes_no_call_fact_accounting_or_provenance(
    rows: list[OperationCall], context: str
) -> None:
    fact = AttemptFact(ROUTER, "answered", None, 1, 1, True)
    with capture_request_accounting(), _scope(*rows):
        operation_provenance.record_attempt_fact(fact)
        operation_provenance.record_call_outcome(CallOutcome("model_1", "/m", "answered", "A"))
        operation_provenance.claim_step("classify", ROUTER)
        before = _sinks()
        _read(context)
        after = _sinks()
    assert before == after and before[4]
