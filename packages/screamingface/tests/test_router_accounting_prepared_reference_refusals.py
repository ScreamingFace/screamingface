"""A prepared Router reference must prove its stored row before accounting omits a member.

FEATURE: Router accounting from the retained Router definition (contracts C2, C3, C14, C15, C16).
A prepared Router's ADMIT holds the literal ``screamingface.router-spec-ref.v1`` intent, and its
``D`` is the stored ``router_definitions`` row for that binding. Accounting reads the Router plan
from the inline envelope ``R`` rebuilt from that ``D``, through the unchanged inline checks.
STORY: as a reader of a saved prepared Router run, I see an unopened member omitted only when the
stored row and the literal reference prove the same Router as its inline twin; otherwise every
member keeps its row, and an unmeasured one stays unknown.
INVARIANT: a refused proof gives no Router plan, never a disabled view or a raised read (#2373),
and a malformed stored body stays the reader's refusal. Reading opens no connection.
"""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any, NamedTuple

import _router_envelopes as env
import pytest
import test_router_accounting_prepared_definition as prepared
import test_router_accounting_retained_definition as retained
from test_router_accounting_selection import GENERAL, _result
from test_router_subset_vote_metadata import PINS
from url4 import Binding, Expression, Node, RelExpr, Source, Text, build, expr, render, src, walk

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.capability_requirements import check_chat_placement
from screamingface._evaluation.model import Candidate, _compiled_candidate
from screamingface._evaluation.router_ir import ADMIT_ROUTE
from screamingface._results.accounting import saved_accounting_context
from screamingface._surface.rebuild import rebuild
from screamingface._ui.accounting_view import case_accounting
from screamingface.errors import ExecutionError, PlanningError
from screamingface.report import CandidateResult
from screamingface.url4 import _decode_candidate

_REF = "screamingface.router-spec-ref.v1"
_MAX_R = 65_536
_OPENED = ["op_model_1", "op_model_2"]
_FALLBACK = [*_OPENED, "op_model_3"]
# WHY the aliases: S1's guard and S3's teardown check refuse and record I/O the same way.
offline = retained.offline
no_io = prepared.no_io


class _Case(NamedTuple):
    inline: Candidate
    envelope: dict[str, Any]
    source: CandidateResult


def _router(prompt: str | None = None) -> sf.Router:
    """S1's select-all Vote Router; ``prompt`` goes to the never-opened ``general`` member."""

    general: Any = GENERAL if prompt is None else sf.Model(GENERAL, prompt=prompt)
    return sf.Router(
        classifier=sf.LLMClassifier(env.CLASSIFIER, labels=["code", "math", "general"], multi=True),
        policy=sf.RoutingPolicy(match="exact"),
        select="all",
        candidates={
            "code": {"model": env.CODE},
            "math": {"model": env.MATH},
            "general": {"model": general},
        },
        synthesizer=sf.Vote(),
        quorum=1,
    )


def _admit(url4: str) -> RelExpr:
    admits = [
        node for node in walk(build(url4)) if isinstance(node, RelExpr) and node.path == ADMIT_ROUTE
    ]
    assert len(admits) == 1 and isinstance(admits[0].intent, Text)
    return admits[0]


def _with_literal(node: Node, text: str) -> Node:
    """``node`` as parsed, with the one ADMIT intent replaced by ``text``."""

    result = node
    if isinstance(node, RelExpr) and node.path == ADMIT_ROUTE:
        result = replace(node, intent=Text(text))
    elif isinstance(node, Source | Binding):
        result = replace(node, value=_with_literal(node.value, text))
    elif isinstance(node, Expression):
        result = replace(node, sources=tuple(_with_literal(item, text) for item in node.sources))
    return result


def _case(router: sf.Router) -> _Case:
    compiled = compile_candidate(router, operators=PINS)
    inline = _compiled_candidate(
        name="triage",
        kind=compiled.kind,
        models=compiled.models,
        url4=compiled.url4,
        operations=compiled.operations,
        members=compiled.members,
        parameter_assignments=compiled.parameter_assignments,
    )
    record, operations = retained._variant("unmeasured")
    source = _result(router, record, operations)
    assert source.url4 == inline.url4
    intent = _admit(inline.url4).intent
    assert isinstance(intent, Text)
    return _Case(inline, json.loads(intent.value), source)


def _carrier(value: object) -> str:
    """C3's transport form, from the contract text: what the inline carrier writes for an intent."""

    text = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return text.replace("$", "\\u0024").replace("\x7f", "\\u007f")


def _reference(envelope: dict[str, Any]) -> dict[str, Any]:
    """C2's six-key reference to ``envelope``'s D: the digest of D's canonical C3 bytes."""

    literal = {key: value for key, value in envelope.items() if key != "definition"}
    digest = prepared._digest(envelope["definition"])
    reference = {"contract": "router-input-ref-v1", "kind": "definition", "sha256": digest}
    return {**literal, "schema": _REF, "definition_ref": reference}


def _row(definition: object, binding: str = "router_1") -> dict[str, Any]:
    revision = prepared._digest({"scheme": "router-definition-v1", "definition": definition})
    return {"binding": binding, "revision": revision, "definition": definition}


def _read(
    case: _Case,
    text: str | None,
    rows: list[dict[str, Any]],
    *,
    revision: str | None = None,
    lane: str = "inline",
    directory: Path | None = None,
    url4: str | None = None,
) -> CandidateResult:
    """Read the saved result whose ADMIT literal is ``text`` (``None``: the inline twin).

    ``url4``, when given, is the saved Candidate text as is (``text`` unused).
    """

    if url4 is None:
        url4 = (
            case.inline.url4
            if text is None
            else render(_with_literal(build(case.inline.url4), text))
        )
    candidate = _compiled_candidate(
        name=case.inline.name,
        kind=case.inline.kind,
        models=case.inline.models,
        url4=url4,
        operations=case.inline.operations,
        members=case.inline.members,
        parameter_assignments=case.inline.parameter_assignments,
    )
    body = retained._body(case.source)
    if rows:
        body["router_definitions"] = rows
    for operation in body["cases"][0]["operations"]:
        if revision is not None and operation.get("router"):
            # WHY: the record names its row's revision, or the reader refuses the body first.
            operation["router"]["revision"] = revision
    if lane == "inline":
        return retained._inline(candidate, body)
    assert directory is not None
    directory.mkdir()
    return retained._cold(directory, candidate, body)


def _generation(result: CandidateResult) -> list[str]:
    return [row.operation_id for row in result.accounting.rows if row.stage == "generation"]


def _assert_fallback(result: CandidateResult) -> None:
    """No plan proves a member unopened: each keeps its row, and the unmeasured one is unknown."""

    view = result.accounting
    assert view.consistent
    assert _generation(result) == _FALLBACK
    unopened = view.by_operation[("generation", "op_model_3")]
    assert (unopened.calls, unopened.usage.cost_usd) == (None, None)


def _assert_twin(result: CandidateResult, expected: CandidateResult) -> None:
    assert _generation(result) == _OPENED
    assert result.accounting.rows == expected.accounting.rows
    assert saved_accounting_context(result) == saved_accounting_context(expected)
    assert case_accounting(result) == case_accounting(expected)


@pytest.mark.parametrize("lane", ["inline", "cold"])
def test_a_reference_to_escaped_text_accounts_like_its_inline_twin(
    lane: str, tmp_path: Path, no_io: None
) -> None:
    case = _case(_router("R\u00e9ponds \u00e0 l'\u00e9t\u00e9 : co\u00fbte $5"))
    definition = case.envelope["definition"]
    # WHY this D: the carrier escapes `$` and keeps the accents; the digest's C3 bytes do the
    # opposite.
    assert "\\u0024" in _carrier(case.envelope) and "$" in json.dumps(definition)
    text = _carrier(_reference(case.envelope))

    result = _read(case, text, [_row(definition)], lane=lane, directory=tmp_path / "prepared")

    _assert_twin(result, _read(case, None, [], lane=lane, directory=tmp_path / "inline"))


@pytest.mark.parametrize("over", [0, 1])
def test_the_rebuilt_envelope_is_bounded_by_its_exact_bytes(over: int, no_io: None) -> None:
    probe = _case(_router("x")).envelope
    case = _case(_router("x" * (1 + _MAX_R - len(_carrier(probe).encode()))))
    assert len(_carrier(case.envelope).encode()) == _MAX_R
    envelope = deepcopy(case.envelope)
    envelope["definition"]["candidates"][2]["model"]["prompt"] += "x" * over
    row = _row(envelope["definition"])
    envelope["revision"] = row["revision"]
    # WHY: D stays within its own canonical bound; only R, with its wrapper, crosses C16's.
    assert len(prepared._canonical(envelope["definition"])) < _MAX_R
    assert len(_carrier(envelope).encode()) == _MAX_R + over

    result = _read(case, _carrier(_reference(envelope)), [row], revision=row["revision"])

    if over:
        _assert_fallback(result)
    else:
        _assert_twin(result, _read(case, None, []))


@pytest.mark.parametrize("stored", ["bare", "inline_admit", "extra", "wrong_binding"])
def test_stored_rows_name_exactly_the_prepared_admits(stored: str, no_io: None) -> None:
    case = _case(_router())
    definition = case.envelope["definition"]
    text = None if stored == "inline_admit" else _carrier(_reference(case.envelope))
    rows = {
        "bare": [],
        "inline_admit": [_row(definition)],
        "extra": [_row(definition), _row(definition, "router_2")],
        "wrong_binding": [_row(definition, "router_2")],
    }[stored]

    _assert_fallback(_read(case, text, rows))


def _forms(envelope: dict[str, Any]) -> dict[str, str]:
    """Refused ADMIT literals: C2's closed forms, the two digests, Calls and the carrier bytes."""

    reference = _reference(envelope)
    ref, digest = dict(reference["definition_ref"]), reference["definition_ref"]["sha256"]
    other = prepared._digest({**envelope["definition"], "quorum": 2})
    calls = dict(reference["calls"])
    changes: dict[str, dict[str, Any]] = {
        "seventh_key": {"note": "x"},
        "definition_beside_ref": {"definition": envelope["definition"]},
        "ref_under_inline_schema": {"schema": "screamingface.router-spec.v1"},
        "ref_fourth_key": {"definition_ref": {**ref, "size": 1}},
        "ref_contract": {"definition_ref": {**ref, "contract": "router-input-ref-v2"}},
        "ref_kind_question": {"definition_ref": {**ref, "kind": "question"}},
        "digest_uppercase": {"definition_ref": {**ref, "sha256": "sha256:" + digest[7:].upper()}},
        "digest_63": {"definition_ref": {**ref, "sha256": digest[:-1]}},
        "digest_65": {"definition_ref": {**ref, "sha256": digest + "0"}},
        "digest_unprefixed": {"definition_ref": {**ref, "sha256": digest[7:]}},
        "digest_stale": {"definition_ref": {**ref, "sha256": other}},
        "digest_is_revision": {"definition_ref": {**ref, "sha256": reference["revision"]}},
        "revision_not_recomputed": {"revision": other},
        "revision_scheme": {"revision_scheme": "router-definition-v2"},
        "router": {"router": "router_2"},
        "calls_reordered": {"calls": {**calls, "candidates": calls["candidates"][::-1]}},
        "calls_classifier": {"calls": {**calls, "classifier": None}},
    }
    forms = {name: _carrier({**reference, **change}) for name, change in changes.items()}
    kindless = {key: value for key, value in ref.items() if key != "kind"}
    forms["missing_kind"] = _carrier({**reference, "definition_ref": kindless})
    forms["missing_calls"] = _carrier({k: v for k, v in reference.items() if k != "calls"})
    forms["spacing"] = json.dumps(
        reference, sort_keys=True, separators=(", ", ": "), ensure_ascii=False
    )
    forms["key_order"] = json.dumps(reference, separators=(",", ":"), ensure_ascii=False)
    escaped = _carrier(reference).replace("router-input-ref-v1", "\\u0072outer-input-ref-v1")
    forms["escaped_letter"] = escaped
    return forms


@pytest.mark.parametrize(
    "name",
    [
        "seventh_key",
        "missing_calls",
        "definition_beside_ref",
        "ref_under_inline_schema",
        "ref_fourth_key",
        "missing_kind",
        "ref_contract",
        "ref_kind_question",
        "digest_uppercase",
        "digest_63",
        "digest_65",
        "digest_unprefixed",
        "digest_stale",
        "digest_is_revision",
        "revision_not_recomputed",
        "revision_scheme",
        "router",
        "calls_reordered",
        "calls_classifier",
        "spacing",
        "key_order",
        "escaped_letter",
    ],
)
def test_a_reference_that_is_not_its_carrier_bytes_proves_nothing(name: str, no_io: None) -> None:
    case = _case(_router())
    text = _forms(case.envelope)[name]
    # WHY: each literal still parses, so only the reference check or the inline checks refuse it.
    assert isinstance(json.loads(text), dict) and text != _carrier(_reference(case.envelope))

    _assert_fallback(_read(case, text, [_row(case.envelope["definition"])]))


def test_a_row_for_another_definition_stays_the_readers_refusal(no_io: None) -> None:
    case = _case(_router())
    other = _case(_router("another")).envelope["definition"]

    with pytest.raises(ExecutionError, match="router_definitions"):
        _read(case, _carrier(_reference(case.envelope)), [_row(other)])


def _bare(case: _Case) -> str:
    """The prepared url4 alone, with no stored row beside it."""

    return render(_with_literal(build(case.inline.url4), _carrier(_reference(case.envelope))))


@pytest.mark.parametrize("reader", ["decode", "rebuild", "to_python"])
def test_a_bare_reference_stays_refused_by_every_url4_reader(reader: str, no_io: None) -> None:
    """Accounting alone reads the stored row: a reader of the url4 by itself still refuses it."""

    case = _case(_router())
    bare = _bare(case)
    readers = {
        "decode": _decode_candidate,
        "rebuild": rebuild,
        "to_python": lambda value: sf.Url4(value).to_python(),
    }
    # WHY the twin: it passes the Router definition check, so only the reference fails it below.
    assert _decode_candidate(case.inline.url4).topology.kind == "router"

    with pytest.raises(ValueError, match="invalid Router definition"):
        readers[reader](bare)


def test_a_bare_reference_stays_closed_to_the_chat_route(no_io: None) -> None:
    """The chat capability caller cannot prove the panel subset, so it refuses the bare url4."""

    case = _case(_router())
    check_chat_placement(case.inline.url4)

    with pytest.raises(PlanningError, match="below the root"):
        check_chat_placement(_bare(case))


def _linked(candidate_url4: str, *others: Node) -> str:
    """The linked Evaluation shape (``_evaluation/linking.py``): the Candidate is the zero-weight
    ``candidate`` Text source, beside the other sources."""

    candidate = src(Text(candidate_url4), name="candidate", weight=0.0)
    return render(expr(candidate, *others, intent=Text("")))


def test_a_reference_outside_the_recompiled_candidate_proves_nothing(no_io: None) -> None:
    """A row proves the Candidate the inline checks recompile, not another source beside it."""

    case = _case(_router())
    decoy = _with_literal(_admit(case.inline.url4), _carrier(_reference(case.envelope)))
    # WHY: the inline checks recompile the embedded `candidate` Text (S1, inline here), so a
    # valid reference in a sibling source must not consume the row for `router_1`.
    url4 = _linked(case.inline.url4, src(decoy, name="decoy"))

    _assert_fallback(_read(case, None, [_row(case.envelope["definition"])], url4=url4))


def test_a_reference_beside_a_deeper_candidate_proves_nothing(no_io: None) -> None:
    """Two `candidate` Text carriers: the row proves only the Candidate the decode reads last."""

    case = _case(_router())
    decoy = _with_literal(_admit(case.inline.url4), _carrier(_reference(case.envelope)))
    # WHY: the first selection reaches the middle expression, whose sibling holds the reference;
    # the decode selects again and reads the inline Router one level deeper.
    middle = _linked(case.inline.url4, src(decoy, name="decoy"))

    _assert_fallback(_read(case, None, [_row(case.envelope["definition"])], url4=_linked(middle)))


def test_a_linked_reference_accounts_like_its_linked_inline_twin(no_io: None) -> None:
    case = _case(_router())
    text = _carrier(_reference(case.envelope))
    prepared_url4 = render(_with_literal(build(case.inline.url4), text))

    result = _read(case, None, [_row(case.envelope["definition"])], url4=_linked(prepared_url4))

    _assert_twin(result, _read(case, None, [], url4=_linked(case.inline.url4)))
