"""The spec and context rules of the similarity vote (OME-2183 similarity vote, unit 1).

FEATURE: OME-2183 similarity vote, unit 1 (similarity-operator): the reducer ``similarity_vote``
takes only the reduce operator ``similarity_mode`` and the select operator ``first_holder``, no
weights and no narrow step (P8), and its combine context carries the similarity result as text.
STORY: as the endpoint, a similarity vote spec that pairs the wrong operators, or a context whose
``similarity`` key does not follow the reducer, is a ``SpecInvalid`` before any member is read.
INVARIANT defended: OP-12, OP-13 (the parse part), OP-14 and OP-25 (OP-S23).
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from combine_support import context_text, spec_text, vote_spec

from screamingface_engine.combine.ports import SpecInvalid
from screamingface_engine.combine.spec import parse_context, parse_spec

_MEMBERS = ["member_1", "member_2", "member_3"]
_AGREEMENT = {"cmp": ">=", "observe": "agreement", "otherwise": "abstain", "threshold": 0.7}
_NARROW = {
    "extract": None,
    "normalize": None,
    "reduce": {"op": "filter@1", "args": {"key": "judge", "cmp": ">=", "value": 1}},
    "select": {"op": "kept@1", "args": {}},
}


def _similarity(**overrides: Any) -> dict[str, Any]:
    spec: dict[str, Any] = vote_spec(
        3,
        reducer="similarity_vote",
        reduce={"op": "similarity_mode@1", "args": {"threshold": 0.85}},
        select={"op": "first_holder@1", "args": {}},
    )
    spec.update(overrides)
    return spec


def _refused(spec: dict[str, Any]) -> str:
    with pytest.raises(SpecInvalid) as caught:
        parse_spec(spec_text(spec))
    assert caught.value.code == "combine_spec_invalid"
    return str(caught.value)


# --- OP-14: the reducer parses; the spec stays closed ----------------------------------------


def test_a_similarity_vote_spec_parses() -> None:
    assert parse_spec(spec_text(_similarity())).reducer == "similarity_vote"


def test_a_similarity_vote_spec_with_an_unknown_key_is_refused() -> None:
    _refused(_similarity(extra=1))


# --- OP-12: the operator pair of the reducer -------------------------------------------------


def test_the_similarity_vote_refuses_the_select_max_weight_holder() -> None:
    message = _refused(_similarity(select={"op": "max_weight_holder@1", "args": {}}))
    assert "similarity_vote needs the reduce operator similarity_mode@1" in message


def test_the_similarity_vote_accepts_the_select_first_holder() -> None:
    spec = parse_spec(spec_text(_similarity(select={"op": "first_holder@1", "args": {}})))
    assert spec.select.op == "first_holder@1"


def test_the_similarity_mode_operator_under_the_vote_reducer_is_refused() -> None:
    message = _refused(_similarity(reducer="vote"))
    assert "similarity_mode@1 needs the reducer similarity_vote" in message


@pytest.mark.parametrize("reducer", ["pick", "merge", "rank", "filter"])
def test_the_similarity_mode_operator_under_any_other_reducer_is_refused(reducer: str) -> None:
    message = _refused(_similarity(reducer=reducer))
    assert "similarity_mode@1 needs the reducer similarity_vote" in message


def test_the_similarity_vote_refuses_the_reduce_mode() -> None:
    message = _refused(_similarity(reduce={"op": "mode@1", "args": {}}))
    assert "similarity_vote needs the reduce operator similarity_mode@1" in message


def test_the_similarity_vote_refuses_weights() -> None:
    weights = {member: 1.0 for member in _MEMBERS}
    assert "reducer similarity_vote forbids weights" in _refused(_similarity(weights=weights))


def test_the_similarity_vote_refuses_a_narrow_step() -> None:
    assert "similarity_vote takes no narrow step" in _refused(_similarity(narrow=[_NARROW]))


# --- OP-25 (OP-S23): the gates on the similarity vote ----------------------------------------


def test_an_agreement_gate_on_the_similarity_vote_is_accepted() -> None:
    spec = parse_spec(spec_text(_similarity(gate=_AGREEMENT)))
    assert spec.gate is not None and spec.gate.observe == "agreement"


def test_a_chosen_gate_on_the_similarity_vote_is_refused() -> None:
    signals = {"conf": {"source": "verbalized", "pattern": "Confidence: ([0-9]+)"}}
    gate = {**_AGREEMENT, "observe": "chosen:conf", "threshold": 80}
    message = _refused(_similarity(signals=signals, gate=gate))
    assert "a chosen:<name> gate needs a reducer that chooses one member" in message


def test_an_agreement_gate_on_the_median_is_still_refused() -> None:
    spec = vote_spec(
        3,
        reducer="median",
        normalize={"op": "numeric@1", "args": {}},
        reduce={"op": "median@1", "args": {}},
        select={"op": "value@1", "args": {}},
        gate=_AGREEMENT,
    )
    assert "an agreement gate needs a vote" in _refused(spec)


# --- OP-13 (the parse part): the context key follows the reducer -----------------------------


def _context(**extra: object) -> str:
    body = json.loads(context_text(["a", "b", "c"]))
    body.update(extra)
    return json.dumps(body)


def test_a_similarity_context_without_the_key_is_refused() -> None:
    with pytest.raises(SpecInvalid, match="exactly when the reducer is similarity_vote"):
        parse_context(_context(), _MEMBERS, similarity_expected=True)


def test_a_context_with_the_key_for_another_reducer_is_refused() -> None:
    with pytest.raises(SpecInvalid, match="exactly when the reducer is similarity_vote"):
        parse_context(_context(similarity="{}"), _MEMBERS)


@pytest.mark.parametrize("value", [{"schema": "x"}, None, 1, ["{}"]])
def test_a_similarity_value_that_is_not_text_is_refused(value: object) -> None:
    with pytest.raises(SpecInvalid, match='"similarity" is a JSON text'):
        parse_context(_context(similarity=value), _MEMBERS, similarity_expected=True)


def test_the_similarity_text_is_kept_verbatim() -> None:
    text = '{"schema": "any", "rows": [[1.0]]}'
    parsed = parse_context(_context(similarity=text), _MEMBERS, similarity_expected=True)
    assert parsed.similarity == text


def test_a_context_without_the_key_has_no_similarity() -> None:
    assert parse_context(_context(), _MEMBERS).similarity is None
