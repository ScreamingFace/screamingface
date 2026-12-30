"""The accounting plan of a Candidate: which calls a retained Router record proves never opened.

FEATURE: Router placement. A root Router has one plan (``router_accounting_plan``). Any other root
has one for each placed Router (each place ``router_places`` names), built from that Router's own
ADMIT and its own operations, so one Router's record proves nothing of another call.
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
from screamingface._evaluation.router_decision import decision_envelopes
from screamingface._evaluation.router_member import has_router_member, member_envelopes
from screamingface._evaluation.router_places import has_placed_router, routers_with_position
from screamingface._evaluation.topology import _topology_bindings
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

    if kind != "router":
        return CandidateRouterPlan(_placed_plans(kind, url4, operations))
    plan = router_accounting_plan(kind, url4, operations)
    return CandidateRouterPlan(() if plan is None else (plan,))


def _placed_plans(
    kind: str, url4: str, operations: Sequence[OperationInfo]
) -> tuple[_RouterAccountingPlan, ...]:
    # WHY first: an ordinary Recipe has no Router JOIN, and its report never pays for a decode.
    if not any(operation.kind == "router" for operation in operations):
        return ()
    try:
        return _checked_plans(kind, url4, operations)
    except (ExecutionError, TypeError, ValueError):
        return ()


def _checked_plans(
    kind: str, url4: str, operations: Sequence[OperationInfo]
) -> tuple[_RouterAccountingPlan, ...]:
    from screamingface.url4 import _decode_candidate

    decoded = _decode_candidate(url4)
    topology = decoded.topology
    # INVARIANT: a root of another kind contradicts the Candidate kind, so it proves nothing.
    if topology.kind != kind or not has_placed_router(topology):
        return ()
    routes = {name: value.model for name, value in decoded.calls.items()}
    envelopes = decision_envelopes(decoded.candidate, topology, routes)
    if has_router_member(topology):
        envelopes |= member_envelopes(decoded.candidate, topology, routes)
    edges = _topology_bindings(topology)
    plans = []
    for node in routers_with_position(topology):
        assert node.router is not None
        own = len(_own_calls(node.router))
        upstream = edges[block_join(node.binding)].operation_dependencies[:-own]
        owned = _owned(node.binding, node.router, upstream, operations)
        if owned is not None:
            plans.append(_plan(node.binding, node.router, envelopes[node.binding], owned))
    return tuple(plan for plan in plans if plan is not None)


def _own_calls(calls: _RouterCalls) -> tuple[str, ...]:
    names = (calls.classifier, *calls.opened, calls.synthesizer)
    return tuple(name for name in names if name is not None)


def _owned(
    binding: str,
    calls: _RouterCalls,
    upstream: Sequence[str],
    operations: Sequence[OperationInfo],
) -> tuple[OperationInfo, ...] | None:
    """The Router's JOIN and its calls; None when the JOIN does not depend on exactly ``upstream``,
    the operations the Router reads, and then on those calls.

    INVARIANT: an upstream operation is never the Router's own, so its record says nothing of it.
    """

    join = f"op_{block_join(binding)}"
    own = tuple(f"op_{name}" for name in _own_calls(calls))
    reads = (*(f"op_{name}" for name in upstream), *own)
    joins = [operation for operation in operations if operation.id == join]
    if len(joins) != 1 or joins[0].depends_on != reads:
        return None
    return tuple(operation for operation in operations if operation.id in {join, *own})


__all__ = ["CandidateRouterPlan", "candidate_router_plan"]
