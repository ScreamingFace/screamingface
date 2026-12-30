"""The dataset-id lookup bounds its request body before JSON parsing (OME-1821 review).

REGRESSION (PR #2327 review): ``POST /v1/benchmarks/{id}/case-ids`` parsed the whole body
with ``request.json()`` and only then checked the 1,000-id cap, so any body size was parsed.
Now a body over the cap is a 413 Problem before any of it is parsed, as on ``POST /runs``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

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
from screamingface_engine.benchmarks.case_ids import CaseIdRow, CaseIdTable, prompt_sha256
from screamingface_engine.benchmarks.protocol import build_evaluation_protocol
from screamingface_engine.benchmarks.selection import MAX_SELECTED_CASE_IDS
from screamingface_engine.config import Settings
from screamingface_engine.rest import benchmarks as benchmarks_route
from screamingface_engine.testing import InMemoryEventStream

pytestmark = pytest.mark.asyncio

_DIGEST = "d" * 64


@dataclass(frozen=True)
class _Source:
    case_digest: str = _DIGEST
    excluded_ids: frozenset[str] = field(default_factory=frozenset)

    def table(self) -> CaseIdTable:
        row = CaseIdRow(1, "q-alpha", prompt_sha256("question 1"), None)
        return CaseIdTable("smoke", _DIGEST, 1, "dataset", (row,))


def _app() -> FastAPI:
    benchmark = Benchmark(
        id="example-smoke",
        title="Example Smoke",
        description="One non-comparable structural probe.",
        revision="example-smoke-v1",
        case_count=1,
        declaration=BenchmarkDeclaration(
            failure_policy="coverage_declare", interaction="single_shot", difficulty="easy"
        ),
        build=lambda selected: build_evaluation_protocol(
            cases_route="/cases",
            case_evaluation=candidate("$item.input", web_search=False),
            selected_case_count=selected,
            available_case_count=1,
            aggregate_route="/aggregate",
        ),
        case_ids=_Source(),
    )
    return create_app(
        Settings(jwt_secret="s"),
        stream=InMemoryEventStream(),
        benchmarks=BenchmarkRegistry((benchmark,)),
    )


async def _post(raw: bytes) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_app()), base_url="http://engine.test"
    ) as client:
        return await client.post(
            "/v1/benchmarks/example-smoke/case-ids",
            content=raw,
            headers={"content-type": "application/json"},
        )


async def test_a_body_over_the_cap_is_a_413_before_parsing() -> None:
    # WHY not JSON at all: a 422 here would mean the body was parsed before the cap.
    raw: bytes = b"x" * (benchmarks_route.MAX_CASE_IDS_BODY_BYTES + 1)

    response = await _post(raw)

    assert response.status_code == 413
    assert response.headers["content-type"].startswith("application/problem+json")
    assert str(benchmarks_route.MAX_CASE_IDS_BODY_BYTES) in response.json()["detail"]


async def test_the_cap_fits_the_largest_list_of_long_ids() -> None:
    """1,000 ids of 1,000 characters each still reach the id checks (a 422, not a 413)."""

    ids: list[str] = [f"{n:04d}" + "x" * 996 for n in range(MAX_SELECTED_CASE_IDS)]
    raw: bytes = json.dumps({"dataset_ids": ids}).encode("utf-8")
    assert len(raw) <= benchmarks_route.MAX_CASE_IDS_BODY_BYTES

    response = await _post(raw)

    assert response.status_code == 422
    assert "0000" in response.json()["detail"]


async def test_a_small_body_still_maps() -> None:
    response = await _post(b'{"dataset_ids": ["q-alpha"]}')

    assert response.status_code == 200
    assert response.json()["data"][0]["case_id"] == 1
