"""A stored Fusion with prepared sf.Router members decodes and replays with its rows (C15 4b, 6).

FEATURE: prepared-in-Fusion read-back. The rows are held to the whole Candidate once, and each
prepared ADMIT is then proved by the row of its own binding.
STORY: as a reader of a saved run, I get the Recipe and the replay plan of the inline twin, for one
or more prepared members, beside inline ones or not.
INVARIANT: a missing, extra or exchanged row proves nothing, and with no rows both readers still
refuse every prepared member. Reading opens no connection.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import replace
from typing import Any

import pytest
import test_router_accounting_prepared_reference_refusals as root
from _router_fixtures import protocol, refusal, replayed
from _router_member_fixtures import (
    BYTES,
    DEFINITION,
    Sources,
    compiled,
    two_routers,
    with_panel,
)
from _stored_member_fixtures import (
    CASES,
    Row,
    Stored,
    admit_text,
    plain_fusion,
    reference_text,
    row_of,
    stored,
    stored_case,
    with_admit,
)
from url4 import build

from screamingface._evaluation.url4 import _candidate_text, _replayed_url4
from screamingface.url4 import _decode_candidate

# WHY the aliases: the merged guard refuses and records I/O; `no_io` asks for `offline`.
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


def _refusal(reader: str, url4: str, rows: _Rows) -> tuple[str, str]:
    return refusal(lambda value: READERS[reader](value, rows), url4)


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_public_decoder_reads_prepared_members_as_their_inline_twin(
    case: str, no_io: None
) -> None:
    value = stored_case(case)

    decoded = _decode_candidate(value.url4, router_definitions=value.rows)

    twin = _decode_candidate(value.inline)
    assert value.url4 != value.inline
    assert (decoded.topology, decoded.calls) == (twin.topology, twin.calls)


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_replay_keeps_the_stored_members_and_plans_like_the_inline_twin(
    case: str, no_io: None
) -> None:
    value = stored_case(case)

    back = _replayed_url4(protocol(value.url4), router_definitions=value.rows)

    twin = replayed(value.inline)
    # INVARIANT: the inline R proves the plan; it never rewrites a stored reference.
    assert _candidate_text(build(back.candidate.url4)) == value.url4
    assert back.candidate.operations == twin.candidate.operations
    assert back.candidate.models == twin.candidate.models
    assert back.candidate.members == twin.candidate.members
    assert (back.pinned, back.seeded) == (twin.pinned, twin.seeded)


def test_the_rows_of_eleven_members_are_sorted_as_strings() -> None:
    bindings = [row["binding"] for row in stored_case("eleven").rows]

    assert bindings[:4] == ["router_1", "router_10", "router_11", "router_2"]


# --- the binding set of the whole Candidate -------------------------------------------------------


def _exchanged(rows: list[Row]) -> list[Row]:
    first, second = rows
    return [{**second, "binding": first["binding"]}, {**first, "binding": second["binding"]}]


def _third(rows: list[Row]) -> Row:
    return {**deepcopy(rows[0]), "binding": "router_3"}


# Each edit of the two right rows, and the rule that refuses it.
ROWS: dict[str, tuple[Callable[[list[Row]], list[Row]], str]] = {
    "none": (lambda rows: [], ADMIT),
    "first-missing": (lambda rows: rows[1:], RULES),
    "second-missing": (lambda rows: rows[:1], RULES),
    "extra": (lambda rows: [*rows, _third(rows)], RULES),
    "another-binding": (lambda rows: [rows[0], _third(rows)], RULES),
    "reordered": (lambda rows: rows[::-1], RULES),
    "repeated": (lambda rows: [rows[0], rows[0], rows[1]], RULES),
    "malformed": (lambda rows: [{"binding": "router_1"}, rows[1]], RULES),
    # WHY this site: both bindings are right, so only each slot's own row can refuse these two.
    "exchanged": (_exchanged, ADMIT),
    "first-definition-twice": (
        lambda rows: [rows[0], {**rows[0], "binding": "router_2"}],
        ADMIT,
    ),
}


@_BOTH
@pytest.mark.parametrize("name", sorted(ROWS))
def test_the_rows_are_exactly_the_prepared_members(name: str, reader: str, no_io: None) -> None:
    value = stored_case("both")
    edit, site = ROWS[name]
    assert READERS[reader](value.url4, value.rows) is not None

    assert _refusal(reader, value.url4, edit(value.rows)) == (DEFINITION, site)


@_BOTH
@pytest.mark.parametrize("prepared", ["router_1", "router_2"])
def test_a_row_for_the_inline_member_is_refused(prepared: str, reader: str, no_io: None) -> None:
    value = stored(compiled(two_routers()), [prepared])
    both = [row_of(value.inline, join) for join in ("router_1", "router_2")]
    other = [row for row in both if row["binding"] != prepared]

    assert READERS[reader](value.url4, value.rows) is not None
    assert _refusal(reader, value.url4, both) == (DEFINITION, RULES)
    assert _refusal(reader, value.url4, other) == (DEFINITION, RULES)


@_BOTH
def test_rows_for_a_fusion_with_no_router_member_are_refused(reader: str, no_io: None) -> None:
    url4 = plain_fusion()
    rows = stored_case("one-beside-a-model").rows
    assert READERS[reader](url4, ()) is not None

    assert _refusal(reader, url4, rows) == (DEFINITION, RULES)


# --- each member's own reference ------------------------------------------------------------------


def _stale(value: Stored) -> str:
    literal: dict[str, Any] = json.loads(reference_text(value.inline, "router_2"))
    literal["definition_ref"]["sha256"] = "0" * 64
    return with_admit(value.url4, "router_2", root._carrier(literal))


def _spaced(value: Stored) -> str:
    literal = json.loads(reference_text(value.inline, "router_2"))
    return with_admit(value.url4, "router_2", json.dumps(literal, sort_keys=True))


def _first_twice(value: Stored) -> str:
    # WHY through a marker: a literal is replaced only where it occurs once.
    marked = with_admit(value.url4, "router_2", "{}")
    return with_admit(marked, "router_2", admit_text(value.url4, "router_1"))


def _slots_exchanged(value: Stored) -> str:
    first, second = (admit_text(value.url4, join) for join in ("router_1", "router_2"))
    marked = with_admit(value.url4, "router_1", "{}")
    return with_admit(with_admit(marked, "router_2", first), "router_1", second)


TAMPERED: dict[str, Callable[[Stored], str]] = {
    "stale-digest": _stale,
    "other-bytes": _spaced,
    "one-reference-twice": _first_twice,
    "references-exchanged": _slots_exchanged,
}


@_BOTH
@pytest.mark.parametrize("name", sorted(TAMPERED))
def test_a_tampered_member_reference_is_refused(name: str, reader: str, no_io: None) -> None:
    value = stored_case("both")

    assert _refusal(reader, TAMPERED[name](value), value.rows) == (DEFINITION, ADMIT)


@_BOTH
@pytest.mark.parametrize("case", ["both", "prepared-then-inline", "inline-then-prepared"])
def test_the_whole_stored_fusion_still_recompiles_to_its_bytes(
    case: str, reader: str, no_io: None
) -> None:
    # Rule 6: the rows prove every ADMIT here, and only the marks of the second slot are gone.
    value = stored_case(case)

    def unmarked(slots: Sources) -> Sources:
        return [slots[0], replace(slots[1], annotations=(), expand=False)]

    changed = with_panel(value.url4, unmarked)

    assert changed != value.url4
    assert _refusal(reader, changed, value.rows) == (BYTES, "_require_recompiles")
