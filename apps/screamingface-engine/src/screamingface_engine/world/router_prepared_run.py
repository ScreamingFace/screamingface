"""A run's prepared inputs: its verified definitions and its question pair (C2, C3, C14).

FEATURE: Router Recipe extension, Unit 6 prepared inputs. A run that names a prepared input opens
its authority once, before anything is scheduled: every ``definition_ref`` is verified against it
and the declarations are frozen from those rows alone. The sole standalone root
``/ensemble/router/v1/answer(/ensemble/router/v1/input/question()!'<ref>')!'<block>'`` then runs as
this module's two nodes through the run's own ``url4.dag.run``, so url4 emits their frames, binds
their usage and propagates cancellation exactly as it does for the text form.

INVARIANT (C3): the question-to-answer edge is structural. The question node is the answer node's
one dependency, and only these two hold the run's token; no endpoint serves the question route.
INVARIANT (C2): an ordinary run never opens the authority, and a definition failure
ends the run before its sink, copy or question are touched.
WHY duck-typed nodes: they satisfy `url4.dag.DagNode` structurally, and this module is not on the
url4 allowlist (`tests/unit/test_url4_executor.py`).
"""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping
from contextlib import AbstractAsyncContextManager, AsyncExitStack, contextmanager
from dataclasses import dataclass
from types import MappingProxyType, TracebackType
from typing import Final, Never

from screamingface_engine.benchmarks.failure_classes import benchmark_contract_error
from screamingface_engine.router_definition_lease import DefinitionSet
from screamingface_engine.world.router_answer import Evaluate, answer_prepared, refuse_ambient_case
from screamingface_engine.world.router_definition_set import freeze_prepared, prepared_references
from screamingface_engine.world.router_prepared_input import (
    PreparedInputAuthority,
    PreparedInputContext,
    resolve_authorized_definitions,
)
from screamingface_engine.world.router_question import HandoffToken, QuestionHandoff, read_question
from screamingface_engine.world.router_steps import (
    ROUTER_ANSWER_ROUTE,
    ROUTER_QUESTION_ROUTE,
    StepCall,
)

_CONTEXT: Final = "context"
_NO_DEPS: Mapping[str, Never] = MappingProxyType({})
_logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class QuestionPlan:
    """The sole prepared root, read with no I/O: its question digest, its block, its one Router."""

    digest: str
    block: str
    consumer: str


def question_plan(digest: str, block: str, declarations: DefinitionSet | None) -> QuestionPlan:
    """The plan of a canonical root, whose one declared Router consumes the question (C3).

    WHY one Router: the seed names the one ADMIT that may carry the question's failure, and a run
    with no Router, or several, has no such ADMIT; it is refused before any read.

    Raises:
        ResolutionError: `benchmark_contract_error` when the run declares no Router, or several.
    """
    if declarations is None or len(declarations) != 1:
        raise benchmark_contract_error("a prepared question is answered by exactly one Router")
    (consumer,) = declarations.by_binding
    return QuestionPlan(digest, block, consumer)


class PreparedQuestionNode:
    """Reads the run's question once through its authority, into the handoff (C3, B4-B6)."""

    path: Final = ROUTER_QUESTION_ROUTE

    def __init__(
        self,
        authority: PreparedInputAuthority,
        digest: str,
        handoff: QuestionHandoff,
        token: HandoffToken,
    ) -> None:
        self._authority, self._digest = authority, digest
        self._handoff, self._token = handoff, token

    @property
    def deps(self) -> Mapping[str, Never]:
        return _NO_DEPS

    async def resolve(self, inputs: Mapping[str, object], ctx: object) -> str:
        del inputs, ctx
        refuse_ambient_case()
        # INVARIANT: the reservation is one synchronous step before the read's first await,
        # so a second read in this run is refused before it reads.
        self._handoff.reserve(self._token)
        document = await read_question(self._authority, self._digest)
        self._handoff.deliver(self._token, document)
        return document


class PreparedAnswerNode:
    """Answers the run's question with its block, over the handoff alone (C3, C13)."""

    path: Final = ROUTER_ANSWER_ROUTE

    def __init__(
        self,
        question: PreparedQuestionNode,
        plan: QuestionPlan,
        evaluate: Evaluate,
        handoff: QuestionHandoff,
        token: HandoffToken,
    ) -> None:
        self._deps = MappingProxyType({_CONTEXT: question})
        self._plan, self._evaluate = plan, evaluate
        self._handoff, self._token = handoff, token

    @property
    def deps(self) -> Mapping[str, PreparedQuestionNode]:
        return self._deps

    @property
    def revoked(self) -> bool:
        """Whether the run's handoff has ended: no question or answer step can run any more."""
        return self._handoff.revoked

    async def resolve(self, inputs: Mapping[str, object], ctx: object) -> str:
        del ctx
        context = inputs.get(_CONTEXT)
        if not isinstance(context, str):
            raise benchmark_contract_error("router answer context is its question's document")
        call = StepCall(context, self._plan.block, {})
        plan = self._plan
        return await answer_prepared(
            call, self._evaluate, self._handoff, self._token, plan.consumer
        )


@dataclass(frozen=True, slots=True)
class PreparedQuestion:
    """A run's sole prepared root and the authority its question reads through."""

    plan: QuestionPlan
    authority: PreparedInputAuthority

    @contextmanager
    def pair(self, evaluate: Evaluate) -> Iterator[PreparedAnswerNode]:
        """The run's two nodes over one new handoff, revoked however the run ends."""
        token = HandoffToken()
        handoff = QuestionHandoff(token)
        question = PreparedQuestionNode(self.authority, self.plan.digest, handoff, token)
        try:
            yield PreparedAnswerNode(question, self.plan, evaluate, handoff, token)
        finally:
            handoff.revoke()


class _QuietClose:
    """The run's authority context, whose close never decides how the run ends.

    INVARIANT: like the world's teardown (`Url4Executor._aclose_world`), a close failure is logged
    by its type alone and never replaces the run's failure, its stop or a completed result; a
    cancellation raised while closing still propagates.
    WHY False: the authority never suppresses the run's own error either.
    """

    def __init__(self, context: AbstractAsyncContextManager[PreparedInputAuthority]) -> None:
        self._context = context

    async def __aenter__(self) -> PreparedInputAuthority:
        return await self._context.__aenter__()

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> bool:
        try:
            await self._context.__aexit__(kind, error, trace)
        except Exception as exc:  # noqa: BLE001 - teardown failure must not mask the run's outcome
            if exc is not error:
                # WHY the type alone: a reader's error text may name its transport or sources.
                _logger.warning(
                    "prepared input authority close failed error=%s", type(exc).__name__
                )
        return False


async def open_prepared_inputs(
    stack: AsyncExitStack,
    opener: PreparedInputContext | None,
    declarations: DefinitionSet | None,
    plan: QuestionPlan | None,
) -> tuple[DefinitionSet | None, PreparedQuestion | None]:
    """Open the run's authority on ``stack`` when it names a prepared input, and freeze its ``D``.

    INVARIANT (C2): every definition is authorized and verified before the run schedules anything,
    and the declarations are frozen from the verified rows alone; a failure leaves no partial set.
    With no authority (``opener`` None) the scanned set is kept, whose ADMIT refuses an unfrozen
    reference; the caller refuses a prepared question before this point.

    Raises:
        PreparedInputError: the authority could not open, or a definition could not be verified.
    """
    references = {} if declarations is None else prepared_references(declarations)
    if opener is None or (plan is None and not references):
        return declarations, None
    authority = await stack.enter_async_context(_QuietClose(opener()))
    if declarations is not None and references:
        verified = await resolve_authorized_definitions(authority, references)
        declarations = freeze_prepared(declarations, verified)
    return declarations, None if plan is None else PreparedQuestion(plan, authority)


__all__ = [
    "PreparedAnswerNode",
    "PreparedQuestion",
    "PreparedQuestionNode",
    "QuestionPlan",
    "open_prepared_inputs",
    "question_plan",
]
