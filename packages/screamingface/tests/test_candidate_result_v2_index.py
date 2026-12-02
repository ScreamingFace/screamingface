"""Version-isolated SQLite projections for Candidate result v1/v2 bodies."""

from __future__ import annotations

import errno
import json
import sqlite3
from pathlib import Path
from typing import Any, cast

import pytest
from test_candidate_result_v2 import V1, V2, _body, _json

from screamingface._results.cases import index_result
from screamingface._results.index_integrity import digest
from screamingface.errors import ExecutionError


def _source(tmp_path: Path, body: dict, *, text: str | None = None) -> Path:
    path = tmp_path / "result.json"
    path.write_text(_json(body) if text is None else text)
    return path


def _receipt(path: Path) -> dict:
    return json.loads(path.with_suffix(".index.json").read_text())


def _version_one_receipt(path: Path) -> dict[str, object]:
    return {
        "version": 1,
        "source_sha256": digest(path),
        "index_sha256": digest(path.with_suffix(".sqlite3")),
    }


def _router(cases: Any) -> Any:
    return cast(Any, cases[0].operations)[0].router


def test_cold_v2_build_publishes_version_two_receipt_and_router_table(tmp_path: Path) -> None:
    source = _source(tmp_path, _body())

    metadata, cases = index_result(source)

    assert metadata["schema"] == V2
    assert _router(cases)["router"] == "router_7"
    assert _receipt(source) == {
        "version": 2,
        "contract": V2,
        "source_sha256": digest(source),
        "index_sha256": digest(source.with_suffix(".sqlite3")),
    }
    with sqlite3.connect(source.with_suffix(".sqlite3")) as db:
        assert db.execute(
            "SELECT name FROM sqlite_master WHERE name='router_records'"
        ).fetchone() == ("router_records",)


def test_exact_warm_v2_read_makes_no_raw_rule_pass(tmp_path: Path, monkeypatch) -> None:
    source = _source(tmp_path, _body())
    index_result(source)
    index_sha = digest(source.with_suffix(".sqlite3"))

    def fail_profile(*_args, **_kwargs):
        raise AssertionError("warm v2 revalidated the raw body")

    monkeypatch.setattr("screamingface._results.cases.profile_stream", fail_profile)
    monkeypatch.setattr("screamingface._results.cases.validate_unicode", fail_profile)

    metadata, cases = index_result(source)

    assert metadata["schema"] == V2
    assert _router(cases) is not None
    assert digest(source.with_suffix(".sqlite3")) == index_sha


def test_cold_v1_build_makes_no_raw_profile_pass(tmp_path: Path, monkeypatch) -> None:
    body = _body(schema=V1, definitions=None)
    del body["cases"][0]["operations"][0]["router"]
    source = _source(tmp_path, body)

    def fail_profile(*_args, **_kwargs):
        raise AssertionError("cold v1 entered the v2 raw profiler")

    monkeypatch.setattr("screamingface._results.cases.profile_stream", fail_profile)

    metadata, cases = index_result(source)

    assert metadata["schema"] == V1
    assert cases.contract == V1


def test_disk_v2_requires_nonempty_router_content(tmp_path: Path) -> None:
    body = _body(definitions=[])
    del body["cases"][0]["operations"][0]["router"]
    body["router_definitions"] = None
    source = _source(tmp_path, body)

    with pytest.raises(ExecutionError, match="router_definitions"):
        index_result(source)

    assert not source.with_suffix(".sqlite3").exists()
    assert not source.with_suffix(".index.json").exists()


def test_disk_v2_rejects_present_null_definitions_with_an_operation_record(
    tmp_path: Path,
) -> None:
    body = _body()
    body["router_definitions"] = None
    source = _source(tmp_path, body)

    with pytest.raises(ExecutionError, match="router_definitions"):
        index_result(source)

    assert not source.with_suffix(".sqlite3").exists()
    assert not source.with_suffix(".index.json").exists()


def test_exact_read_only_v2_receipt_needs_no_temporary_index(tmp_path: Path, monkeypatch) -> None:
    source = _source(tmp_path, _body())
    index_result(source)

    def denied(*_args, **_kwargs):
        raise AssertionError("exact read-only v2 tried to build an index")

    monkeypatch.setattr("screamingface._results.cases.NamedTemporaryFile", denied)

    metadata, cases = index_result(source)

    assert metadata["schema"] == V2
    assert _router(cases) is not None


def test_old_sdk_version_one_receipt_over_v2_rebuilds_once(tmp_path: Path) -> None:
    source = _source(tmp_path, _body())
    index_result(source)
    source.with_suffix(".index.json").write_text(json.dumps(_version_one_receipt(source)))

    index_result(source)
    repaired = _receipt(source)
    index_result(source)

    assert repaired["version"] == 2
    assert repaired["contract"] == V2
    assert _receipt(source) == repaired


def test_old_sdk_poison_cannot_hide_a_repeated_router_member(tmp_path: Path) -> None:
    source = _source(tmp_path, _body())
    index_result(source)
    text = source.read_text().replace(
        '"status":"answered"', '"status":"answered","status":"answered"', 1
    )
    source.write_text(text)
    source.with_suffix(".index.json").write_text(json.dumps(_version_one_receipt(source)))

    with pytest.raises(ExecutionError, match="repeat"):
        index_result(source)


def test_v1_body_with_v2_receipt_rebuilds_to_byte_exact_v1_receipt(tmp_path: Path) -> None:
    body = _body(schema=V1, definitions=None)
    del body["cases"][0]["operations"][0]["router"]
    source = _source(tmp_path, body)
    index_result(source)
    expected = _receipt(source)
    poisoned = {
        "version": 2,
        "contract": V2,
        **{key: value for key, value in expected.items() if key != "version"},
    }
    source.with_suffix(".index.json").write_text(json.dumps(poisoned))

    index_result(source)

    assert _receipt(source) == expected
    assert set(expected) == {"version", "source_sha256", "index_sha256"}


def test_read_only_v2_mismatch_fails_without_readonly_rebuild(tmp_path: Path, monkeypatch) -> None:
    source = _source(tmp_path, _body())
    index_result(source)
    source.with_suffix(".index.json").write_text(json.dumps(_version_one_receipt(source)))

    def denied(*_args, **_kwargs):
        error = PermissionError(errno.EACCES, "read-only")
        raise error

    def no_fallback(*_args, **_kwargs):
        raise AssertionError("v2 used the legacy read-only rebuild")

    def no_profile(*_args, **_kwargs):
        raise AssertionError("read-only v2 mismatch entered the raw profiler")

    monkeypatch.setattr("screamingface._results.cases.NamedTemporaryFile", denied)
    monkeypatch.setattr("screamingface._results.cases._readonly_index", no_fallback)
    monkeypatch.setattr("screamingface._results.cases.profile_stream", no_profile)

    with pytest.raises(PermissionError):
        index_result(source)


@pytest.mark.parametrize(
    ("body", "version"),
    [
        (_body(schema=V1, definitions=None), True),
        (_body(), 2.0),
    ],
    ids=("bool-v1", "float-v2"),
)
def test_receipt_version_requires_an_exact_integer(
    tmp_path: Path, body: dict, version: object
) -> None:
    if body["schema"] == V1:
        del body["cases"][0]["operations"][0]["router"]
    source = _source(tmp_path, body)
    index_result(source)
    receipt = _receipt(source)
    receipt["version"] = version
    source.with_suffix(".index.json").write_text(json.dumps(receipt))

    index_result(source)

    repaired = _receipt(source)
    assert type(repaired["version"]) is int
    assert repaired["version"] == (1 if body["schema"] == V1 else 2)


@pytest.mark.parametrize("table", ["case_stats", "case_failures", "router_records"])
def test_v2_index_missing_any_required_table_rebuilds_instead_of_upgrading(
    tmp_path: Path, table: str
) -> None:
    source = _source(tmp_path, _body())
    index_result(source)
    with sqlite3.connect(source.with_suffix(".sqlite3")) as db:
        db.execute(f"DROP TABLE {table}")
        db.commit()
    source.with_suffix(".index.json").write_text(
        json.dumps(
            {
                "version": 2,
                "contract": V2,
                "source_sha256": digest(source),
                "index_sha256": digest(source.with_suffix(".sqlite3")),
            }
        )
    )

    index_result(source)

    with sqlite3.connect(source.with_suffix(".sqlite3")) as db:
        assert db.execute("SELECT gradeable FROM case_stats").fetchone() == (1,)
        assert db.execute(
            "SELECT name FROM sqlite_master WHERE name='router_records'"
        ).fetchone() == ("router_records",)


def test_disk_v2_contract_is_independent_of_top_level_key_order(tmp_path: Path) -> None:
    body = _body()
    reordered = {key: body[key] for key in (*[k for k in body if k != "schema"], "schema")}
    source = _source(tmp_path, reordered)

    metadata, cases = index_result(source)

    assert metadata["schema"] == V2
    assert _router(cases) is not None


@pytest.mark.parametrize(
    "raw",
    [
        b"\xef\xbb\xbf{}",
        b'{"schema":"screamingface.candidate-result.v2","cases":[],"x":"\xff"}',
    ],
    ids=("bom", "invalid-utf8"),
)
def test_disk_v2_refuses_non_utf8_profiles(tmp_path: Path, raw: bytes) -> None:
    source = tmp_path / "result.json"
    source.write_bytes(raw)

    with pytest.raises(ExecutionError):
        index_result(source)
