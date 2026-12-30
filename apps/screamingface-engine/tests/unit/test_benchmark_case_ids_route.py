"""``POST /v1/benchmarks/{id}/case-ids`` maps a dataset's own ids to Case ids (OME-1821).

FEATURE (OME-1821): a researcher posts ``{"dataset_ids": ["1355683c-…", …]}`` and gets, in
request order, each id's Case id and two parity hashes, plus the Case Digest the table was
built for. The answer feeds ``sf.evaluate(..., cases=[...])`` (OME-1739).

INVARIANT: the route answers only from a table sealed for this Benchmark's Case Digest; a
positional, repeated, missing or stale table is a 409 by name, never a guessed mapping.
INVARIANT: the new ``Benchmark.case_ids`` port never reaches the catalogue: ``GET
/v1/benchmarks`` stays byte-identical.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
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
from screamingface_engine.benchmarks.case_ids import (
    CASE_PARITY,
    CaseIdRow,
    CaseIdSource,
    CaseIdTable,
    choice_order_sha256,
    prompt_sha256,
)
from screamingface_engine.benchmarks.protocol import build_evaluation_protocol
from screamingface_engine.benchmarks.selection import MAX_SELECTED_CASE_IDS
from screamingface_engine.config import Settings
from screamingface_engine.testing import InMemoryEventStream

pytestmark = pytest.mark.asyncio

_CASE_COUNT = 3
_DIGEST = "d" * 64


@dataclass(frozen=True)
class _StubSource:
    """A ``CaseIdSource`` over an in-memory table."""

    case_digest: str
    held: CaseIdTable | None
    excluded_ids: frozenset[str] = field(default_factory=frozenset)

    def table(self) -> CaseIdTable | None:
        return self.held


def _rows() -> tuple[CaseIdRow, ...]:
    return tuple(
        CaseIdRow(
            case_id=case_id,
            dataset_id=dataset_id,
            prompt_sha256=prompt_sha256(f"question {case_id}"),
            choice_order_sha256=choice_order_sha256(["A", "B"] if case_id == 2 else None),
        )
        for case_id, dataset_id in ((1, "q-alpha"), (2, "q-beta"), (3, "q-gamma"))
    )


def _table(**overrides: Any) -> CaseIdTable:
    fields: dict[str, Any] = {
        "benchmark_key": "smoke",
        "case_digest": _DIGEST,
        "case_count": _CASE_COUNT,
        "id_kind": "dataset",
        "rows": _rows(),
    }
    fields.update(overrides)
    return CaseIdTable(**fields)


def _benchmark(source: CaseIdSource | None) -> Benchmark:
    return Benchmark(
        id="example-smoke",
        title="Example Smoke",
        description="One non-comparable structural probe.",
        revision="example-smoke-v1",
        case_count=_CASE_COUNT,
        declaration=BenchmarkDeclaration(
            failure_policy="coverage_declare", interaction="single_shot", difficulty="easy"
        ),
        build=lambda selected: build_evaluation_protocol(
            cases_route="/cases",
            case_evaluation=candidate("$item.input", web_search=False),
            selected_case_count=selected,
            available_case_count=_CASE_COUNT,
            aggregate_route="/aggregate",
        ),
        case_ids=source,
    )


_DEFAULT_SOURCE = _StubSource(case_digest=_DIGEST, held=None, excluded_ids=frozenset({"q-dropped"}))


def _app(source: _StubSource | None = _DEFAULT_SOURCE, *, held: bool = True) -> FastAPI:
    if source is not None and held and source.held is None:
        source = replace(source, held=_table())
    return create_app(
        Settings(jwt_secret="s"),
        stream=InMemoryEventStream(),
        benchmarks=BenchmarkRegistry((_benchmark(source),)),
    )


async def _post(
    app: FastAPI, body: Any, benchmark_id: str = "example-smoke", *, raw: bytes | None = None
) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://engine.test"
    ) as client:
        if raw is not None:
            return await client.post(
                f"/v1/benchmarks/{benchmark_id}/case-ids",
                content=raw,
                headers={"content-type": "application/json"},
            )
        return await client.post(f"/v1/benchmarks/{benchmark_id}/case-ids", json=body)


def _detail(response: httpx.Response) -> str:
    assert response.headers["content-type"].startswith("application/problem+json")
    detail: str = response.json()["detail"]
    return detail


# ── the answer ───────────────────────────────────────────────────────────────


async def test_ids_map_to_cases_in_request_order_with_both_hashes() -> None:
    response = await _post(_app(), {"dataset_ids": ["q-gamma", "q-alpha", "q-beta"]})

    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    assert body == {
        "object": "list",
        "benchmark": "example-smoke",
        "revision": "example-smoke-v1",
        "case_digest": _DIGEST,
        "parity": CASE_PARITY,
        "data": [
            {
                "case_id": 3,
                "dataset_id": "q-gamma",
                "prompt_sha256": prompt_sha256("question 3"),
                "choice_order_sha256": None,
            },
            {
                "case_id": 1,
                "dataset_id": "q-alpha",
                "prompt_sha256": prompt_sha256("question 1"),
                "choice_order_sha256": None,
            },
            {
                "case_id": 2,
                "dataset_id": "q-beta",
                "prompt_sha256": prompt_sha256("question 2"),
                "choice_order_sha256": choice_order_sha256(["A", "B"]),
            },
        ],
    }


async def test_the_answer_carries_no_etag() -> None:
    """WHY: a POST answer is per request, never a shared copy (the OME-1739 rule)."""

    response = await _post(_app(), {"dataset_ids": ["q-alpha"]})

    assert response.status_code == 200
    assert "etag" not in response.headers


async def test_the_catalogue_listing_is_byte_identical_with_or_without_a_source() -> None:
    async def listing(app: FastAPI) -> tuple[bytes, bytes]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://engine.test"
        ) as client:
            listed = await client.get("/v1/benchmarks")
            one = await client.get("/v1/benchmarks/example-smoke")
        return listed.content, one.content

    assert await listing(_app()) == await listing(_app(None))


# ── 404 and 409 ──────────────────────────────────────────────────────────────


async def test_an_unknown_benchmark_is_a_404() -> None:
    response = await _post(_app(), {"dataset_ids": ["q-alpha"]}, "example-missing")

    assert response.status_code == 404
    assert "example-missing" in _detail(response)


async def test_a_benchmark_without_a_source_is_a_409_by_name() -> None:
    """MedXpertQA's shape: a hand-built Benchmark declares no dataset-id lookup."""

    response = await _post(_app(None), {"dataset_ids": ["q-alpha"]})

    assert response.status_code == 409
    assert "example-smoke" in _detail(response)


async def test_a_benchmark_with_no_committed_table_yet_is_a_409() -> None:
    response = await _post(_app(_DEFAULT_SOURCE, held=False), {"dataset_ids": ["q-alpha"]})

    assert response.status_code == 409
    assert "no dataset-id table" in _detail(response)


@pytest.mark.parametrize(("kind", "word"), [("positional", "position"), ("repeated", "repeat")])
async def test_a_table_that_maps_nothing_is_a_409_naming_why(kind: str, word: str) -> None:
    source = _StubSource(case_digest=_DIGEST, held=_table(id_kind=kind, rows=()))

    response = await _post(_app(source), {"dataset_ids": ["q-alpha"]})

    assert response.status_code == 409
    assert word in _detail(response)


async def test_a_table_sealed_for_another_case_digest_is_a_409() -> None:
    """INVARIANT: a stale table never answers; the Cases it names may have moved."""

    source = _StubSource(case_digest="e" * 64, held=_table())

    response = await _post(_app(source), {"dataset_ids": ["q-alpha"]})

    assert response.status_code == 409
    detail: str = _detail(response)
    assert "d" * 64 in detail and "e" * 64 in detail


# ── 422 ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"dataset_ids": []},
        {"dataset_ids": "q-alpha"},
        {"dataset_ids": ["q-alpha", "q-alpha"]},
        {"dataset_ids": [""]},
        {"dataset_ids": [17]},
        {"dataset_ids": [None]},
        {"dataset_ids": ["q-alpha"], "limit": 3},
        {"cases": [1]},
        ["q-alpha"],
        {"dataset_ids": [f"id-{n}" for n in range(MAX_SELECTED_CASE_IDS + 1)]},
    ],
)
async def test_a_malformed_body_is_a_422_problem(body: Any) -> None:
    response = await _post(_app(), body)

    assert response.status_code == 422
    assert "example-smoke" in _detail(response)


async def test_a_body_that_is_not_json_is_a_422_problem() -> None:
    response = await _post(_app(), None, raw=b"{not json")

    assert response.status_code == 422
    _detail(response)


async def test_unknown_ids_are_all_named() -> None:
    response = await _post(_app(), {"dataset_ids": ["q-alpha", "q-zeta", "q-omega"]})

    assert response.status_code == 422
    detail: str = _detail(response)
    assert "q-zeta" in detail and "q-omega" in detail
    assert "q-alpha" not in detail


async def test_an_excluded_id_is_named_as_excluded() -> None:
    """A Named Deviation dropped it before the Cases were numbered, so it has no Case."""

    response = await _post(_app(), {"dataset_ids": ["q-dropped", "q-zeta"]})

    assert response.status_code == 422
    detail: str = _detail(response)
    assert "excluded" in detail and "q-dropped" in detail
    assert "q-zeta" in detail


class _UnreadableSource:
    """A source whose committed file is not a v1 table (the offline test keeps this away)."""

    case_digest: str = _DIGEST
    excluded_ids: frozenset[str] = frozenset()

    def table(self) -> CaseIdTable | None:
        raise ValueError("case-ids table: schema must be 'screamingface.case-ids.v1'")


async def test_an_unreadable_table_is_a_409_not_a_500() -> None:
    app = create_app(
        Settings(jwt_secret="s"),
        stream=InMemoryEventStream(),
        benchmarks=BenchmarkRegistry((_benchmark(_UnreadableSource()),)),
    )

    response = await _post(app, {"dataset_ids": ["q-alpha"]})

    assert response.status_code == 409
    assert "unreadable" in _detail(response)
