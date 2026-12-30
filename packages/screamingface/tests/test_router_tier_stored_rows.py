"""A sf.Cascade takes no stored Router row, whichever tier the Router is (C15 "A Router tier").

FEATURE: Router placement, the Cascade tier; the accounting of a run whose Router is inline.
STORY: as a reader of a saved run, I see which candidates the Router of a tier never called; a
stored prepared Router in a tier is refused, not half read.
INVARIANT: the right row of a prepared ADMIT proves it under a root Pipeline or Fusion, so only the
place of the Router refuses it here.
"""

from __future__ import annotations

import functools

import pytest
import test_router_accounting_prepared_reference_refusals as root
from _router_fixtures import replayed
from _router_member_fixtures import DEFINITION
from _router_tier_fixtures import VALID, tier_url4
from _stored_member_fixtures import Stored, row_of, stored
from test_router_branch_stored_rows import KINDS, _record
from test_router_stage_stored_rows import READERS, RULES, _refusal, _stray

from screamingface._evaluation.router_member_accounting import candidate_router_plan
from screamingface._evaluation.router_reference import inline_router_url4
from screamingface.case_result import CaseOperation

offline = root.offline
no_io = root.no_io
_BOTH = pytest.mark.parametrize("reader", sorted(READERS))
FIRST, SECOND = "router_1", "router_2"

# The Candidate and its prepared Routers; any other Router of it stays inline.
CASES: dict[str, tuple[str, tuple[str, ...]]] = {
    "first": ("first", (FIRST,)),
    "scoring": ("scoring", (FIRST,)),
    "middle": ("middle", (FIRST,)),
    "both": ("two-tiers", (FIRST, SECOND)),
    "prepared-then-inline": ("two-tiers", (FIRST,)),
    "inline-then-prepared": ("two-tiers", (SECOND,)),
    "tier-then-prepared-last": ("tier-then-last", (SECOND,)),
    "after-a-panel": ("after-a-panel", (FIRST,)),
    "last": ("last", (FIRST,)),
    "third": ("third", (FIRST,)),
}
_EACH = pytest.mark.parametrize("case", sorted(CASES))


@functools.cache
def _case(name: str) -> Stored:
    url4, joins = CASES[name]
    return stored(tier_url4(url4), joins)


@_BOTH
@_EACH
def test_a_prepared_tier_is_refused_with_its_own_rows(case: str, reader: str, no_io: None) -> None:
    value = _case(case)
    assert READERS[reader](value.inline, ())

    assert _refusal(reader, value.url4, value.rows) == (DEFINITION, RULES)


@_BOTH
@_EACH
def test_a_prepared_tier_with_no_row_is_refused(case: str, reader: str, no_io: None) -> None:
    assert _refusal(reader, _case(case).url4, ())[0] == DEFINITION


@_BOTH
@pytest.mark.parametrize("name", ["first", "middle", "two-tiers", "third"])
def test_a_row_beside_an_inline_tier_is_refused(name: str, reader: str, no_io: None) -> None:
    url4 = tier_url4(name)

    for row in (row_of(url4, FIRST), _stray()[1]):
        assert _refusal(reader, url4, [row]) == (DEFINITION, RULES)


@pytest.mark.parametrize("kind", KINDS)
@_EACH
def test_the_accounting_rebuilds_no_prepared_tier(case: str, kind: str, no_io: None) -> None:
    value = _case(case)

    assert inline_router_url4(kind, value.url4, value.rows) is None


# --- the calls that the Router of a tier never opened --------------------------------------------

# The Candidate, the Router whose record is read, and the one call that record proves unopened.
UNOPENED: dict[str, tuple[int, str, str]] = {
    "first": (1, "first", "op_model_2"),
    "middle": (1, "first", "op_model_3"),
    "two-tiers": (2, "second", "op_model_4"),
    "tier-then-last": (2, "second", "op_model_4"),
    "after-a-panel": (1, "first", "op_model_5"),
    "last": (1, "first", "op_model_3"),
    "third": (1, "first", "op_model_4"),
}


@pytest.mark.parametrize("name", sorted(UNOPENED))
def test_the_record_of_a_tier_router_proves_its_unopened_candidate(name: str) -> None:
    number, router, unopened = UNOPENED[name]
    url4 = tier_url4(name)
    operations = replayed(url4).candidate.operations
    records = [
        CaseOperation(item.id, "answer", "stop", None)
        for item in operations
        if item.kind != "router" and item.id != unopened
    ]

    plan = candidate_router_plan("gate", url4, operations)

    assert plan.proven_unopened([*records, _record(url4, number, router)]) == {unopened}
    assert plan.proven_unopened(records) == frozenset()


@pytest.mark.parametrize("name", sorted(VALID))
def test_each_router_of_a_cascade_has_its_plan(name: str) -> None:
    url4 = tier_url4(name)

    plan = candidate_router_plan("gate", url4, replayed(url4).candidate.operations)

    assert len(plan.routers) == url4.count("_admit:0.0:/ensemble/router/v1/admit?") > 0
