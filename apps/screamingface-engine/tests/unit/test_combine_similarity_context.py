"""The similarity context of a combine call, end to end (OME-2183 similarity vote, unit 1).

FEATURE: OME-2183 similarity vote, unit 1 (similarity-operator): the endpoint reads the combine
context key ``similarity``, checks it against the voters and hands the matrix to the operator
similarity_mode@1.
STORY: as a benchmark author, a similarity vote picks the group of similar answers, and a matrix
that does not describe the answers fails the call with similarity_mismatch.
INVARIANT defended: OP-3, OP-4, OP-5, OP-9, OP-12, OP-13, OP-14 and OP-25, through run_combine.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from combine_similarity_support import similarity_context as _context
from combine_similarity_support import similarity_result as _result
from combine_similarity_support import similarity_spec as _spec
from combine_similarity_support import step as _step
from combine_support import run, spec_text, vote_spec

from screamingface_engine.combine.builtins import BUILTIN_OPERATORS
from screamingface_engine.combine.endpoint import CombineOutcome
from screamingface_engine.combine.ports import CombineError

_TEXTS = ("Paris", "It is Paris", "Lyon")
_MATRIX = [[1.0, 0.93, 0.41], [0.93, 1.0, 0.38], [0.41, 0.38, 1.0]]
_AGREEMENT = {"cmp": ">=", "observe": "agreement", "otherwise": "abstain", "threshold": 0.6}


def _run(spec: dict[str, Any], outputs: Sequence[str], similarity: str | None) -> CombineOutcome:
    return run(spec_text(spec), _context(outputs, similarity), registry=BUILTIN_OPERATORS)


def _code(spec: dict[str, Any], outputs: Sequence[str], similarity: str | None) -> str:
    with pytest.raises(CombineError) as caught:
        _run(spec, outputs, similarity)
    return caught.value.code


# --- OP-S1: the happy path ------------------------------------------------------------------


def test_two_similar_members_win_with_two_thirds() -> None:
    outcome = _run(_spec(), _TEXTS, _result(_TEXTS, _MATRIX))

    assert outcome.output == "Paris"
    assert outcome.evidence.result.member_id == "member_1"
    assert outcome.evidence.agreement == 2 / 3
    assert outcome.evidence.tie is False


# --- OP-4, OP-5: the matrix must describe the voters ----------------------------------------


def test_a_wrong_digest_is_a_similarity_mismatch() -> None:
    wrong = _result(("Paris", "It is Paris", "Lyon!"), _MATRIX)

    assert _code(_spec(), _TEXTS, wrong) == "similarity_mismatch"


def test_members_out_of_order_are_a_similarity_mismatch() -> None:
    swapped = _result(_TEXTS, _MATRIX, members=["member_2", "member_1", "member_3"])

    assert _code(_spec(), _TEXTS, swapped) == "similarity_mismatch"


def test_an_asymmetric_matrix_is_a_similarity_mismatch() -> None:
    asymmetric = [[1.0, 0.93, 0.41], [0.92, 1.0, 0.38], [0.41, 0.38, 1.0]]

    assert _code(_spec(), _TEXTS, _result(_TEXTS, asymmetric)) == "similarity_mismatch"


# --- OP-13, OP-12, OP-14: the spec and the context key --------------------------------------


def test_the_similarity_reducer_without_the_context_key_is_refused() -> None:
    assert _code(_spec(), _TEXTS, None) == "combine_spec_invalid"


def test_the_context_key_with_a_plain_vote_is_refused() -> None:
    vote = vote_spec(
        3,
        extract=_step("whole@1"),
        normalize=_step("identity@1"),
        reduce=_step("mode@1"),
        select=_step("first_holder@1"),
    )

    assert _code(vote, _TEXTS, _result(_TEXTS, _MATRIX)) == "combine_spec_invalid"


def test_similarity_mode_with_max_weight_holder_is_refused() -> None:
    spec = _spec(select=_step("max_weight_holder@1"))

    assert _code(spec, _TEXTS, _result(_TEXTS, _MATRIX)) == "combine_spec_invalid"


def test_an_unknown_spec_key_is_refused() -> None:
    assert _code(_spec(extra=1), _TEXTS, _result(_TEXTS, _MATRIX)) == "combine_spec_invalid"


# --- OP-25 (OP-S23): the gates on the similarity vote ---------------------------------------


def test_an_agreement_gate_that_passes_keeps_the_vote() -> None:
    outcome = _run(_spec(gate=_AGREEMENT), _TEXTS, _result(_TEXTS, _MATRIX))

    assert outcome.output == "Paris"
    gate = outcome.evidence.gate
    assert gate is not None
    assert (gate.observed, gate.branch) == (2 / 3, "majority")


def test_an_agreement_gate_that_fails_abstains_gate_not_met() -> None:
    gate = {**_AGREEMENT, "threshold": 0.7}
    outcome = _run(_spec(gate=gate), _TEXTS, _result(_TEXTS, _MATRIX))

    assert outcome.output == ""
    assert outcome.evidence.result.reason == "gate_not_met"


def test_a_chosen_gate_on_the_similarity_vote_is_refused() -> None:
    signals = {"conf": {"source": "field", "field": "confidence"}}
    gate = {**_AGREEMENT, "observe": "chosen:conf", "threshold": 80}
    spec = _spec(signals=signals, gate=gate)

    assert _code(spec, _TEXTS, _result(_TEXTS, _MATRIX)) == "combine_spec_invalid"


# --- OP-3, OP-9 (OP-S11, OP-S13, OP-S14): failed members and no voter ------------------------


def test_a_failed_member_lowers_the_agreement() -> None:
    texts = ("Paris", "It is Paris")
    outcome = _run(_spec(), (*texts, ""), _result(texts, [[1.0, 0.93], [0.93, 1.0]]))

    assert outcome.output == "Paris"
    assert outcome.evidence.agreement == 2 / 3
    assert outcome.evidence.dropped == 1


def test_one_voter_and_two_failed_members_is_one_third() -> None:
    outcome = _run(_spec(), ("Paris", "", ""), _result(("Paris",), [[1.0]]))

    assert outcome.output == "Paris"
    assert outcome.evidence.agreement == 1 / 3


def test_no_voter_abstains_no_votes() -> None:
    outcome = _run(_spec(), ("", "", ""), _result((), []))

    assert outcome.output == ""
    assert outcome.evidence.result.reason == "no_votes"
