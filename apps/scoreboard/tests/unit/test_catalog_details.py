"""Current catalogue facts stay compact, conditional and readable without JavaScript."""

from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any

import pytest
from fastapi.testclient import TestClient

from scoreboard.home_pages import _card
from scoreboard.scores.catalog import BenchmarkSummary
from scoreboard.scores.models import Benchmark, BenchmarkRevision, Score
from tests.unit import test_catalog_summary
from tests.unit.test_readable_pages import Page

catalog_client = test_catalog_summary.catalog_client


async def seed_details() -> None:
    for ident, count, saturation in [
        ("full", 1319, "saturated"),
        ("count-only", 1, "unknown"),
        ("verdict-only", None, "open"),
        ("empty", None, None),
        ("future", 0, "future"),
        ("private", 42, "open"),
    ]:
        await Benchmark.create(
            id=ident,
            display_name=ident,
            revision="current",
            case_count=count,
            saturation=saturation,
            visibility="private" if ident == "private" else "public",
        )
    await BenchmarkRevision.create(
        benchmark_id="full",
        revision="old",
        case_count=7,
        first_seen_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    for revision, count, score in [("old", 7, 0.99), ("current", 1400, 0.5)]:
        await Score.create(
            benchmark_id="full",
            spec_id="model",
            benchmark_revision=revision,
            total_questions=count,
            score=score,
            ran_with_providers=[],
            url4_expression="url4://test",
        )


@pytest.mark.parametrize("endpoint", ["/v1/benchmarks/summary", "/v1/homepage"])
def test_catalogue_facts_use_current_registration_and_remain_optional(
    catalog_client: TestClient, endpoint: str
) -> None:
    assert catalog_client.portal is not None
    catalog_client.portal.call(seed_details)
    response = catalog_client.get(endpoint)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    rows = {b["id"]: b for b in response.json()["benchmarks"]}
    assert {ident: (b["case_count"], b["saturation"]) for ident, b in rows.items()} == {
        "full": (1319, "saturated"),
        "count-only": (1, None),
        "verdict-only": (None, "open"),
        "empty": (None, None),
        "future": (None, None),
    }
    assert rows["full"]["best_score"] == 0.5

    async def change() -> None:
        await Benchmark.filter(id="full").update(case_count=1400, saturation="open")
        await Benchmark.filter(id="count-only").update(visibility="private")

    catalog_client.portal.call(change)
    refreshed = {b["id"]: b for b in catalog_client.get(endpoint).json()["benchmarks"]}
    assert (refreshed["full"]["case_count"], refreshed["full"]["saturation"]) == (1400, "open")
    assert "count-only" not in refreshed


def summary(**fields: Any) -> BenchmarkSummary:
    return BenchmarkSummary.model_validate(
        dict(
            id="b",
            display_name="Board",
            description=None,
            focus=None,
            best_score=0.5,
            fusion_leads=False,
            **fields,
        )
    )


@pytest.mark.parametrize("count", [None, 0, -1, True, 1.5, "12", {}, 2**53])
def test_unusable_optional_count_does_not_break_summary(count: Any) -> None:
    result = summary(case_count=count, saturation="open").model_dump()
    assert result["case_count"] is None
    assert result["saturation"] == "open"


@pytest.mark.parametrize("verdict", [None, "unknown", "future", "", "Open", {}, ["open"]])
def test_unusable_optional_verdict_does_not_break_summary(verdict: Any) -> None:
    result = summary(case_count=1, saturation=verdict).model_dump()
    assert result["case_count"] == 1
    assert result["saturation"] is None


class Facts(HTMLParser):
    def __init__(self, markup: str) -> None:
        super().__init__()
        self.rows = 0
        self.values: list[tuple[str, str]] = []
        self.active: str | None = None
        self.feed(markup)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        css = dict(attrs).get("class", "")
        if css == "card-facts":
            self.rows += 1
        if tag == "span" and css in {"card-case-count", "card-saturation"}:
            self.active = css

    def handle_data(self, data: str) -> None:
        if self.active:
            self.values.append((self.active, data))

    def handle_endtag(self, tag: str) -> None:
        if tag == "span":
            self.active = None


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        (
            {"case_count": 1319, "saturation": "saturated"},
            [("card-case-count", "1,319 cases"), ("card-saturation", "Saturated")],
        ),
        ({"case_count": 1}, [("card-case-count", "1 case")]),
        ({"saturation": "open"}, [("card-saturation", "Open")]),
        ({"case_count": 0, "saturation": "unknown"}, []),
        ({}, []),
    ],
)
def test_server_card_omits_empty_facts(fields: dict, expected: list) -> None:
    parsed = Facts(_card(summary(**fields)))
    assert parsed.rows == int(bool(expected))
    assert parsed.values == expected


def test_initial_homepage_and_noscript_continuation_include_facts(
    catalog_client: TestClient,
) -> None:
    assert catalog_client.portal is not None
    catalog_client.portal.call(seed_details)
    response = catalog_client.get("/")
    assert response.status_code == 200
    parsed = Facts(response.text)
    # One scored card in the main grid; both sparse cards in the noscript continuation.
    assert parsed.rows == 3
    assert parsed.values == [
        ("card-case-count", "1,319 cases"),
        ("card-saturation", "Saturated"),
        ("card-case-count", "1 case"),
        ("card-saturation", "Open"),
    ]
    embedded = Page(response.text).initial()["/v1/homepage"]
    assert embedded["benchmarks"] == catalog_client.get("/v1/homepage").json()["benchmarks"]
