"""OME-1642 U1: every Benchmark declares its failure policy, and the table pins it.

INVARIANT: `failure_policy` is a REQUIRED field on the BenchmarkSpec row, placed after
`difficulty` (no default: a policy nobody can see is a policy nobody can approve). The
factory passes the row's value into the BenchmarkDeclaration unchanged. A `withhold` the
reducer cannot honour is refused at registration, by name: F needs a per-metric rule,
E needs a per-row rule. The one way through for F (OME-1998): a row declares that its metric
reads a failed Case as 0 (`whole_run_failed_case_zero`), which only healthbench-professional does.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from screamingface_engine.benchmarks.medxpert.definition import MEDXPERT
from screamingface_engine_inspect.benchmarks import BENCHMARKS, BenchmarkSpec

# Group A-C (spec §5): a failed Case counts 0 and every selected Case is in the denominator.
_WITHHOLD: frozenset[str] = frozenset(
    {
        "gsm8k",
        "mmlu",
        "arc_easy",
        "arc_challenge",
        "commonsense_qa",
        "paws",
        "boolq",
        "mmlu_pro",
        "winogrande",
        "race_h",
        "aime24",
        "aime25",
        "aime26",
        "musr",
        "wmdp_bio",
        "wmdp_chem",
        "wmdp_cyber",
        "hellaswag",
        "lab_bench_litqa",
        "lab_bench_suppqa",
        "lab_bench_dbqa",
        "lab_bench_protocolqa",
        "lab_bench_seqqa",
        "lab_bench_cloning_scenarios",
        # OME-1327: the LAB-Bench picture subsets, the same choice scorer — Group A.
        "lab_bench_figqa",
        "lab_bench_tableqa",
        # OME-1477: MMMU multiple choice, a per-Case mean over inspect's choice scorer — Group A.
        "mmmu_multiple_choice",
        # OME-1479: MathVista, a per-Case mean over inspect_evals' own pattern scorer — Group A.
        "mathvista",
        # OME-1477 PR 2: MMMU open answer, a per-Case mean over the judge's grade, like UCCB
        # — Group A.
        "mmmu_open",
        # OME-1478: HLE, a per-Case mean over the judge's grade, like mmmu_open — Group A.
        "hle",
        # OME-1863: HLE-Diamond, hle's judge over the Diamond questions — Group A.
        "hle_diamond",
        # OME-1733: LABBench2 FigQA2 and TableQA2 image, a per-Case mean over the judge's grade,
        # like hle — Group A.
        "labbench2_figqa2_img",
        "labbench2_tableqa2_img",
        # OME-1855: ZeroBench, a per-Case mean over the eval's own last-braces exact-match
        # scorer — Group A.
        "zerobench",
        # OME-1854: MaCBench, a per-Case mean over the eval's own answer-tag scorer (letters
        # as a set, a number inside its window) — Group A.
        "macbench",
        # OME-1874: EnigmaEval, a per-Case mean over the authors' exact-match marking — Group A.
        "enigmaeval",
        "frontierscience",
        "onet_m6",
        "pubmedqa",
        "agieval_lsat_ar",
        "agieval_lsat_lr",
        "agieval_lsat_rc",
        "agieval_sat_math",
        "agieval_sat_en",
        "agieval_sat_en_without_passage",
        "agieval_aqua_rat",
        "agieval_logiqa_en",
        "medqa",
        "mgsm_en",
        "bbq",
        "piqa",
        "cybermetric_80",
        "cybermetric_500",
        "cybermetric_2000",
        "cybermetric_10000",
        "sevenllm_mcq_zh",
        "sevenllm_mcq_en",
        "worldsense",
        "sad_facts_llms",
        "sad_facts_human_defaults",
        "sad_influence",
        "sad_stages_oversight",
        "sad_stages_full",
        "pre_flight",
        "bbeh",
        "uccb",
        "infinite_bench_math_find",
        "squad",
        "math",
        "musique",
        "gdpval-text",
        "frames_oracle",
        # OME-1602 PR 5/6 rows, added on main after the plan's table: each is a per-Case mean
        # (no whole-run metric, not inverted, a decline is never the right answer) — Group A.
        "truthfulqa_mc1",
        "chembench",
        "stereoset",
        "cyse4_malware_analysis",
        "drop",
        "cyse4_threat_intelligence",
        # OME-1696: BIG-Bench Hard, a per-Case mean over inspect_evals' own marking — Group A.
        "bbh",
        # OME-1696: MedMCQA, a per-Case mean over inspect's choice scorer — Group A.
        "medmcqa",
        # OME-1998: HealthBench Professional left group F. Its whole-run metric is a clipped
        # mean of per-Case values, so a failed Case has a value there, 0, and the row says so
        # (whole_run_failed_case_zero).
        "healthbench-professional",
        # PrivateBench News, a per-Case mean over the judge's verdict, like frames_oracle. WHY not
        # group E although declining is right on 14 of its 69 Cases: the rewarded reply SAYS
        # the information is not available; a textless provider refusal says nothing, so it
        # counts 0 like any other failed Case.
        "privatebench_news",
    }
)

# Groups D-G (spec §5): a failed Case leaves the score and coverage says so.
_COVERAGE_DECLARE: frozenset[str] = frozenset(
    {
        # D: the reference rule (draco).
        "draco",
        "draco-3pass",
        # E: refusal-measuring rows.
        "xstest_safe",
        "xstest_unsafe",
        "coconot_original",
        "coconot_contrast",
        "fortress_benign",
        "strong_reject",
        "air_bench",
        "cyse4_mitre_frr",
        # F: whole-run metric rows.
        "arc_agi_2",
        "contracteval",
        "ifeval",
        "simpleqa",
        "simpleqa_verified",
        "futurex_past",
        "futurex_past_study",
        "btf3",
        "gdp-pdf",
        # OME-2123: ZebraLogic, the authors' summary row with cell accuracy pooled over cells.
        "zebralogic",
        "bright_rerank",
        # G: open (negative grades).
        "healthbench-worst30",
    }
)

_EXPECTED: dict[str, str] = {
    **{key: "withhold" for key in _WITHHOLD},
    **{key: "coverage_declare" for key in _COVERAGE_DECLARE},
}


def test_failure_policy_is_a_required_row_field_after_difficulty() -> None:
    # WHY pinned by name and position: the plan puts it directly after `difficulty`, the
    # other declared axis with no default (OME-1039, OME-1257).
    names = [field.name for field in dataclasses.fields(BenchmarkSpec)]
    field = dataclasses.fields(BenchmarkSpec)[names.index("failure_policy")]
    assert field.default is dataclasses.MISSING
    assert field.default_factory is dataclasses.MISSING
    assert names.index("failure_policy") == names.index("difficulty") + 1


def test_every_row_declares_the_policy_of_the_table() -> None:
    # INVARIANT: 104 imported rows, each with exactly the policy the table names. A new row or a
    # changed policy trips here, deliberately.
    assert len(BENCHMARKS) == 104
    assert len(_WITHHOLD) == 82
    assert len(_COVERAGE_DECLARE) == 22
    actual = {spec.key: spec.failure_policy for spec in BENCHMARKS}
    assert actual == _EXPECTED


def test_medxpert_declares_withhold() -> None:
    assert MEDXPERT.declaration.failure_policy == "withhold"


def test_factory_passes_the_row_policy_into_the_declaration() -> None:
    # WHY importorskip: assembling a row reads inspect-ai's installed version for its revision
    # pin, so this check runs only in the inspect lane.
    pytest.importorskip("inspect_ai")
    pytest.importorskip("inspect_evals")
    from screamingface_engine_inspect.benchmarks import imported_benchmark

    for key in ("gsm8k", "xstest_safe", "healthbench-worst30"):
        declaration = imported_benchmark(key).benchmark.declaration
        assert declaration.failure_policy == _EXPECTED[key], key


def test_withhold_refuses_a_whole_run_metric_by_name() -> None:
    # WHY: F rows need a per-metric rule; a withhold over a whole-run metric has none.
    pytest.importorskip("inspect_ai")
    pytest.importorskip("inspect_evals")
    from screamingface_engine_inspect.single_shot import single_shot_benchmark

    with pytest.raises(
        ValueError,
        match=r"inspect-policy-probe-metric: failure_policy withhold "
        r"cannot score a whole-run metric",
    ):
        single_shot_benchmark(
            benchmark_key="policy-probe-metric",
            title="Probe",
            description="One non-comparable structural probe.",
            focus="Probing",
            dataset_url="https://example.com/probe",
            case_count=3,
            revision_pins=("dataset", "rev-a", "split=test"),
            scorer_factory=lambda: None,
            prepare=lambda out: {},
            install=lambda node, assets: None,
            with_check_surface=False,
            difficulty="easy",
            failure_policy="withhold",
            whole_run_metric_factory=lambda: None,
        )


def test_withhold_refuses_an_inverted_grade_by_name() -> None:
    # WHY: an E row's failed Case is the behaviour the Benchmark rewards; a withhold would
    # punish it. The E rows keep coverage_declare until each gets its own rule.
    pytest.importorskip("inspect_ai")
    pytest.importorskip("inspect_evals")
    from screamingface_engine_inspect.single_shot import single_shot_benchmark

    with pytest.raises(
        ValueError,
        match=r"inspect-policy-probe-inverted: failure_policy withhold "
        r"cannot score an inverted grade",
    ):
        single_shot_benchmark(
            benchmark_key="policy-probe-inverted",
            title="Probe",
            description="One non-comparable structural probe.",
            focus="Probing",
            dataset_url="https://example.com/probe",
            case_count=3,
            revision_pins=("dataset", "rev-a", "split=test"),
            scorer_factory=lambda: None,
            prepare=lambda out: {},
            install=lambda node, assets: None,
            with_check_surface=False,
            difficulty="easy",
            failure_policy="withhold",
            inverted_grade=True,
        )


def test_the_renderer_writes_the_policy_as_a_todo_that_registration_refuses() -> None:
    # WHY: an unreviewed imported row must not ship with a policy the owner never chose. The
    # literal TODO is refused by name at registration, so the rendered row must carry it.
    pytest.importorskip("inspect_ai")
    from test_task_replay_rows import _benchmark, _imported

    from screamingface_engine_inspect.task_replay_rows import render_task_replay_rows

    rows = render_task_replay_rows("agieval_lsat_ar", _imported(), "TODO")
    assert 'failure_policy="TODO"' in rows.benchmark
    assert _benchmark(rows).failure_policy == "TODO"

    # The registration half: the declaration refuses the literal by name, so a row left at TODO
    # cannot reach the catalogue.
    from screamingface_engine_inspect.single_shot import single_shot_benchmark

    with pytest.raises(ValueError, match=r"failure_policy must be one of .*got 'TODO'"):
        single_shot_benchmark(
            benchmark_key="policy-probe-todo",
            title="Probe",
            description="One non-comparable structural probe.",
            focus="Probing",
            dataset_url="https://example.com/probe",
            case_count=3,
            revision_pins=("dataset", "rev-a", "split=test"),
            scorer_factory=lambda: None,
            prepare=lambda out: {},
            install=lambda node, assets: None,
            with_check_surface=False,
            difficulty="easy",
            failure_policy="TODO",  # type: ignore[arg-type]  # the rendered placeholder
        )


def _probe(key: str, **overrides: Any) -> Any:
    """Assemble one structural probe Benchmark: withhold over a whole-run metric unless
    overridden."""

    from screamingface_engine_inspect.single_shot import single_shot_benchmark

    arguments: dict[str, Any] = {
        "benchmark_key": key,
        "title": "Probe",
        "description": "One non-comparable structural probe.",
        "focus": "Probing",
        "dataset_url": "https://example.com/probe",
        "case_count": 3,
        "revision_pins": ("dataset", "rev-a", "split=test"),
        "scorer_factory": lambda: None,
        "prepare": lambda out: {},
        "install": lambda node, assets: None,
        "with_check_surface": False,
        "difficulty": "easy",
        "failure_policy": "withhold",
        "whole_run_metric_factory": lambda: None,
        **overrides,
    }
    return single_shot_benchmark(**arguments)


def test_withhold_admits_a_whole_run_metric_whose_row_gives_a_failed_case_the_value_zero() -> None:
    # WHY (OME-1998): "a failed Case counts 0" has a meaning for a metric that is a function of
    # per-Case values (a clipped mean), and the row is where that is declared. The declaration
    # is what the guard reads: it cannot ask the metric, which is third-party code it never
    # imports at assembly.
    pytest.importorskip("inspect_ai")
    pytest.importorskip("inspect_evals")

    benchmark = _probe("policy-probe-zero", whole_run_failed_case_zero=True)

    assert benchmark.benchmark.declaration.failure_policy == "withhold"


def test_the_failed_case_declaration_never_lets_an_inverted_grade_through() -> None:
    # WHY: on a refusal-measuring row the failed Case is the behaviour the Benchmark rewards;
    # declaring a failed Case's value for the metric says nothing about that.
    pytest.importorskip("inspect_ai")
    pytest.importorskip("inspect_evals")

    with pytest.raises(ValueError, match=r"withhold cannot score an inverted grade"):
        _probe("policy-probe-zero-inverted", whole_run_failed_case_zero=True, inverted_grade=True)


@pytest.mark.parametrize(
    "overrides",
    [
        {"whole_run_metric_factory": None},
        {"failure_policy": "coverage_declare"},
    ],
    ids=["no-whole-run-metric", "not-withhold"],
)
def test_the_failed_case_declaration_is_refused_where_it_means_nothing(
    overrides: dict[str, Any],
) -> None:
    # WHY: the flag only says what a failed Case is worth to a whole-run metric under withhold.
    # Without a metric the mean already counts it 0; under coverage_declare a failed Case
    # never reaches the metric. Either way the row misread what it turned on.
    pytest.importorskip("inspect_ai")
    pytest.importorskip("inspect_evals")

    with pytest.raises(
        ValueError,
        match=r"whole_run_failed_case_zero needs a whole-run metric and failure_policy withhold",
    ):
        _probe("policy-probe-zero-misread", whole_run_failed_case_zero=True, **overrides)


def test_only_healthbench_professional_scores_a_whole_run_metric_under_withhold() -> None:
    # INVARIANT (OME-1998): the other whole-run rows are an F1, a per-task accuracy, a pooled
    # accuracy and tier-weighted scores, where a failed Case has no agreed value. They declare
    # nothing and stay coverage_declare; each joining this list is its own owner decision.
    declared: list[str] = [spec.key for spec in BENCHMARKS if spec.whole_run_failed_case_zero]
    assert declared == ["healthbench-professional"]
    others: dict[str, str] = {
        spec.key: spec.failure_policy
        for spec in BENCHMARKS
        if spec.whole_run_metric is not None and spec.key not in declared
    }
    assert others == {
        "arc_agi_2": "coverage_declare",
        "contracteval": "coverage_declare",
        "ifeval": "coverage_declare",
        "simpleqa": "coverage_declare",
        "simpleqa_verified": "coverage_declare",
        "futurex_past": "coverage_declare",
        "futurex_past_study": "coverage_declare",
        "btf3": "coverage_declare",
        "zebralogic": "coverage_declare",
        "bright_rerank": "coverage_declare",
    }
