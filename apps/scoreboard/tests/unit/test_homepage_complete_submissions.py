"""OME-2176: activity requires known full case coverage, not capture or pricing."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from scoreboard.scores.models import Benchmark, BenchmarkRevision
from tests.unit import test_homepage_activity as activity

homepage_client = activity.homepage_client
add_score = activity.add_score


@pytest.mark.parametrize("partial_count", [1, 65])
def test_partial_runs_do_not_take_latest_slots(
    homepage_client: TestClient, partial_count: int
) -> None:
    async def seed() -> None:
        await Benchmark.create(id="b", display_name="B", revision="r1", case_count=10)
        for i in range(5):
            await add_score("b", f"full-{i}", 0.5, i)
        for i in range(partial_count):
            await add_score("b", f"partial-{i}", 1, i + 5, total_questions=9)

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    response = homepage_client.get("/v1/homepage")
    assert response.status_code == 200
    data = response.json()
    assert [r["spec_id"] for r in data["latest_submissions"]] == [
        "full-4",
        "full-3",
        "full-2",
        "full-1",
    ]
    # INVARIANT: the stored-submission census is not the activity eligibility rule.
    assert data["totals"]["submissions"] == 5 + partial_count


@pytest.mark.parametrize("total", [9, 10, 11])
def test_latest_uses_the_board_case_count_boundary(homepage_client: TestClient, total: int) -> None:
    async def seed() -> None:
        await Benchmark.create(id="b", display_name="B", revision="r1", case_count=10)
        await add_score("b", "fusion", 0.5, 0, total_questions=total)

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    data = homepage_client.get("/v1/homepage").json()
    board = homepage_client.get("/v1/leaderboard/b").json()
    expected = ["fusion"] if total >= 10 else []
    assert [r["spec_id"] for r in data["latest_submissions"]] == expected
    assert [r["spec_id"] for r in board["entries"]] == expected


@pytest.mark.parametrize("current_count", [5, 100])
def test_historical_runs_use_their_own_revision_count(
    homepage_client: TestClient, current_count: int
) -> None:
    async def seed() -> None:
        await Benchmark.create(id="b", display_name="B", revision="r2", case_count=current_count)
        await BenchmarkRevision.create(
            benchmark_id="b",
            revision="r1",
            case_count=10,
            first_seen_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        await add_score("b", "full-old", 0.5, 0)
        await add_score("b", "partial-old", 0.9, 1, total_questions=9)

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    recent = homepage_client.get("/v1/homepage").json()["latest_submissions"]
    assert [r["spec_id"] for r in recent] == ["full-old"]
    assert recent[0]["rank"] is None
    assert recent[0]["new_best"] is False


@pytest.mark.parametrize("revision", [None, "r1"])
def test_registered_count_wins_over_a_stale_revision_record(
    homepage_client: TestClient, revision: str | None
) -> None:
    async def seed() -> None:
        await Benchmark.create(id="b", display_name="B", revision=revision, case_count=10)
        await BenchmarkRevision.create(
            benchmark_id="b",
            revision="r1",
            case_count=100,
            first_seen_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        await add_score("b", "full", 0.5, 0)
        await add_score("b", "partial", 0.9, 1, total_questions=9)

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    recent = homepage_client.get("/v1/homepage").json()["latest_submissions"]
    assert [r["spec_id"] for r in recent] == ["full"]


@pytest.mark.parametrize("historical", [False, True])
def test_unknown_case_count_keeps_legacy_activity(
    homepage_client: TestClient, historical: bool
) -> None:
    async def seed() -> None:
        await Benchmark.create(
            id="b",
            display_name="B",
            revision="r2" if historical else "r1",
            case_count=100 if historical else None,
        )
        await add_score("b", "unknown-size", 0.5, 0, total_questions=1)

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    recent = homepage_client.get("/v1/homepage").json()["latest_submissions"]
    assert [r["spec_id"] for r in recent] == ["unknown-size"]


@pytest.mark.parametrize("capture", [None, "partial", "complete"])
@pytest.mark.parametrize("pricing", [None, "partial", "unavailable", "complete"])
def test_full_case_coverage_survives_capture_cost_and_grading_gaps(
    homepage_client: TestClient, capture: str | None, pricing: str | None
) -> None:
    async def seed() -> None:
        await Benchmark.create(id="b", display_name="B", revision="r1", case_count=10)
        await add_score(
            "b",
            "full",
            0.5,
            0,
            capture_status=capture,
            run_cost_status=pricing,
            run_cost_usd="1" if pricing == "complete" else None,
            graded_questions=8,
        )

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    recent = homepage_client.get("/v1/homepage").json()["latest_submissions"]
    assert [r["spec_id"] for r in recent] == ["full"]


def test_initial_html_omits_the_same_partial_run(homepage_client: TestClient) -> None:
    from tests.unit.test_readable_pages import Page

    async def seed() -> None:
        await Benchmark.create(id="b", display_name="B", revision="r1", case_count=10)
        await add_score("b", "full", 0.5, 0)
        await add_score("b", "partial", 0.9, 1, total_questions=1)

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    data = Page(homepage_client.get("/").text).initial()["/v1/homepage"]
    assert [r["spec_id"] for r in data["latest_submissions"]] == ["full"]
    assert data == homepage_client.get("/v1/homepage").json()
