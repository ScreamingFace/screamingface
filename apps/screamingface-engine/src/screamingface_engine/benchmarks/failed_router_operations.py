"""Operations a Router-failed Case keeps, carried from its Candidate to its stored result (C11).

FEATURE (Router report evidence, C11 + C15): a Router that fails at JOIN records its completed C5
record, and the calls before it are attributed as on any exit, but the Candidate raised, so no
Candidate Invocation envelope carries them: a per-Case iterate keeps only the error's kind,
message, code and retryable. The Candidate adapter notes them here by Case and Attempt; the
Candidate Result builder attaches them to that failed Case, or Attempt, before it is marked.

INVARIANT: one carrier per run, bound beside the run's Case-result store
(``OperationCapturingExecutor``). With none bound nothing is noted or attached, and one run's
notes never reach another run.
INVARIANT: only a failed Case or Attempt with a candidate-stage failure and no operations of its
own takes a note; every other Case is returned as it came. What is noted at all is decided by
``evaluate_candidate_recipe``: only a terminal error that a Router's JOIN raised itself.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from screamingface_engine.benchmarks.case_context import current_case_attempt, current_case_id
from screamingface_engine.benchmarks.contract import CaseAttempt, CaseResult, OperationOutput

# WHY str(): the adapter and the aggregate may spell one Case id as 1 or "1"; a run holds one
# Benchmark's Cases, so (Case id, Attempt) names one Candidate evaluation (as R1 keys them).
type FailedRouterOperations = dict[tuple[str, int], list[OperationOutput]]

_bound: ContextVar[FailedRouterOperations | None] = ContextVar(
    "screamingface_failed_router_operations", default=None
)


@contextmanager
def binding_failed_router_operations(carrier: FailedRouterOperations | None) -> Iterator[None]:
    """Bind the run's carrier for the enclosed steps; ``None`` notes and attaches nothing."""

    token = _bound.set(carrier)
    try:
        yield
    finally:
        _bound.reset(token)


def note_failed_router_operations(operations: list[OperationOutput] | None) -> None:
    """Note the current Case Attempt's Router-failed operations; ``None`` forgets them.

    WHY forget: a retried source runs the Candidate again in the same Attempt, and a later
    exit that is not a failed Router must not leave the earlier note behind.
    """

    carrier = _bound.get()
    case_id = current_case_id()
    if carrier is None or case_id is None:
        return
    key = (str(case_id), current_case_attempt() or 1)
    if operations is None:
        carrier.pop(key, None)
    else:
        carrier[key] = operations


def with_failed_router_operations(case: CaseResult) -> CaseResult:
    """``case`` with each noted Router-failed operations attached; the same object when none."""

    carrier = _bound.get()
    if not carrier:
        return case
    case_id = str(case.case_id)
    if case.attempts is None:
        return _attached(carrier, (case_id, 1), case)
    # INVARIANT: under Attempts each Attempt carries its own operations, the Case none.
    attempts = [_attached(carrier, (case_id, item.attempt), item) for item in case.attempts]
    changed = any(new is not old for new, old in zip(attempts, case.attempts, strict=True))
    return case.model_copy(update={"attempts": attempts}) if changed else case


def _attached[Owner: (CaseResult, CaseAttempt)](
    carrier: FailedRouterOperations, key: tuple[str, int], owner: Owner
) -> Owner:
    """``owner`` with its note, when it failed at the candidate stage and holds no operations.

    WHY no status test: only a failed Case or Attempt carries failures (a scored one carries none).
    """

    noted = carrier.get(key)
    if (
        noted is None
        or owner.operations is not None
        or not any(failure.stage == "candidate" for failure in owner.failures)
    ):
        return owner
    return owner.model_copy(update={"operations": noted})


__all__ = [
    "FailedRouterOperations",
    "binding_failed_router_operations",
    "note_failed_router_operations",
    "with_failed_router_operations",
]
