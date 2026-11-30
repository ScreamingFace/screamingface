"""Saved-run and report surfaces retain strict v2 Router values without a writer."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any, cast

import pytest
from test_candidate_result_v2 import V1, _body, _candidate, _json

import screamingface as sf
from screamingface._core.ports import _RunOutcome
from screamingface._evaluation.model import _compiled_candidate
from screamingface._results.store import ResultStore
from screamingface.errors import ExecutionError


def _saved(
    directory: Path,
    *,
    run_id: str,
    body: dict,
    evaluation_id: str = "evaluation",
    candidate=None,
    expected: list[str] | None = None,
):
    from recovery_fixtures import large_report

    source = large_report(1)
    outcome = _RunOutcome(
        run_id=run_id,
        started_at=source.candidates[0].started_at,
        completed_at=source.candidates[0].completed_at,
        result_body=_json(body),
        media_type="application/json",
        root_usage=source.candidates[0].usage,
    )
    selected = _candidate() if candidate is None else candidate
    context = {
        "id": evaluation_id,
        "benchmark": asdict(source.benchmark),
        "case_count": 1,
        "candidates": expected or [selected.name],
    }
    saved = ResultStore(directory).record("http://127.0.0.1:1", selected, outcome, context)
    saved.persist_inline()
    return saved


def test_saved_v2_read_retains_router_fields_and_adds_them_to_report_v1(tmp_path: Path) -> None:
    saved = _saved(tmp_path, run_id="run_v2", body=_body())

    report = sf.reports.get(saved.key, directory=tmp_path)

    candidate = report.candidates[0]
    operation = cast(Any, candidate.cases[0].operations)[0]
    assert candidate.router_definitions[0]["binding"] == "router_7"
    assert operation.router["router"] == "router_7"
    exported: Any = json.loads(report.to_json())
    assert exported["candidates"][0]["router_definitions"][0]["binding"] == "router_7"
    assert exported["candidates"][0]["cases"][0]["operations"][0]["router"]["router"] == "router_7"


def test_copy_run_carries_v2_in_body_and_rebuilds_strictly_at_destination(tmp_path: Path) -> None:
    source_dir, destination_dir = tmp_path / "source", tmp_path / "destination"
    saved = _saved(source_dir, run_id="run_copy", body=_body())

    copied = ResultStore(destination_dir).copy_run(saved)
    report = sf.reports.get(copied.key, directory=destination_dir)

    assert copied.path.read_bytes() == saved.path.read_bytes()
    assert report.candidates[0].router_definitions[0]["binding"] == "router_7"
    assert copied.path.with_suffix(".index.json").exists()


def test_copied_v2_body_is_revalidated_strictly_without_derivatives(tmp_path: Path) -> None:
    source_dir, destination_dir = tmp_path / "source", tmp_path / "destination"
    saved = _saved(source_dir, run_id="run_copy_invalid", body=_body())
    saved.path.write_text(
        saved.path.read_text().replace(
            '"status":"answered"', '"status":"answered","status":"answered"', 1
        )
    )

    copied = ResultStore(destination_dir).copy_run(saved)

    with pytest.raises(ExecutionError) as error:
        sf.reports.get(copied.key, directory=destination_dir)
    assert "repeat" in cast(Any, error.value.details)["failure_messages"]["router"]
    assert copied.path.read_bytes() == saved.path.read_bytes()
    assert not copied.path.with_suffix(".index.json").exists()


def test_mixed_saved_v1_and_v2_candidates_decode_under_their_own_contract(tmp_path: Path) -> None:
    v1 = _body(schema=V1, definitions=None)
    del v1["cases"][0]["operations"][0]["router"]
    router = _candidate()
    legacy = _compiled_candidate(
        name="legacy",
        kind=router.kind,
        models=router.models,
        url4=router.url4,
        operations=router.operations,
    )
    expected = ["legacy", "router"]
    _saved(
        tmp_path,
        run_id="run_v1",
        body=v1,
        evaluation_id="mixed",
        candidate=legacy,
        expected=expected,
    )
    _saved(
        tmp_path,
        run_id="run_v2",
        body=_body(),
        evaluation_id="mixed",
        candidate=router,
        expected=expected,
    )

    report = sf.reports.get("mixed", directory=tmp_path)

    legacy_result, router_result = report.candidates
    assert legacy_result.router_definitions == ()
    assert "router_definitions" not in legacy_result.to_dict()
    assert router_result.router_definitions[0]["binding"] == "router_7"


def test_v1_report_export_remains_byte_identical_without_router_fields(tmp_path: Path) -> None:
    v1 = _body(schema=V1, definitions=None)
    del v1["cases"][0]["operations"][0]["router"]
    saved = _saved(tmp_path, run_id="run_legacy", body=v1)

    report = sf.reports.get(saved.key, directory=tmp_path)
    exported = json.loads(report.to_json())

    candidate = exported["candidates"][0]
    assert "router_definitions" not in candidate
    assert "router" not in candidate["cases"][0]["operations"][0]
