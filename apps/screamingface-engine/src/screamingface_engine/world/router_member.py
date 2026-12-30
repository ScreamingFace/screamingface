"""A placed Router's member read: its block's completed C5 record as a member list (C18, Unit 7).

FEATURE: Router Recipe extension, placement. In a panel the member slot
`router_N_member:0.0:/ensemble/router/v1/member?binding=router_N&q=($router_N_block)!''` reads the
record the occurrence's JOIN published in the same live capture. An answered record is `[answer]`
(`[""]` included), an abstention is `[]`, and a failed record re-raises its recorded code.

WHY no url4 import: this module is not on the url4 allowlist (`tests/unit/test_url4_executor.py`);
`gateway_endpoints` registers it and converts its `RunnerRequestError`.
INVARIANT: pure. It makes no provider call and writes no operation, provenance, attempt, usage or
accounting record: neither a Router block nor its member read is an operation.
INVARIANT: an error message names a field or a rule, never a value from the context.
INVARIANT: fail closed. A malformed record, a repeated binding or a status outside C5 is a
permanent contract error, never an answer, an empty list or a transient failure.
"""

from __future__ import annotations

from collections.abc import Sequence

from screamingface_engine.benchmarks.failure_classes import benchmark_contract_error
from screamingface_engine.operation_calls import OperationCall, current_operation_calls
from screamingface_engine.router_decision import RouterDecision
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.router_steps import (
    ROUTER_JOIN_ROUTE,
    StepCall,
    compact_json,
    step_binding,
)


def member(call: StepCall) -> str:
    """The member list of the Router ``binding=router_N`` names, from its block's JOIN record.

    Raises:
        RunnerRequestError: the record failed: its recorded code, transient.
        ResolutionError: `benchmark_contract_error` for an invalid invocation, identity or context.
    """
    router = step_binding(call.params, "member")
    if call.intent:
        raise benchmark_contract_error("router member intent is empty")
    calls = current_operation_calls()
    if calls is None:
        raise benchmark_contract_error("router member reads a live capture scope")
    join, record = completed(calls, router)
    # INVARIANT (C18): the context is the lexical `$router_N_block` value, so it equals what JOIN
    # returned; the check supplements, never replaces, the binding and the dependency edge.
    # WHY no size bound of its own: an equal context is no larger than the output JOIN published.
    if call.context != join.output:
        raise benchmark_contract_error("router member context is its JOIN's output")
    return _projected(router, join.output, record)


def completed(calls: Sequence[OperationCall], router: str) -> tuple[OperationCall, RouterDecision]:
    """The one call of this scope that is ``router``'s JOIN, with its completed record.

    INVARIANT (C18): every call that claims to be this Router's JOIN, by route and binding param
    (extra params included) or by its record, is counted, and exactly one may: a conflicting call
    never hides behind a valid one, and there is no fallback to an older call or an outer scope.
    INVARIANT: a record field holds a completed C5 record or nothing. Any other value (a DECIDE
    draft, a mapping, a look-alike) fails the read before one of its fields is read.
    """
    if not all(call.router is None or isinstance(call.router, RouterDecision) for call in calls):
        raise benchmark_contract_error("router member reads only completed C5 records")
    claims = [candidate for candidate in calls if _claims(candidate, router)]
    if len(claims) != 1:
        raise benchmark_contract_error("router member reads the one record its JOIN published")
    (join,) = claims
    record = join.router
    evidence = (join.accounting, join.signal_accounting, join.reply_logprobs, join.combine)
    if (
        record is None
        or record.router != router
        or (join.path, join.params) != (ROUTER_JOIN_ROUTE, (("binding", router),))
        or any(field is not None for field in (*evidence, join.decision, join.pending))
    ):
        raise benchmark_contract_error("router member record is not its JOIN's")
    return join, record


def _claims(call: OperationCall, router: str) -> bool:
    # WHY the JOIN route on the param side: a scoring CLASSIFY call also carries the binding.
    # WHY the pair, not a mapping: a repeated binding key never hides this Router's binding.
    by_route = call.path == ROUTER_JOIN_ROUTE and ("binding", router) in call.params
    return by_route or (call.router is not None and call.router.router == router)


def _projected(router: str, output: str, record: RouterDecision) -> str:
    """The member list of a completed record whose identity and context were proven."""
    if record.status == "answered":
        return compact_json([output])
    if output:
        raise benchmark_contract_error("router member reads no output beside an unanswered record")
    if record.status == "abstained":
        return compact_json([])
    failure = record.failure
    # INVARIANT (C5): only a failed record with its failure re-raises; a status outside C5 (a copy
    # that skipped validation) is refused, never read as a failure.
    if record.status != "failed" or failure is None:
        raise benchmark_contract_error("router member reads a C5 status, and a failure when failed")
    # WHY transient: a C5 failure keeps its code and no permanence, so the read raises url4's
    # resolution default rather than inventing one.
    raise RunnerRequestError(
        f"the Router {router} failed at {failure.phase}", code=failure.code, permanent=False
    )


__all__ = ["completed", "member"]
