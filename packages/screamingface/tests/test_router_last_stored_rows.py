"""A stored Candidate that ends in a prepared sf.Router reads back with its rows (C15 rule 4g).

FEATURE: prepared read-back of a Router that is the last stage of the root Pipeline. Authoring
refuses such a Router, so each stored url4 is an inline compile with some ADMIT literals replaced.
STORY: as a reader of a saved run, I get the plan and the accounting of the inline twin.
INVARIANT: a row proves only the prepared ADMIT of a Router position, whatever the root kind says.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Callable
from copy import deepcopy
from typing import Any

import _router_envelopes as env
import pytest
import test_router_accounting_prepared_reference_refusals as root
from _router_fixtures import protocol, replayed
from _router_last_fixtures import DRAFT, last_url4
from _router_member_fixtures import DEFINITION, SIBLING, compiled
from _stored_member_fixtures import (
    Row,
    Stored,
    admit_text,
    reference_text,
    row_of,
    stored,
    stored_case,
)
from test_router_stage_stored_rows import (
    ADMIT,
    FIRST,
    READERS,
    RULES,
    SECOND,
    STRAY,
    _beside,
    _refusal,
    _stray,
)
from url4 import build

import screamingface as sf
from screamingface._evaluation.router_member_accounting import candidate_router_plan
from screamingface._evaluation.router_reference import inline_router_url4
from screamingface._evaluation.url4 import _candidate_text, _replayed_url4
from screamingface.case_result import CaseOperation
from screamingface.url4 import _decode_candidate

offline = root.offline
no_io = root.no_io
_BOTH = pytest.mark.parametrize("reader", sorted(READERS))

# The Candidate and its prepared Routers; any other Router of it stays inline.
CASES: dict[str, tuple[str, tuple[str, ...]]] = {
    "draft": ("draft", (FIRST,)),
    "alone": ("alone", (FIRST,)),
    "both": ("two-routers", (FIRST, SECOND)),
    "prepared-then-inline": ("two-routers", (FIRST,)),
    "inline-then-prepared": ("two-routers", (SECOND,)),
    "stage-between": ("stage-between", (FIRST, SECOND)),
    "combined": ("combined", (FIRST,)),
    "subset": ("subset", (FIRST,)),
    "two-votes": ("two-votes", (FIRST, SECOND)),
}
_EACH = pytest.mark.parametrize("case", sorted(CASES))


@functools.cache
def _case(name: str) -> Stored:
    url4, joins = CASES[name]
    return stored(last_url4(url4), joins)


@_EACH
def test_the_public_decoder_reads_a_prepared_last_router_as_its_inline_twin(
    case: str, no_io: None
) -> None:
    value = _case(case)

    decoded = _decode_candidate(value.url4, router_definitions=value.rows)

    twin = _decode_candidate(value.inline)
    assert value.url4 != value.inline
    assert (decoded.topology, decoded.calls) == (twin.topology, twin.calls)


@_EACH
def test_the_replay_keeps_the_stored_router_and_plans_like_the_inline_twin(
    case: str, no_io: None
) -> None:
    value = _case(case)

    back = _replayed_url4(protocol(value.url4), router_definitions=value.rows)

    twin = replayed(value.inline)
    assert _candidate_text(build(back.candidate.url4)) == value.url4
    assert back.candidate.operations == twin.candidate.operations
    assert back.candidate.models == twin.candidate.models
    assert (back.pinned, back.seeded) == (twin.pinned, twin.seeded)


@_EACH
def test_the_accounting_plan_of_a_prepared_last_router_is_the_one_of_its_inline_twin(
    case: str, no_io: None
) -> None:
    value = _case(case)
    operations = replayed(value.inline).candidate.operations

    inline = inline_router_url4("pipeline", value.url4, value.rows)

    assert inline is not None and inline == value.inline
    plan = candidate_router_plan("pipeline", inline, operations)
    assert plan == candidate_router_plan("pipeline", value.inline, operations)
    assert len(plan.routers) == value.inline.count("_admit:0.0:/ensemble/router/v1/admit?")


# --- the calls the last Router never opened ------------------------------------------------------


def _record(url4: str, number: int, name: str) -> CaseOperation:
    """The checked record of the LLM Router ``name`` that opened its first candidate, ``code``."""

    envelope = json.loads(admit_text(url4, f"router_{number}"))
    model = f"{name}/code"
    value = env.decision(
        router=f"router_{number}",
        policy=dict(env.EXACT_ONE),
        evidence={"source": "llm", "labels": ["code"], "unknown": [], "parse": "ok"},
        reason="exact",
        selected=[{"index": 0, "label": "code", "model": model}],
        classifier_call=env.call(f"selector_{number}"),
        branches=[env.branch("candidate", model, 0, "code")],
    )
    checked: dict[str, Any] = deepcopy(value) | {
        "revision": envelope["revision"],
        "revision_scheme": envelope["revision_scheme"],
    }
    return CaseOperation(f"op_router_{number}", "answer", "stop", None, router=checked)


UNOPENED: dict[str, tuple[tuple[tuple[int, str], ...], set[str]]] = {
    "draft": (((1, "first"),), {"op_model_3"}),
    "alone": (((1, "first"),), {"op_model_2"}),
    "two-routers": (((1, "first"), (2, "second")), {"op_model_2", "op_model_4"}),
    "stage-between": (((1, "first"), (2, "second")), {"op_model_2", "op_model_5"}),
}


@pytest.mark.parametrize("name", sorted(UNOPENED))
def test_the_record_of_the_last_router_proves_its_unopened_candidate(name: str) -> None:
    routers, unopened = UNOPENED[name]
    url4 = last_url4(name)
    operations = replayed(url4).candidate.operations
    records = [_record(url4, *item) for item in routers]
    calls = [
        CaseOperation(item.id, "answer", "stop", None)
        for item in operations
        if item.kind != "router" and item.id not in unopened
    ]

    plan = candidate_router_plan("pipeline", url4, operations)

    assert plan.proven_unopened([*calls, *records]) == unopened
    assert plan.proven_unopened(calls) == frozenset()


# --- the rows and the Candidate ------------------------------------------------------------------


def _third(rows: list[Row]) -> Row:
    return {**deepcopy(rows[0]), "binding": "router_3"}


# Each edit of the two right rows, and the rule that refuses it.
ROWS: dict[str, tuple[Callable[[list[Row]], list[Row]], str]] = {
    "none": (lambda rows: [], ADMIT),
    "first-missing": (lambda rows: rows[1:], RULES),
    "last-missing": (lambda rows: rows[:1], RULES),
    "extra": (lambda rows: [*rows, _third(rows)], RULES),
    "exchanged": (
        lambda rows: [{**rows[1], "binding": FIRST}, {**rows[0], "binding": SECOND}],
        ADMIT,
    ),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(ROWS))
def test_the_rows_are_exactly_the_prepared_routers(name: str, reader: str, no_io: None) -> None:
    value = _case("both")
    edit, site = ROWS[name]
    assert READERS[reader](value.url4, value.rows)

    assert _refusal(reader, value.url4, edit(value.rows)) == (DEFINITION, site)


@_BOTH
def test_a_row_for_an_inline_last_router_is_refused(reader: str, no_io: None) -> None:
    value = _case("prepared-then-inline")
    both = [row_of(value.inline, join) for join in (FIRST, SECOND)]

    assert _refusal(reader, value.url4, both) == (DEFINITION, RULES)
    assert inline_router_url4("pipeline", value.url4, both) is None


@_BOTH
@pytest.mark.parametrize("collection", [False, True], ids=["body", "collection"])
def test_a_row_for_an_admit_that_is_no_position_is_refused(
    collection: bool, reader: str, no_io: None
) -> None:
    value = _case("draft")
    literal, row = _stray()
    url4 = _beside(value.url4, STRAY, literal, collection=collection)

    assert _refusal(reader, url4, [*value.rows, row]) == (DEFINITION, RULES)


@_BOTH
@_EACH
def test_with_no_rows_a_prepared_last_router_stays_refused(
    case: str, reader: str, no_io: None
) -> None:
    assert _refusal(reader, _case(case).url4, ()) == (DEFINITION, ADMIT)


# --- the root kind and its Router: one condition alone each time ---------------------------------


def test_a_fusion_under_the_kind_pipeline_proves_nothing(no_io: None) -> None:
    # INVARIANT: the Fusion holds a placed Router with its right row, so only its kind refuses it.
    value = stored_case("one-beside-a-model")

    assert inline_router_url4("fusion", value.url4, value.rows) == value.inline
    assert inline_router_url4("pipeline", value.url4, value.rows) is None


def test_a_pipeline_with_no_router_position_proves_nothing(no_io: None) -> None:
    # INVARIANT: the row is the right one of the only prepared ADMIT, and the root is a Pipeline,
    # so only the missing Router position refuses it.
    plain = compiled(sf.Pipeline([DRAFT, SIBLING]))
    draft = last_url4("draft")
    url4 = _beside(plain, FIRST, reference_text(draft, FIRST))

    assert inline_router_url4("pipeline", url4, [row_of(draft, FIRST)]) is None
