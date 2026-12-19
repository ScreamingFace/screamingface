"""A run's prepared inputs: its verified definitions and its question pair on url4 (C2, C3, C14).

FEATURE: Router Recipe extension, Unit 6 prepared inputs. The sole prepared root runs as two Engine
nodes through `url4.dag.run`: url4 observes both, and the question reaches the answer only along
the structural edge, once, under the run's token.
STORY: as an SDK caller with a prepared question, my run reads the question once and answers it
exactly as inline; a second read, a late read or a forged answer context reads nothing.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Mapping
from contextlib import AsyncExitStack
from types import MappingProxyType
from typing import Any

import pytest
from router_decision_support import record_document
from router_support import ROUTER, fixed_definition
from test_router_answer_prepared import _Block, _failed_record
from test_router_input_authority import _Authority
from test_router_prepared_freeze import _inline_intent, _ref_intent, _scanned

from screamingface_engine.router_definition_lease import DefinitionSet
from screamingface_engine.world.router_answer import Evaluated
from screamingface_engine.world.router_prepared_input import (
    INPUT_INVALID,
    INPUT_UNAVAILABLE,
    PreparedInputUnavailable,
)
from screamingface_engine.world.router_prepared_run import (
    PreparedAnswerNode,
    PreparedQuestion,
    PreparedQuestionNode,
    QuestionPlan,
    open_prepared_inputs,
    question_plan,
)
from screamingface_engine.world.router_steps import (
    ROUTER_ANSWER_ROUTE,
    ROUTER_QUESTION_ROUTE,
    compact_json,
    failed_document,
)
from url4.core.errors import ResolutionError
from url4.dag import run as url4_run
from url4.io.static import StaticIOLayer
from url4.observe import NodeFinished, NodeStarted, ObservationEvent, RunFinished, RunStarted

_BLOCK = "(block)!'$router_1'"
_TEXT = "Which integral solves this?\r\n"
_DATA = _TEXT.encode()
_DIGEST = hashlib.sha256(_DATA).hexdigest()
_DOCUMENT = compact_json({"input": _TEXT})
_PLAN = QuestionPlan(_DIGEST, _BLOCK, ROUTER)


class _Events:
    def __init__(self) -> None:
        self.events: list[ObservationEvent] = []

    def on_event(self, event: ObservationEvent) -> None:
        self.events.append(event)


def _stored(data: bytes = _DATA) -> _Authority:
    authority = _Authority()
    authority.rows[hashlib.sha256(data).hexdigest()] = data
    return authority


async def _run_pair(
    authority: _Authority, block: _Block, observer: _Events | None = None
) -> tuple[object, PreparedAnswerNode]:
    question = PreparedQuestion(_PLAN, authority)
    with question.pair(block) as root:
        try:
            value: object = await url4_run(root, StaticIOLayer({}), observer=observer)
        except ResolutionError as exc:
            value = exc
        assert not root.revoked
    return value, root


def test_the_pair_runs_on_url4_as_two_observed_nodes_question_first_answer_root() -> None:
    authority, block, events = _stored(), _Block(record_document(), _evaluated()), _Events()
    value, root = asyncio.run(_run_pair(authority, block, events))
    assert isinstance(value, str) and '"status":"answered"' in value
    assert block.calls == [(_BLOCK, {"input": _DOCUMENT})]
    started = [e for e in events.events if isinstance(e, NodeStarted)]
    finished = [e for e in events.events if isinstance(e, NodeFinished)]
    assert [(e.node_kind, e.detail) for e in started] == [
        ("PreparedAnswerNode", ROUTER_ANSWER_ROUTE),
        ("PreparedQuestionNode", ROUTER_QUESTION_ROUTE),
    ]
    # INVARIANT (C3): the question is the answer's dependency, so its span is the answer's child.
    assert started[1].parent_span_id == started[0].span_id
    assert [e.status for e in finished] == ["ok", "ok"]
    assert isinstance(events.events[0], RunStarted)
    assert isinstance(events.events[-1], RunFinished)
    # One authorization and one read of the one question source.
    assert [[ref.kind for ref in refs] for refs in authority.authorized] == [["question"]]
    assert len(authority.reads) == 1
    # INVARIANT: the handoff is revoked when the pair's scope ends.
    assert root.revoked


def _evaluated() -> Evaluated:
    return Evaluated("4")


@pytest.mark.parametrize(
    ("authority", "code"),
    [
        pytest.param(_Authority(), INPUT_UNAVAILABLE, id="missing"),
        pytest.param(_Authority(denied={"question"}), INPUT_UNAVAILABLE, id="denied"),
        pytest.param(_Authority(outage="read"), INPUT_UNAVAILABLE, id="outage"),
    ],
)
def test_a_question_the_run_cannot_read_reaches_the_block_as_its_failure(
    authority: _Authority, code: str
) -> None:
    block = _Block(_failed_record(code), _evaluated())
    asyncio.run(_run_pair(authority, block))
    assert [env["input"] for _, env in block.calls] == [
        failed_document(code, authority.outage is None)
    ]


def test_bytes_that_are_not_the_question_reach_the_block_as_invalid() -> None:
    authority = _stored()
    authority.rows[_DIGEST] = b"\xff"
    block = _Block(_failed_record(INPUT_INVALID), _evaluated())
    asyncio.run(_run_pair(authority, block))
    assert [env["input"] for _, env in block.calls] == [failed_document(INPUT_INVALID, True)]


def test_a_second_question_read_in_one_run_is_refused_before_its_read() -> None:
    # INVARIANT: the reservation is synchronous, before the read's first await.
    async def scenario() -> tuple[object, object, _Authority]:
        authority = _stored()
        authority.gate = asyncio.Event()
        with PreparedQuestion(_PLAN, authority).pair(
            _Block(record_document(), _evaluated())
        ) as root:
            (question,) = root.deps.values()
            first = asyncio.ensure_future(question.resolve(MappingProxyType({}), None))
            await asyncio.sleep(0)
            # WHY bounded: a second read that reached the authority would wait on its gate.
            reread = question.resolve(MappingProxyType({}), None)
            second = await _settled(asyncio.wait_for(reread, timeout=5))
            authority.gate.set()
            return await first, second, authority

    first, second, authority = asyncio.run(scenario())
    assert first == _DOCUMENT
    assert isinstance(second, ResolutionError) and second.code == "benchmark_contract_error"
    assert len(authority.authorized) == len(authority.reads) == 1


def test_a_read_after_the_pair_scope_ends_reads_nothing() -> None:
    async def scenario() -> tuple[object, _Authority]:
        authority = _stored()
        with PreparedQuestion(_PLAN, authority).pair(
            _Block(record_document(), _evaluated())
        ) as root:
            (question,) = root.deps.values()
        return await _settled(question.resolve(MappingProxyType({}), None)), authority

    late, authority = asyncio.run(scenario())
    assert isinstance(late, ResolutionError) and late.code == "benchmark_contract_error"
    assert authority.authorized == authority.reads == []


def test_an_answer_context_that_is_not_its_questions_document_never_runs_the_block() -> None:
    async def scenario() -> tuple[object, _Block, bool]:
        authority, block = _stored(), _Block(record_document(), _evaluated())
        with PreparedQuestion(_PLAN, authority).pair(block) as root:
            (question,) = root.deps.values()
            await question.resolve(MappingProxyType({}), None)
            forged = MappingProxyType({"context": compact_json({"input": "forged"})})
            value = await _settled(root.resolve(forged, None))
            # WHY inside the scope: leaving it revokes anyway; the forged context itself must.
            return value, block, root.revoked

    value, block, revoked = asyncio.run(scenario())
    assert isinstance(value, ResolutionError) and value.code == "benchmark_contract_error"
    assert block.calls == []
    assert revoked


def test_a_cancelled_question_read_leaves_no_answer_and_a_revoked_handoff() -> None:
    async def scenario() -> tuple[_Block, PreparedAnswerNode, _Authority]:
        authority, block = _stored(), _Block(record_document(), _evaluated())
        authority.gate = asyncio.Event()
        with PreparedQuestion(_PLAN, authority).pair(block) as root:
            task = asyncio.ensure_future(url4_run(root, StaticIOLayer({})))
            while not authority.authorized:
                await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        return block, root, authority

    block, root, authority = asyncio.run(scenario())
    assert block.calls == []
    assert authority.reads == []
    assert root.revoked


async def _settled(run: Any) -> object:
    try:
        return await run
    except ResolutionError as exc:
        return exc


def _declared(*intents: tuple[str, str]) -> DefinitionSet:
    return _scanned(*intents)


def test_a_plan_names_the_runs_one_router_as_its_consumer() -> None:
    declarations = _declared((ROUTER, _ref_intent(fixed_definition(), ROUTER)))
    assert question_plan(_DIGEST, _BLOCK, declarations) == QuestionPlan(_DIGEST, _BLOCK, ROUTER)


@pytest.mark.parametrize("count", [0, 2])
def test_a_prepared_question_beside_other_than_one_router_is_refused(count: int) -> None:
    bindings = [f"router_{k + 1}" for k in range(count)]
    declarations = _declared(*((b, _ref_intent(fixed_definition(), b)) for b in bindings))
    with pytest.raises(ResolutionError) as refused:
        question_plan(_DIGEST, _BLOCK, declarations)
    assert (refused.value.code, refused.value.permanent) == ("benchmark_contract_error", True)


def test_an_unscanned_run_has_no_consumer() -> None:
    with pytest.raises(ResolutionError):
        question_plan(_DIGEST, _BLOCK, None)


class _Opener:
    """A run's authority context that counts its entries and exits."""

    def __init__(self, authority: _Authority, *, fail: bool = False) -> None:
        self.authority, self.fail = authority, fail
        self.entered = self.exited = 0

    def __call__(self) -> _Opener:
        return self

    async def __aenter__(self) -> _Authority:
        self.entered += 1
        if self.fail:
            raise PreparedInputUnavailable()
        return self.authority

    async def __aexit__(self, *exc: object) -> None:
        self.exited += 1


async def _opened(
    opener: _Opener | None, declarations: DefinitionSet | None, plan: QuestionPlan | None
) -> tuple[DefinitionSet | None, PreparedQuestion | None, _Opener | None]:
    async with AsyncExitStack() as stack:
        frozen, question = await open_prepared_inputs(stack, opener, declarations, plan)
    return frozen, question, opener


def _inline_only() -> DefinitionSet:
    return _declared((ROUTER, _inline_intent(fixed_definition(), ROUTER)))


def test_an_ordinary_run_never_opens_the_authority() -> None:
    opener, declarations = _Opener(_stored()), _inline_only()
    frozen, question, _ = asyncio.run(_opened(opener, declarations, None))
    assert frozen is declarations
    assert question is None
    assert opener.entered == 0


def test_a_run_with_no_authority_keeps_its_scanned_declarations() -> None:
    declarations = _declared((ROUTER, _ref_intent(fixed_definition(), ROUTER)))
    frozen, question, _ = asyncio.run(_opened(None, declarations, None))
    assert frozen is declarations
    assert question is None


def test_a_prepared_question_alone_opens_the_authority_and_freezes_nothing() -> None:
    authority, declarations = _stored(), _inline_only()
    opener = _Opener(authority)
    frozen, question, _ = asyncio.run(_opened(opener, declarations, _PLAN))
    assert frozen is declarations
    assert question == PreparedQuestion(_PLAN, authority)
    assert (opener.entered, opener.exited) == (1, 1)
    assert authority.authorized == []


def test_a_definition_reference_is_frozen_from_the_verified_row() -> None:
    authority = _Authority()
    authority.put(fixed_definition())
    declarations = _declared((ROUTER, _ref_intent(fixed_definition(), ROUTER)))
    frozen, question, opener = asyncio.run(_opened(_Opener(authority), declarations, None))
    assert question is None
    assert frozen is not None and frozen[ROUTER].prepared
    assert [row["binding"] for row in frozen.prepared_rows()] == [ROUTER]
    assert opener is not None and (opener.entered, opener.exited) == (1, 1)


def test_an_authority_that_fails_to_open_fails_before_any_read() -> None:
    declarations = _declared((ROUTER, _ref_intent(fixed_definition(), ROUTER)))
    opener = _Opener(_stored(), fail=True)
    with pytest.raises(PreparedInputUnavailable):
        asyncio.run(_opened(opener, declarations, None))
    assert opener.authority.authorized == []


def test_a_definition_failure_is_raised_typed_and_closes_the_authority() -> None:
    declarations = _declared((ROUTER, _ref_intent(fixed_definition(), ROUTER)))
    opener = _Opener(_Authority())
    with pytest.raises(PreparedInputUnavailable):
        asyncio.run(_opened(opener, declarations, _PLAN))
    assert (opener.entered, opener.exited) == (1, 1)


def test_the_nodes_satisfy_the_url4_node_port() -> None:
    authority, block = _stored(), _Block(record_document(), _evaluated())
    with PreparedQuestion(_PLAN, authority).pair(block) as root:
        assert isinstance(root, PreparedAnswerNode)
        (question,) = root.deps.values()
        assert isinstance(question, PreparedQuestionNode)
        assert dict(question.deps) == {}
        assert isinstance(root.deps, Mapping)
    assert root.path == ROUTER_ANSWER_ROUTE
    assert question.path == ROUTER_QUESTION_ROUTE


def test_one_runs_pair_ending_leaves_another_runs_pair_live() -> None:
    async def scenario() -> tuple[object, bool, bool]:
        block = _Block(record_document(), _evaluated())
        with PreparedQuestion(_PLAN, _stored()).pair(block) as other:
            with PreparedQuestion(_PLAN, _stored()).pair(block) as one:
                pass
            ended = (one.revoked, other.revoked)
            return await url4_run(other, StaticIOLayer({})), *ended

    value, one_revoked, other_revoked = asyncio.run(scenario())
    assert (one_revoked, other_revoked) == (True, False)
    assert isinstance(value, str) and '"status":"answered"' in value
