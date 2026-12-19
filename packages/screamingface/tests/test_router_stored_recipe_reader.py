"""A stored prepared Router decodes and replays only with its trusted stored row (C15 rules 4, 6).

FEATURE: Unit 6, the C15 stored-Recipe reader. A prepared Router's ADMIT holds the
literal ``screamingface.router-spec-ref.v1`` intent, and its stored result keeps ``D`` as the
``router_definitions`` row for that binding. Both url4 readers (the public decoder and the
evaluation replay) take those rows as a private keyword. They rebuild ``R`` from the row, run the
unchanged inline checks on it, and prove the stored bytes by recompiling in the original carrier.
STORY: as a reader of a saved prepared Router run, I get the Recipe and the replay plan its inline
twin gives, and the replay keeps the stored reference as it was saved.
INVARIANT: with no rows every reader still refuses a prepared Router (bare url4), and a row proves
only the exact prepared ADMIT binding set. Reading opens no connection.
"""

from __future__ import annotations

import traceback
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from typing import Any

import pytest
import test_router_accounting_prepared_reference_refusals as refusals
from _router_fixtures import CASES, CONTROLS, DATA, protocol, replayed
from _router_mutations import envelope
from url4 import build, render, src

import screamingface as sf
from screamingface._evaluation.benchmark import _CheckSurface
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.url4 import (
    _candidate_from_url4,
    _candidate_text,
    _replayed_url4,
)
from screamingface._surface.rebuild import rebuild_decoded
from screamingface.url4 import _decode_candidate

_DEFINITION = "URL4 Candidate has an invalid Router definition"
_RULE_4 = (_DEFINITION, "check_router_admit")
_RULE_6 = ("URL4 Candidate does not match its Recipe metadata", "_require_recompiles")
_MAX_R = 65_536
# WHY the aliases: the #2422 guard refuses and records I/O; `no_io` asks for `offline`.
offline = refusals.offline
no_io = refusals.no_io
_Rows = Sequence[Mapping[str, object]]


def _decode(url4: str, rows: _Rows) -> object:
    return _decode_candidate(url4, router_definitions=rows)


def _replay(url4: str, rows: _Rows) -> object:
    return _replayed_url4(protocol(url4), router_definitions=rows)


# The two C15 readers of a stored Candidate, each given the stored rows.
READERS: dict[str, Callable[[str, _Rows], object]] = {"public": _decode, "replay": _replay}


def _refusal(reader: str, url4: str, rows: _Rows) -> tuple[str, str]:
    """The refusal message and the function that raised it (the rule's own site)."""

    with pytest.raises(ValueError) as caught:
        READERS[reader](url4, rows)
    return str(caught.value), traceback.extract_tb(caught.value.__traceback__)[-1].name


def _prepared(url4: str, value: dict[str, Any] | None = None) -> str:
    """``url4`` with its ADMIT holding the C2 reference carrier to ``value`` (default: its own R).

    WHY the contract-text helpers: the expected bytes come from C3's transport form as the
    contract writes it, never from the encoder under test.
    """

    reference = refusals._reference(envelope(url4) if value is None else value)
    return render(refusals._with_literal(build(url4), refusals._carrier(reference)))


def _row(url4: str, binding: str = "router_1") -> dict[str, Any]:
    return refusals._row(envelope(url4)["definition"], binding)


def _embedded(url4: str) -> str:
    """The Candidate text a replayed evaluation url4 carries (its ``candidate`` source)."""

    return _candidate_text(build(url4))


# --- the readers accept a prepared Router with its stored row -----------------------------------


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_public_decoder_reads_a_stored_prepared_router_as_its_inline_twin(
    case: str, no_io: None
) -> None:
    inline = compile_candidate(CASES[case]()).url4

    decoded = _decode_candidate(_prepared(inline), router_definitions=[_row(inline)])

    twin = _decode_candidate(inline)
    assert decoded.topology == twin.topology
    assert decoded.calls == twin.calls
    # WHY the same refusal: the public rebuild refuses every Router (C15), prepared or inline.
    for value in (decoded, twin):
        with pytest.raises(ValueError, match="cannot rebuild"):
            rebuild_decoded(value)


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_replay_keeps_the_stored_reference_and_plans_like_its_inline_twin(
    case: str, no_io: None
) -> None:
    inline = compile_candidate(CASES[case]()).url4
    prepared = _prepared(inline)

    back = _replayed_url4(protocol(prepared), router_definitions=[_row(inline)])

    twin = replayed(inline)
    # INVARIANT: the inline R proves the plan; it never rewrites the stored reference.
    assert _embedded(back.candidate.url4) == prepared != inline == _embedded(twin.candidate.url4)
    assert back.candidate.operations == twin.candidate.operations
    assert back.candidate.models == twin.candidate.models
    assert (back.pinned, back.seeded) == (twin.pinned, twin.seeded)


def test_rows_from_a_stored_result_prove_its_escaped_reference(no_io: None) -> None:
    """The trusted caller's rows: frozen, as the v2 stored-result reader returns them."""

    case = refusals._case(refusals._router("R\u00e9ponds : co\u00fbte $5"))
    definition = case.envelope["definition"]
    text = refusals._carrier(refusals._reference(case.envelope))
    # WHY this D: R's carrier escapes `$` and keeps the accents; the digest's C3 bytes do the
    # opposite. (Authoring refuses DEL in a prompt or a parameter; the encoder tests cover it.)
    inline_carrier = refusals._carrier(case.envelope)
    raw = refusals.prepared._canonical(definition).decode()
    assert "\\u0024" in inline_carrier and "\u00fb" in inline_carrier
    assert "$" in raw and "\\u00fb" in raw and "$" not in inline_carrier
    stored = refusals._read(case, text, [refusals._row(definition)])
    rows = stored.router_definitions
    assert stored.url4 != case.inline.url4 and not isinstance(rows[0], dict)

    decoded = _decode_candidate(stored.url4, router_definitions=rows)
    back = _replayed_url4(protocol(stored.url4), router_definitions=rows)
    linked = _decode_candidate(refusals._linked(stored.url4), router_definitions=rows)

    assert decoded.topology == _decode_candidate(case.inline.url4).topology
    assert linked.topology == decoded.topology
    assert back.candidate.operations == replayed(case.inline.url4).candidate.operations
    assert _embedded(back.candidate.url4) == stored.url4


# --- the exact prepared ADMIT binding set ---------------------------------------------------------


@pytest.mark.parametrize("reader", sorted(READERS))
@pytest.mark.parametrize(
    "stored", ["bare", "wrong_binding", "extra", "reordered", "repeated", "other_definition"]
)
def test_rows_must_name_exactly_the_prepared_admit(stored: str, reader: str, no_io: None) -> None:
    inline = compile_candidate(CASES["llm_selector"]()).url4
    other = compile_candidate(CASES["choice_scoring"]()).url4
    row, second = _row(inline), _row(inline, "router_2")
    rows = {
        "bare": [],
        "wrong_binding": [second],
        "extra": [row, second],
        # WHY reordered and repeated: C15 rows are strictly ascending, each binding once.
        "reordered": [second, row],
        "repeated": [row, deepcopy(row)],
        "other_definition": [_row(other)],
    }[stored]

    assert _refusal(reader, _prepared(inline), rows) == _RULE_4


@pytest.mark.parametrize("reader", sorted(READERS))
@pytest.mark.parametrize("case", ["choice_scoring", "llm_seeded_candidate"])
def test_a_row_never_proves_an_inline_admit_with_the_same_r(
    case: str, reader: str, no_io: None
) -> None:
    """Inline substitution: the stored carrier holds the very R the row rebuilds, inline."""

    inline = compile_candidate(CASES[case]()).url4
    assert READERS[reader](inline, ()) is not None

    assert _refusal(reader, inline, [_row(inline)]) == _RULE_4


def _without_router(kind: str) -> str:
    if kind != "corrective_loop":
        return compile_candidate(CONTROLS[kind]()).url4
    # WHY a check surface: a corrective loop compiles only against a mid-run check route.
    surface = _CheckSurface(
        check_route="/benchmarks/ifeval/revision-1/check-surface",
        feedback_intent="feedback",
        expected_check_cost="free",
    )
    loop = sf.CorrectiveLoop(["provider/a", "provider/b"], judge="provider/j")
    return compile_candidate(loop, check_surface=surface).url4


@pytest.mark.parametrize("reader", sorted(READERS))
@pytest.mark.parametrize("kind", [*sorted(CONTROLS), "corrective_loop"])
def test_a_row_for_a_candidate_without_a_router_proves_nothing(
    kind: str, reader: str, no_io: None
) -> None:
    """WHY the corrective loop: its check returns before the Router rules, so the row check
    must come first."""

    url4 = _without_router(kind)
    row = refusals._row(envelope(compile_candidate(CASES["llm_selector"]()).url4)["definition"])
    assert READERS[reader](url4, ()) is not None

    assert _refusal(reader, url4, [row]) == (_DEFINITION, "_router_rules")


def test_a_row_proves_only_the_candidate_the_decode_reads(no_io: None) -> None:
    """A valid reference in a sibling source must not consume the row for ``router_1``."""

    inline = compile_candidate(CASES["llm_selector"]()).url4
    decoy = refusals._with_literal(
        refusals._admit(inline), refusals._carrier(refusals._reference(envelope(inline)))
    )
    # WHY the public decoder: it selects the linked `candidate` Text (inline here), as replay does.
    linked = refusals._linked(inline, src(decoy, name="decoy"))
    assert _decode_candidate(linked).topology.kind == "router"

    assert _refusal("public", linked, [_row(inline)]) == _RULE_4


# --- the reference literal is exactly its carrier bytes ------------------------------------------


@pytest.mark.parametrize("reader", sorted(READERS))
@pytest.mark.parametrize(
    "name", sorted(refusals._forms(refusals._case(refusals._router()).envelope))
)
def test_a_literal_that_is_not_its_carrier_bytes_is_refused(
    name: str, reader: str, no_io: None
) -> None:
    case = refusals._case(refusals._router())
    text = refusals._forms(case.envelope)[name]
    url4 = render(refusals._with_literal(build(case.inline.url4), text))
    rows = [refusals._row(case.envelope["definition"])]
    # WHY the control: the canonical reference with the same row is accepted.
    assert READERS[reader](refusals._bare(case), rows) is not None

    assert _refusal(reader, url4, rows) == _RULE_4


@pytest.mark.parametrize("reader", sorted(READERS))
@pytest.mark.parametrize("over", [0, 1])
def test_the_rebuilt_r_is_bounded_by_its_exact_bytes(over: int, reader: str, no_io: None) -> None:
    probe = refusals._case(refusals._router("x")).envelope
    case = refusals._case(
        refusals._router("x" * (1 + _MAX_R - len(refusals._carrier(probe).encode())))
    )
    value = deepcopy(case.envelope)
    value["definition"]["candidates"][2]["model"]["prompt"] += "x" * over
    row = refusals._row(value["definition"])
    value["revision"] = row["revision"]
    # WHY: D stays within its own canonical bound; only R, with its wrapper, crosses C16's.
    assert len(refusals.prepared._canonical(value["definition"])) < _MAX_R
    assert len(refusals._carrier(value).encode()) == _MAX_R + over
    # WHY one url4 for both: the reference names the row's D, so rule 4 builds the 64 KiB R first.
    url4 = _prepared(case.inline.url4, value)

    if over:
        assert _refusal(reader, url4, [row]) == _RULE_4
    else:
        assert READERS[reader](url4, [row]) is not None


# --- rule 6 proves the stored bytes in their original carrier -----------------------------------


@pytest.mark.parametrize("reader", sorted(READERS))
@pytest.mark.parametrize("case", sorted(CASES))
def test_a_prepared_red_pin_is_refused_only_by_the_recompile(
    case: str, reader: str, no_io: None
) -> None:
    """The pins pass rules 1-5 with the row; only their bytes differ from the compile."""

    pin = DATA["positives"][case]["candidate"]

    assert _refusal(reader, _prepared(pin), [_row(pin)]) == _RULE_6


# --- the bare readers still refuse ---------------------------------------------------------------


@pytest.mark.parametrize(
    "reader", ["replay", "candidate_from_url4", "public_no_rows", "replay_no_rows"]
)
def test_a_bare_prepared_router_stays_refused_by_both_decoders(reader: str, no_io: None) -> None:
    case = refusals._case(refusals._router())
    bare = refusals._bare(case)
    readers: dict[str, Callable[[str], object]] = {
        "replay": lambda value: _replayed_url4(protocol(value)),
        "candidate_from_url4": lambda value: _candidate_from_url4(protocol(value)),
        "public_no_rows": lambda value: _decode_candidate(value, router_definitions=()),
        "replay_no_rows": lambda value: _replayed_url4(protocol(value), router_definitions=()),
    }

    with pytest.raises(ValueError, match=_DEFINITION):
        readers[reader](bare)
