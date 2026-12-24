"""OME-1903: model disclosures describe the selected run, not the latest spec."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from ipaddress import ip_network
from typing import Any
from xml.etree import ElementTree

import httpx
import pytest
import pytest_asyncio

from scoreboard.board_content import _community_cells
from scoreboard.config import Settings
from scoreboard.main import create_app
from scoreboard.scores.models import Benchmark, Score
from scoreboard.scores.store import ScoreStore

pytestmark = pytest.mark.asyncio
ROUTES = ["openrouter/openai/gpt-5.5", "openrouter/deepseek/deepseek-v4-pro"]


@pytest_asyncio.fixture
async def client(
    tortoise_db: None, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "192.0.2.1")
    app = create_app(
        Settings(
            database_url="sqlite://:memory:",
            cors_origins=[],
            auth_mode="cloudflare_headers",
            allowed_networks=(ip_network("127.0.0.1/32"),),
        )
    )
    await ScoreStore().register_benchmark("board", "Board", revision="r1", case_count=10)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http


async def put(spec: str = "fusion", **changes: Any) -> Score:
    values: dict[str, Any] = dict(
        benchmark_id="board",
        spec_id=spec,
        score=0.9,
        total_questions=10,
        ran_with_providers=["openrouter"],
        url4_expression="url4://example",
        benchmark_revision="r1",
        models=ROUTES,
        metadata={"candidate_kind": "fusion"},
        submitted_by="alice@example.test",
        submitted_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    values.update(changes)
    return await Score.create(**values)


async def entries(client: httpx.AsyncClient, **params: Any) -> list[dict[str, Any]]:
    response = await client.get("/v1/leaderboard/board", params=params)
    assert response.status_code == 200
    return response.json()["entries"]


async def test_selected_run_models_are_distinct_and_not_from_newer_run(
    client: httpx.AsyncClient,
) -> None:
    await put(models=[ROUTES[0], ROUTES[1], ROUTES[0]])
    await put(
        score=0.5,
        models=["openrouter/other/model"],
        submitted_at=datetime(2026, 12, 1, tzinfo=UTC) + timedelta(days=1),
    )
    rows = await entries(client)
    assert len(rows) == 1
    assert rows[0]["declared_models"] == ROUTES


async def test_each_revision_keeps_its_own_models(client: httpx.AsyncClient) -> None:
    await put()
    await ScoreStore().register_benchmark("board", "Board", revision="r2", case_count=10)
    await put(benchmark_revision="r2", models=[ROUTES[1]])
    assert (await entries(client))[0]["declared_models"] == [ROUTES[1]]
    assert (await entries(client, revision="r1"))[0]["declared_models"] == ROUTES


@pytest.mark.parametrize("kind", ["model", "pipeline", None])
async def test_other_kinds_do_not_gain_the_fusion_field(
    client: httpx.AsyncClient, kind: str | None
) -> None:
    await put(metadata={"candidate_kind": kind})
    assert "declared_models" not in (await entries(client))[0]


@pytest.mark.parametrize("models", [None, []])
async def test_absence_does_not_infer_models(
    client: httpx.AsyncClient, models: list[str] | None
) -> None:
    await put(spec="gpt-and-deepseek", models=models)
    assert "declared_models" not in (await entries(client))[0]


async def test_no_extra_member_read_and_page_bound_is_preserved(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    selected = await put()
    await put(spec="lower", score=0.1)
    seen: list[list[str]] = []
    real = ScoreStore.frontier_member_models

    async def read(self: ScoreStore, ids: list[str], **kwargs: Any) -> Any:
        seen.append(ids)
        return await real(self, ids, **kwargs)

    monkeypatch.setattr(ScoreStore, "frontier_member_models", read)
    assert (await entries(client, top=1))[0]["declared_models"] == ROUTES
    assert seen == [[str(selected.id)]]


async def test_private_board_does_not_publish_lineups(client: httpx.AsyncClient) -> None:
    await put()
    await Benchmark.filter(id="board").update(visibility="private")
    response = await client.get(
        "/v1/leaderboard/board", headers={"X-User-Email": "alice@example.test"}
    )
    assert response.status_code == 200
    data = response.json()
    assert data["entries"] == []
    assert len(data["my_submissions"]) == 1
    assert "declared_models" not in data["my_submissions"][0]


async def test_server_table_has_native_disclosure_with_literal_routes(
    client: httpx.AsyncClient,
) -> None:
    hostile = 'provider/<script>alert("x")</script>'
    await put(models=[hostile, ROUTES[0]])
    row = (await entries(client))[0]
    fragment = ElementTree.fromstring("<div>" + _community_cells(row, "board")[1] + "</div>")
    details = fragment.find("details")
    assert details is not None
    assert "open" not in details.attrib
    assert details.findtext("summary") == "2 declared models"
    assert [child.tag for child in details] == ["summary", "ul"]
    codes = details.findall("ul/li/code")
    assert [item.text for item in codes] == [hostile, "openai/gpt-5.5"]
    assert [item.attrib["title"] for item in codes] == [hostile, ROUTES[0]]
    assert details.find(".//script") is None


async def test_missing_models_have_an_explicit_noninteractive_fallback(
    client: httpx.AsyncClient,
) -> None:
    await put(models=None)
    fragment = ElementTree.fromstring(
        "<div>" + _community_cells((await entries(client))[0], "board")[1] + "</div>"
    )
    assert fragment.find("details") is None
    assert fragment.findtext("span") == "Models unavailable"


async def test_missing_exact_member_read_does_not_guess_from_another_run(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await put()

    async def missing(self: ScoreStore, ids: list[str], **kwargs: Any) -> dict[str, Any]:
        return {}

    monkeypatch.setattr(ScoreStore, "frontier_member_models", missing)
    row = (await entries(client))[0]
    assert row["candidate_kind"] == "fusion"
    assert "declared_models" not in row


async def test_board_turned_private_during_member_read_does_not_leak_models(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await put()
    real = ScoreStore.frontier_member_models

    async def flip(self: ScoreStore, ids: list[str], **kwargs: Any) -> Any:
        members = await real(self, ids, **kwargs)
        await Benchmark.filter(id="board").update(visibility="private")
        return members

    monkeypatch.setattr(ScoreStore, "frontier_member_models", flip)
    assert await entries(client) == []


async def test_canonical_page_bootstraps_the_same_declaration(client: httpx.AsyncClient) -> None:
    from tests.unit.test_readable_pages import Page

    await put()
    response = await client.get("/benchmarks/board/")
    assert response.status_code == 200
    page = Page(response.text)
    bootstrapped = page.initial()["/v1/leaderboard/board?top=50"]["entries"][0]
    assert bootstrapped["declared_models"] == ROUTES
    details = [attrs for tag, attrs in page.tags if tag == "details"]
    assert {"class": "model-details"} in details
    scripts = [attrs["src"] for tag, attrs in page.tags if tag == "script" and "src" in attrs]
    assert scripts.index("/model-details.js") < scripts.index("/benchmark.js")


async def test_visible_labels_hide_only_openrouter_and_preserve_full_hover_routes(
    client: httpx.AsyncClient,
) -> None:
    routes = ["openrouter/openai/gpt-6.1-sol", "openai/gpt-6.1-sol", "provider/openrouter/model"]
    await put(models=routes)
    row = (await entries(client))[0]
    assert row["declared_models"] == routes
    fragment = ElementTree.fromstring("<div>" + _community_cells(row, "board")[1] + "</div>")
    codes = fragment.findall("details/ul/li/code")
    assert [code.text for code in codes] == [
        "openai/gpt-6.1-sol",
        "openai/gpt-6.1-sol",
        "provider/openrouter/model",
    ]
    assert [code.attrib["title"] for code in codes] == routes
    assert fragment.findtext("details/summary") == "3 declared models"
