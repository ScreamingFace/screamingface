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
        assert page.initial()["/v1/homepage"]["benchmarks"] == summaries["benchmarks"]


async def _seed_nonfinite_score(kind: str, bad: float) -> str:
    from scoreboard.scores.baseline_store import BaselineStore
    from scoreboard.scores.models import Baseline, Score
    from tests.unit.scores.test_baseline_comparison import BOARD, REVISION, _board, _row

    await _board()
    await BaselineStore().import_baseline(_row(model_name="Healthy reference"))
    if kind == "baseline":
        await BaselineStore().import_baseline(_row(model_name="Unreadable"))
        await Baseline.filter(benchmark_id=BOARD, model_name="Unreadable").update(score=bad)
    else:
        await Score.create(
            benchmark_id=BOARD,
            benchmark_revision=REVISION,
            spec_id="Unreadable",
            score=bad,
            total_questions=206,
            ran_with_providers=["openai"],
            url4_expression="url4://unreadable",
        )
    return BOARD


@pytest.mark.parametrize("kind", ["baseline", "community"])
@pytest.mark.parametrize("bad", [float("inf"), float("-inf")])
def test_nonfinite_stored_scores_keep_the_page_and_wire_data_readable(
    client: TestClient, kind: str, bad: float
) -> None:
    assert client.portal is not None
    ident = client.portal.call(_seed_nonfinite_score, kind, bad)
    key = f"/v1/leaderboard/{ident}?top=50"
    api = client.get(key)
    assert api.status_code == 200
    data = api.json()
    rows = data["baselines" if kind == "baseline" else "entries"]
    assert any(row["score"] is None for row in rows)
    response = client.get(f"/benchmarks/{ident}/")
    assert response.status_code == 200
    page = Page(response.text)
    assert page.initial()[key] == data
    assert page.cells[2].strip() == "Healthy reference External result; not reproducible."
    if kind == "community":
        assert page.cells[11].strip() == "Unreadable"
        assert page.cells[14].strip() == "—"
    else:
        assert len(page.cells) == 9


@pytest.mark.parametrize(
    "metadata,label,href",
    [
        ({"website": 123, "full_name": "Alice Example"}, "Alice Example", None),
        ({"website": ["https://example.org/"]}, "alice", None),
        ({"website": {"url": "https://example.org/"}}, "alice", None),
        ({"website": "https://trusted.example@evil.test/"}, "alice", None),
        ({"website": "https://alice:secret@example.org/"}, "alice", None),
        ({"website": "https://example.org/", "full_name": 123}, "alice", "https://example.org/"),
        ({"full_name": {"name": "Alice"}}, "alice", None),
    ],
)
def test_legacy_author_metadata_matches_browser_fallbacks(
    client: TestClient, metadata: dict, label: str, href: str | None
) -> None:
    from scoreboard.scores.models import Score

    async def seed() -> None:
        await Score.filter(benchmark_id="draco-3pass").update(
            authors=["alice@example.org"], authors_metadata={"alice@example.org": metadata}
        )

    assert client.portal is not None
    client.portal.call(seed)
    key = "/v1/leaderboard/draco-3pass?top=50"
    api = client.get(key)
    assert api.status_code == 200
    response = client.get("/benchmarks/draco-3pass/")
    assert response.status_code == 200
    page = Page(response.text)
    assert page.initial()[key] == api.json()
    assert page.cells[4].strip() == label
    if href:
        assert href in page.links
    elif isinstance(metadata.get("website"), str):
        assert metadata["website"] not in page.links


@pytest.mark.parametrize("board,populated", [("draco-3pass", True), ("empty-board", False)])
def test_initial_html_explains_rank_only_for_populated_boards(
    client: TestClient, board: str, populated: bool
) -> None:
    page = Page(client.get(f"/benchmarks/{board}/").text)
    assert bool(page.cells) == populated
    assert ("hidden" not in page.elements["leaderboard-legend"]) == populated
    assert "Cost doesn’t affect rank." in page.text["leaderboard-legend"]
    assert "hidden" in page.elements["legend-pareto"]
    assert "hidden" in page.elements["legend-highest"]


@pytest.mark.parametrize(
    "first,display,explanation",
    [
        (float("inf"), "—", "Ranks are based on score."),
        (0.0, "0", "The highest score ranks first."),
    ],
)
def test_initial_rank_note_distinguishes_unreadable_scores_from_zero(
    client: TestClient, first: float, display: str, explanation: str
) -> None:
    from scoreboard.scores.models import Score

    async def seed() -> None:
        await Score.filter(benchmark_id="draco-3pass").update(score=first)
        await Score.create(
            benchmark_id="draco-3pass",
            spec_id="negative",
            score=-0.2,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://negative",
        )

    assert client.portal is not None
    client.portal.call(seed)
    page = Page(client.get("/benchmarks/draco-3pass/").text)
    assert [cell.strip() for cell in page.cells[5::9]] == [display, "-0.2"]
    assert "hidden" not in page.elements["leaderboard-legend"]
    legend = page.text["leaderboard-legend"].strip()
    assert legend.startswith(f"{explanation} Cost doesn’t affect rank.")
