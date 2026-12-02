"""A Candidate result's `schema` partitions it by Router content (C15, result writer).

FEATURE: Router Recipe extension, C15 stored-result contract. `screamingface.candidate-result.v1`
is every Router-free result; `screamingface.candidate-result.v2` is every Router-bearing one.
STORY: as a reader of a stored result, I get the same verdict from the Engine model as from the
Client's reader, so the Engine never keeps a result that the Client refuses.
INVARIANT: v1 carries no Router key: a top-level `router_definitions`, or a `router` key on a
Case or Attempt operation, `null` included. v2 carries Router data: a non-empty
`router_definitions` or a non-null operation `router`. Only the top-level `schema` selects the
contract, whatever the order of the keys.
WHY one corpus: the Client's reader test reads the same rows, so the two sides agree row by row.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_candidate_result_contract import _candidate, _scored_case
from test_router_result_reader import SELECTED, _join

from screamingface_engine.benchmarks.contract import (
    CANDIDATE_RESULT_SCHEMA,
    CANDIDATE_RESULT_SCHEMA_V2,
    CandidateResult,
    OperationOutput,
)

_CORPUS = json.loads(
    (Path(__file__).parent / "data/combine_contract/candidate_result_partition.json").read_text()
)
_ROWS = [pytest.param(row["body"], row["verdict"], id=row["name"]) for row in _CORPUS["rows"]]
_V1_KEY = "a candidate-result.v1 result carries no Router key"
_V2_DATA = "a candidate-result.v2 result carries Router data"


def _verdict(read: Callable[[], object]) -> str:
    try:
        read()
    except ValidationError:
        return "refuse"
    return "accept"


def _model(**router: object) -> OperationOutput:
    fields = {"operation_id": "op_model_1", "output": "{}", "finish_reason": "stop"}
    return OperationOutput.model_validate({**fields, "accounting": None, **router})


def test_the_v2_constant_sits_beside_the_unchanged_v1_constant() -> None:
    # INVARIANT: Benchmark revisions and imported fingerprints hash the v1 constant.
    assert CANDIDATE_RESULT_SCHEMA == "screamingface.candidate-result.v1"
    assert CANDIDATE_RESULT_SCHEMA_V2 == "screamingface.candidate-result.v2"


def test_the_corpus_holds_both_verdicts_for_both_contracts() -> None:
    labels = {(json.loads(row["body"]).get("schema"), row["verdict"]) for row in _CORPUS["rows"]}

    for schema in (CANDIDATE_RESULT_SCHEMA, CANDIDATE_RESULT_SCHEMA_V2):
        assert {(schema, "accept"), (schema, "refuse")} <= labels


@pytest.mark.parametrize(("body", "verdict"), _ROWS)
def test_the_engine_gives_each_corpus_row_the_readers_verdict(body: str, verdict: str) -> None:
    # WHY both: the JSON text and a decoded value are the two ways a stored body reaches the model.
    assert _verdict(lambda: CandidateResult.model_validate_json(body)) == verdict
    assert _verdict(lambda: CandidateResult.model_validate(json.loads(body))) == verdict


@pytest.mark.parametrize("schema", [CANDIDATE_RESULT_SCHEMA, CANDIDATE_RESULT_SCHEMA_V2])
def test_an_operation_naming_router_twice_with_a_last_null_is_refused(schema: str) -> None:
    # WHY: the Client's reader refuses the repeated name itself; the Engine reads the last value,
    # a null Router key with no Router data, which neither contract accepts.
    row = next(row for row in _CORPUS["rows"] if row["name"] == "v1-case-operation-router")
    payload = json.loads(row["body"]) | {"schema": schema}
    operation = json.dumps(payload["cases"][0]["operations"][1], separators=(",", ":"))
    body = json.dumps(payload, separators=(",", ":"))
    repeated = body.replace(operation, operation[:-1] + ',"router":null}')
    assert repeated.count('"router":null') == 1

    assert _verdict(lambda: CandidateResult.model_validate_json(repeated)) == "refuse"


def test_keyword_construction_keeps_its_schema_and_never_derives_it() -> None:
    # WHY: the default `schema` stays v1, so a Router-bearing value must name v2 itself; a
    # contract derived from content would differ between keyword construction and model_validate.
    case = _scored_case(operations=[_join(SELECTED)])

    with pytest.raises(ValidationError, match=_V1_KEY):
        _candidate(cases=[case])

    payload = _candidate(schema=CANDIDATE_RESULT_SCHEMA_V2, cases=[case]).as_payload()
    assert payload["schema"] == CANDIDATE_RESULT_SCHEMA_V2
    assert payload["cases"][0]["operations"][0]["router"] == json.loads(SELECTED)


def test_an_explicit_null_router_is_a_router_key_but_not_router_data() -> None:
    null_case = _scored_case(operations=[_model(router=None)])

    with pytest.raises(ValidationError, match=_V1_KEY):
        _candidate(cases=[null_case])
    with pytest.raises(ValidationError, match=_V2_DATA):
        _candidate(schema=CANDIDATE_RESULT_SCHEMA_V2, cases=[null_case])

    # Control: with no `router` key at all, the same operation is an ordinary v1 operation.
    payload = _candidate(cases=[_scored_case(operations=[_model()])]).as_payload()
    assert payload["schema"] == CANDIDATE_RESULT_SCHEMA
    assert "router" not in payload["cases"][0]["operations"][0]


@pytest.mark.parametrize("schema", ["screamingface.candidate-result.v3", "", "v2"])
def test_any_other_schema_is_refused_by_name(schema: str) -> None:
    with pytest.raises(ValidationError, match="schema must be") as refused:
        _candidate(schema=schema)

    assert CANDIDATE_RESULT_SCHEMA in str(refused.value)
    assert CANDIDATE_RESULT_SCHEMA_V2 in str(refused.value)
