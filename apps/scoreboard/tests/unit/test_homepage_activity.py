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
    assert [r["spec_id"] for r in recent] == ["partial", "old", "first", "winner"]
    assert [r["rank"] for r in recent] == [None, None, None, 1]
    assert [r["new_best"] for r in recent] == [False, False, False, True]
    assert recent[2]["run_cost_usd"] == "0.300000"
    assert [r["submitted_by"] for r in recent] == ["alice", "alice", "alice", "bob"]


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
