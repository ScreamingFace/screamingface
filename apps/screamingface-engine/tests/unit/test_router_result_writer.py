"""The held and parked builders store one contract and one byte string (C15, result writer).

FEATURE: Router Recipe extension, C15 "Engine writer". STORY: as the Engine finishing a
Candidate result, I store a Router-bearing result as `candidate-result.v2` and every other result
as today's v1 bytes, whether its Cases were held in memory or parked.
INVARIANT: the held (`finish_result`) and parked (`finish_body`) builders derive the same contract
from the same marks and give identical bytes on every delivery lane; a v2 body holds no
non-finite number and is strict UTF-8; a Router-bearing result with a non-finite number is
refused at finish with a named error; a v1 body is `compact_json` of its payload, `NaN` included.
WHY non-finite numbers arrive by `model_copy`: validation refuses them in every field a result
carries, so only an update after validation (the `nan_metric` fixture of test_result_body does
the same) can put one in a Case.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from test_candidate_result_contract import _grade, _scored_case
from test_router_result_reader import DEFINITIONS, SELECTED, _join

from screamingface_engine.artifacts.filesystem import FilesystemArtifactStore
from screamingface_engine.artifacts.spool import ResultSpool, binding_result_spool
from screamingface_engine.benchmarks.aggregation import (
    CandidateScore,
    SelectedCase,
    finalize_candidate_result,
)
from screamingface_engine.benchmarks.case_result_store import CaseResultStore
from screamingface_engine.benchmarks.contract import (
    CANDIDATE_RESULT_SCHEMA,
    CANDIDATE_RESULT_SCHEMA_V2,
    CandidateResult,
    CaseAttempt,
    CaseResult,
    OperationOutput,
)
from screamingface_engine.benchmarks.grading_endpoints import deliver_result_sync
from screamingface_engine.benchmarks.result_body import (
    HeldResultBody,
    compact_json,
    encode_result_body,
)
from screamingface_engine.benchmarks.result_builder import CandidateResultBuilder, ParkedResultBody
from screamingface_engine.benchmarks.result_contract import NonFiniteRouterResultError

type Cases = Callable[[], list[CaseResult]]

_ROW: dict[str, Any] = {"binding": "router_7", **DEFINITIONS["v1"]}
_MATCHED = SELECTED.replace(json.loads(SELECTED)["revision"], _ROW["revision"])
_NAN, _INF = float("nan"), float("inf")
_NON_FINITE = [
    pytest.param(_NAN, id="nan"),
    pytest.param(_INF, id="inf"),
    pytest.param(-_INF, id="-inf"),
]
_MODES = ["held", "parked-store", "parked-memory"]
_SCORED = CandidateScore(score=1.0, metrics={"pass_rate": 1.0})
_SCORER_FIELDS = ["score", "metrics", "scores"]
_V1_KEY = "a candidate-result.v1 result carries no Router key"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[CaseResultStore]:
    case_store = CaseResultStore.create(tmp_path)
    yield case_store
    case_store.close()


def _model(**router: object) -> OperationOutput:
    fields = {"operation_id": "op_model_1", "output": "{}", "finish_reason": "stop"}
    return OperationOutput.model_validate({**fields, "accounting": None, **router})


def _attempt(attempt: int, *operations: OperationOutput) -> CaseAttempt:
    values = {"attempt": attempt, "status": "scored", "output": "{}", "finish_reason": "stop"}
    extra = {"refusal": None, "grade": _grade(), "failures": [], "operations": list(operations)}
    return CaseAttempt.model_validate(values | extra)


def _routed(**overrides: Any) -> list[CaseResult]:
    return [_scored_case(operations=[_model(), _join(SELECTED)], **overrides)]


def _poisoned(case: CaseResult, value: float, *, grade: bool = False) -> CaseResult:
    """``case`` holding ``value`` in its metadata, or deeper, in its grade's metrics."""

    if not grade:
        return case.model_copy(update={"metadata": {"seed": value}})
    assert case.grade is not None
    return case.model_copy(
        update={"grade": case.grade.model_copy(update={"metrics": {"strict": value}})}
    )


def _scored_with(field: str, value: float) -> CandidateScore:
    """A scorer result holding ``value`` in ``field``; a CandidateScore is never validated."""

    if field == "score":
        return CandidateScore(score=value, metrics={"pass_rate": 1.0})
    if field == "metrics":
        return CandidateScore(score=1.0, metrics={"pass_rate": 1.0, "detail": [{"x": value}]})
    return CandidateScore(score=1.0, metrics={"pass_rate": 1.0}, scores={"strict": value})


def _builder(
    cases: list[CaseResult],
    *,
    parked: bool,
    store: CaseResultStore | None = None,
    definitions: list[dict[str, Any]] | None = None,
    scored: CandidateScore = _SCORED,
) -> CandidateResultBuilder:
    builder = CandidateResultBuilder(
        benchmark_id="ifeval",
        benchmark_revision="rev",
        selected_cases=[
            SelectedCase(case_id=case.case_id, input=case.input, metadata=case.metadata)
            for case in cases
        ],
        scorer=lambda _cases: scored,
        failure_policy="coverage_declare",
        parked=parked,
        store=store,
        router_definitions=() if definitions is None else definitions,
    )
    for case in cases:
        builder.add(case)
    return builder


def _held(cases: Cases, **options: Any) -> CandidateResult:
    return _builder(cases(), parked=False, **options).finish_result()


def _parked(cases: Cases, store: CaseResultStore | None, **options: Any) -> ParkedResultBody:
    return _builder(cases(), parked=True, store=store, **options).finish_body()


def _finish(
    mode: str, cases: Cases, store: CaseResultStore, **options: Any
) -> CandidateResult | ParkedResultBody:
    if mode == "held":
        return _held(cases, **options)
    return _parked(cases, store if mode == "parked-store" else None, **options)


def _lanes(cases: Cases, store: CaseResultStore, **options: Any) -> tuple[str, list[str]]:
    """``compact_json`` of the held payload, and the text of every delivery lane of both modes."""

    held = _held(cases, **options)
    texts = [
        deliver_result_sync(held),
        deliver_result_sync(held.as_payload()),
        encode_result_body(HeldResultBody(held)),
        deliver_result_sync(_parked(cases, store, **options)),
        deliver_result_sync(_parked(cases, None, **options)),
    ]
    return compact_json(held.as_payload()), texts


def _no_constant(token: str) -> object:
    raise AssertionError(f"a v2 body holds the non-finite token {token}")


_SCENARIOS = [
    pytest.param(
        lambda: [_scored_case(operations=[_model()])],
        None,
        CANDIDATE_RESULT_SCHEMA,
        id="router-free",
    ),
    pytest.param(_routed, None, CANDIDATE_RESULT_SCHEMA_V2, id="operation-router"),
    pytest.param(
        lambda: [_scored_case(attempts=[_attempt(1, _model()), _attempt(2, _join(SELECTED))])],
        None,
        CANDIDATE_RESULT_SCHEMA_V2,
        id="attempt-router",
    ),
    pytest.param(
        lambda: [_scored_case(operations=[_model()])],
        [_ROW],
        CANDIDATE_RESULT_SCHEMA_V2,
        id="router-definitions",
    ),
    pytest.param(
        lambda: [_scored_case(operations=[_model(), _join(_MATCHED)])],
        [_ROW],
        CANDIDATE_RESULT_SCHEMA_V2,
        id="router-definitions-and-record",
    ),
    pytest.param(
        lambda: [_scored_case(7, operations=[_model()]), *_routed(case_id=8)],
        None,
        CANDIDATE_RESULT_SCHEMA_V2,
        id="router-free-case-beside-a-router",
    ),
    pytest.param(
        lambda: [_scored_case(operations=[_model(router=None), _join(SELECTED)])],
        None,
        CANDIDATE_RESULT_SCHEMA_V2,
        id="null-router-beside-a-record",
    ),
]


@pytest.mark.parametrize(("cases", "definitions", "schema"), _SCENARIOS)
def test_held_and_parked_store_one_contract_with_identical_bytes(
    cases: Cases, definitions: list[dict[str, Any]] | None, schema: str, store: CaseResultStore
) -> None:
    expected, texts = _lanes(cases, store, definitions=definitions)

    assert json.loads(expected)["schema"] == schema
    assert texts == [expected] * len(texts)
    json.loads(expected, parse_constant=_no_constant)


@pytest.mark.parametrize("value", _NON_FINITE)
def test_a_router_free_result_keeps_todays_v1_bytes_with_a_non_finite_number(
    value: float, store: CaseResultStore
) -> None:
    def cases() -> list[CaseResult]:
        case = _scored_case(operations=[_model()])
        return [_poisoned(_poisoned(case, value), value, grade=True)]

    expected, texts = _lanes(cases, store)

    assert json.loads(expected)["schema"] == CANDIDATE_RESULT_SCHEMA
    assert texts == [expected] * len(texts)
    assert expected.count(f":{json.dumps(value)}") == 2


@pytest.mark.parametrize("mode", _MODES)
def test_a_record_naming_another_revision_than_its_row_is_refused_at_finish(
    mode: str, store: CaseResultStore
) -> None:
    with pytest.raises(ValueError, match="row revision"):
        _finish(mode, _routed, store, definitions=[_ROW])


@pytest.mark.parametrize("mode", _MODES)
@pytest.mark.parametrize("value", _NON_FINITE)
@pytest.mark.parametrize("place", ["router-case", "router-case-grade", "other-case", "rows-only"])
def test_a_router_bearing_result_with_a_non_finite_number_is_refused_by_name(
    mode: str, value: float, place: str, store: CaseResultStore
) -> None:
    # WHY each place: the parked builder keeps only a projection of each Case, so it must have
    # read the number in the Router Case, deep in its grade, in a Router-free Case beside it,
    # and in a Case of a result whose only Router data is its rows.
    def cases() -> list[CaseResult]:
        if place == "other-case":
            return [_poisoned(_scored_case(7), value), *_routed(case_id=8)]
        if place == "rows-only":
            return [_poisoned(_scored_case(operations=[_model()]), value)]
        return [_poisoned(case, value, grade=place == "router-case-grade") for case in _routed()]

    definitions = [_ROW] if place == "rows-only" else None

    with pytest.raises(NonFiniteRouterResultError, match="non-finite"):
        _finish(mode, cases, store, definitions=definitions)


@pytest.mark.parametrize("mode", _MODES)
def test_an_explicit_null_router_alone_is_refused_at_finish(
    mode: str, store: CaseResultStore
) -> None:
    def cases() -> list[CaseResult]:
        return [_scored_case(operations=[_model(router=None)])]

    with pytest.raises(ValueError, match=_V1_KEY):
        _finish(mode, cases, store)


def test_an_unreadable_router_definitions_input_is_refused_at_construction() -> None:
    with pytest.raises(ValueError, match="router_definitions"):
        _builder([], parked=False, definitions=[{"binding": "router_7"}])


def test_a_lone_surrogate_fails_to_encode_only_in_a_v2_body() -> None:
    def free() -> list[CaseResult]:
        return [_scored_case(metadata={"note": "\ud800"}, operations=[_model()])]

    def routed() -> list[CaseResult]:
        return _routed(metadata={"note": "\ud800"})

    # Control: v1 keeps today's text, lone surrogate included.
    assert encode_result_body(_parked(free, None)) == compact_json(_held(free).as_payload())

    held = _held(routed)
    for encode in (
        lambda: deliver_result_sync(held),
        lambda: deliver_result_sync(held.as_payload()),
        lambda: encode_result_body(HeldResultBody(held)),
        lambda: encode_result_body(_parked(routed, None)),
    ):
        with pytest.raises(UnicodeEncodeError):
            encode()


def test_the_v2_encoder_refuses_a_non_finite_number_the_builder_never_saw() -> None:
    # WHY: the finish refusal is the named error; the strict encoder is the backstop for a value
    # changed after finish.
    poisoned = _held(_routed).model_copy(update={"metrics": {"pass_rate": _NAN}})

    for encode in (
        lambda: deliver_result_sync(poisoned),
        lambda: deliver_result_sync(poisoned.as_payload()),
        lambda: encode_result_body(HeldResultBody(poisoned)),
    ):
        with pytest.raises(ValueError, match="Out of range float values"):
            encode()

    # Control: the same value in a v1 payload keeps today's NaN token.
    v1 = poisoned.as_payload() | {"schema": CANDIDATE_RESULT_SCHEMA}
    assert deliver_result_sync(v1) == compact_json(v1)


def test_the_spool_stores_the_same_v2_bytes_from_both_modes(
    tmp_path: Path, store: CaseResultStore
) -> None:
    expected = compact_json(_held(_routed).as_payload())
    spooled = tmp_path / "spool"
    spooled.mkdir()
    spool = ResultSpool(FilesystemArtifactStore(spooled), inline_cap=64, hard_cap=1_000_000)

    with binding_result_spool(spool):
        refs = [deliver_result_sync(_held(_routed)), deliver_result_sync(_parked(_routed, store))]
        artifacts = [spool.redeem(ref) for ref in refs]

    assert json.loads(expected)["schema"] == CANDIDATE_RESULT_SCHEMA_V2
    for artifact in artifacts:
        assert artifact is not None
        assert (spooled / artifact.id).read_bytes() == expected.encode("utf-8")


@pytest.mark.parametrize("mode", _MODES)
@pytest.mark.parametrize("value", _NON_FINITE)
@pytest.mark.parametrize("field", _SCORER_FIELDS)
@pytest.mark.parametrize("place", ["router-case", "rows-only"])
def test_a_non_finite_scorer_output_in_a_router_bearing_result_is_refused_by_name(
    mode: str, value: float, field: str, place: str, store: CaseResultStore
) -> None:
    # WHY: the scorer's result is the one input no model validates before the finish, so a
    # Router-bearing result must name its non-finite number there too, in both modes.
    def cases() -> list[CaseResult]:
        return _routed() if place == "router-case" else [_scored_case(operations=[_model()])]

    definitions = [_ROW] if place == "rows-only" else None

    with pytest.raises(NonFiniteRouterResultError, match="non-finite"):
        _finish(mode, cases, store, definitions=definitions, scored=_scored_with(field, value))


@pytest.mark.parametrize("mode", _MODES)
@pytest.mark.parametrize("field", _SCORER_FIELDS)
def test_a_router_free_result_refuses_a_non_finite_scorer_output_as_today(
    mode: str, field: str, store: CaseResultStore
) -> None:
    # Control: v1 keeps today's validation error, never the v2 name.
    def cases() -> list[CaseResult]:
        return [_scored_case(operations=[_model()])]

    with pytest.raises(ValidationError, match="finite number or null|JSON values"):
        _finish(mode, cases, store, scored=_scored_with(field, _NAN))


@pytest.mark.parametrize(("cases", "definitions", "schema"), _SCENARIOS)
def test_a_finite_scorer_output_reaches_every_lane_unchanged(
    cases: Cases, definitions: list[dict[str, Any]] | None, schema: str, store: CaseResultStore
) -> None:
    metrics = {"pass_rate": 0.5, "detail": [1.5, {"n": 2}]}
    scored = CandidateScore(score=0.5, metrics=metrics, scores={"strict": 0.5, "loose": None})

    expected, texts = _lanes(cases, store, definitions=definitions, scored=scored)

    payload = json.loads(expected)
    assert payload["schema"] == schema
    assert (payload["score"], payload["metrics"], payload["scores"]) == (
        0.5,
        metrics,
        scored.scores,
    )
    assert texts == [expected] * len(texts)


def test_a_router_free_held_finish_dumps_no_payload_before_delivery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY: only a v2 result is walked for a non-finite number, so a real held v1 finish must not
    # dump every Case into one payload for a check it never runs; delivery's dump is the one.
    dump = CandidateResult.as_payload
    calls: list[CandidateResult] = []

    def counted(result: CandidateResult) -> dict[str, Any]:
        calls.append(result)
        return dump(result)

    monkeypatch.setattr(CandidateResult, "as_payload", counted)
    cases = [_scored_case(7, operations=[_model()]), _scored_case(8, operations=[_model()])]
    result = finalize_candidate_result(
        benchmark_id="ifeval",
        benchmark_revision="rev",
        selected_cases=[
            SelectedCase(case_id=case.case_id, input=case.input, metadata=case.metadata)
            for case in cases
        ],
        cases=cases,
        scorer=lambda _cases: _SCORED,
        failure_policy="coverage_declare",
    )

    assert result.schema_version == CANDIDATE_RESULT_SCHEMA
    assert calls == []
    text = deliver_result_sync(result)
    assert len(calls) == 1 and calls[0] is result
    assert text == compact_json(dump(result))
