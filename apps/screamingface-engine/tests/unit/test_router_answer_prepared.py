"""The prepared Router answer: the sole root's question handoff in, `router-answer.v1` out (C3).

FEATURE: Router Recipe extension, Unit 6 prepared question. The run's own question delivers one
C4 input document; the answer takes it once, under the run's token, and evaluates the block over
it exactly as the inline entry does over its literal document.
STORY: as an SDK caller with a prepared question, I read the same typed outcome as inline; a
forged context, a second answer or an ambient Benchmark Case is refused before the block runs.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, nullcontext
from typing import Any

import pytest
from router_decision_support import record_document
from router_support import ROUTER

from screamingface_engine.benchmarks.case_context import case_attempt_scope, case_scope
from screamingface_engine.grading_call_scope import grading_call_scope
from screamingface_engine.operation_calls import record_router_call
from screamingface_engine.router_decision import parse_router_decision
from screamingface_engine.world.router_answer import Evaluated, Failed, answer, answer_prepared
from screamingface_engine.world.router_prepared_input import INPUT_INVALID, INPUT_UNAVAILABLE
from screamingface_engine.world.router_question import (
    HandoffToken,
    QuestionHandoff,
    require_seeded_input,
)
from screamingface_engine.world.router_steps import (
    ROUTER_JOIN_ROUTE,
    StepCall,
    compact_json,
    failed_document,
)
from url4.core.errors import ResolutionError, Url4Error

_BCE = "benchmark_contract_error"
_BLOCK = "(block)!'$router_1'"
_QUESTION = 'What is 2 + 2? It\'s "four".\n'
_DOCUMENT = compact_json({"input": _QUESTION})


def _failed_record(code: str) -> dict[str, Any]:
    """JOIN's record of a question the run could not use: phase ``input``, no identity."""
    return record_document(
        revision=None, revision_scheme=None, policy=None, classifier_call=None, evidence=None,
        outcome="failed", reason=None, selected=[], unknown_labels=[], branches=[],
        status="failed", failure={"phase": "input", "code": code},
    )  # fmt: skip


class _Block:
    """A fake block that publishes one record the way JOIN does, and remembers what it saw."""

    def __init__(self, document: dict[str, Any], outcome: Evaluated | Failed) -> None:
        self.document, self.outcome = document, outcome
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.inside: Callable[[str], None] | None = None

    async def __call__(self, expression: str, env: Mapping[str, str]) -> Evaluated | Failed:
        self.calls.append((expression, dict(env)))
        if self.inside is not None:
            self.inside(env["input"])
        decision = parse_router_decision(compact_json(self.document))
        record_router_call(ROUTER_JOIN_ROUTE, {"binding": ROUTER}, "4", decision)
        return self.outcome


def _delivered(document: str = _DOCUMENT) -> tuple[QuestionHandoff, HandoffToken]:
    token = HandoffToken()
    handoff = QuestionHandoff(token)
    handoff.reserve(token)
    handoff.deliver(token, document)
    return handoff, token


async def _settled(run: Any) -> object:
    try:
        return await run
    except Url4Error as exc:
        return exc


def _refused(value: object) -> None:
    assert isinstance(value, ResolutionError), value
    assert (value.code, value.permanent) == (_BCE, True)


def test_a_prepared_answer_is_byte_equal_to_the_inline_answer_over_the_same_text() -> None:
    # INVARIANT (C3): the delivered document is the inline entry's own `$input`, byte for byte.
    inline, prepared = (
        _Block(record_document(), Evaluated("4")),
        _Block(record_document(), Evaluated("4")),
    )
    handoff, token = _delivered()
    expected = asyncio.run(answer(StepCall(_DOCUMENT, _BLOCK, {}), inline))
    call = StepCall(_DOCUMENT, _BLOCK, {})
    actual = asyncio.run(answer_prepared(call, prepared, handoff, token, ROUTER))
    assert actual == expected
    assert prepared.calls == inline.calls == [(_BLOCK, {"input": _DOCUMENT})]


@pytest.mark.parametrize("permanent", [True, False])
@pytest.mark.parametrize("code", [INPUT_UNAVAILABLE, INPUT_INVALID])
def test_a_question_failure_is_seeded_for_the_consumer_and_published_at_phase_input(
    code: str, permanent: bool
) -> None:
    failed = failed_document(code, permanent)
    block = _Block(_failed_record(code), Failed(code, ResolutionError("x", code=code)))
    # WHY inside the block: ADMIT checks the seed while the answer evaluates, not afterwards.
    block.inside = lambda context: require_seeded_input(ROUTER, context, code)
    handoff, token = _delivered(failed)
    value = asyncio.run(
        answer_prepared(StepCall(failed, _BLOCK, {}), block, handoff, token, ROUTER)
    )
    assert block.calls == [(_BLOCK, {"input": failed})]
    assert isinstance(value, str)
    assert '"phase":"input"' in value
    assert '"may_have_billed":false' in value
    # INVARIANT: the seed closes with the answer's scope.
    with pytest.raises(ResolutionError) as late:
        require_seeded_input(ROUTER, failed, code)
    assert late.value.code == _BCE


def test_the_seed_names_only_its_consumer_binding() -> None:
    failed = failed_document(INPUT_UNAVAILABLE, True)
    block = _Block(_failed_record(INPUT_UNAVAILABLE), Evaluated(""))
    block.inside = lambda context: require_seeded_input("router_2", context, INPUT_UNAVAILABLE)
    handoff, token = _delivered(failed)
    call = StepCall(failed, _BLOCK, {})
    _refused(asyncio.run(_settled(answer_prepared(call, block, handoff, token, ROUTER))))


def _forged() -> tuple[QuestionHandoff, HandoffToken, StepCall]:
    handoff, token = _delivered()
    return handoff, token, StepCall(compact_json({"input": "forged"}), _BLOCK, {})


def _other_token() -> tuple[QuestionHandoff, HandoffToken, StepCall]:
    handoff, _ = _delivered()
    return handoff, HandoffToken(), StepCall(_DOCUMENT, _BLOCK, {})


def _undelivered() -> tuple[QuestionHandoff, HandoffToken, StepCall]:
    token = HandoffToken()
    handoff = QuestionHandoff(token)
    handoff.reserve(token)
    return handoff, token, StepCall(_DOCUMENT, _BLOCK, {})


def _equal_but_reformatted() -> tuple[QuestionHandoff, HandoffToken, StepCall]:
    # WHY: equal JSON is a consistency check, never authority; only the delivered bytes pass.
    handoff, token = _delivered()
    return handoff, token, StepCall('{"input": ' + compact_json(_QUESTION) + "}", _BLOCK, {})


@pytest.mark.parametrize(
    "case", [_forged, _other_token, _undelivered, _equal_but_reformatted],
    ids=["forged-literal", "other-token", "undelivered", "reformatted"],
)  # fmt: skip
def test_a_context_that_is_not_the_runs_delivered_document_is_refused_before_the_block(
    case: Callable[[], tuple[QuestionHandoff, HandoffToken, StepCall]],
) -> None:
    handoff, token, call = case()
    block = _Block(record_document(), Evaluated("4"))
    _refused(asyncio.run(_settled(answer_prepared(call, block, handoff, token, ROUTER))))
    assert block.calls == []


def test_a_second_answer_in_one_run_is_refused_before_the_block() -> None:
    handoff, token = _delivered()
    first = _Block(record_document(), Evaluated("4"))
    call = StepCall(_DOCUMENT, _BLOCK, {})
    asyncio.run(answer_prepared(call, first, handoff, token, ROUTER))
    second = _Block(record_document(), Evaluated("4"))
    _refused(asyncio.run(_settled(answer_prepared(call, second, handoff, token, ROUTER))))
    assert second.calls == []


def test_a_forged_context_revokes_the_handoff() -> None:
    handoff, token, call = _forged()
    asyncio.run(
        _settled(
            answer_prepared(call, _Block(record_document(), Evaluated("")), handoff, token, ROUTER)
        )
    )
    assert handoff.revoked


@pytest.mark.parametrize(
    ("intent", "params", "ambient"),
    [
        pytest.param(_BLOCK, {"binding": ROUTER}, nullcontext, id="param"),
        pytest.param(" ", {}, nullcontext, id="blank-intent"),
        pytest.param(_BLOCK, {}, lambda: case_scope("c1"), id="case"),
        pytest.param(_BLOCK, {}, lambda: grading_call_scope("g"), id="grading-case"),
        pytest.param(_BLOCK, {}, lambda: case_attempt_scope(2), id="attempt"),
    ],
)
def test_a_malformed_call_or_an_ambient_case_is_refused_and_keeps_the_handoff(
    intent: str,
    params: dict[str, str],
    ambient: Callable[[], AbstractContextManager[object]],
) -> None:
    handoff, token = _delivered()
    block = _Block(record_document(), Evaluated("4"))

    async def scenario() -> object:
        with ambient():
            call = StepCall(_DOCUMENT, intent, params)
            return await _settled(answer_prepared(call, block, handoff, token, ROUTER))

    _refused(asyncio.run(scenario()))
    assert block.calls == []
    # WHY: a refusal before the take leaves the delivered document untaken, not revoked.
    assert not handoff.revoked
    assert handoff.consume(token, _DOCUMENT) == _DOCUMENT
