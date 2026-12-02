"""HTTP regressions found by the independent initial-HTML review."""

from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from scoreboard.scores.models import Benchmark
from tests.unit import test_readable_pages
from tests.unit.test_readable_pages import Page

client = test_readable_pages.client


@pytest.mark.parametrize("revision", ["", "x" * 65])
def test_invalid_revision_links_remain_readable_html(client: TestClient, revision: str) -> None:
    response = client.get("/benchmarks/draco-3pass/", params={"revision": revision})
    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0] == "text/html"
    page = Page(response.text)
    if revision:
        assert "/benchmarks/draco-3pass/" in page.links
    else:
        assert page.initial()["/v1/leaderboard/draco-3pass?top=50"]["entries"][0]["score"] == 0.5


def test_duplicate_revision_parameters_use_the_first_like_javascript(client: TestClient) -> None:
    response = client.get("/benchmarks/draco-3pass/?revision=&revision=missing")
    assert response.status_code == 200
    assert Page(response.text).initial()["/v1/leaderboard/draco-3pass?top=50"]["entries"]


def test_benchmark_punctuation_matches_encode_uri_component(client: TestClient) -> None:
    ident = "legal!(test)*'"

    async def seed() -> None:
        await Benchmark.create(id=ident, display_name="Legal punctuation")

    assert client.portal is not None
    client.portal.call(seed)
    page = Page(client.get(f"/benchmarks/{quote(ident, safe='')}/").text)
    key = f"/v1/leaderboard/{ident}?top=50"
    assert list(page.initial()) == [key]
    assert page.initial()[key] == client.get(key).json()


def test_author_full_name_is_preserved_without_a_website(client: TestClient) -> None:
    from scoreboard.scores.models import Score

    async def change() -> None:
        await Score.filter(benchmark_id="draco-3pass").update(
            authors=["alice@example.org"],
            authors_metadata={"alice@example.org": {"full_name": "Alice Example"}},
        )

    assert client.portal is not None
    client.portal.call(change)
    page = Page(client.get("/benchmarks/draco-3pass/").text)
    assert page.cells[4].strip() == "Alice Example"


def test_overlong_revision_recovers_on_a_registered_board(client: TestClient) -> None:
    from scoreboard.scores.store import ScoreStore
    from tests.unit.test_leaderboard_revisions_route import _board_with_a_bump

    assert client.portal is not None
    client.portal.call(_board_with_a_bump, ScoreStore())
    response = client.get("/benchmarks/mmlu_pro/", params={"revision": "x" * 65})
    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0] == "text/html"
    assert "/benchmarks/mmlu_pro/" in Page(response.text).links


@pytest.mark.parametrize("ident", [".", ".."])
@pytest.mark.parametrize("scored", [False, True])
def test_unaddressable_board_does_not_break_homepages(
    client: TestClient, ident: str, scored: bool
) -> None:
    from scoreboard.scores.models import Score
    from scoreboard.scores.store import ScoreStore

    async def seed() -> None:
        await ScoreStore().register_benchmark(ident, "Dot benchmark")
        if scored:
            await Score.filter(benchmark_id="hostile").update(benchmark_id=ident)

    assert client.portal is not None
    client.portal.call(seed)
    summaries = client.get("/v1/benchmarks/summary").json()
    assert ident in {board["id"] for board in summaries["benchmarks"]}
    for url in ("/", "/index.html"):
        response = client.get(url)
        assert response.status_code == 200
        assert response.headers["content-type"].split(";")[0] == "text/html"
        page = Page(response.text)
        assert "/benchmarks/draco-3pass/" in page.links
        assert "/benchmarks/empty-board/" in page.links
        assert f"/benchmarks/{ident}/" not in page.links
        assert page.initial()["/v1/benchmarks/summary"] == summaries
