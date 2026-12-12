# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""Capture keeps each Case's dataset id beside it, and says what kind of ids they are (OME-1821).

FEATURE (OME-1821): Case Preparation drops the Sample id once the Cases are numbered; capture
now returns ``str(sample.id)`` per kept Case beside the prepared records, never inside them.

INVARIANT (D2): ids are ``positional`` when any is missing or they are exactly the integers
1..N inspect's ``auto_id`` gives, ``repeated`` when two kept Cases share one, else ``dataset``.
INVARIANT: ``captured_case_records`` returns the same records as before; the Case Digest of
every sealed Benchmark depends on it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("inspect_ai")

from inspect_ai import Task  # noqa: E402
from inspect_ai.dataset import MemoryDataset, Sample, json_dataset  # noqa: E402

from screamingface_engine_inspect.capture import (  # noqa: E402
    captured_case_records,
    captured_cases_with_ids,
)
from screamingface_engine_inspect.prepare import TaskReplayCasesSpec  # noqa: E402

_UNSEALED: str = "0" * 64


def _spec(**overrides: Any) -> TaskReplayCasesSpec:
    fields: dict[str, Any] = {"task": "stand_in:task", "case_count": 1, "case_digest": _UNSEALED}
    fields.update(overrides)
    return TaskReplayCasesSpec(**fields)


def _task(ids: list[Any]) -> Task:
    """A Task over one Sample per id, each asking a distinct question (inspect's default solver)."""

    samples: list[Sample] = [
        Sample(input=f"Question {index}?", target="x", id=sample_id)
        for index, sample_id in enumerate(ids)
    ]
    return Task(dataset=MemoryDataset(samples))


def test_string_ids_are_dataset_ids_in_case_order() -> None:
    prepared, sample_ids, kind = captured_cases_with_ids(
        _task(["1355683c-a", "9f00-b", "77-c"]), _spec()
    )

    assert sample_ids == ["1355683c-a", "9f00-b", "77-c"]
    assert [item["case"]["id"] for item in prepared] == [1, 2, 3]
    assert kind == "dataset"


def test_ids_follow_the_kept_cases_after_exclusions() -> None:
    prepared, sample_ids, kind = captured_cases_with_ids(
        _task(["q-a", "q-b", "q-c"]), _spec(excluded_sample_ids=("q-b",))
    )

    assert sample_ids == ["q-a", "q-c"]
    assert [item["case"]["input"] for item in prepared] == ["Question 0?", "Question 2?"]
    assert kind == "dataset"


def test_a_missing_id_makes_the_ids_positional() -> None:
    _, sample_ids, kind = captured_cases_with_ids(_task(["q-a", None]), _spec())

    assert sample_ids == ["q-a", None]
    assert kind == "positional"


def test_auto_ids_one_to_n_are_positional(tmp_path: Path) -> None:
    """inspect's own ``auto_id=True`` reader numbers the rows 1..N in load order."""

    rows: Path = tmp_path / "rows.jsonl"
    rows.write_text(
        "".join(json.dumps({"input": f"Question {n}?", "target": "x"}) + "\n" for n in range(3)),
        encoding="utf-8",
    )
    task: Task = Task(dataset=json_dataset(str(rows), auto_id=True))

    _, sample_ids, kind = captured_cases_with_ids(task, _spec())

    assert sample_ids == ["1", "2", "3"]
    assert kind == "positional"


def test_integers_one_to_n_before_an_exclusion_are_still_positional() -> None:
    """WHY over every yielded Sample: an exclusion leaves 1, 3 kept, still positions."""

    _, sample_ids, kind = captured_cases_with_ids(
        _task([1, 2, 3]), _spec(excluded_sample_ids=("2",))
    )

    assert sample_ids == ["1", "3"]
    assert kind == "positional"


def test_string_ids_one_to_n_are_dataset_ids() -> None:
    """D2 reads the raw type: the dataset itself wrote "1".."N" as its own ids."""

    _, _, kind = captured_cases_with_ids(_task(["1", "2", "3"]), _spec())

    assert kind == "dataset"


def test_integer_ids_that_are_not_one_to_n_are_dataset_ids() -> None:
    _, sample_ids, kind = captured_cases_with_ids(_task([10, 20, 30]), _spec())

    assert sample_ids == ["10", "20", "30"]
    assert kind == "dataset"


def test_two_equal_ids_are_repeated() -> None:
    _, _, kind = captured_cases_with_ids(_task(["q-a", "q-b", "q-a"]), _spec())

    assert kind == "repeated"


def test_an_int_and_its_string_spelling_are_the_same_id() -> None:
    """WHY by text: the table and the lookup name an id by ``str(sample.id)``."""

    _, _, kind = captured_cases_with_ids(_task([7, "7"]), _spec())

    assert kind == "repeated"


def test_the_records_wrapper_returns_the_same_records() -> None:
    task_ids: list[Any] = ["q-a", "q-b", "q-c"]

    with_ids, _, _ = captured_cases_with_ids(_task(task_ids), _spec())
    records = captured_case_records(_task(task_ids), _spec())

    assert records == with_ids
    assert all(set(item) == {"case", "grading_material"} for item in records)
