"""Candidate Invocation adapter installed into the shared Runner URL4 world."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import AbstractContextManager, nullcontext

from screamingface_engine.activity_kinds import ActivityKind
from screamingface_engine.benchmarks.case_context import case_attempt_scope, case_scope
from screamingface_engine.benchmarks.case_request import (
    CASE_ATTEMPT_PARAM,
    CONTEXT_FORMAT_PARAM,
    candidate_attempt,
    candidate_input,
    candidate_position,
)
from screamingface_engine.benchmarks.contract import CANDIDATE_ROUTE
from screamingface_engine.benchmarks.failed_router_operations import (
    note_failed_router_operations,
)
from screamingface_engine.benchmarks.failures import CandidateExecutionError
from screamingface_engine.benchmarks.graded_answer import install_graded_answer_endpoint
from screamingface_engine.benchmarks.invocation import evaluate_candidate_recipe
from screamingface_engine.benchmarks.phases import observe_phase
from screamingface_engine.candidate_scope import candidate_invocation_scope
from screamingface_engine.retrieval_policy import (
    RetrievalPolicy,
    RetrievalPolicyError,
    normalize_excluded_domains,
    retrieval_scope,
)
from screamingface_engine.world.connector import key_refusal_as_url4_error
from screamingface_engine.world.refused_key_stop import watch_case_refusals
from screamingface_engine.world.router_error_origin import raised_by_router_join
from url4.core.errors import ResolutionError, Url4Error
from url4.peer.server import Request, Url4Node

_POLICY_PARAMS = frozenset({"web_search", "web_search_exclude"})
# Engine call metadata, decoded by the adapter and never part of the retrieval policy.
_METADATA_PARAMS = frozenset({CONTEXT_FORMAT_PARAM, CASE_ATTEMPT_PARAM})


class _CandidateInvocation:
    """Evaluate linked Candidate URL4 in the same world under a narrower ambient policy."""

    __slots__ = ("_node",)

    def __init__(self, node: Url4Node) -> None:
        self._node = node

    async def __call__(self, request: Request) -> str:
        if not request.intent.strip():
            raise ResolutionError(
                "Candidate Invocation expression must be non-empty",
                code="candidate_contract_error",
                permanent=True,
            )
        input_text, case_id = candidate_input(request)
        attempt: int | None = candidate_attempt(request)
        policy = _candidate_policy(
            {key: value for key, value in request.params.items() if key not in _METADATA_PARAMS}
        )
        try:
            # WHY: retrieval narrows what the candidate may fetch; the
            # candidate-invocation flag marks its calls as ANSWERING, which is what lets
            # the run's answer seed reach them and never the benchmark's judges (OME-1038).
            # Case scope adds explicit identity to nested observations, outside model input.
            # FEATURE (OME-1458): the Attempt scope tells the model calls inside which Attempt
            # they answer, so Attempt 2 is never served Attempt 1's stored reply.
            with (
                retrieval_scope(policy),
                candidate_invocation_scope(),
                case_scope(case_id, position=candidate_position(request)),
                _attempt_scope(attempt),
                # FEATURE (OME-1989): the refused-key rule judges this whole Case here, where its
                # outcome is known — a call refused inside a Candidate that still answers (a
                # dropped quorum member, a fallback Gate, a collected row) never stops a run.
                key_refusal_as_url4_error(),
                watch_case_refusals(case_id),
            ):
                return await self._evaluate(request.intent, input_text)
        except RetrievalPolicyError as exc:
            raise ResolutionError(
                str(exc),
                code="candidate_policy_escalation",
                permanent=True,
            ) from exc

    @observe_phase(ActivityKind.ANSWERING)
    async def _evaluate(self, expression: str, input_text: str) -> str:
        # WHY: stage entry must occur inside the decoded Case scope, so its start,
        # terminal record and nested calls all share the explicit identity.
        # FEATURE (C11): each evaluation starts with no note; a failed Router's exit notes its
        # operations for this Case Attempt, which the Candidate Result builder attaches. WHY the
        # JOIN provenance: only the error the Router's JOIN raised itself is its failure (C13).
        note_failed_router_operations(None)
        try:
            return await evaluate_candidate_recipe(
                self._node,
                expression,
                input_text,
                isolate_operation_calls=True,
                on_failed_router=note_failed_router_operations,
                raised_by_router=raised_by_router_join,
            )
        except Url4Error as exc:
            # WHY: attribute at the recipe boundary, before collection drops scope.
            # Codes remain diagnostic; URL4 already preserves this exception's kind.
            raise CandidateExecutionError(str(exc), code=exc.code, permanent=exc.permanent) from exc


def _attempt_scope(attempt: int | None) -> AbstractContextManager[None]:
    """Open the Attempt scope for Attempt 2 and later; Attempt 1 opens nothing."""

    return nullcontext() if attempt is None else case_attempt_scope(attempt)


def install_candidate_invocation(node: Url4Node) -> None:
    """Install the one Engine-owned Candidate adapter on ``node``."""

    node.endpoint(CANDIDATE_ROUTE)(_CandidateInvocation(node))
    install_graded_answer_endpoint(node)


def _candidate_policy(params: Mapping[str, str]) -> RetrievalPolicy:
    unknown = sorted(set(params) - _POLICY_PARAMS)
    if unknown:
        raise ResolutionError(
            f"unsupported Candidate policy parameter(s) {unknown}",
            code="candidate_policy_invalid",
            permanent=True,
        )
    raw_search = params.get("web_search")
    if raw_search not in {"true", "false"}:
        raise ResolutionError(
            "Candidate policy requires web_search=true or web_search=false",
            code="candidate_policy_invalid",
            permanent=True,
        )
    excluded = _excluded_domains(params.get("web_search_exclude"))
    if raw_search == "false" and excluded:
        raise ResolutionError(
            "web_search_exclude requires web_search=true",
            code="candidate_policy_invalid",
            permanent=True,
        )
    return RetrievalPolicy(web_search=raw_search == "true", excluded_domains=excluded)


def _excluded_domains(value: str | None) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, str):
        raise ResolutionError(
            "web_search_exclude must be a colon-separated list of bare domains",
            code="candidate_policy_invalid",
            permanent=True,
        )
    try:
        return normalize_excluded_domains(value.split(":"))
    except ValueError as exc:
        raise ResolutionError(
            "web_search_exclude must be a colon-separated list of bare domains",
            code="candidate_policy_invalid",
            permanent=True,
        ) from exc


__all__ = ["install_candidate_invocation"]
