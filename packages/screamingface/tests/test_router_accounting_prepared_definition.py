"""A saved prepared Router result accounts from its retained definition on both readers.

FEATURE: Router accounting from the retained Router definition (contracts C2, C3, C14, C15). A
prepared Router's ADMIT holds the literal ``screamingface.router-spec-ref.v1`` envelope: the same
binding, ``calls`` and recomputed revision as the inline envelope, with a reference to the
canonical definition ``D`` in place of ``D``. Its v2 result keeps ``D`` as one canonical
``router_definitions`` row for that binding.
STORY: as a reader of a saved prepared Router run, I see the accounting the same compiled inline
Router gives: the measured selected member, the selected member without retained accounting as
unknown, and no row for the member the Router never opened.
INVARIANT: reading a stored result never opens a connection, fetches the referenced source, reads
a frozen copy or reruns classification; ``D`` comes from the retained row.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, NamedTuple

import _router_envelopes as env
import pytest
import test_router_accounting_retained_definition as retained
from test_router_accounting_selection import GENERAL, _result, _subset

from screamingface._evaluation.model import Candidate, _compiled_candidate
from screamingface._results.accounting import saved_accounting_context
from screamingface._ui.accounting_view import case_accounting
from screamingface.report import CandidateResult

_BINDING = "router_1"
_REF_SCHEMA = "screamingface.router-spec-ref.v1"
_REF_KEYS = {"schema", "router", "revision", "revision_scheme", "calls", "definition_ref"}
_SCHEME = "router-definition-v1"
# WHY the S1 guard: both proofs refuse and record I/O the same way (pytest registers the alias).
offline = retained.offline


class _Prepared(NamedTuple):
    candidate: Candidate
    inline_envelope: dict[str, Any]
    envelope: dict[str, Any]
    row: dict[str, Any]


def _canonical(value: object) -> bytes:
    """C3 canonical JSON, written from the contract text rather than from the SDK helper."""

    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode()


def _digest(value: object) -> str:
    return "sha256:" + hashlib.sha256(_canonical(value)).hexdigest()


def _thaw(value: object) -> object:
    """Plain JSON values from a reader's frozen mappings and tuples, for an equality check."""

    if isinstance(value, Mapping):
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, tuple | list):
        return [_thaw(item) for item in value]
    return value


def _admit_text(url4: str) -> str:
    """The ADMIT intent: the quoted literal after the ``router_1_admit`` call's ``!``."""

    start = url4.index(f"({_BINDING}_admit:")
    begin = url4.index("!'", start) + 2
    return url4[begin : url4.index("'", begin)]


def _prepared(inline: Candidate) -> _Prepared:
    """The same compiled case with a prepared ADMIT, and the canonical retained row for its D."""

    text = _admit_text(inline.url4)
    inline_envelope = json.loads(text)
    literal = {key: value for key, value in inline_envelope.items() if key != "definition"}
    definition = inline_envelope["definition"]
    reference = {"contract": "router-input-ref-v1", "kind": "definition", "sha256": ""}
    # WHY C14: the reference digest covers the canonical bytes of D alone, not C3's preimage.
    reference["sha256"] = _digest(definition)
    envelope = {**literal, "schema": _REF_SCHEMA, "definition_ref": reference}
    prepared = json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    # INVARIANT: url4 carries the literal verbatim, so it holds no quote, `$` or DEL to escape.
    assert not {"'", "$", "\x7f"} & set(prepared)
    assert inline.url4.count(f"!'{text}'") == 1
    url4 = inline.url4.replace(f"!'{text}'", f"!'{prepared}'")
    candidate = _compiled_candidate(
        name=inline.name,
        kind=inline.kind,
        models=inline.models,
        url4=url4,
        operations=inline.operations,
        members=inline.members,
        parameter_assignments=inline.parameter_assignments,
    )
    revision = _digest({"scheme": _SCHEME, "definition": definition})
    row = {"binding": literal["router"], "revision": revision, "definition": definition}
    return _Prepared(candidate, inline_envelope, envelope, row)


def _read(
    lane: str, directory: Path, candidate: Candidate, body: dict[str, Any]
) -> CandidateResult:
    directory.mkdir()
    if lane == "inline":
        return retained._inline(candidate, body)
    return retained._cold(directory, candidate, body)


@pytest.fixture
def no_io(offline: list[tuple[object, ...]]) -> Iterator[None]:
    yield
    # WHY at teardown: a failing assertion in the test still proves the read opened nothing.
    assert offline == [], "reading a stored prepared Router result opened a connection"


def _check_reference(prepared: _Prepared, inline: Candidate) -> None:
    """C2 as decided: the exact keys, the literal binding and Calls, a revision that recomputes
    from D, and a reference digest distinct from that revision."""

    envelope, row = prepared.envelope, prepared.row
    assert set(envelope) == _REF_KEYS
    assert (envelope["router"], envelope["calls"]) == (
        _BINDING,
        prepared.inline_envelope["calls"],
    )
    assert envelope["revision"] == row["revision"] == prepared.inline_envelope["revision"]
    assert envelope["revision_scheme"] == _SCHEME
    assert envelope["definition_ref"]["sha256"] != row["revision"]
    assert prepared.candidate.url4 != inline.url4


def _check_accounting(result: CandidateResult) -> None:
    """S1's expected accounting: measured, unknown, and no row for the unopened member."""

    view = result.accounting
    assert [item.operation_id for item in view.rows if item.stage == "generation"] == [
        "op_model_1",
        "op_model_2",
    ]
    measured = view.by_operation[("generation", "op_model_1")]
    unknown = view.by_operation[("generation", "op_model_2")]
    assert (measured.calls, measured.usage.input_tokens) == (1, 10)
    assert (unknown.calls, unknown.usage.cost_usd) == (None, None)
    assert view.by_stage["generation"].calls is None
    assert "op_model_3" not in {item.operation_id for item in view.rows}
    assert GENERAL not in view.by_model
    html = case_accounting(result)[result.cases[0].case_id]
    assert env.CODE in html and GENERAL not in html


@pytest.mark.parametrize("variant", ["unmeasured", "failed"])
@pytest.mark.parametrize("lane", ["inline", "cold"])
def test_a_prepared_router_accounts_from_its_retained_definition(
    lane: str, variant: str, tmp_path: Path, no_io: None
) -> None:
    record, operations = retained._variant(variant)
    inline = retained._candidate()
    prepared = _prepared(inline)
    _check_reference(prepared, inline)
    source = _result(_subset("vote"), record, operations)
    # WHY: the stamped record names the binding and revision the reference keeps literal.
    assert source.url4 == inline.url4
    body = retained._body(source)
    body["router_definitions"] = [prepared.row]

    result = _read(lane, tmp_path / "prepared", prepared.candidate, body)

    # The reader keeps the prepared url4 and the retained D, as stored.
    assert result.url4 == prepared.candidate.url4
    assert [_thaw(item) for item in result.router_definitions] == [prepared.row]
    _check_accounting(result)
    # The same views S1 proves for the inline Router of this compiled case, on this lane.
    expected = _read(lane, tmp_path / "inline", inline, retained._body(source))
    assert result.accounting.rows == expected.accounting.rows
    assert saved_accounting_context(result) == saved_accounting_context(expected)
    assert case_accounting(result) == case_accounting(expected)
