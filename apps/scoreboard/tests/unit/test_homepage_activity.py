"""OME-2071: public activity counts and exact submission attribution."""

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tortoise import Tortoise
from tortoise.backends.base import executor

from scoreboard.config import Settings
from scoreboard.main import create_app
from scoreboard.scores.models import Benchmark, Score


@pytest.fixture(params=["sqlite", "postgres"])
def homepage_client(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[TestClient]:
    url = f"sqlite://{tmp_path / 'homepage.sqlite3'}"
    if request.param == "postgres":
        url = request.getfixturevalue("postgres_schema_database_url")
    monkeypatch.setattr(executor, "EXECUTOR_CACHE", {})
    with TestClient(create_app(Settings(database_url=url, cors_origins=[]))) as client:
        assert client.portal is not None
        client.portal.call(Tortoise.generate_schemas)
        yield client


async def add_score(board: str, spec: str, score: float, day: int, **fields: object) -> Score:
    data: dict[str, Any] = dict(
        benchmark_id=board,
        spec_id=spec,
        score=score,
        benchmark_revision="r1",
        total_questions=10,
        ran_with_providers=[],
        url4_expression="url4://test",
        submitted_by="alice@example.org",
        metadata={"candidate_kind": "fusion"},
    )
    data.update(fields)
    row = await Score.create(**data)
    await Score.filter(id=row.id).update(
        submitted_at=datetime(2026, 12, 1, tzinfo=UTC) + timedelta(days=day)
    )
    return row


async def seed_activity() -> None:
    for name in ["public", "private", "empty"]:
        await Benchmark.create(
            id=name,
            display_name=name,
            visibility=name if name == "private" else "public",
            revision="r1",
            case_count=10,
        )
    await add_score("public", "model", 0.4, 0, metadata={"candidate_kind": "model"})
    await add_score("public", "first", 0.6, 1, authors=["alice@example.org", "bob@example.org"])
    await add_score(
        "public", "winner", 0.9, 2, submitted_by="bob@another.org", authors=["bob@another.org"]
    )
    await add_score(
        "public",
        "first",
        0.5,
        3,
        run_cost_status="complete",
        run_cost_usd="0.100000",
        cache_saved_cost_usd="0.200000",
    )
    await add_score("public", "old", 1, 4, benchmark_revision="r0")
    await add_score("public", "partial", 1, 5, total_questions=1)
    await add_score("private", "secret", 99, 6, submitted_by="secret@example.org")


def test_homepage_totals_recent_rows_and_holders(homepage_client: TestClient) -> None:
    assert homepage_client.portal is not None
    homepage_client.portal.call(seed_activity)
    response = homepage_client.get("/v1/homepage")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["totals"] == {
        "benchmarks_with_scores": 1,
        "submissions": 6,
        "authors": 3,
        "latest_result": "2026-12-06T00:00:00Z",
    }
    assert set(b["id"] for b in data["benchmarks"]) == {"public", "empty"}
    assert data["best_holders"] == {
        "public": {"spec_id": "winner", "submitted_by": "bob", "score": 0.9}
    }
    recent = data["latest_submissions"]
    assert [r["spec_id"] for r in recent] == ["old", "first", "winner", "first"]
    assert [r["rank"] for r in recent] == [None, None, 1, 2]
    assert [r["new_best"] for r in recent] == [False, False, True, True]
    assert recent[1]["run_cost_usd"] == "0.300000"
    assert [r["submitted_by"] for r in recent] == ["alice", "alice", "bob", "alice"]


def test_empty_homepage(homepage_client: TestClient) -> None:
    response = homepage_client.get("/v1/homepage")
    assert response.status_code == 200
    assert response.json() == {
        "benchmarks": [],
        "best_holders": {},
        "totals": {
            "benchmarks_with_scores": 0,
            "submissions": 0,
            "authors": 0,
            "latest_result": None,
        },
        "latest_submissions": [],
    }


def test_new_best_is_historical_not_current_rank(homepage_client: TestClient) -> None:
    async def seed() -> None:
        await Benchmark.create(id="b", display_name="B", revision="r1", case_count=10)
        await add_score("b", "first", 0, 0)
        await add_score("b", "better", 0.8, 1)
        await add_score("b", "tie", 0.8, 2)
        await add_score("b", "unknown", 0.95, 3, metadata={"candidate_kind": "pipeline"})

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    data = homepage_client.get("/v1/homepage").json()
    assert [(r["spec_id"], r["rank"], r["new_best"]) for r in data["latest_submissions"]] == [
        ("tie", 3, False),
        ("better", 2, True),
        ("first", 4, True),
    ]
    board = homepage_client.get("/v1/leaderboard/b").json()
    ranks = {r["spec_id"]: r["rank"] for r in board["entries"]}
    assert all(r["rank"] == ranks[r["spec_id"]] for r in data["latest_submissions"])


def test_public_identity_counts_use_full_identity(homepage_client: TestClient) -> None:
    async def seed() -> None:
        await Benchmark.create(id="b", display_name="B")
        await add_score(
            "b", "a", 0.5, 0, authors=["ALICE@example.org", "alice@example.org", "alice@other.org"]
        )
        await add_score("b", "b", 0.6, 1, authors=None)

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    data = homepage_client.get("/v1/homepage").json()
    assert data["totals"]["authors"] == 2
    assert all(r["submitted_by"] == "alice" for r in data["latest_submissions"])


def test_visibility_recheck_filters_every_contribution(
    homepage_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scoreboard.scores import catalog

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed_activity)
    original = catalog._revalidate_visibility

    async def turn_private() -> set[str]:
        await Benchmark.filter(id="public").update(visibility="private")
        return await original()

    monkeypatch.setattr(catalog, "_revalidate_visibility", turn_private)
    data = homepage_client.get("/v1/homepage").json()
    assert [b["id"] for b in data["benchmarks"]] == ["empty"]
    assert data["best_holders"] == {}
    assert data["latest_submissions"] == []
    assert data["totals"] == {
        "benchmarks_with_scores": 0,
        "submissions": 0,
        "authors": 0,
        "latest_result": None,
    }


def test_unreadable_scores_and_providers_do_not_break_activity(homepage_client: TestClient) -> None:
    async def seed() -> None:
        await Benchmark.create(id="b", display_name="B", revision="r1")
        await add_score("b", "good", 0.6, 0)
        await add_score("b", "bad-providers", 0.8, 1, ran_with_providers={"not": "a list"})
        bad = await add_score("b", "bad-score", 0.9, 2)
        connection = Tortoise.get_connection("default")
        if connection.capabilities.dialect == "sqlite":
            await connection.execute_query(
                "UPDATE scores SET score = 'broken' WHERE spec_id = 'bad-score'"
            )
        else:
            await Score.filter(id=bad.id).update(score=float("nan"))

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    response = homepage_client.get("/v1/homepage")
    assert response.status_code == 200
    data = response.json()
    assert data["totals"]["submissions"] == 3
    assert [r["spec_id"] for r in data["latest_submissions"]] == ["good"]
    assert data["best_holders"] == {}


def test_recent_scan_passes_models_and_unknown_kinds(homepage_client: TestClient) -> None:
    async def seed() -> None:
        await Benchmark.create(id="b", display_name="B")
        for i in range(5):
            await add_score("b", f"fusion-{i}", 0.5, i)
        for i in range(65):
            await add_score("b", f"model-{i}", 0.6, i + 6, metadata={"candidate_kind": "model"})
        await add_score("b", "unknown", 0.7, 80, metadata=None)

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    response = homepage_client.get("/v1/homepage")
    assert response.status_code == 200
    assert [r["spec_id"] for r in response.json()["latest_submissions"]] == [
        "fusion-4",
        "fusion-3",
        "fusion-2",
        "fusion-1",
    ]


def test_same_timestamp_tie_does_not_claim_two_records(homepage_client: TestClient) -> None:
    async def seed() -> None:
        await Benchmark.create(id="b", display_name="B", revision="r1")
        await add_score("b", "one", 0.7, 0)
        await add_score("b", "two", 0.7, 0)

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    rows = homepage_client.get("/v1/homepage").json()["latest_submissions"]
    assert len(rows) == 2
    assert [r["new_best"] for r in rows] == [False, False]
    assert [r["id"] for r in rows] == sorted((r["id"] for r in rows), reverse=True)


@pytest.mark.parametrize("board_count", [1, 86])
def test_projection_query_count_does_not_grow_per_board(
    homepage_client: TestClient, monkeypatch: pytest.MonkeyPatch, board_count: int
) -> None:
    from unittest.mock import AsyncMock

    from scoreboard.scores import catalog, homepage_data

    async def seed() -> None:
        for i in range(board_count):
            await Benchmark.create(id=f"b{i}", display_name=f"Board {i}")
            await add_score(f"b{i}", "fusion", 0.8, i)

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    spy = AsyncMock(wraps=catalog.execute_pypika)
    monkeypatch.setattr(catalog, "execute_pypika", spy)
    monkeypatch.setattr(homepage_data, "execute_pypika", spy)
    response = homepage_client.get("/v1/homepage")
    assert response.status_code == 200
    # One ranked catalogue projection, one census, one recent metadata/cost batch.
    assert spy.await_count == 3
    assert len(response.json()["latest_submissions"]) == min(4, board_count)


def test_bad_author_credit_degrades_without_publishing_metadata(
    homepage_client: TestClient,
) -> None:
    async def seed() -> None:
        await Benchmark.create(id="b", display_name="B")
        await add_score("b", "fusion", 0.7, 0, authors={"secret": "bad shape"})

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    response = homepage_client.get("/v1/homepage")
    assert response.status_code == 200
    data = response.json()
    assert data["totals"]["authors"] == 1
    assert set(data["latest_submissions"][0]) == {
        "id",
        "spec_id",
        "submitted_by",
        "score",
        "benchmark_id",
        "benchmark_name",
        "benchmark_revision",
        "submitted_at",
        "run_cost_usd",
        "rank",
        "new_best",
    }
    assert data["latest_submissions"][0]["submitted_by"] == "alice"


@pytest.mark.parametrize("scope_changed", [False, True])
def test_activity_rank_matches_displayed_imports_and_community_ties(
    homepage_client: TestClient, scope_changed: bool
) -> None:
    from scoreboard.scores.baseline_store import BaselineStore
    from tests.unit.scores.test_baseline_comparison import BOARD, REVISION, _board, _review, _row

    async def seed() -> None:
        await _board()
        store = BaselineStore()
        await store.import_baseline(_row())
        await store.import_baseline(
            _row(model_name="Tie", score=0.6, metadata={"comparison": _review(original_score=60)})
        )
        await store.import_baseline(_row(model_name="Unreviewed", score=0.99, metadata=None))
        if scope_changed:
            await Benchmark.filter(id=BOARD).update(revision="new")
        for spec, value, day in [("better", 0.7, 0), ("fusion", 0.6, 1), ("tie", 0.6, 2)]:
            await add_score(
                BOARD,
                spec,
                value,
                day,
                benchmark_revision="new" if scope_changed else REVISION,
                total_questions=206,
            )

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    data = homepage_client.get("/v1/homepage").json()
    board = homepage_client.get(f"/v1/leaderboard/{BOARD}").json()
    # Mirror the public portal's stable merged ordering: community precedes imported ties.
    displayed = sorted(
        board["entries"] + [b for b in board["baselines"] if b["ranking_eligible"]],
        key=lambda row: -row["score"],
    )
    ranks = {r["spec_id"]: i + 1 for i, r in enumerate(displayed) if "spec_id" in r}
    assert {r["spec_id"]: r["rank"] for r in data["latest_submissions"]} == ranks
    assert ranks["fusion"] == (2 if scope_changed else 3)
    # Imports never turn a historical community record into a non-record.
    assert next(r for r in data["latest_submissions"] if r["spec_id"] == "better")["new_best"]
    assert data["totals"]["submissions"] == 3


def test_baseline_ranks_use_one_bulk_read_for_recent_public_boards(
    homepage_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    from scoreboard.scores.models import Baseline

    async def seed() -> None:
        for i in range(12):
            await Benchmark.create(id=f"b{i}", display_name=f"Board {i}")
            await add_score(f"b{i}", "fusion", 0.8, i)
        await Benchmark.create(id="secret", display_name="Secret", visibility="private")
        await add_score("secret", "fusion", 1, 13)

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    query = Mock(wraps=Baseline.filter)
    monkeypatch.setattr(Baseline, "filter", query)
    response = homepage_client.get("/v1/homepage")
    assert response.status_code == 200
    query.assert_called_once()
    assert set(query.call_args.kwargs["benchmark_id__in"]) == {"b8", "b9", "b10", "b11"}


@pytest.mark.parametrize("url", ["/", "/index.html"])
def test_home_html_and_activity_bootstrap_share_one_public_snapshot(
    homepage_client: TestClient, monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    from unittest.mock import AsyncMock

    from scoreboard import home_pages
    from tests.unit.test_readable_pages import Page

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed_activity)
    read = AsyncMock(wraps=home_pages.read_homepage)
    monkeypatch.setattr(home_pages, "read_homepage", read)
    response = homepage_client.get(url)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    read.assert_awaited_once()
    page = Page(response.text)
    assert list(page.initial()) == ["/v1/homepage"]
    data = page.initial()["/v1/homepage"]
    assert data == homepage_client.get("/v1/homepage").json()
    assert data["benchmarks"] == homepage_client.get("/v1/benchmarks/summary").json()["benchmarks"]
    assert "/benchmarks/public/" in page.links
    assert "/benchmarks/empty/" in page.links
    assert "/benchmarks/private/" not in page.links
    assert "secret@example.org" not in response.text
    assert "alice@example.org" not in response.text
    assert "bob@another.org" not in response.text


def test_home_html_final_privacy_check_removes_all_initial_data(
    homepage_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scoreboard.scores import catalog
    from tests.unit.test_readable_pages import Page

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed_activity)
    original = catalog._revalidate_visibility

    async def turn_private() -> set[str]:
        await Benchmark.filter(id="public").update(visibility="private")
        return await original()

    monkeypatch.setattr(catalog, "_revalidate_visibility", turn_private)
    page = Page(homepage_client.get("/").text)
    data = page.initial()["/v1/homepage"]
    assert [b["id"] for b in data["benchmarks"]] == ["empty"]
    assert data["best_holders"] == {}
    assert data["latest_submissions"] == []
    assert data["totals"]["submissions"] == 0
    assert "/benchmarks/public/" not in page.links


@pytest.mark.parametrize(
    ("bad", "value", "expected_rank"),
    [
        (float("inf"), 0.0, 3),
        (float("-inf"), 0.0, 2),
        (float("inf"), -0.5, 3),
        (float("-inf"), -0.5, 3),
        (float("inf"), 0.5, 2),
        (float("-inf"), 0.5, 2),
    ],
)
def test_activity_rank_matches_retained_null_scores_on_displayed_board(
    homepage_client: TestClient, bad: float, value: float, expected_rank: int
) -> None:
    from scoreboard.scores.baseline_store import BaselineStore
    from tests.unit.scores.test_baseline_comparison import BOARD, REVISION, _board, _row
    from tests.unit.test_readable_pages import Page

    async def seed() -> None:
        await _board()
        await BaselineStore().import_baseline(_row())
        await add_score(
            BOARD, "nonfinite", bad, 0, benchmark_revision=REVISION, total_questions=206
        )
        await add_score(BOARD, "valid", value, 1, benchmark_revision=REVISION, total_questions=206)

    async def add_unreadable_provider() -> None:
        await add_score(
            BOARD,
            "bad-providers",
            0.99,
            2,
            benchmark_revision=REVISION,
            total_questions=206,
            ran_with_providers={"not": "a list"},
        )

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    board = homepage_client.get(f"/v1/leaderboard/{BOARD}").json()
    assert {row["spec_id"] for row in board["entries"]} == {"nonfinite", "valid"}
    assert next(row for row in board["entries"] if row["spec_id"] == "nonfinite")["score"] is None
    page = Page(homepage_client.get(f"/benchmarks/{BOARD}/").text)
    rendered = _displayed_ranks(page)
    assert rendered["valid"] == expected_rank
    # Homepage already tolerates malformed providers independently of the board read.
    homepage_client.portal.call(add_unreadable_provider)
    recent = homepage_client.get("/v1/homepage").json()["latest_submissions"]
    assert [row["spec_id"] for row in recent] == ["valid"]
    assert recent[0]["rank"] == rendered["valid"]


@pytest.mark.parametrize("imported", [False, True])
@pytest.mark.parametrize("outside", ["negative-infinity", "bad-providers", "finite"])
def test_activity_rank_uses_linked_board_candidate_and_display_limits(
    homepage_client: TestClient, imported: bool, outside: str
) -> None:
    from scoreboard.scores.baseline_store import BaselineStore
    from tests.unit.scores.test_baseline_comparison import BOARD, REVISION, _board, _row
    from tests.unit.test_readable_pages import Page

    async def seed() -> None:
        await _board()
        for i in range(49):
            await add_score(
                BOARD,
                f"model-{i}",
                0.9,
                i,
                benchmark_revision=REVISION,
                total_questions=206,
                metadata={"candidate_kind": "model"},
            )
        await add_score(
            BOARD,
            "recent-fusion",
            -0.5,
            50,
            benchmark_revision=REVISION,
            total_questions=206,
        )
        await add_score(
            BOARD,
            "outside",
            -0.75 if outside == "finite" else float("-inf"),
            49,
            benchmark_revision=REVISION,
            total_questions=206,
            metadata={"candidate_kind": "model"},
            ran_with_providers={"bad": "shape"} if outside == "bad-providers" else [],
        )
        if imported:
            await BaselineStore().import_baseline(_row())

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    board = homepage_client.get(f"/v1/leaderboard/{BOARD}?top=50").json()
    assert len(board["entries"]) == 50
    assert board["entries"][-1]["spec_id"] == "recent-fusion"
    assert not any(row["spec_id"] == "outside" for row in board["entries"])
    page = Page(homepage_client.get(f"/benchmarks/{BOARD}/").text)
    displayed = _displayed_ranks(page)
    assert len(displayed) == 50
    assert displayed.get("recent-fusion") == (None if imported else 50)
    recent = homepage_client.get("/v1/homepage").json()["latest_submissions"]
    assert [row["spec_id"] for row in recent] == ["recent-fusion"]
    assert recent[0]["rank"] == displayed.get("recent-fusion")


@pytest.mark.parametrize("unreadable_first", [False, True])
def test_activity_does_not_refill_the_candidate_window_after_decoding(
    homepage_client: TestClient, unreadable_first: bool
) -> None:
    from tests.unit.test_readable_pages import Page

    async def seed() -> None:
        await Benchmark.create(id="b", display_name="B", revision="r1", case_count=10)
        for i in range(50):
            await add_score(
                "b",
                f"model-{i}",
                0.9,
                i,
                metadata={"candidate_kind": "model"},
                ran_with_providers={"bad": "shape"} if unreadable_first and i == 0 else [],
            )
        await add_score("b", "recent-fusion", -0.5, 50)

    assert homepage_client.portal is not None
    homepage_client.portal.call(seed)
    if not unreadable_first:
        board = homepage_client.get("/v1/leaderboard/b?top=50").json()
        assert len(board["entries"]) == 50
        assert not any(row["spec_id"] == "recent-fusion" for row in board["entries"])
        page = Page(homepage_client.get("/benchmarks/b/").text)
        assert "recent-fusion" not in [cell.strip() for cell in page.cells]
    # The homepage's existing tolerance for malformed providers must not pull the
    # 51st candidate into the window when one of the first 50 cannot be decoded.
    recent = homepage_client.get("/v1/homepage").json()["latest_submissions"]
    assert [row["spec_id"] for row in recent] == ["recent-fusion"]
    assert recent[0]["rank"] is None


def _displayed_ranks(page: Any) -> dict[str, int]:
    """Use each submission link's identity; the cell now also holds its model disclosure."""
    from urllib.parse import parse_qs, urlsplit

    result = {}
    for i in range(0, len(page.cells), 9):
        links = page.cell_links[i + 2]
        name = parse_qs(urlsplit(links[0]).query)["spec"][0] if links else page.cells[i + 2].strip()
        result[name] = int(page.cells[i].strip())
    return result
