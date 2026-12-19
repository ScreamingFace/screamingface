"""A dataset-id table this build found stale is never promoted nor served (OME-1821).

REGRESSION (PR #2327 review, finding 2): a mismatch failed only the strict build, and the
lookup served the committed table whenever its Case Digest matched. The Case Digest does not
cover dataset ids, so after a same-digest id swap the build saw the drift and the lookup still
answered the old Case id.

Owner decision 2026-12-09: a mismatch fails EVERY build (unconfirmed Cases stay strict-only),
and an Engine that holds a prepared bundle answers 409 when the bundle's own table differs
from the committed one. With no bundle (the hosted control plane) nothing changes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from screamingface_engine.app import create_app
from screamingface_engine.benchmarks import (
    Benchmark,
    BenchmarkDeclaration,
    BenchmarkRegistry,
    candidate,
)
from screamingface_engine.benchmarks import prepare as prepare_module
from screamingface_engine.benchmarks.case_ids import (
    CASE_IDS_MISMATCH_KEY,
    CaseIdRefusal,
    CaseIdRow,
    CaseIdTable,
    HeldCaseIds,
    encode_case_ids,
    map_dataset_ids,
    prompt_sha256,
)
from screamingface_engine.benchmarks.deployment import UNCONFIRMED_CASES_KEY
from screamingface_engine.benchmarks.prepare import FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES_ENV
from screamingface_engine.benchmarks.protocol import build_evaluation_protocol
from screamingface_engine.benchmarks.registry import BENCHMARK_ASSETS_ENV, declared_assets_root
from screamingface_engine.config import Settings
from screamingface_engine.local import create_local_app
from screamingface_engine.rest.benchmarks import install_benchmark_assets_root
from screamingface_engine.testing import InMemoryEventStream

_DIGEST = "d" * 64


def _table(first: str = "q-alpha", second: str = "q-beta") -> CaseIdTable:
    return CaseIdTable(
        benchmark_key="smoke",
        case_digest=_DIGEST,
        case_count=2,
        id_kind="dataset",
        rows=(
            CaseIdRow(1, first, prompt_sha256("first?"), None),
            CaseIdRow(2, second, prompt_sha256("second?"), None),
        ),
    )


@dataclass(frozen=True)
class _BundleSource:
    """A source whose Engine holds ``held`` for the Benchmark (None: holds no bundle)."""

    committed: CaseIdTable
    held: HeldCaseIds | None
    case_digest: str = _DIGEST
    excluded_ids: frozenset[str] = field(default_factory=frozenset)
    asked: list[Path] = field(default_factory=list)

    def table(self) -> CaseIdTable | None:
        return self.committed

    def held_case_ids(self, assets_root: Path) -> HeldCaseIds | None:
        self.asked.append(assets_root)
        return self.held


_ROOT = Path("/opt/benchmarks")


# ── the lookup (core) ────────────────────────────────────────────────────────


def test_a_same_digest_id_swap_in_the_bundle_is_a_409() -> None:
    swapped: bytes = encode_case_ids(_table("q-beta", "q-alpha"))
    source = _BundleSource(_table(), HeldCaseIds(swapped))

    with pytest.raises(CaseIdRefusal) as refused:
        map_dataset_ids(source, ["q-alpha"], assets_root=_ROOT)

    assert refused.value.status == 409
    assert "differs" in refused.value.reason
    assert "q-alpha" not in refused.value.reason
    assert "q-beta" not in refused.value.reason


def test_a_bundle_without_a_table_is_a_409() -> None:
    source = _BundleSource(_table(), HeldCaseIds(None))

    with pytest.raises(CaseIdRefusal) as refused:
        map_dataset_ids(source, ["q-alpha"], assets_root=_ROOT)

    assert refused.value.status == 409
    assert "dataset-id table" in refused.value.reason


def test_an_unreadable_bundle_table_is_a_409_without_echoing_it() -> None:
    source = _BundleSource(_table(), HeldCaseIds(b'{"rows": ["q-secret"]}'))

    with pytest.raises(CaseIdRefusal) as refused:
        map_dataset_ids(source, ["q-alpha"], assets_root=_ROOT)

    assert refused.value.status == 409
    assert "q-secret" not in refused.value.reason


def test_an_equal_bundle_table_serves_even_when_formatted_differently() -> None:
    """Parsed tables are compared, so whitespace or key order alone never refuses."""

    pretty: dict[str, Any] = json.loads(encode_case_ids(_table()))
    compact: bytes = json.dumps(dict(reversed(list(pretty.items())))).encode("utf-8")
    source = _BundleSource(_table(), HeldCaseIds(compact))

    rows = map_dataset_ids(source, ["q-beta"], assets_root=_ROOT)

    assert [row.case_id for row in rows] == [2]
    assert source.asked == [_ROOT]


def test_an_engine_holding_no_bundle_serves_the_committed_table() -> None:
    source = _BundleSource(_table(), None)

    assert [row.case_id for row in map_dataset_ids(source, ["q-alpha"], assets_root=_ROOT)] == [1]


def test_without_an_assets_root_the_bundle_is_never_asked() -> None:
    swapped: bytes = encode_case_ids(_table("q-beta", "q-alpha"))
    source = _BundleSource(_table(), HeldCaseIds(swapped))

    assert [row.case_id for row in map_dataset_ids(source, ["q-alpha"])] == [1]
    assert source.asked == []


# ── the route ────────────────────────────────────────────────────────────────


def _benchmark(source: _BundleSource) -> Benchmark:
    return Benchmark(
        id="example-smoke",
        title="Example Smoke",
        description="One non-comparable structural probe.",
        revision="example-smoke-v1",
        case_count=2,
        declaration=BenchmarkDeclaration(
            failure_policy="coverage_declare", interaction="single_shot", difficulty="easy"
        ),
        build=lambda selected: build_evaluation_protocol(
            cases_route="/cases",
            case_evaluation=candidate("$item.input", web_search=False),
            selected_case_count=selected,
            available_case_count=2,
            aggregate_route="/aggregate",
        ),
        case_ids=source,
    )


def _app(source: _BundleSource, root: Path | None) -> FastAPI:
    app = create_app(
        Settings(jwt_secret="s"),
        stream=InMemoryEventStream(),
        benchmarks=BenchmarkRegistry((_benchmark(source),)),
    )
    install_benchmark_assets_root(app, root)
    return app


async def _post(app: FastAPI) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://engine.test"
    ) as client:
        return await client.post(
            "/v1/benchmarks/example-smoke/case-ids", json={"dataset_ids": ["q-alpha"]}
        )


@pytest.mark.asyncio
async def test_the_route_answers_409_when_the_bundle_table_differs() -> None:
    swapped: bytes = encode_case_ids(_table("q-beta", "q-alpha"))
    source = _BundleSource(_table(), HeldCaseIds(swapped))

    response = await _post(_app(source, _ROOT))

    assert response.status_code == 409
    assert "differs" in response.json()["detail"]
    assert source.asked == [_ROOT]


@pytest.mark.asyncio
async def test_the_route_without_an_assets_root_is_unchanged() -> None:
    swapped: bytes = encode_case_ids(_table("q-beta", "q-alpha"))
    source = _BundleSource(_table(), HeldCaseIds(swapped))

    response = await _post(_app(source, None))

    assert response.status_code == 200
    assert response.json()["data"][0]["case_id"] == 1
    assert source.asked == []


# ── where the assets root comes from ─────────────────────────────────────────


def test_the_assets_root_is_declared_only_by_its_variable(tmp_path: Path) -> None:
    assert declared_assets_root({}) is None
    assert declared_assets_root({BENCHMARK_ASSETS_ENV: str(tmp_path)}) == tmp_path


def test_a_local_engine_holds_the_assets_root_its_env_declares(tmp_path: Path) -> None:
    settings = Settings(jwt_secret="s" * 32)
    held = create_local_app(settings, env={BENCHMARK_ASSETS_ENV: str(tmp_path)})
    bare = create_local_app(settings, env={})

    assert held.state.benchmark_assets_root == tmp_path
    assert bare.state.benchmark_assets_root is None


# ── the build (every mode) ───────────────────────────────────────────────────


def _run_prepare(
    summaries: dict[str, dict[str, object]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> int:
    def prepare(_root: Path, on_prepared: object = None, **_only: object) -> dict[str, object]:
        for bundle, summary in summaries.items():
            if on_prepared is not None:
                on_prepared(bundle, summary)  # type: ignore[operator]
        return summaries  # type: ignore[return-value]

    monkeypatch.setattr(prepare_module, "prepare_builtin_assets", prepare)
    return prepare_module.main(["--root", str(tmp_path)])


def test_a_mismatch_fails_a_non_strict_build_by_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv(FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES_ENV, raising=False)

    status: int = _run_prepare(
        {
            "inspect-lab_bench_seqqa": {
                "cases": 600,
                CASE_IDS_MISMATCH_KEY: "lab_bench_seqqa: case 17 differs",
            },
            "inspect-gsm8k": {"cases": 1319},
        },
        tmp_path,
        monkeypatch,
    )

    assert status == 1
    err: str = capsys.readouterr().err
    assert "inspect-lab_bench_seqqa: lab_bench_seqqa: case 17 differs" in err
    assert "inspect-gsm8k" not in err
    # WHY: the strict switch is no longer what fails it, so the message must not name it.
    assert FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES_ENV not in err


def test_unconfirmed_cases_stay_strict_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES_ENV, raising=False)

    status: int = _run_prepare(
        {"inspect-a": {"cases": 0, UNCONFIRMED_CASES_KEY: "digest moved"}}, tmp_path, monkeypatch
    )

    assert status == 0


def test_the_hint_does_not_tell_a_replay_without_ids_to_recommit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Internal review: recommitting cannot fix a replay that sent no Sample ids."""

    monkeypatch.delenv(FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES_ENV, raising=False)
    reason = (
        "noids: the committed dataset-id table exists, but this build's replay sent no "
        "Sample ids to compare"
    )

    status: int = _run_prepare(
        {"inspect-noids": {"cases": 2, CASE_IDS_MISMATCH_KEY: reason}}, tmp_path, monkeypatch
    )

    assert status == 1
    err: str = capsys.readouterr().err
    assert reason in err
    assert "recommit it" not in err
