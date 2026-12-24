"""The accounting plan of a Candidate: which calls a retained Router record proves never opened.

FEATURE: Router placement, the direct root Fusion member. A root Router has one plan
(``router_accounting_plan``). A root Fusion has one for each Router member, built from that
member's own ADMIT and its own operations, so one member's record proves nothing of another call.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from screamingface._evaluation.router_accounting import (
    _plan,
    _RouterAccountingPlan,
    router_accounting_plan,
)
from screamingface._evaluation.router_member import has_router_member, member_envelopes
from screamingface._operation_bindings import block_join
from screamingface.errors import ExecutionError

if TYPE_CHECKING:
    from screamingface._evaluation.topology import _RouterCalls
    from screamingface.case_result import CaseOperation
    from screamingface.operation import OperationInfo


@dataclass(frozen=True, slots=True)
class CandidateRouterPlan:
    """The plans of a Candidate's Routers; empty when there is none, or none could be checked."""

    routers: tuple[_RouterAccountingPlan, ...] = ()

    def proven_unopened(self, operations: Sequence[CaseOperation] | None) -> frozenset[str]:
        # INVARIANT: the Routers share no call, so a union never drops a call one of them opened.
        return frozenset().union(*(plan.proven_unopened(operations) for plan in self.routers))


def candidate_router_plan(
    kind: str, url4: str, operations: Sequence[OperationInfo]
) -> CandidateRouterPlan:
    """Never raises for a Candidate it cannot check: with no plan, every call keeps its row."""

    if kind == "fusion":
        return CandidateRouterPlan(_member_plans(url4, operations))
    plan = router_accounting_plan(kind, url4, operations)
    return CandidateRouterPlan(() if plan is None else (plan,))


def _member_plans(
    url4: str, operations: Sequence[OperationInfo]
) -> tuple[_RouterAccountingPlan, ...]:
    # WHY first: an ordinary Fusion has no Router JOIN, and its report never pays for a decode.
    if not any(operation.kind == "router" for operation in operations):
        return ()
    try:
        return _checked_plans(url4, operations)
    except (ExecutionError, TypeError, ValueError):
        return ()


def _checked_plans(
    url4: str, operations: Sequence[OperationInfo]
) -> tuple[_RouterAccountingPlan, ...]:
    from screamingface.url4 import _decode_candidate

    decoded = _decode_candidate(url4)
    topology = decoded.topology
    if not has_router_member(topology):
        return ()
    routes = {name: value.model for name, value in decoded.calls.items()}
    envelopes = member_envelopes(decoded.candidate, topology, routes)
    plans = (
        _plan(member.binding, member.router, envelopes[member.binding], owned)
        for member in topology.members
        if member.router is not None
        and (owned := _owned(member.binding, member.router, operations)) is not None
    )
    return tuple(plan for plan in plans if plan is not None)


def _owned(
    binding: str, calls: _RouterCalls, operations: Sequence[OperationInfo]
) -> tuple[OperationInfo, ...] | None:
    """The Router's JOIN and its calls; None when the JOIN does not depend on exactly them."""

    join = f"op_{block_join(binding)}"
    names = (calls.classifier, *calls.opened, calls.synthesizer)
    reads = tuple(f"op_{name}" for name in names if name is not None)
    joins = [operation for operation in operations if operation.id == join]
    if len(joins) != 1 or joins[0].depends_on != reads:
        return None
    return tuple(operation for operation in operations if operation.id in {join, *reads})


__all__ = ["CandidateRouterPlan", "candidate_router_plan"]
