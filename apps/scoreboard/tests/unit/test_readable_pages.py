"""Initial HTML is real public data, even when the reader executes no JavaScript."""

from __future__ import annotations

import json
from collections.abc import Generator
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from tortoise import Tortoise

from scoreboard.config import Settings
from scoreboard.main import create_app
from scoreboard.scores.models import Benchmark, Score
from tests.unit.test_board_pages import _seed


class Page(HTMLParser):
    def __init__(self, markup: str) -> None:
        super().__init__()
        self.elements: dict[str, dict[str, str | None]] = {}
        self.text: dict[str, str] = {}
        self.links: list[str] = []
        self.cells: list[str] = []
        self.cell_links: list[list[str]] = []
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.stack: list[tuple[str, str | None]] = []
        self.feed(markup)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        self.tags.append((tag, values))
        if tag == "td":
            self.cells.append("")
            self.cell_links.append([])
        if values.get("href"):
            self.links.append(str(values["href"]))
            if any(open_tag == "td" for open_tag, _ in self.stack):
                self.cell_links[-1].append(str(values["href"]))
        ident = values.get("id")
        if ident:
            self.elements[ident] = values
            self.text[ident] = ""
        if tag not in {"meta", "link", "img", "input", "br", "hr", "source"}:
            self.stack.append((tag, ident))

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                self.stack = self.stack[:index]
                break

    def handle_data(self, data: str) -> None:
        if any(tag == "td" for tag, _ in self.stack):
            self.cells[-1] += data
        for _, ident in self.stack:
            if ident:
                self.text[ident] += data

    def initial(self) -> dict:
        return json.loads(self.text["portal-data"])


@pytest.fixture
def client(tmp_path: Path) -> Generator[TestClient]:
    settings = Settings(database_url=f"sqlite://{tmp_path / 'readable.sqlite3'}", cors_origins=[])
    with TestClient(create_app(settings), follow_redirects=False) as test_client:
        assert test_client.portal is not None
        test_client.portal.call(Tortoise.generate_schemas)
        test_client.portal.call(_seed)
        yield test_client


@pytest.mark.parametrize("url", ["/", "/index.html"])
def test_catalogue_is_readable_and_bootstraps_only_public_summaries(
    client: TestClient, url: str
) -> None:
    response = client.get(url)
    page = Page(response.text)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "hidden" not in page.elements["benchmark-cards"]
    assert "/benchmarks/draco-3pass/" in page.links
    assert "/benchmarks/empty-board/" in page.links
    data = page.initial()["/v1/homepage"]
    assert {row["id"] for row in data["benchmarks"]} == {
        "draco-3pass",
        "empty-board",
        "hostile",
        "no-focus",
        "long-name",
    }
    assert "/benchmarks/challenge/" not in page.links


def test_board_html_contains_the_same_public_rows_as_the_initial_response(
    client: TestClient,
) -> None:
    response = client.get("/benchmarks/draco-3pass/")
    page = Page(response.text)
    data = page.initial()["/v1/leaderboard/draco-3pass?top=50"]
    assert data == client.get("/v1/leaderboard/draco-3pass?top=50").json()
    assert "hidden" not in page.elements["leaderboard-wrap"]
    assert page.text["leaderboard-body"].split().count("entry") == 1
    assert "0.5" in page.text["leaderboard-body"].split()
    assert "/spec.html?benchmark=draco-3pass&spec=entry" in page.links


def test_empty_board_still_has_readable_headers_and_no_fake_scores(client: TestClient) -> None:
    page = Page(client.get("/benchmarks/empty-board/").text)
    assert "hidden" not in page.elements["leaderboard-wrap"]
    assert page.text["leaderboard-head"].strip()
    assert not page.text["leaderboard-body"].strip()
    assert page.text["leaderboard-status"].strip()
    assert page.initial()["/v1/leaderboard/empty-board?top=50"]["entries"] == []


@pytest.mark.parametrize("headers", [{}, {"X-User-Email": "someone@example.org"}])
def test_private_board_never_embeds_data_even_for_an_identified_request(
    client: TestClient, headers: dict
) -> None:
    page = Page(client.get("/benchmarks/challenge/", headers=headers).text)
    assert "portal-data" not in page.elements
    assert not page.text["leaderboard-body"]
    assert page.text["benchmark-name"] == "Leaderboard"


def test_script_termination_and_html_are_data_not_executable_markup(client: TestClient) -> None:
    hostile = '</script><img src=x onerror="alert(1)">&'

    async def change() -> None:
        await Score.filter(benchmark_id="hostile").update(spec_id=hostile)

    assert client.portal is not None
    client.portal.call(change)
    page = Page(client.get("/benchmarks/hostile/").text)
    assert page.initial()["/v1/leaderboard/hostile?top=50"]["entries"][0]["spec_id"] == hostile
    assert hostile in page.text["leaderboard-body"]
    assert not any("onerror" in attrs for _, attrs in page.tags)
    assert all(attrs.get("src") != "x" for _, attrs in page.tags)


def test_each_request_observes_new_scores_and_visibility(client: TestClient) -> None:
    before = Page(client.get("/benchmarks/draco-3pass/").text).initial()

    async def change() -> None:
        await Score.filter(benchmark_id="draco-3pass").update(score=0.8)

    assert client.portal is not None
    client.portal.call(change)
    after = Page(client.get("/benchmarks/draco-3pass/").text).initial()
    key = "/v1/leaderboard/draco-3pass?top=50"
    assert before[key]["entries"][0]["score"] == 0.5
    assert after[key]["entries"][0]["score"] == 0.8

    async def privatize() -> None:
        await Benchmark.filter(id="draco-3pass").update(visibility="private")

    client.portal.call(privatize)
    assert "portal-data" not in Page(client.get("/benchmarks/draco-3pass/").text).elements


def test_archived_revision_uses_its_own_complete_runs(client: TestClient) -> None:
    from scoreboard.scores.store import ScoreStore
    from tests.unit.test_leaderboard_revisions_route import _board_with_a_bump

    assert client.portal is not None
    client.portal.call(_board_with_a_bump, ScoreStore())
    page = Page(client.get("/benchmarks/mmlu_pro/?revision=rev-old").text)
    data = page.initial()["/v1/leaderboard/mmlu_pro?top=50&revision=rev-old"]
    assert [(r["spec_id"], r["score"]) for r in data["entries"]] == [("trio", 0.93), ("opus", 0.91)]
    assert page.text["revision-static"] == "rev-old"
    assert data == client.get("/v1/leaderboard/mmlu_pro?top=50&revision=rev-old").json()
    unknown = Page(client.get("/benchmarks/mmlu_pro/?revision=missing").text)
    assert "portal-data" not in unknown.elements
    assert "/benchmarks/mmlu_pro/" in unknown.links


def test_board_becoming_private_during_result_read_discards_all_data(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scoreboard.scores.store import ScoreStore

    original = ScoreStore.leaderboard

    async def changed(store: ScoreStore, *args, **kwargs):
        rows = await original(store, *args, **kwargs)
        await Benchmark.filter(id="draco-3pass").update(visibility="private")
        return rows

    monkeypatch.setattr(ScoreStore, "leaderboard", changed)
    page = Page(client.get("/benchmarks/draco-3pass/").text)
    assert "portal-data" not in page.elements
    assert page.text["benchmark-name"] == "Leaderboard"
    assert not page.text["benchmark-desc"]
    assert not page.text["leaderboard-body"]


def test_imported_results_retain_ranking_and_comparison_context(client: TestClient) -> None:
    from scoreboard.scores.baseline_store import BaselineStore
    from tests.unit.scores.test_baseline_comparison import BOARD, _board, _review, _row

    async def seed() -> None:
        await _board()
        await BaselineStore().import_baseline(_row())
        await BaselineStore().import_baseline(_row(model_name="Unreviewed", metadata=None))

    assert client.portal is not None
    client.portal.call(seed)
    page = Page(client.get(f"/benchmarks/{BOARD}/").text)
    assert (
        len(
            [
                attrs
                for tag, attrs in page.tags
                if tag == "tr" and attrs.get("class") == "external-result"
            ]
        )
        == 1
    )
    assert "https://example.org/report" in page.links
    assert "hidden" not in page.elements["external-comparison"]
    assert page.text["external-comparison"].split("Example")[-1] == _review()["prompt_note"]
    assert page.initial()[f"/v1/leaderboard/{BOARD}?top=50"]["baselines"][0]["metadata"] == {
        "comparison": _review()
    }


def test_catalogue_allows_browsing_past_first_nine_without_scripts(client: TestClient) -> None:
    async def seed() -> None:
        for number in range(12):
            await Benchmark.create(id=f"extra-{number}", display_name=f"Extra {number}")
            await Score.create(
                benchmark_id=f"extra-{number}",
                spec_id="model",
                score=0,
                total_questions=10,
                ran_with_providers=[],
                url4_expression="model",
            )

    assert client.portal is not None
    client.portal.call(seed)
    page = Page(client.get("/").text)
    board_links = [href for href in page.links if href.startswith("/benchmarks/")]
    assert len(board_links) == len(set(board_links)) == 17
    assert len(page.initial()["/v1/homepage"]["benchmarks"]) == 17


def test_public_identity_serializers_apply_to_both_html_and_initial_json(
    client: TestClient,
) -> None:
    async def change() -> None:
        await Score.filter(benchmark_id="draco-3pass").update(
            submitted_by="person@example.com", authors=["person@example.com"]
        )

    assert client.portal is not None
    client.portal.call(change)
    page = Page(client.get("/benchmarks/draco-3pass/").text)
    entry = page.initial()["/v1/leaderboard/draco-3pass?top=50"]["entries"][0]
    assert entry["submitted_by"] != "person@example.com"
    assert entry["authors"] != ["person@example.com"]
    assert entry["authors"][0] in page.text["leaderboard-body"].split()


@pytest.mark.parametrize(
    ("cost", "expected"),
    [
        ("0.000001", "<$0.0001"),
        ("0.001234", "$0.0012"),
        ("0.009999", "$0.01"),
        ("0.000000", "$0.00"),
        ("1234.560000", "$1,234.56"),
    ],
)
def test_initial_table_preserves_cost_precision_and_incomplete_grading(
    client: TestClient, cost: str, expected: str
) -> None:
    async def change() -> None:
        await Score.filter(benchmark_id="draco-3pass").update(
            run_cost_usd=cost, run_cost_status="complete", graded_questions=8
        )

    assert client.portal is not None
    client.portal.call(change)
    page = Page(client.get("/benchmarks/draco-3pass/").text)
    assert page.cells[6].strip() == expected
    assert page.cells[5].strip() == "0.58 / 10 graded"
