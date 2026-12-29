"""Current catalogue facts stay compact, conditional and readable without JavaScript."""

from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tortoise import Tortoise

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
    assert {ident: (b["case_count"], b["score_status"]) for ident, b in rows.items()} == {
        "full": (1319, "below_90"),
        "count-only": (1, "not_assessed"),
        "verdict-only": (None, "not_assessed"),
        "empty": (None, "not_assessed"),
        "future": (None, "not_assessed"),
    }
    assert rows["full"]["best_score"] == 0.5

    async def change() -> None:
        await Benchmark.filter(id="full").update(case_count=1400, saturation="open")
        await Benchmark.filter(id="count-only").update(visibility="private")

    catalog_client.portal.call(change)
    refreshed = {b["id"]: b for b in catalog_client.get(endpoint).json()["benchmarks"]}
    assert (refreshed["full"]["case_count"], refreshed["full"]["score_status"]) == (
        1400,
        "below_90",
    )
    assert "count-only" not in refreshed


def summary(*, best_score: float | None = 0.5, **fields: Any) -> BenchmarkSummary:
    return BenchmarkSummary.model_validate(
        dict(
            id="b",
            display_name="Board",
            description=None,
            focus=None,
            best_score=best_score,
            fusion_leads=False,
            **fields,
        )
    )


@pytest.mark.parametrize("count", [None, 0, -1, True, 1.5, "12", {}, 2**53])
def test_unusable_optional_count_does_not_break_summary(count: Any) -> None:
    result = summary(case_count=count, score_status="below_90").model_dump()
    assert result["case_count"] is None
    assert result["score_status"] == "below_90"


@pytest.mark.parametrize("verdict", [None, "unknown", "future", "", "Open", {}, ["open"]])
def test_unusable_optional_verdict_does_not_break_summary(verdict: Any) -> None:
    result = summary(case_count=1, score_status=verdict).model_dump()
    assert result["case_count"] == 1
    assert result["score_status"] == "not_assessed"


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
        if tag == "span" and css in {"card-case-count", "card-score-status"}:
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
            {"case_count": 1319, "score_status": "near_ceiling"},
            [("card-case-count", "1,319 cases"), ("card-score-status", "Near ceiling")],
        ),
        ({"case_count": 1}, [("card-case-count", "1 case"), ("card-score-status", "Not assessed")]),
        ({"score_status": "below_90"}, [("card-score-status", "Below 90%")]),
        ({"case_count": 0, "score_status": "unknown"}, [("card-score-status", "Not assessed")]),
        ({}, [("card-score-status", "Not assessed")]),
    ],
)
def test_server_card_omits_empty_facts(fields: dict, expected: list) -> None:
    parsed = Facts(_card(summary(**fields)))
    assert parsed.rows == int(bool(expected))
    assert parsed.values == expected


@pytest.mark.parametrize(
    ("value", "status", "display"),
    [
        (0.8999999, "below_90", "&lt;0.9"),
        (0.9, "near_ceiling", "0.9"),
        (1.0, "near_ceiling", "1"),
        (1.0000001, "not_assessed", "&gt;1"),
        (0.87654321, "below_90", "0.876543"),
        (None, "not_assessed", "—"),
    ],
)
def test_server_card_rounding_preserves_score_boundaries(
    value: float | None, status: str, display: str
) -> None:
    markup = _card(summary(best_score=value, score_status=status))
    assert f'<span class="card-best-val mono">{display}</span>' in markup


def test_score_guide_is_available_outside_hidden_controls_and_cards(
    catalog_client: TestClient,
) -> None:
    assert catalog_client.portal is not None
    catalog_client.portal.call(seed_details)
    page = Page(catalog_client.get("/").text)
    guide = page.elements["score-guide"]
    assert ("details", guide) in page.tags and "hidden" not in guide
    assert page.tags[page.tags.index(("details", guide)) + 1][0] == "summary"
    explanation = page.text["score-guide"]
    assert explanation.strip().startswith("Score labels explained")
    for phrase in ("Near ceiling", "Below 90%", "Not assessed", "current revision", "maximum of 1"):
        assert phrase in explanation
    assert "at least 90%" in explanation
    assert explanation in page.text["benchmarks"]
    assert explanation not in page.text["benchmark-controls"]
    assert explanation not in page.text["benchmark-cards"]


def test_initial_homepage_and_noscript_continuation_include_facts(
    catalog_client: TestClient,
) -> None:
    assert catalog_client.portal is not None
    catalog_client.portal.call(seed_details)
    response = catalog_client.get("/")
    assert response.status_code == 200
    parsed = Facts(response.text)
    # One scored card in the main grid; every unscored card explicitly remains not assessed.
    assert parsed.rows == 5
    assert parsed.values == [
        ("card-case-count", "1,319 cases"),
        ("card-score-status", "Below 90%"),
        ("card-case-count", "1 case"),
        ("card-score-status", "Not assessed"),
        ("card-score-status", "Not assessed"),
        ("card-score-status", "Not assessed"),
        ("card-score-status", "Not assessed"),
    ]
    embedded = Page(response.text).initial()["/v1/homepage"]
    assert embedded["benchmarks"] == catalog_client.get("/v1/homepage").json()["benchmarks"]


@pytest.mark.parametrize("endpoint", ["/v1/benchmarks/summary", "/v1/homepage"])
@pytest.mark.parametrize(
    ("score", "revision", "count", "expected"),
    [
        (0.9, "current", 10, "near_ceiling"),
        (0.8999999, "current", 10, "below_90"),
        (0.8999, "current", 10, "below_90"),
        (0.98, "current", 10, "near_ceiling"),
        (1.0, "current", 10, "near_ceiling"),
        (1.0000001, "current", 10, "not_assessed"),
        (0.0, "current", 10, "below_90"),
        (-0.5, "current", 10, "below_90"),
        (1.01, "current", 10, "not_assessed"),
        (0.98, None, 10, "not_assessed"),
        (0.98, "", 10, "not_assessed"),
        (0.98, " \t\u2003", 10, "not_assessed"),
        (0.98, " révision ", 10, "near_ceiling"),
        (0.98, "current", None, "not_assessed"),
        (None, "current", 10, "not_assessed"),
    ],
)
def test_indicator_uses_current_score_not_historical_saturation(
    catalog_client: TestClient,
    endpoint: str,
    score: float | None,
    revision: str | None,
    count: int | None,
    expected: str,
) -> None:
    async def seed() -> None:
        await Benchmark.create(
            id="b", display_name="B", revision=revision, case_count=count, saturation="open"
        )
        if score is not None:
            await Score.create(
                benchmark_id="b",
                spec_id="m",
                score=score,
                benchmark_revision=revision,
                total_questions=10,
                ran_with_providers=[],
                url4_expression="url4://test",
            )

    assert catalog_client.portal is not None
    catalog_client.portal.call(seed)
    response = catalog_client.get(endpoint)
    assert response.status_code == 200
    board = response.json()["benchmarks"][0]
    assert board["score_status"] == expected
    assert "saturation" not in board


def test_old_revision_and_partial_runs_do_not_assess_current_board(
    catalog_client: TestClient,
) -> None:
    async def seed() -> None:
        await Benchmark.create(id="b", display_name="B", revision="current", case_count=10)
        for revision, count in [("old", 10), ("current", 1)]:
            await Score.create(
                benchmark_id="b",
                spec_id=revision,
                score=1.0,
                benchmark_revision=revision,
                total_questions=count,
                ran_with_providers=[],
                url4_expression="url4://test",
            )

    assert catalog_client.portal is not None
    catalog_client.portal.call(seed)
    for endpoint in ["/v1/benchmarks/summary", "/v1/homepage"]:
        board = catalog_client.get(endpoint).json()["benchmarks"][0]
        assert board["best_score"] is None
        assert board["score_status"] == "not_assessed"


@pytest.mark.parametrize("score", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_score_cannot_be_assessed(score: float) -> None:
    from scoreboard.scores.catalog import score_status

    assert score_status(score, "current", 10, 10) == "not_assessed"


@pytest.mark.parametrize("catalog_client", ["sqlite"], indirect=True)
@pytest.mark.parametrize("total", ["bad", 11.5])
def test_invalid_run_total_prevents_assessment_without_changing_ranking(
    catalog_client: TestClient, total: str | float
) -> None:
    async def seed() -> None:
        await Benchmark.create(id="b", display_name="B", revision="current", case_count=10)
        for spec, score in [("top", 0.98), ("runner-up", 0.7)]:
            await Score.create(
                benchmark_id="b",
                spec_id=spec,
                score=score,
                benchmark_revision="current",
                total_questions=10,
                ran_with_providers=[],
                url4_expression="url4://test",
            )
        # Bypass the ORM to exercise SQLite's permissive integer column.
        await Tortoise.get_connection("default").execute_query(
            "UPDATE scores SET total_questions = ? WHERE spec_id = 'top'", [total]
        )

    assert catalog_client.portal is not None
    catalog_client.portal.call(seed)
    for endpoint in ["/v1/benchmarks/summary", "/v1/homepage"]:
        board = catalog_client.get(endpoint).json()["benchmarks"][0]
        assert board["best_score"] == 0.98
        assert board["score_status"] == "not_assessed"


@pytest.mark.parametrize("catalog_client", ["sqlite"], indirect=True)
@pytest.mark.parametrize(
    ("update", "count", "best"),
    [
        # A run can still rank without a registration, but cannot supply one.
        ("UPDATE benchmarks SET revision = NULL WHERE id = 'full'", 1319, 0.5),
        ("UPDATE benchmarks SET case_count = CAST(x'ff' AS TEXT) WHERE id = 'full'", None, None),
        ("UPDATE benchmarks SET revision = CAST(x'ff' AS TEXT) WHERE id = 'full'", 1319, None),
        (
            "UPDATE scores SET total_questions = CAST(x'ff' AS TEXT) WHERE benchmark_id = 'full'",
            1319,
            0.5,
        ),
    ],
)
def test_missing_or_invalid_utf8_catalogue_facts_do_not_hide_other_boards(
    catalog_client: TestClient, update: str, count: int | None, best: float | None
) -> None:
    async def seed() -> None:
        await seed_details()
        await Score.create(
            benchmark_id="count-only",
            spec_id="model",
            benchmark_revision="current",
            total_questions=1,
            score=0.98,
            ran_with_providers=[],
            url4_expression="url4://test",
        )
        await Tortoise.get_connection("default").execute_query(update)

    assert catalog_client.portal is not None
    catalog_client.portal.call(seed)
    response = catalog_client.get("/v1/benchmarks/summary")
    assert response.status_code == 200
    boards = {b["id"]: b for b in response.json()["benchmarks"]}
    assert "private" not in boards
    assert boards["full"]["case_count"] == count
    assert boards["full"]["best_score"] == best
    assert boards["full"]["score_status"] == "not_assessed"
    assert boards["count-only"]["best_score"] == 0.98
    assert boards["count-only"]["score_status"] == "near_ceiling"
    sitemap = catalog_client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    assert "/benchmarks/count-only/" in sitemap.text
    assert catalog_client.get("/benchmarks/count-only/").status_code == 200


def test_imported_score_cannot_determine_reproducible_indicator(catalog_client: TestClient) -> None:
    from scoreboard.scores.catalog import catalog_rows, summaries_from_rows

    async def read() -> dict:
        await seed_details()
        rows, _ = await catalog_rows()
        return {b.id: b for b in summaries_from_rows(rows, {"full": 0.99, "empty": 1.0})}

    assert catalog_client.portal is not None
    boards = catalog_client.portal.call(read)
    assert boards["full"].best_score == 0.99
    assert boards["full"].score_status == "below_90"
    assert boards["empty"].best_score == 1.0
    assert boards["empty"].score_status == "not_assessed"


def test_score_and_scope_changes_refresh_indicator(catalog_client: TestClient) -> None:
    async def improve() -> None:
        await Score.filter(benchmark_id="full", benchmark_revision="current").update(score=0.98)

    async def change_revision() -> None:
        await Benchmark.filter(id="full").update(revision="next")

    assert catalog_client.portal is not None
    catalog_client.portal.call(seed_details)
    for change, expected in [(improve, "near_ceiling"), (change_revision, "not_assessed")]:
        catalog_client.portal.call(change)
        for endpoint in ["/v1/benchmarks/summary", "/v1/homepage"]:
            boards = {b["id"]: b for b in catalog_client.get(endpoint).json()["benchmarks"]}
            assert boards["full"]["score_status"] == expected


def test_unreadable_candidate_does_not_claim_near_ceiling(catalog_client: TestClient) -> None:
    async def corrupt() -> None:
        await seed_details()
        await Score.filter(benchmark_id="full", benchmark_revision="current").update(
            score=0.98, ran_with_providers={"bad": "data"}
        )

    assert catalog_client.portal is not None
    catalog_client.portal.call(corrupt)
    for endpoint in ["/v1/benchmarks/summary", "/v1/homepage"]:
        response = catalog_client.get(endpoint)
        assert response.status_code == 200
        board = next(b for b in response.json()["benchmarks"] if b["id"] == "full")
        assert board["best_score"] is None
        assert board["score_status"] == "not_assessed"
