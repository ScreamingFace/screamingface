"""A stored Candidate whose prepared sf.Router decides a generated Gate reads back with its rows.

FEATURE: prepared read-back of a Router before a stage (C15 rule 4g, test-plan row D17). Authoring
refuses such a Router, so each stored url4 is an inline compile with some ADMIT literals replaced.
STORY: as a reader of a saved run, I get the plan and the accounting of the inline twin.
INVARIANT: the rows are held to the whole Candidate before any Router is checked: each prepared
ADMIT has one row, stands once, and is the ADMIT of a Router position. A root sf.Fusion with a
Router member is held to the same.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy

import pytest
import test_router_accounting_prepared_reference_refusals as root
from _router_fixtures import protocol, refusal, replayed
from _router_member_fixtures import BYTES, DEFINITION, Sources, compiled, regex_router, with_top
from _router_stage_fixtures import stage_url4, swapped
from _stored_member_fixtures import (
    Row,
    Stored,
    admit_text,
    reference_text,
    row_of,
    stored,
    stored_case,
)
from url4 import Node, RelExpr, Source, Text, build, expr, iterate, src, text

import screamingface as sf
from screamingface._evaluation.router_member_accounting import candidate_router_plan
from screamingface._evaluation.router_reference import inline_router_url4
from screamingface._evaluation.url4 import _candidate_text, _replayed_url4
from screamingface.url4 import _decode_candidate

offline = root.offline
no_io = root.no_io
_Rows = Sequence[Mapping[str, object]]

READERS: dict[str, Callable[[str, _Rows], object]] = {
    "public": lambda url4, rows: _decode_candidate(url4, router_definitions=rows),
    "replay": lambda url4, rows: _replayed_url4(protocol(url4), router_definitions=rows),
}
_BOTH = pytest.mark.parametrize("reader", sorted(READERS))
RULES = "_router_rules"
ADMIT = "check_router_admit"
FIRST, SECOND, STRAY = "router_1", "router_2", "router_7"

# The Candidate and its prepared Routers; any other Router of it stays inline.
CASES: dict[str, tuple[str, tuple[str, ...]]] = {
    "alone": ("v1", (FIRST,)),
    "after-a-draft": ("v2-named", (FIRST,)),
    "both": ("v3-two-routers", (FIRST, SECOND)),
    "prepared-then-inline": ("v3-two-routers", (FIRST,)),
    "inline-then-prepared": ("v3-two-routers", (SECOND,)),
    "subset": ("v4", (FIRST,)),
    "two-votes": ("v5-two-votes", (FIRST, SECOND)),
    "before-a-gate": ("v7", (FIRST, SECOND)),
}


@functools.cache
def _case(name: str) -> Stored:
    url4, joins = CASES[name]
    return stored(stage_url4(url4), joins)


def _refusal(reader: str, url4: str, rows: _Rows) -> tuple[str, str]:
    return refusal(lambda value: READERS[reader](value, rows), url4)


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_public_decoder_reads_prepared_decisions_as_their_inline_twin(
    case: str, no_io: None
) -> None:
    value = _case(case)

    decoded = _decode_candidate(value.url4, router_definitions=value.rows)

    twin = _decode_candidate(value.inline)
    assert value.url4 != value.inline
    assert (decoded.topology, decoded.calls) == (twin.topology, twin.calls)


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_replay_keeps_the_stored_decisions_and_plans_like_the_inline_twin(
    case: str, no_io: None
) -> None:
    value = _case(case)

    back = _replayed_url4(protocol(value.url4), router_definitions=value.rows)

    twin = replayed(value.inline)
    assert _candidate_text(build(back.candidate.url4)) == value.url4
    assert back.candidate.operations == twin.candidate.operations
    assert back.candidate.models == twin.candidate.models
    assert (back.pinned, back.seeded) == (twin.pinned, twin.seeded)


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_accounting_of_a_prepared_decision_is_the_one_of_its_inline_twin(
    case: str, no_io: None
) -> None:
    value = _case(case)
    operations = replayed(value.inline).candidate.operations

    inline = inline_router_url4("pipeline", value.url4, value.rows)

    assert inline is not None and inline == value.inline
    plan = candidate_router_plan("pipeline", inline, operations)
    assert plan == candidate_router_plan("pipeline", value.inline, operations)
    assert len(plan.routers) == value.inline.count("_admit:0.0:/ensemble/router/v1/admit?")


# --- the rows and the Candidate ------------------------------------------------------------------


def _exchanged(rows: list[Row]) -> list[Row]:
    first, second = rows
    return [{**second, "binding": FIRST}, {**first, "binding": SECOND}]


def _third(rows: list[Row]) -> Row:
    return {**deepcopy(rows[0]), "binding": "router_3"}


# Each edit of the two right rows, and the rule that refuses it.
ROWS: dict[str, tuple[Callable[[list[Row]], list[Row]], str]] = {
    "none": (lambda rows: [], ADMIT),
    "first-missing": (lambda rows: rows[1:], RULES),
    "second-missing": (lambda rows: rows[:1], RULES),
    "extra": (lambda rows: [*rows, _third(rows)], RULES),
    "another-binding": (lambda rows: [rows[0], _third(rows)], RULES),
    "repeated": (lambda rows: [rows[0], rows[0], rows[1]], RULES),
    "reordered": (lambda rows: rows[::-1], RULES),
    "malformed": (lambda rows: [{"binding": FIRST}, rows[1]], RULES),
    # WHY this site: both bindings are right, so only each ADMIT's own row refuses it.
    "exchanged": (_exchanged, ADMIT),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(ROWS))
def test_the_rows_are_exactly_the_prepared_decisions(name: str, reader: str, no_io: None) -> None:
    value = _case("both")
    edit, site = ROWS[name]
    assert READERS[reader](value.url4, value.rows)

    assert _refusal(reader, value.url4, edit(value.rows)) == (DEFINITION, site)


@_BOTH
@pytest.mark.parametrize("case", ["prepared-then-inline", "inline-then-prepared"])
def test_a_row_for_an_inline_decision_is_refused(case: str, reader: str, no_io: None) -> None:
    value = _case(case)
    both = [row_of(value.inline, join) for join in (FIRST, SECOND)]

    assert _refusal(reader, value.url4, both) == (DEFINITION, RULES)
    assert inline_router_url4("pipeline", value.url4, both) is None


@_BOTH
def test_rows_for_a_pipeline_with_no_router_are_refused(reader: str, no_io: None) -> None:
    url4 = compiled(sf.Pipeline(["acme/a", "acme/b"]))
    assert READERS[reader](url4, ())

    assert _refusal(reader, url4, _case("alone").rows) == (DEFINITION, RULES)
    assert inline_router_url4("pipeline", url4, _case("alone").rows) is None


@_BOTH
def test_a_stale_digest_and_an_edited_name_are_refused(reader: str, no_io: None) -> None:
    value = _case("both")
    digest = reference_text(value.inline, SECOND).split('"sha256":"')[1][:64]

    stale = swapped(value.url4, digest, "0" * 64)
    # Both unnamed chains: the Candidate's and the one in the `then` of its generated Gate.
    chain = '"name":"gate","named":false'
    renamed = swapped(value.url4, chain, chain.replace("gate", "other"), count=2)

    assert _refusal(reader, stale, value.rows) == (DEFINITION, ADMIT)
    assert _refusal(reader, renamed, value.rows) == (BYTES, "_require_recompiles")


# --- a prepared ADMIT that is no Router position -------------------------------------------------


def _iterate(admit: Node, collection: bool) -> Node:
    """``admit`` as the collection of an ``iterate``, or in the body of one."""

    if collection:
        rows, body = expr(admit, intent=text("$stray")), src(text("x"), name="one")
        return src(iterate(rows, body=[body], intent=text("$one")), name="extra", weight=0.0)
    loop = iterate("$input", body=[admit], intent=text("$stray"))
    return src(loop, name="extra", weight=0.0)


def _beside(url4: str, join: str, literal: str, *, collection: bool = False) -> str:
    """``url4`` with one more source that holds an ADMIT of ``join`` in an ``iterate``."""

    call = RelExpr(
        path="/ensemble/router/v1/admit",
        context="fixed",
        intent=Text(literal),
        params=(("binding", join),),
    )
    extra = _iterate(src(call, name="stray", weight=0.0), collection)
    assert isinstance(extra, Source)

    def edit(sources: Sources) -> Sources:
        return [extra, *sources]

    return with_top(url4, edit)


def _stray() -> tuple[str, Row]:
    """A reference and its valid row for a Router that no node of the Candidate names."""

    url4 = compiled(regex_router("stray")).replace(FIRST, STRAY)
    return reference_text(url4, STRAY), row_of(url4, STRAY)


ROOTS: dict[str, Callable[[], Stored]] = {
    "pipeline": lambda: _case("alone"),
    "fusion": lambda: stored_case("one-beside-a-model"),
}
_ROOTS = pytest.mark.parametrize("kind", sorted(ROOTS))
_PLACE = pytest.mark.parametrize("collection", [False, True], ids=["body", "collection"])


@_BOTH
@_ROOTS
@_PLACE
def test_a_row_for_an_admit_that_is_no_position_is_refused(
    kind: str, collection: bool, reader: str, no_io: None
) -> None:
    value = ROOTS[kind]()
    literal, row = _stray()
    with_own = _beside(value.url4, STRAY, literal, collection=collection)
    alone = _beside(value.inline, STRAY, literal, collection=collection)

    # INVARIANT: the bindings of the rows and of the ADMITs are equal in both, so only the
    # positions tell that this row proves no Router.
    assert _refusal(reader, with_own, [*value.rows, row]) == (DEFINITION, RULES)
    assert _refusal(reader, alone, [row]) == (DEFINITION, RULES)


@_BOTH
@_ROOTS
@_PLACE
def test_two_prepared_admits_of_one_binding_are_refused(
    kind: str, collection: bool, reader: str, no_io: None
) -> None:
    value = ROOTS[kind]()
    twice = _beside(value.url4, FIRST, admit_text(value.url4, FIRST), collection=collection)

    assert _refusal(reader, twice, value.rows) == (DEFINITION, RULES)
    assert inline_router_url4(kind, twice, value.rows) is None


@_BOTH
@_ROOTS
def test_a_prepared_admit_in_an_iterate_never_stands_for_the_position(
    kind: str, reader: str, no_io: None
) -> None:
    # The Router's own ADMIT is inline; the one prepared ADMIT of its binding is no position.
    value = ROOTS[kind]()
    moved = _beside(value.inline, FIRST, reference_text(value.inline, FIRST))

    assert _refusal(reader, moved, value.rows)[0] == DEFINITION


@_BOTH
@pytest.mark.parametrize("case", sorted(CASES))
def test_with_no_rows_a_prepared_decision_stays_refused(
    case: str, reader: str, no_io: None
) -> None:
    assert _refusal(reader, _case(case).url4, ()) == (DEFINITION, ADMIT)
