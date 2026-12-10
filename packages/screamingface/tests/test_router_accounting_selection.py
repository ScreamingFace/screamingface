from copy import deepcopy
from typing import Any

import _router_envelopes as env
import pytest
from test_accounting_breakdown import accounting, replace
from test_report_panel import candidate, case
from test_router_subset_vote_metadata import PINS

import screamingface as sf
from screamingface._evaluation.candidate import compile_candidate
from screamingface._evaluation.router_accounting import router_accounting_plan
from screamingface._evaluation.router_topology import check_router_admit
from screamingface._operation_bindings import block_join
from screamingface._ui.accounting_view import case_accounting
from screamingface.case_result import CaseOperation
from screamingface.operation import OperationInfo
from screamingface.report import CandidateResult
from screamingface.url4 import _decode_candidate

GENERAL, DEFAULT = "acme/general", "acme/default"


def _single(
    *, default: str | None = None, regex: bool = False, llm: bool = False, multi: bool = True
) -> sf.Router:
    classifier: Any = sf.ScoringClassifier(env.CLASSIFIER)
    if regex:
        classifier = sf.RegexClassifier([("code", "code"), ("math", "math")], multi=multi)
    elif llm:
        classifier = sf.LLMClassifier(env.CLASSIFIER, labels=["code", "math"], multi=multi)
    return sf.Router(
        classifier=classifier,
        policy=sf.RoutingPolicy(match="exact" if regex or llm else "best"),
        select="one",
        candidates={"code": {"model": env.CODE}, "math": {"model": env.MATH}},
        default=default,
    )


def _subset(kind: str, *, default: str | None = None, first_label: str = "code") -> sf.Router:
    return sf.Router(
        classifier=sf.LLMClassifier(
            env.CLASSIFIER, labels=[first_label, "math", "general"], multi=True
        ),
        policy=sf.RoutingPolicy(match="exact"),
        select="all",
        candidates={
            first_label: {"model": env.CODE},
            "math": {"model": env.MATH},
            "general": {"model": GENERAL},
        },
        default=default,
        synthesizer=env.FALLBACK if kind == "model" else sf.Vote(),
        quorum="all" if default is not None else 1,
    )


def _result(
    recipe: sf.Router,
    record: dict[str, Any],
    retained: list[CaseOperation],
) -> CandidateResult:
    compiled = compile_candidate(
        recipe, operators=PINS if isinstance(recipe.synthesizer, sf.Vote) else None
    )
    decoded = _decode_candidate(compiled.url4)
    routes = {name: value.model for name, value in decoded.calls.items()}
    envelope = check_router_admit(decoded.candidate, decoded.topology, routes)
    checked = deepcopy(record) | {
        "router": block_join(decoded.topology.binding),
        "revision": envelope["revision"],
        "revision_scheme": envelope["revision_scheme"],
    }
    join = next(value.id for value in compiled.operations if value.kind == "router")
    retained.append(CaseOperation(join, "answer", "stop", None, router=checked))
    selected_case = replace(case(), operations=tuple(retained))
    return replace(
        candidate("triage", 1.0, cases=(selected_case,)),
        kind="router",
        url4=compiled.url4,
        models=compiled.models,
        operations=compiled.operations,
        usage=sf.Usage(input_tokens=99, output_tokens=33, cost_usd="9"),
        run_cost_status=None,
    )


def _measured(model: str, *, cost: str | None = "0", hit: bool = False) -> sf.OperationAccounting:
    if not hit:
        return accounting(cost, request_model=model)
    return accounting(
        "0",
        request_model=model,
        usage=sf.Usage(input_tokens=0, output_tokens=0, cost_usd="0"),
        cache=sf.OperationCache(hits=1, misses=0, bypasses=0, unknown=0),
    )


def _partial(kind: str, *, floor: int = 1) -> dict[str, Any]:
    record = env.subset(
        env.synthesis(kind, "answered", billed=False if kind == "model" else None), "answered"
    )
    record = deepcopy(record)
    record["quorum"]["floor"] = floor
    return record


def _subset_none(outcome: str = "no_selection") -> dict[str, Any]:
    return env.decision(
        policy=dict(env.EXACT_ALL),
        evidence={"source": "llm", "labels": [], "unknown": ["other"], "parse": "unrecognized"},
        outcome=outcome,
        reason="unknown_only",
        selected=[],
        unknown_labels=["other"],
        classifier_call=env.call("selector_1", billed=False),
        branches=[]
        if outcome == "no_selection"
        else [env.branch("default", DEFAULT, billed=False)],
        status="abstained" if outcome == "no_selection" else "answered",
    )


def _generation(result: CandidateResult):
    return result.accounting.by_stage["generation"]


def _ids(result: CandidateResult, stage: str | None = None) -> list[str]:
    rows = result.accounting.rows
    return [row.operation_id for row in rows if stage is None or row.stage == stage]


def _members(*, hit: bool = False) -> list[CaseOperation]:
    return [
        CaseOperation("op_model_1", "answer", "stop", _measured(env.CODE, hit=hit)),
        CaseOperation("op_model_2", "answer", "stop", _measured(env.MATH, hit=hit)),
    ]


def test_single_and_no_selection_suppress_only_calls_proven_unopened() -> None:
    result = _result(_single(), env.decision(), _members()[:1])
    assert (_generation(result).calls, _generation(result).usage.input_tokens) == (1, 10)
    assert set(result.accounting.by_model) == {env.CODE} and _ids(result) == ["op_model_1"]
    assert "Unknown model" not in case_accounting(result)[1]
    subset = _result(
        _subset("model"),
        _subset_none(),
        [CaseOperation("op_selector_1", "other", "stop", _measured(env.CLASSIFIER))],
    )
    assert _ids(subset) == ["op_selector_1"] and "generation" not in subset.accounting.by_stage
    selected = _result(
        _subset("model", default=DEFAULT),
        _partial("model", floor=2),
        [
            CaseOperation("op_selector_1", "code", "stop", _measured(env.CLASSIFIER)),
            *_members(),
            CaseOperation("op_synthesis_1", "written", "stop", _measured(env.FALLBACK)),
        ],
    )
    assert "op_model_4" not in _ids(selected)
    assert selected.accounting.by_operation[("synthesis", "op_synthesis_1")].calls == 1
    default = _result(
        _subset("model", default=DEFAULT),
        _subset_none("default"),
        [
            CaseOperation("op_selector_1", "other", "stop", _measured(env.CLASSIFIER)),
            CaseOperation("op_model_4", "fallback", "stop", _measured(DEFAULT)),
        ],
    )
    assert _ids(default) == ["op_selector_1", "op_model_4"]


@pytest.mark.parametrize("kind", ["model", "vote"])
def test_partial_subset_counts_only_selected_candidates(kind: str) -> None:
    retained = [
        CaseOperation("op_selector_1", "code", "stop", _measured(env.CLASSIFIER)),
        *_members(),
    ]
    if kind == "model":
        retained.append(CaseOperation("op_synthesis_1", "written", "stop", _measured(env.FALLBACK)))
    result = _result(_subset(kind), _partial(kind), retained)
    assert (_generation(result).calls, _generation(result).usage.input_tokens) == (2, 20)
    assert _ids(result, "generation") == ["op_model_1", "op_model_2"]
    if kind == "model":
        for observed in (False, True):
            operations = _members()
            if observed:
                operations.append(CaseOperation("op_synthesis_1", "written", "stop", None))
            missing = _result(_subset("model"), _partial("model"), operations)
            assert missing.accounting.by_stage["synthesis"].calls is None
            assert "op_synthesis_1" in _ids(missing)
        return
    recipe = _subset("vote")
    first = _result(recipe, _partial("vote"), _members(hit=True))
    second_record = _partial("vote")
    second_record["evidence"]["labels"] = ["general"]
    second_record["selected"] = [{"index": 2, "label": "general", "model": GENERAL}]
    second_record["branches"] = [env.branch("candidate", GENERAL, 2, "general", billed=False)]
    second_record["quorum"].update(selected=1, answered=1)
    second = _result(
        recipe,
        second_record,
        [CaseOperation("op_model_3", "answer", "stop", _measured(GENERAL, hit=True))],
    ).cases[0]
    result = replace(first, cases=(first.cases[0], replace(second, case_id=2)))
    summary = _generation(result)
    assert (summary.calls, summary.usage.input_tokens, summary.usage.cost_usd) == (3, 0, 0)
    assert summary.cache is not None and (summary.cache.hits, summary.cache.misses) == (3, 0)


@pytest.mark.parametrize("attempted", [False, True])
def test_selected_missing_subset_member_stays_unknown(attempted: bool) -> None:
    record = _partial("vote")
    record["evidence"] = {**env.SELECTOR_SUBSET, "labels": ["math", "code", "general"]}
    selected = [*record["selected"], {"index": 2, "label": "general", "model": GENERAL}]
    branches = list(record["branches"])
    if attempted:
        branches.append(
            env.branch(
                "candidate", GENERAL, 2, "general", status="failed", code="aigateway_http_403"
            )
        )
    record.update(
        selected=selected, branches=branches, quorum={"floor": 1, "selected": 3, "answered": 2}
    )
    result = _result(_subset("vote"), record, _members())
    assert _generation(result).calls is None
    assert _ids(result, "generation") == ["op_model_1", "op_model_2", "op_model_3"]


def test_unpriced_failed_and_cross_record_rows_stay_conservative() -> None:
    failed = _result(_single(), env.generate_failed(), _members()[:1])
    unmeasured = _result(
        _single(), env.decision(), [CaseOperation("op_model_1", "answer", "stop", None)]
    )
    assert _generation(failed).calls is None and _ids(failed) == ["op_model_1", "op_model_2"]
    assert _generation(unmeasured).calls is None and _ids(unmeasured) == ["op_model_1"]
    unpriced = _result(
        _single(),
        env.decision(),
        [CaseOperation("op_model_1", "answer", "stop", _measured(env.CODE, cost=None))],
    )
    assert (_generation(unpriced).calls, _generation(unpriced).usage.cost_usd) == (1, None)
    assert all(value.charges is None for value in unpriced.cases[0].operations or ())
    contradictory = _result(_single(default=DEFAULT), env.decision(), _members())
    assert _generation(contradictory).calls is None
    assert _ids(contradictory) == ["op_model_1", "op_model_2", "op_model_3"]
    valid = _result(_single(), env.decision(), _members()[:1])
    assert valid.cases[0].operations is not None
    join = next(op for op in valid.cases[0].operations if op.router is not None)
    assert join.router is not None
    revision = replace(
        valid,
        cases=(
            replace(
                valid.cases[0],
                operations=tuple(
                    replace(op, router={**join.router, "revision": "sha256:" + "f" * 64})
                    if op.operation_id == join.operation_id
                    else op
                    for op in valid.cases[0].operations
                ),
            ),
        ),
    )
    extra = replace(
        valid,
        operations=(
            *valid.operations,
            OperationInfo(id="op_extra", kind="synthesis", label="extra"),
        ),
    )
    kind = replace(
        valid,
        operations=tuple(
            replace(op, kind="synthesis") if op.id == "op_model_2" else op
            for op in valid.operations
        ),
    )
    assert (_generation(valid).calls, _ids(valid)) == (1, ["op_model_1"])
    assert _generation(revision).calls is None and _ids(revision) == ["op_model_1", "op_model_2"]
    assert _ids(extra) == ["op_model_1", "op_model_2", "op_extra"]
    assert _ids(kind) == ["op_model_1", "op_model_2"]


def test_c5_model_label_failed_status_and_default_inconsistencies_fail_closed() -> None:
    wrong_model = env.decision(
        selected=[{"index": 0, "label": "code", "model": "acme/not-code"}],
        branches=[env.branch("candidate", "acme/not-code", 0, "code")],
    )
    model_result = _result(_single(), wrong_model, _members()[:1])
    wrong_label = _partial("vote")
    wrong_label["evidence"] = {**env.SELECTOR_SUBSET, "labels": ["code", "math"]}
    wrong_label["selected"][0]["label"], wrong_label["selected"][1]["label"] = "code", "math"
    wrong_label["branches"][0]["label"], wrong_label["branches"][1]["label"] = "math", "code"
    label_result = _result(_subset("vote"), wrong_label, _members())
    synthesis_result = _result(_subset("vote"), _partial("model"), _members())
    wrong_policy = _subset_none()
    wrong_policy["policy"]["select"] = "one"
    wrong_policy["evidence"].update(labels=[], unknown=[], parse="unparsed")
    wrong_policy["unknown_labels"], wrong_policy["reason"] = [], "empty"
    policy_result = _result(
        _subset("vote"),
        wrong_policy,
        [CaseOperation("op_selector_1", "other", "stop", _measured(env.CLASSIFIER))],
    )
    wrong_binding = _partial("vote")
    wrong_binding["classifier_call"]["binding"] = "selector_2"
    classifier_result = _result(_subset("vote"), wrong_binding, _members())
    failed_subset = _partial("vote")
    failed_subset.update(
        status="failed",
        failure={"phase": "synthesize", "code": "quorum_not_met"},
        synthesis=env.synthesis("vote", "failed", None, "quorum_not_met"),
    )
    failed_result = _result(_subset("vote"), failed_subset, _members())
    wrong_default = _result(
        _single(default=DEFAULT),
        env.default_route(),
        [CaseOperation("op_model_3", "fallback", "stop", _measured(DEFAULT))],
    )
    impossible = _result(
        _single(default=DEFAULT, regex=True),
        env.no_selection(),
        [CaseOperation("op_model_3", "fallback", "stop", _measured(DEFAULT))],
    )
    assert _generation(model_result).calls is None
    for result in (label_result, synthesis_result, policy_result, classifier_result, failed_result):
        assert _generation(result).calls is None
        assert _ids(result, "generation") == ["op_model_1", "op_model_2", "op_model_3"]
    for result in (wrong_default, impossible):
        assert _generation(result).calls is None
        assert _ids(result) == ["op_model_1", "op_model_2", "op_model_3"]


def test_definition_dependent_evidence_and_quorum_fail_closed() -> None:
    short_unknown = _subset_none()
    short_unknown["evidence"]["unknown"] = short_unknown["unknown_labels"] = ["code"]
    selector = CaseOperation("op_selector_1", "other", "stop", _measured(env.CLASSIFIER))
    unknown_result = _result(_subset("vote"), short_unknown, [selector])
    wrong_quorum = _partial("vote")
    wrong_quorum["quorum"]["floor"] = 2
    quorum_result = _result(_subset("vote"), wrong_quorum, _members())
    bogus_labels = _subset_none()
    bogus_labels["policy"]["select"] = "one"
    bogus_labels["evidence"].update(labels=["code", "CODE"], unknown=[], parse="ok")
    bogus_labels["unknown_labels"], bogus_labels["reason"] = [], "multiple_selected"
    bogus_result = _result(_single(llm=True), bogus_labels, [selector])
    sharp, long_label, truncated = _subset_none(), "x" * 32, _subset_none()
    sharp["evidence"]["unknown"] = sharp["unknown_labels"] = ["ß"]
    sharp_result = _result(_subset("vote", first_label="ss"), sharp, [selector])
    truncated["evidence"]["unknown"] = truncated["unknown_labels"] = [long_label + "y" * 32]
    truncated_result = _result(_subset("vote", first_label=long_label), truncated, [selector])
    for result in (unknown_result, quorum_result):
        assert _generation(result).calls is None
        assert _ids(result, "generation") == ["op_model_1", "op_model_2", "op_model_3"]
    assert _generation(bogus_result).calls is None
    assert _ids(bogus_result, "generation") == ["op_model_1", "op_model_2"]
    assert _ids(sharp_result) == _ids(truncated_result) == ["op_selector_1"]


def test_classifier_multi_matches_admitted_definition() -> None:
    selector = CaseOperation("op_selector_1", "other", "stop", _measured(env.CLASSIFIER))
    (multi_record := _subset_none())["policy"]["select"] = "one"
    multi_record["evidence"].update(labels=["code", "math"], unknown=[], parse="ok")
    multi_record["unknown_labels"], multi_record["reason"] = [], "multiple_selected"
    multi_record["outcome"], multi_record["status"] = "default", "answered"
    multi_record["branches"] = [env.branch("default", DEFAULT, billed=False)]
    default_op = CaseOperation("op_model_3", "fallback", "stop", _measured(DEFAULT))
    multi_results = []
    for source in ("llm", "regex"):
        record = deepcopy(multi_record)
        record["evidence"]["source"] = source
        record["classifier_call"] = record["classifier_call"] if source == "llm" else None
        for multi in (True, False):
            recipe = _single(default=DEFAULT, multi=multi, **{source: True})
            retained = [default_op, *([selector] if source == "llm" else [])]
            multi_results.append(_result(recipe, record, retained))
    assert tuple(_generation(result).calls for result in multi_results) == (1, None, 1, None)


def test_scoring_partition_matches_admitted_candidates() -> None:
    wrong_model, incomplete = env.decision(), env.decision()
    wrong_model["evidence"]["model"] = "acme/not-the-classifier"
    incomplete["evidence"]["scores"] = incomplete["evidence"]["scores"][:1]
    known, omitted = env.decision(), env.decision()
    known.update(
        outcome="default",
        reason="unknown_selected",
        selected=[],
        unknown_labels=["code"],
        branches=[env.branch("default", DEFAULT)],
    )
    known_result = _result(
        _single(default=DEFAULT),
        known,
        [CaseOperation("op_model_3", "fallback", "stop", _measured(DEFAULT))],
    )
    omitted["evidence"]["scores"].append({"label": "other", "score": 0.0})
    valid = deepcopy(omitted)
    valid["unknown_labels"] = ["other"]
    for record in (wrong_model, incomplete, omitted):
        result = _result(_single(), record, _members()[:1])
        assert _generation(result).calls is None
        assert _ids(result, "generation") == ["op_model_1", "op_model_2"]
    assert _generation(known_result).calls is None
    assert _ids(known_result, "generation") == ["op_model_1", "op_model_2", "op_model_3"]
    valid_result = _result(_single(), valid, _members()[:1])
    assert (_generation(valid_result).calls, _ids(valid_result)) == (1, ["op_model_1"])


def test_older_malformed_duplicate_and_non_router_controls_remain_conservative() -> None:
    valid = _result(_single(), env.decision(), [])
    old = replace(valid, url4="(model_1:0.0:/acme/code($input)!'')!'$model_1'")
    missing = replace(valid, cases=(replace(valid.cases[0], operations=()),))
    assert valid.cases[0].operations is not None
    join = next(op for op in valid.cases[0].operations if op.router is not None)
    duplicate = replace(
        valid, cases=(replace(valid.cases[0], operations=(*valid.cases[0].operations, join)),)
    )
    for result in (old, missing):
        assert _generation(result).calls is None
    assert duplicate.accounting.consistent is False
    model = replace(candidate("model", 1.0), cases=(replace(case(), operations=()),))
    gate = replace(valid, kind="gate")
    assert _generation(model).calls is None and _ids(model) == ["op"]
    assert _generation(gate).calls is None and _ids(gate) == ["op_model_1", "op_model_2"]
    malformed = _result(_single(), env.decision(), [])
    plan = router_accounting_plan("router", malformed.url4, malformed.operations)
    assert plan is not None and plan._selected({"index": 0, "model": env.CODE}) is None
    folded = replace(plan, candidate_labels=("code", "CODE"), classifier=("llm", None, None, False))
    same = {"evidence": {"labels": ["code", "CODE"]}, "unknown_labels": []}
    mixed = {"evidence": {"labels": ["code"]}, "unknown_labels": ["other"]}
    assert folded._same_unknown_tokens(same) and not folded._same_unknown_tokens(mixed)
    result = _result(
        _subset("model"),
        _partial("model"),
        [
            CaseOperation("op_selector_1", "code", "stop", _measured(env.CLASSIFIER)),
            *_members(),
            CaseOperation("op_synthesis_1", "written", "stop", _measured(env.FALLBACK)),
        ],
    )
    wire, retained = result.to_dict(), result.cases[0].operations
    answers, trace = result.cases[0].answers(), result.cases[0].trace()
    assert result.accounting.unattributed_cost_usd == 9 and dict(result.accounting.by_member) == {}
    assert result.to_dict() == wire and result.cases[0].operations == retained
    assert result.cases[0].answers() == answers and result.cases[0].trace() == trace
    assert _ids(result) == ["op_selector_1", "op_model_1", "op_model_2", "op_synthesis_1"]
