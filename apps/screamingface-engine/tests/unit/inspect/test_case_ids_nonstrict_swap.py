# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against.
"""A same-digest dataset-id swap, in a NON-strict build: the build fails and the lookup refuses.

REGRESSION (PR #2327 review, finding 2): the Case Digest does not cover dataset ids, so a
committed table whose ids were swapped between two Cases still carries this build's digest.
The build saw the drift but only a strict build failed, and the lookup still served the old
Case id. Owner decision 2026-12-09: the build fails in every mode, and an Engine holding the
bundle answers 409 on the lookup while the Benchmark's Cases keep serving.
"""

from __future__ import annotations

import json
import os
import textwrap
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

pytest.importorskip("inspect_ai")

from screamingface_engine.app import create_app  # noqa: E402
from screamingface_engine.benchmarks import BenchmarkRegistry  # noqa: E402
from screamingface_engine.benchmarks import prepare as prepare_module  # noqa: E402
from screamingface_engine.benchmarks.case_ids import (  # noqa: E402
    CASE_IDS_FILE,
    CaseIdTable,
    decode_case_ids,
    encode_case_ids,
)
from screamingface_engine.benchmarks.prepare import (  # noqa: E402
    FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES_ENV,
)
from screamingface_engine.config import Settings  # noqa: E402
from screamingface_engine.rest.benchmarks import install_benchmark_assets_root  # noqa: E402
from screamingface_engine.testing import InMemoryEventStream  # noqa: E402
from screamingface_engine_inspect import case_id_files, task_replay  # noqa: E402
from screamingface_engine_inspect.benchmarks import imported_benchmark  # noqa: E402
from screamingface_engine_inspect.case_id_files import CommittedCaseIds  # noqa: E402
from screamingface_engine_inspect.prepare import TaskReplayCasesSpec, case_digest  # noqa: E402
from screamingface_engine_inspect.task_replay import (  # noqa: E402
    prepare_replayed_cases,
    replayed_cases,
)
from url4 import RelExpr, Text, expr, render, src  # noqa: E402
from url4.peer.server import Url4Node  # noqa: E402

_EVAL: str = textwrap.dedent(
    """
    from inspect_ai import Task, task
    from inspect_ai.dataset import MemoryDataset, Sample

    @task
    def swapped() -> Task:
        return Task(dataset=MemoryDataset([
            Sample(id="q-alpha", input="What is 6 times 7?", target="42"),
            Sample(id="q-beta", input="Pick the prime.", choices=["4", "5"], target="B"),
        ]))
    """
)

#: A real row, so its real installer serves the bundle this test prepares. Its committed table
#: is replaced only inside a test, and the decoded cache is cleared around each one.
_KEY: str = "lab_bench_seqqa"


@pytest.fixture
def spec(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TaskReplayCasesSpec:
    (tmp_path / "case_ids_swap_eval.py").write_text(_EVAL, encoding="utf-8")
    existing: str | None = os.environ.get("PYTHONPATH")
    monkeypatch.setenv(
        "PYTHONPATH", str(tmp_path) if not existing else f"{tmp_path}{os.pathsep}{existing}"
    )
    monkeypatch.delenv(FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES_ENV, raising=False)
    probe = TaskReplayCasesSpec(
        task="case_ids_swap_eval:swapped", case_count=2, case_digest="0" * 64
    )
    return TaskReplayCasesSpec(
        task=probe.task, case_count=2, case_digest=case_digest(replayed_cases(probe))
    )


@pytest.fixture(autouse=True)
def _fresh_committed_cache() -> Iterator[None]:
    case_id_files.committed_case_ids_bytes.cache_clear()
    case_id_files._committed_table.cache_clear()  # pyright: ignore[reportPrivateUsage]
    yield
    # WHY only the decoded cache here: `committed_case_ids_bytes` may still be monkeypatched
    # at this point, and the real one is never called while it is.
    case_id_files._committed_table.cache_clear()  # pyright: ignore[reportPrivateUsage]


def _id_swap(built: bytes) -> bytes:
    """The same table with Cases 1 and 2's dataset ids swapped: the Case Digest is unchanged."""

    table: CaseIdTable = decode_case_ids(built)
    first, second = table.rows
    return encode_case_ids(
        replace(
            table,
            rows=(
                replace(first, dataset_id=second.dataset_id),
                replace(second, dataset_id=first.dataset_id),
            ),
        )
    )


async def _cases(node: Url4Node, path: str, count: int) -> list[dict[str, Any]]:
    expression = expr(
        src(RelExpr(path=path, intent=Text(str(count))), name="result", weight=0.0),
        intent=Text("$result"),
    )
    return json.loads((await node.evaluate(render(expression))).text)


def _commit_a_swapped_table(
    spec: TaskReplayCasesSpec, scratch: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Commit what an honest earlier build made, with two ids then swapped by hand."""

    monkeypatch.setattr(task_replay, "committed_case_ids_bytes", lambda key: None)
    prepare_replayed_cases(spec, scratch, benchmark_key=_KEY)
    committed: bytes = _id_swap((scratch / CASE_IDS_FILE).read_bytes())
    assert decode_case_ids(committed).case_digest == spec.case_digest
    monkeypatch.setattr(task_replay, "committed_case_ids_bytes", lambda key: committed)
    monkeypatch.setattr(
        case_id_files, "committed_case_ids_bytes", lambda key: committed if key == _KEY else None
    )


def _build_into(spec: TaskReplayCasesSpec, bundle_id: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the prepare CLI prepare only this test's bundle, under ``bundle_id``."""

    def prepare(root: Path, on_prepared: object = None, **_only: object) -> dict[str, object]:
        summary: dict[str, Any] = prepare_replayed_cases(spec, root / bundle_id, benchmark_key=_KEY)
        if on_prepared is not None:
            on_prepared(bundle_id, summary)  # type: ignore[operator]
        return {bundle_id: summary}

    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", prepare)


async def _ask(app: FastAPI, bundle_id: str) -> tuple[httpx.Response, httpx.Response]:
    """The lookup for ``q-alpha`` and the Benchmark's resource, from ``app``."""

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://engine.test"
    ) as client:
        lookup = await client.post(
            f"/v1/benchmarks/{bundle_id}/case-ids", json={"dataset_ids": ["q-alpha"]}
        )
        resource = await client.get(f"/v1/benchmarks/{bundle_id}")
    return lookup, resource


@pytest.mark.asyncio
async def test_a_same_digest_id_swap_fails_the_build_and_refuses_the_lookup(
    spec: TaskReplayCasesSpec,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    host = imported_benchmark(_KEY)
    bundle_id: str = host.benchmark.id
    _commit_a_swapped_table(spec, tmp_path / "first", monkeypatch)
    _build_into(spec, bundle_id, monkeypatch)
    root: Path = tmp_path / "assets"

    # (1) the build: non-strict, and still exit 1 naming the Benchmark; its Cases are written.
    assert prepare_module.main(["--root", str(root)]) == 1
    assert f"{bundle_id}: {_KEY}: the committed dataset-id table differs" in (
        capsys.readouterr().err
    )
    assert (root / bundle_id / "cases.json").is_file()

    # (2) an Engine serving that bundle: the lookup is a 409, the Benchmark still answers.
    # The row's own source type, sealed for this stand-in's digest.
    source = CommittedCaseIds(_KEY, spec.case_digest)
    app = create_app(
        Settings(jwt_secret="s"),
        stream=InMemoryEventStream(),
        benchmarks=BenchmarkRegistry((replace(host.benchmark, case_ids=source),)),
    )
    install_benchmark_assets_root(app, root)
    lookup, resource = await _ask(app, bundle_id)
    assert lookup.status_code == 409
    assert "differs" in lookup.json()["detail"]
    assert "q-alpha" not in lookup.json()["detail"]
    assert resource.status_code == 200
    # The Benchmark's Cases route still serves the sealed Cases from the same bundle.
    node = Url4Node("nonstrict-swap")
    host.benchmark.install(node, root)
    assert [row["id"] for row in await _cases(node, host.cases_route, 2)] == [1, 2]

    # Control: the same Engine with no assets root (the hosted control plane) is unchanged.
    install_benchmark_assets_root(app, None)
    hosted, _ = await _ask(app, bundle_id)
    assert hosted.status_code == 200
    assert hosted.json()["data"][0]["case_id"] == 2


def test_the_source_reads_the_bundle_its_row_installs(
    spec: TaskReplayCasesSpec, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root: Path = tmp_path / "assets"
    bundle_id: str = imported_benchmark(_KEY).benchmark.id
    monkeypatch.setattr(task_replay, "committed_case_ids_bytes", lambda key: None)
    prepare_replayed_cases(spec, root / bundle_id, benchmark_key=_KEY)
    source = CommittedCaseIds(_KEY, spec.case_digest)

    held = source.held_case_ids(root)

    assert held is not None
    assert held.raw == (root / bundle_id / CASE_IDS_FILE).read_bytes()
    assert source.held_case_ids(tmp_path / "elsewhere") is None
    assert CommittedCaseIds("no_such_row", spec.case_digest).held_case_ids(root) is None
