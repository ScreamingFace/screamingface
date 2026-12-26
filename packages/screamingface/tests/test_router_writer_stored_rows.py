"""A stored Fusion that a prepared sf.Router writes reads back with its row (C15 rule 4g).

FEATURE: prepared read-back of a Router that writes the root Fusion. Authoring refuses such a
Router, so each stored url4 is an inline compile with its ADMIT literal replaced.
STORY: as a reader of a saved run, I get the plan and the accounting of the inline twin.
INVARIANT: a row proves only the prepared ADMIT of a Router position, whatever the root kind says.
"""

from __future__ import annotations

import functools
import json
from copy import deepcopy
from typing import Any

import _router_envelopes as env
import pytest
import test_router_accounting_prepared_reference_refusals as root
from _router_fixtures import protocol, replayed
from _router_member_fixtures import DEFINITION, compiled, fusion
from _router_writer_fixtures import PAIR, writer_url4
from _stored_member_fixtures import Stored, admit_text, reference_text, row_of, stored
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

from screamingface._evaluation.router_member_accounting import candidate_router_plan
from screamingface._evaluation.router_reference import inline_router_url4
from screamingface._evaluation.url4 import _candidate_text, _replayed_url4
from screamingface.case_result import CaseOperation
from screamingface.url4 import _decode_candidate

offline = root.offline
no_io = root.no_io
_BOTH = pytest.mark.parametrize("reader", sorted(READERS))
_EACH = pytest.mark.parametrize("case", ["llm", "default", "scoring", "subset", "vote", "quorum"])


@functools.cache
def _case(name: str) -> Stored:
    return stored(writer_url4(name), (FIRST,))


@_EACH
def test_the_public_decoder_reads_a_prepared_writer_as_its_inline_twin(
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
def test_the_accounting_plan_of_a_prepared_writer_is_the_one_of_its_inline_twin(
    case: str, no_io: None
) -> None:
    value = _case(case)
    operations = replayed(value.inline).candidate.operations

    inline = inline_router_url4("fusion", value.url4, value.rows)

    assert inline is not None and inline == value.inline
    plan = candidate_router_plan("fusion", inline, operations)
    assert plan == candidate_router_plan("fusion", value.inline, operations)
    assert len(plan.routers) == 1


# --- the calls the Router never opened -----------------------------------------------------------


def _record(url4: str) -> CaseOperation:
    """The checked record of the LLM Router that opened its first candidate, ``code``."""

    envelope = json.loads(admit_text(url4, FIRST))
    value = env.decision(
        router=FIRST,
        policy=dict(env.EXACT_ONE),
        evidence={"source": "llm", "labels": ["code"], "unknown": [], "parse": "ok"},
        reason="exact",
        selected=[{"index": 0, "label": "code", "model": "first/code"}],
        classifier_call=env.call("selector_1"),
        branches=[env.branch("candidate", "first/code", 0, "code")],
    )
    checked: dict[str, Any] = deepcopy(value) | {
        "revision": envelope["revision"],
        "revision_scheme": envelope["revision_scheme"],
    }
    return CaseOperation("op_router_1", "answer", "stop", None, router=checked)


def test_the_record_of_the_writer_proves_its_unopened_candidate() -> None:
    url4 = writer_url4("llm")
    operations = replayed(url4).candidate.operations
    unopened = {"op_model_4"}
    calls = [
        CaseOperation(item.id, "answer", "stop", None)
        for item in operations
        if item.kind != "router" and item.id not in unopened
    ]

    plan = candidate_router_plan("fusion", url4, operations)

    assert plan.proven_unopened([*calls, _record(url4)]) == unopened
    assert plan.proven_unopened(calls) == frozenset()


# --- the rows and the Candidate ------------------------------------------------------------------


@_BOTH
@_EACH
def test_with_no_rows_a_prepared_writer_stays_refused(case: str, reader: str, no_io: None) -> None:
    assert _refusal(reader, _case(case).url4, ()) == (DEFINITION, ADMIT)


@_BOTH
def test_one_more_row_is_refused(reader: str, no_io: None) -> None:
    value = _case("llm")
    extra = {**deepcopy(value.rows[0]), "binding": SECOND}
    assert READERS[reader](value.url4, value.rows)

    assert _refusal(reader, value.url4, [*value.rows, extra]) == (DEFINITION, RULES)


@_BOTH
def test_the_row_of_another_router_is_refused(reader: str, no_io: None) -> None:
    value, other = _case("llm"), _case("scoring")

    assert _refusal(reader, value.url4, other.rows) == (DEFINITION, ADMIT)


@_BOTH
def test_a_row_for_an_inline_writer_is_refused(reader: str, no_io: None) -> None:
    value = _case("llm")

    assert _refusal(reader, value.inline, value.rows) == (DEFINITION, RULES)
    assert inline_router_url4("fusion", value.inline, value.rows) is None


@_BOTH
@pytest.mark.parametrize("collection", [False, True], ids=["body", "collection"])
def test_a_row_for_an_admit_that_is_no_position_is_refused(
    collection: bool, reader: str, no_io: None
) -> None:
    value = _case("llm")
    literal, row = _stray()
    url4 = _beside(value.url4, STRAY, literal, collection=collection)

    assert _refusal(reader, url4, [*value.rows, row]) == (DEFINITION, RULES)


# --- the root kind and its Router: one condition alone each time ---------------------------------


@pytest.mark.parametrize("kind", ["pipeline", "gate", "router"])
def test_another_root_kind_proves_nothing(kind: str, no_io: None) -> None:
    value = _case("llm")

    assert inline_router_url4("fusion", value.url4, value.rows) == value.inline
    assert inline_router_url4(kind, value.url4, value.rows) is None


def test_a_fusion_with_no_router_position_proves_nothing(no_io: None) -> None:
    # INVARIANT: the row is the right one of the only prepared ADMIT, and the root is a Fusion,
    # so only the missing Router position refuses it.
    plain = compiled(fusion([*PAIR]))
    written = writer_url4("llm")
    url4 = _beside(plain, FIRST, reference_text(written, FIRST))

    assert inline_router_url4("fusion", url4, [row_of(written, FIRST)]) is None
