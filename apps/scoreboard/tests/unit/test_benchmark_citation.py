"""The citation remains readable without JavaScript, and belongs to today's metadata."""

import pytest
from fastapi.testclient import TestClient

from scoreboard.scores.models import Benchmark, BenchmarkRevision
from tests.unit import test_readable_pages as readable

client = readable.client
Page = readable.Page


@pytest.mark.parametrize("revision", [None, "old-revision"])
def test_current_citation_is_readable_on_latest_and_historical_pages(
    client: TestClient, revision: str | None
) -> None:
    from datetime import UTC, datetime

    citation = '\n@article{test, title={</code><img src=x onerror="bad()"> & research}}\n'

    async def seed() -> None:
        await Benchmark.filter(id="draco-3pass").update(
            provenance={"citation": citation}, revision="current-revision", case_count=10
        )
        await BenchmarkRevision.create(
            benchmark_id="draco-3pass",
            revision="old-revision",
            case_count=10,
            first_seen_at=datetime(2026, 1, 1, tzinfo=UTC),
        )

    assert client.portal is not None
    client.portal.call(seed)
    suffix = f"?revision={revision}" if revision else ""
    response = client.get("/benchmarks/draco-3pass/" + suffix)
    assert response.status_code == 200
    page = Page(response.text)
    assert page.text["benchmark-citation-text"] == citation
    assert page.text["benchmark-citation-label"] == "Current benchmark citation"
    assert "hidden" not in page.elements["benchmark-citation"]
    assert page.elements["benchmark-citation-text"]["tabindex"] == "0"
    assert not any("onerror" in attrs for _, attrs in page.tags)
    assert not any(attrs.get("src") == "x" for _, attrs in page.tags)
    assert "benchmark-citation-copy" not in page.elements


@pytest.mark.parametrize("citation", [None, "", " \n "])
def test_missing_citation_does_not_add_an_empty_panel(
    client: TestClient, citation: str | None
) -> None:
    async def seed() -> None:
        await Benchmark.filter(id="draco-3pass").update(provenance={"citation": citation})

    assert client.portal is not None
    client.portal.call(seed)
    page = Page(client.get("/benchmarks/draco-3pass/").text)
    assert "benchmark-citation-text" not in page.elements
    assert "hidden" in page.elements["benchmark-citation"]


def test_private_board_does_not_expose_citation(client: TestClient) -> None:
    async def seed() -> None:
        await Benchmark.filter(id="challenge").update(provenance={"citation": "private citation"})

    assert client.portal is not None
    client.portal.call(seed)
    page = Page(client.get("/benchmarks/challenge/").text)
    assert "benchmark-citation-text" not in page.elements
    assert "hidden" in page.elements["benchmark-citation"]
