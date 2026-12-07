"""Each revision's note travels from the Engine catalogue onto its own revision record (OME-2001).

FEATURE: revision notes, PR 2 of 3. The Engine serves `revision_notes`, one short line per
revision id saying what changed (PR 1, #2218). This board keeps every revision it ever served in
its revision table, so the note is stored on that revision's row and returned by the revisions
API, e.g. HealthBench Professional:

    revision_notes: {"35c7d07e9058f52d": "Length-adjusted score, judge at low effort, ..."}
    → the 35c7d07e9058f52d row's note is that line; the d8fb037307f35415 row keeps none.

STORY: as a researcher who switches a leaderboard's revision dropdown, I read what changed in the
revision I picked, without asking the team.

The rules these tests defend:
- absent stays absent: an Engine that serves no notes still seeds every Benchmark;
- an unusable note costs that note, never the Benchmark's row;
- a note lands only on a row the board already has; it never creates one;
- the Engine is the author: changed text replaces the stored note, and a deploy that sends none
  never erases one, so a revision and its note stay on the page even if the Engine drops them
  (review of PR 1, 3 Dec 2026);
- a Benchmark whose current revision has older ones on the board but no note is named in the
  deploy log.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import pytest_asyncio

from scoreboard.config import Settings
from scoreboard.main import create_app
from scoreboard.scores.models import BenchmarkRevision
from scoreboard.scores.revisions import REVISION_NOTE_STORAGE_BOUND
from scoreboard.scores.store import ScoreStore
from scoreboard.seed import (
    CatalogRead,
    SeedReport,
    fetch_engine_benchmarks,
    load_benchmarks_json,
    seed_from_sources,
)

pytestmark = pytest.mark.asyncio

ENGINE_URL = "https://engine.test"
_BENCHMARK = "healthbench-professional"
_OLD, _NEW = "d8fb037307f35415", "35c7d07e9058f52d"
_NOTE: str = (
    "Paper's length adjustment, judge at low effort, a failed Case counts as 0. "
    "Not comparable with earlier results."
)


def _catalog(revision: str, **extra: object) -> dict[str, Any]:
    """A one-Benchmark Engine catalogue; `extra` adds keys to the entry (the notes, usually)."""

    return {
        "object": "list",
        "data": [
            {
                "object": "benchmark",
                "id": _BENCHMARK,
                "title": "HealthBench Professional",
                "description": "Clinician-written health conversations, rubric-graded.",
                "revision": revision,
                "case_count": 525,
                **extra,
            }
        ],
    }


def _serving(payload: object) -> httpx.Client:
    """An HTTP client whose every answer is `payload`, standing in for the Engine."""

    return httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
    )


def _read(payload: object) -> CatalogRead:
    """Read one catalogue the way the seed job does, with no database."""

    with _serving(payload) as client:
        return fetch_engine_benchmarks(ENGINE_URL, client=client)


async def _seed(payload: object) -> SeedReport:
    """One seed pass against an Engine serving `payload`, as a scoreboard deploy runs it."""

    with _serving(payload) as client:
        return await seed_from_sources(
            engine_url=ENGINE_URL, configured=[], client=client, retry_delay=0
        )


async def _note(revision: str) -> str | None:
    """The stored note of one HealthBench Professional revision."""

    row: BenchmarkRevision = await BenchmarkRevision.get(benchmark_id=_BENCHMARK, revision=revision)
    return row.note


async def _history() -> None:
    """The board as it stands after two deploys: the old revision served, then the new one."""

    await _seed(_catalog(_OLD))
    await _seed(_catalog(_NEW))


@pytest_asyncio.fixture
async def async_client(tortoise_db: None) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(Settings(database_url="sqlite://:memory:", cors_origins=[]))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


# --- reading the Engine catalogue (no database) ----------------------------------------------


async def test_the_catalogue_reader_carries_the_notes_keyed_by_revision() -> None:
    """INVARIANT: the key is `revision_notes`, the Engine's own name (PR 1's catalogue entry)."""

    read: CatalogRead = _read(_catalog(_NEW, revision_notes={_NEW: _NOTE}))

    assert [row.revision_notes for row in read.rows] == [{_NEW: _NOTE}]


async def test_an_engine_that_serves_no_notes_still_seeds_every_benchmark() -> None:
    """Absent stays absent: a board can read an Engine from before PR 1."""

    read: CatalogRead = _read(_catalog(_OLD))

    assert [(row.id, row.revision_notes) for row in read.rows] == [(_BENCHMARK, {})]
    assert read.rejected == []


@pytest.mark.parametrize(
    "served",
    [
        pytest.param("x" * (REVISION_NOTE_STORAGE_BOUND + 1), id="over-the-storage-bound"),
        pytest.param("", id="empty"),
        pytest.param("   ", id="whitespace"),
        pytest.param(None, id="null"),
        pytest.param({"text": "Judge changed."}, id="not-text"),
        pytest.param("Judge changed.\nNot comparable.", id="two-lines"),
    ],
)
async def test_an_unusable_note_costs_that_note_and_never_the_row(served: object) -> None:
    """WHY dropped, not cut: a note ends with whether scores compare, so a cut note can lose
    exactly that sentence and read as the opposite claim. And never the row (the `case_count`
    rule): a Benchmark must not leave the board because another service wrote a bad note. The
    good note beside it survives."""

    read: CatalogRead = _read(_catalog(_NEW, revision_notes={_NEW: _NOTE, _OLD: served}))

    assert [(row.id, row.revision_notes) for row in read.rows] == [(_BENCHMARK, {_NEW: _NOTE})]
    assert read.rejected == []


@pytest.mark.parametrize(
    "served",
    [
        pytest.param([_NEW, _NOTE], id="a list, not an object"),
        pytest.param("a note", id="text, not an object"),
        pytest.param({"x" * 65: _NOTE}, id="a key longer than a revision column"),
        pytest.param({"": _NOTE}, id="an empty key"),
        # PostgreSQL refuses NUL in a text parameter, so this key would abort the seed transaction.
        pytest.param({"bad\x00revision": _NOTE}, id="a key holding a NUL character"),
    ],
)
async def test_an_unusable_notes_object_costs_the_notes_and_never_the_row(served: object) -> None:
    read: CatalogRead = _read(_catalog(_NEW, revision_notes=served))

    assert [(row.id, row.revision_notes) for row in read.rows] == [(_BENCHMARK, {})]
    assert read.rejected == []


# --- storing the notes (database) --------------------------------------------------------------


async def test_each_note_lands_on_its_own_revision_record(tortoise_db: None) -> None:
    await _history()

    await _seed(_catalog(_NEW, revision_notes={_NEW: _NOTE, _OLD: "First note."}))

    assert (await _note(_NEW), await _note(_OLD)) == (_NOTE, "First note.")


async def test_the_current_revision_gets_its_note_on_the_deploy_that_first_sees_it(
    tortoise_db: None,
) -> None:
    """WHY it matters: registration creates the current revision's row, and the notes are
    written after it, so a moved Benchmark never shows a day without its note."""

    await _seed(_catalog(_OLD))

    await _seed(_catalog(_NEW, revision_notes={_NEW: _NOTE}))

    assert await _note(_NEW) == _NOTE


async def test_a_note_on_a_revision_the_board_never_served_creates_no_row(
    tortoise_db: None,
) -> None:
    """INVARIANT: the revision table lists only revisions this board served; a note is prose
    about a row, never evidence that a revision was published."""

    await _seed(_catalog(_NEW, revision_notes={_NEW: _NOTE, _OLD: "Never served here."}))

    rows: list[BenchmarkRevision] = await BenchmarkRevision.filter(benchmark_id=_BENCHMARK)
    assert [row.revision for row in rows] == [_NEW]


async def test_a_deploy_that_sends_no_note_keeps_the_stored_one(tortoise_db: None) -> None:
    """Filip's case from the review of PR 1: the Engine drops an old revision and its note.
    The board keeps both, so the reader still sees why that revision moved."""

    await _history()
    await _seed(_catalog(_NEW, revision_notes={_NEW: _NOTE, _OLD: "First note."}))

    await _seed(_catalog(_NEW, revision_notes={_NEW: _NOTE}))
    await _seed(_catalog(_NEW))

    assert (await _note(_NEW), await _note(_OLD)) == (_NOTE, "First note.")


async def test_changed_text_replaces_the_stored_note(tortoise_db: None) -> None:
    """The Engine is the author, so a typo fixed there reaches the page on the next deploy."""

    await _history()
    await _seed(_catalog(_NEW, revision_notes={_NEW: "Lenght-adjusted score."}))

    await _seed(_catalog(_NEW, revision_notes={_NEW: _NOTE}))

    assert await _note(_NEW) == _NOTE


async def test_writing_a_note_never_moves_the_first_seen_date(tortoise_db: None) -> None:
    await _history()
    before: datetime = (
        await BenchmarkRevision.get(benchmark_id=_BENCHMARK, revision=_OLD)
    ).first_seen_at

    await _seed(_catalog(_NEW, revision_notes={_OLD: "First note."}))

    after: BenchmarkRevision = await BenchmarkRevision.get(benchmark_id=_BENCHMARK, revision=_OLD)
    assert after.first_seen_at == before
    assert after.note == "First note."


async def test_a_configured_entry_carrying_notes_is_refused(tortoise_db: None) -> None:
    """INVARIANT: notes are Engine-owned like `revision`; deployment configuration restating
    them would be a second author."""

    configured = load_benchmarks_json(
        '[{"id":"demo","display_name":"Demo","revision_notes":{"0123456789abcdef":"A note."}}]'
    )

    report: SeedReport = await seed_from_sources(engine_url=None, configured=configured)

    assert report.refused == ["demo"]
    assert report.seeded == []


# --- the deploy-time flag ----------------------------------------------------------------------


async def test_a_moved_benchmark_with_no_note_on_its_current_revision_is_flagged(
    tortoise_db: None,
) -> None:
    """The review of PR 1 (3 Dec 2026): a move can reach the board with no note, e.g. a
    Benchmark added after the Engine's board snapshot. The deploy names it."""

    await _seed(_catalog(_OLD))

    report: SeedReport = await _seed(_catalog(_NEW))

    assert report.unnoted == [_BENCHMARK]


async def test_a_noted_move_and_a_benchmark_that_never_moved_are_not_flagged(
    tortoise_db: None,
) -> None:
    first: SeedReport = await _seed(_catalog(_OLD))
    moved: SeedReport = await _seed(_catalog(_NEW, revision_notes={_NEW: _NOTE}))

    assert (first.unnoted, moved.unnoted) == ([], [])


async def test_the_flag_reads_the_board_not_the_catalogue(tortoise_db: None) -> None:
    """A note stored on an earlier deploy counts, even when this deploy's catalogue omits it."""

    await _history()
    await _seed(_catalog(_NEW, revision_notes={_NEW: _NOTE}))

    report: SeedReport = await _seed(_catalog(_NEW))

    assert report.unnoted == []


# --- the revisions API -------------------------------------------------------------------------


async def test_failed_note_write_keeps_previous_revision_and_notes(
    async_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scoreboard.seed import record_revision_notes

    await _seed(_catalog(_OLD, revision_notes={_OLD: "Original note."}))
    catalogue = _catalog(_NEW, revision_notes={_OLD: "Updated note.", _NEW: _NOTE})

    async def interrupted(benchmark_id: str, notes: dict[str, str]) -> None:
        await record_revision_notes(benchmark_id, notes)
        raise RuntimeError("interrupted note write")

    with monkeypatch.context() as patch:
        patch.setattr("scoreboard.seed.record_revision_notes", interrupted)
        with pytest.raises(RuntimeError, match="interrupted note write"):
            await _seed(catalogue)

    url = f"/v1/leaderboard/{_BENCHMARK}/revisions"
    response = await async_client.get(url)
    response.raise_for_status()
    assert [(r["revision"], r["current"], r["note"]) for r in response.json()["revisions"]] == [
        (_OLD, True, "Original note.")
    ]

    await _seed(catalogue)
    response = await async_client.get(url)
    response.raise_for_status()
    assert [(r["revision"], r["current"], r["note"]) for r in response.json()["revisions"]] == [
        (_NEW, True, _NOTE),
        (_OLD, False, "Updated note."),
    ]


async def test_missing_note_warning_follows_board_visibility(tortoise_db: None) -> None:
    await _seed(_catalog(_OLD))
    store = ScoreStore()
    await store.set_visibility(_BENCHMARK, "private")
    assert (await _seed(_catalog(_NEW))).unnoted == []

    await store.set_visibility(_BENCHMARK, "public")
    assert (await _seed(_catalog(_NEW))).unnoted == [_BENCHMARK]


async def test_the_revisions_api_returns_each_revisions_note(
    async_client: httpx.AsyncClient,
) -> None:
    await _history()
    await _seed(_catalog(_NEW, revision_notes={_NEW: _NOTE}))

    response: httpx.Response = await async_client.get(f"/v1/leaderboard/{_BENCHMARK}/revisions")

    assert response.status_code == 200
    assert [(r["revision"], r["note"]) for r in response.json()["revisions"]] == [
        (_NEW, _NOTE),
        (_OLD, None),
    ]


async def test_first_seen_dates_are_unchanged_by_this_feature(tortoise_db: None) -> None:
    """Guard: seeding with notes records a revision once, at the moment it is first seen."""

    start: datetime = datetime.now(UTC)
    await _seed(_catalog(_NEW, revision_notes={_NEW: _NOTE}))

    row: BenchmarkRevision = await BenchmarkRevision.get(benchmark_id=_BENCHMARK, revision=_NEW)
    assert row.first_seen_at >= start
