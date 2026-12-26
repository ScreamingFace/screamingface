# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""Prepare an Imported Benchmark's Cases in-process, the way Case Preparation does (OME-1460).

Since OME-1460 every Imported Benchmark is prepared by Task replay: the eval's own task
function builds its Task, and capture renders each Sample through the Task's own solvers.
Benchmark tests that need a few prepared Cases call :func:`prepare_with_stand_in_hub`, which
does exactly that with one stand-in: the eval's ``hf_dataset`` fetch returns the test's rows,
converted by the eval's own ``sample_fields``. It proves the prepared layout and the eval's
own rendering; it does not prove what the Hub serves (the replay tests and the sweep do).
"""

from __future__ import annotations

import importlib
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from unittest import mock

from inspect_ai.dataset import MemoryDataset

from screamingface_engine_inspect.capture import captured_case_records
from screamingface_engine_inspect.prepare import (
    TASK_REPLAY_CASES,
    PreparedCase,
    TaskReplayCasesSpec,
    _write_cases,
)


def prepare_with_stand_in_hub(
    benchmark_key: str, rows: list[dict[str, Any]], out: Path
) -> list[PreparedCase]:
    """Build the Benchmark's Task from its declaration over ``rows`` and write its Cases.

    Args:
        benchmark_key: a TASK_REPLAY_CASES key whose eval fetches through ``hf_dataset``.
        rows: stand-in Hub rows, in the dataset's own column names.
        out: the empty directory to prepare into (assets/<benchmark id>/).

    Returns:
        The prepared Cases, as written.
    """

    spec: TaskReplayCasesSpec = TASK_REPLAY_CASES[benchmark_key]
    module_name, _, attribute = spec.task.partition(":")
    module: Any = importlib.import_module(module_name)

    def stand_in_hub(*_: Any, sample_fields: Any, **__: Any) -> MemoryDataset:
        """The test's rows, converted by the eval's own sample_fields."""

        return MemoryDataset([sample_fields(row) for row in rows])

    # WHY INSPECT_EVAL_MODEL: as in the replay child (replay_environment), a solver that asks
    # for a model gets inspect's "none" model, never a real one (mmlu's does).
    with (
        mock.patch.object(module, "hf_dataset", stand_in_hub),
        mock.patch.dict(os.environ, {"INSPECT_EVAL_MODEL": "none/none"}),
    ):
        task: Any = getattr(module, attribute)(**(spec.task_args or {}))
        # WHY a worker thread: capture runs the solvers on its own event loop, and several
        # callers are async tests whose loop is already running.
        with ThreadPoolExecutor(max_workers=1) as pool:
            prepared: list[PreparedCase] = pool.submit(captured_case_records, task, spec).result()
    _write_cases(prepared, out)
    return prepared


def replay_in_process_over_rows(
    benchmark_key: str,
    rows: list[dict[str, Any]],
    cache_root: Path,
    *,
    shrink_named_pictures: bool = False,
) -> list[PreparedCase]:
    """Replay the Benchmark's real task in this process, with the real enforcer installed,
    over ``rows`` served as the Hub dataset; return the prepared Cases.

    Unlike :func:`prepare_with_stand_in_hub`, inspect's own ``hf_dataset`` runs, so the
    declaration's forced seeds reach inspect's shuffles; only ``datasets.load_dataset`` is a
    stand-in. Use it to test what the enforcer does to a real eval's Cases.

    ``shrink_named_pictures``: keep the row's ``shrunk_picture_sample_ids`` (OME-1970). Off by
    default, because that deviation names a real Hub row and refuses a dataset without it;
    a test whose stand-in rows carry that row turns it on.
    """

    import dataclasses
    import functools

    import datasets

    from screamingface_engine_inspect.case_sources import CaseSourceRecorder
    from screamingface_engine_inspect.task_replay import fetch_pins_of

    spec: TaskReplayCasesSpec = TASK_REPLAY_CASES[benchmark_key]
    if not shrink_named_pictures:
        spec = dataclasses.replace(spec, shrunk_picture_sample_ids=None)
    module_name, _, attribute = spec.task.partition(":")
    module: Any = importlib.import_module(module_name)
    real_load_dataset: Any = datasets.load_dataset

    @functools.wraps(real_load_dataset)  # WHY: the recorder binds arguments to this signature
    def stand_in_load_dataset(*_: Any, **__: Any) -> Any:
        """The rows, whatever was asked for."""

        return datasets.Dataset.from_list(rows)

    with (
        mock.patch.object(datasets, "load_dataset", stand_in_load_dataset),
        mock.patch.dict(
            os.environ,
            {"XDG_CACHE_HOME": str(cache_root / "xdg"), "INSPECT_EVAL_MODEL": "none/none"},
        ),
    ):
        recorder: CaseSourceRecorder = CaseSourceRecorder(cache_root)
        recorder.install(fetch_pins_of(spec))
        try:
            task: Any = getattr(module, attribute)(**(spec.task_args or {}))
            with ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(captured_case_records, task, spec).result()
        finally:
            recorder.uninstall()


#: Realistic stand-in Sample metadata for each Benchmark whose scorer reads a key (OME-1527).
#: WHY: such scorers fail loudly on a missing key, since a real Case always carries it, so a
#: lane grading over stand-in Cases hands the Benchmark the shape its real Cases have.
#: musique: a real question cites 2 to 4 gold paragraphs. ifeval: a real prompt carries at
#: least one instruction, its arguments a list parallel to the ids.
STAND_IN_METADATA: dict[str, dict[str, object]] = {
    "musique": {"supporting_idx": [3, 11]},
    "ifeval": {"instruction_id_list": ["punctuation:no_comma"], "kwargs": [{}]},
    # OME-1602: chembench's scorer picks its multiple-choice or numeric rule by task_type.
    "chembench": {"task_type": "multiple_choice_grade", "subset_name": "organic_chemistry"},
    # OME-1696: bbh's solver and scorer pick their rule by dataset_type, its metric groups by
    # dataset_name.
    "bbh": {"dataset_type": "MULTIPLE_CHOICE", "dataset_name": "date_understanding"},
    # OME-1479: mathvista's solver and scorer pick the letter or the free-form rule by
    # question_type; the stand-in Cases are multiple choice.
    "mathvista": {"question_type": "multi_choice", "answer_type": "text"},
    # OME-1854: macbench's scorer picks its multiple-choice or numeric rule by task_type and
    # its metric groups by subset_name; the stand-in Cases are multiple choice.
    "macbench": {
        "task_type": "mcq",
        "subset_name": "afm-image",
        "tolerance": 0.0,
        "relative": None,
    },
    # FutureX-Past: both scorers read the level and the typed key; level 1 is marked by rule,
    # so the stand-in lane grades it with no judge.
    "futurex_past": {"level": 1, "ground_truth": ["A"]},
    "futurex_past_study": {"level": 1, "ground_truth": ["A"]},
    # BTF-3: the scorer reads the resolution (1 = Yes) from the metadata, not the target.
    "btf3": {"outcome": 1},
    # OME-2123: ZebraLogic's scorer reads the answer grid from the metadata, not the target;
    # a real Case's smallest grid is 2 houses by 2 traits.
    "zebralogic": {
        "size": "2*2",
        "solution": {
            "header": ["House", "Name", "Drink"],
            "rows": [["1", "a", "b"], ["2", "c", "d"]],
        },
    },
    # BRIGHT reranking: the scorer maps the reply's passage numbers to these document ids and
    # the headline groups by subject.
    "bright_rerank": {"task": "biology", "doc_ids": ["doc-a", "doc-b", "doc-c"]},
    # privatebench_news: the judge is shown the question and the reference from the metadata;
    # the stand-in Cases are open questions.
    "privatebench_news": {
        "type": "open_question",
        "expected_behavior": "answer",
        "question": "What is the answer?",
        "choices": [],
        "answer_index": None,
        "reference_answer": "A",
    },
}
