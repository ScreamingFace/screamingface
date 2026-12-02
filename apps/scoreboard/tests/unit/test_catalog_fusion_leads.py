"""`BenchmarkSummary.fusion_leads` (OME-1916): best fusion score vs. best solo-model score.

A dedicated file, not appended to `test_catalog_summary.py`: that file carries an
owner-approved, byte-exact test-contract edit (`.claude/test-change-approvals/OME-1916.json`)
to its existing field-set assertion, and the append-only checker pins the WHOLE file's blob —
any further change to it, even a pure addition elsewhere, would require recomputing and
re-recording that approval. A new file sidesteps that entirely: it carries none of the prior
commit's content, so it is pure addition by construction.
"""

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from tortoise import Tortoise
from tortoise.backends.base import executor

from scoreboard.config import Settings
from scoreboard.main import create_app
from scoreboard.scores.models import Benchmark, Score


@pytest.fixture(params=["sqlite", "postgres"])
def catalog_client(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[TestClient]:
    url = f"sqlite://{tmp_path / 'fusion_leads.sqlite3'}"
    if request.param == "postgres":
        url = request.getfixturevalue("postgres_schema_database_url")
    monkeypatch.setattr(executor, "EXECUTOR_CACHE", {})
    with TestClient(create_app(Settings(database_url=url, cors_origins=[]))) as client:
        assert client.portal is not None
        client.portal.call(Tortoise.generate_schemas)
        yield client


async def _seed_kind_scores(board: str, entries: list[tuple[str, float, str | None]]) -> None:
    """One benchmark with one Score per (spec, score, candidate_kind) entry.

    `candidate_kind` of `None` omits `metadata` entirely (an "unknown" row by
    `classify_candidate_kind`'s own contract, OME-1852); any other string is sent as
    `metadata={"candidate_kind": ...}`, including values the classifier does not
    recognise (still "unknown" — never a guess).
    """
    await Benchmark.create(id=board, display_name=board, revision="r1", case_count=10)
    for spec, score, kind in entries:
        await Score.create(
            benchmark_id=board,
            spec_id=spec,
            benchmark_revision="r1",
            score=score,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata=None if kind is None else {"candidate_kind": kind},
        )


@pytest.mark.parametrize(
    ("entries", "expected"),
    [
        # Best fusion (0.9) beats best model (0.7): a fusion win.
        ([("f1", 0.9, "fusion"), ("m1", 0.7, "model")], True),
        # Best model (0.9) beats best fusion (0.7): not a fusion win.
        ([("f1", 0.7, "fusion"), ("m1", 0.9, "model")], False),
        # Tied maxes: "beats", not "beats or ties" — not a fusion win.
        ([("f1", 0.8, "fusion"), ("m1", 0.8, "model")], False),
        # Only fusion submissions: no solo-model group to beat.
        ([("f1", 0.9, "fusion"), ("f2", 0.5, "fusion")], False),
        # Only solo-model submissions: no fusion group.
        ([("m1", 0.9, "model"), ("m2", 0.5, "model")], False),
        # Only "unknown" (absent/unrecognised) candidate_kind: neither group exists.
        ([("u1", 0.9, None), ("u2", 0.5, "pipeline")], False),
        # An "unknown" row with the single highest score on the board must not count
        # toward either group, or silently suppress a genuine fusion win.
        ([("u1", 0.99, None), ("f1", 0.9, "fusion"), ("m1", 0.7, "model")], True),
    ],
)
def test_fusion_leads_compares_best_fusion_against_best_model(
    catalog_client: TestClient, entries: list[tuple[str, float, str | None]], expected: bool
) -> None:
    assert catalog_client.portal is not None
    catalog_client.portal.call(lambda: _seed_kind_scores("kinds", entries))
    response = catalog_client.get("/v1/benchmarks/summary")
    assert response.status_code == 200
    rows = {row["id"]: row for row in response.json()["benchmarks"]}
    assert rows["kinds"]["fusion_leads"] is expected


def test_fusion_leads_false_on_a_benchmark_with_no_scores_at_all(
    catalog_client: TestClient,
) -> None:
    assert catalog_client.portal is not None
    catalog_client.portal.call(lambda: Benchmark.create(id="no-scores", display_name="No scores"))
    response = catalog_client.get("/v1/benchmarks/summary")
    assert response.status_code == 200
    row = response.json()["benchmarks"][0]
    assert row["id"] == "no-scores"
    assert row["fusion_leads"] is False


def test_fusion_leads_only_compares_the_best_run_per_spec(catalog_client: TestClient) -> None:
    """A stale, lower rerun of the same spec must not drag its kind's max down."""
    assert catalog_client.portal is not None

    async def seed() -> None:
        await Benchmark.create(id="reruns", display_name="Reruns", revision="r1", case_count=10)
        # Same spec, two runs: the lower one is NOT the canonical per-spec entry.
        await Score.create(
            benchmark_id="reruns",
            spec_id="fusion-spec",
            benchmark_revision="r1",
            score=0.95,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "fusion"},
        )
        await Score.create(
            benchmark_id="reruns",
            spec_id="fusion-spec",
            benchmark_revision="r1",
            score=0.2,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "fusion"},
        )
        await Score.create(
            benchmark_id="reruns",
            spec_id="model-spec",
            benchmark_revision="r1",
            score=0.5,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "model"},
        )

    catalog_client.portal.call(seed)
    response = catalog_client.get("/v1/benchmarks/summary")
    assert response.status_code == 200
    row = next(b for b in response.json()["benchmarks"] if b["id"] == "reruns")
    assert row["fusion_leads"] is True


def test_fusion_leads_ignores_a_candidate_whose_score_is_unreadable_even_at_the_top(
    catalog_client: TestClient,
) -> None:
    """A row with the single highest raw score, but corrupted `ran_with_providers`,
    must not decide `fusion_leads`: `_candidate_score` (not the raw `row["score"]`) is
    what every comparison must use, same as `_best_score` just below it already does.
    If the raw score were trusted, this corrupted 0.99 fusion row would outrank the
    model group's genuine 0.65 and wrongly report a fusion win.
    """
    assert catalog_client.portal is not None

    async def seed() -> None:
        await Benchmark.create(
            id="corrupt-top", display_name="Corrupt top", revision="r1", case_count=10
        )
        conn = Tortoise.get_connection("default")
        dialect = conn.capabilities.dialect
        corrupted = await Score.create(
            benchmark_id="corrupt-top",
            spec_id="f-corrupt",
            benchmark_revision="r1",
            score=0.99,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "fusion"},
        )
        await conn.execute_query(
            "UPDATE scores SET ran_with_providers = ? WHERE id = ?"
            if dialect == "sqlite"
            else "UPDATE scores SET ran_with_providers = $1 WHERE id = $2",
            ["broken-json" if dialect == "sqlite" else '"broken-json"', str(corrupted.id)],
        )
        await Score.create(
            benchmark_id="corrupt-top",
            spec_id="f-clean",
            benchmark_revision="r1",
            score=0.6,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "fusion"},
        )
        await Score.create(
            benchmark_id="corrupt-top",
            spec_id="m-clean",
            benchmark_revision="r1",
            score=0.65,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "model"},
        )

    catalog_client.portal.call(seed)
    response = catalog_client.get("/v1/benchmarks/summary")
    assert response.status_code == 200
    row = next(b for b in response.json()["benchmarks"] if b["id"] == "corrupt-top")
    assert row["fusion_leads"] is False


def test_fusion_leads_is_not_suppressed_by_a_corrupt_top_ranked_model_row(
    catalog_client: TestClient,
) -> None:
    """Mirror of `test_fusion_leads_ignores_a_candidate_whose_score_is_unreadable_even_at_the_top`,
    with the corrupt top row on the MODEL side instead of the fusion side.

    This is the scenario that prompted the second review of OME-1916: a corrupt
    top-ranked MODEL row leaves `best_score: null` (by `_best_score`'s deliberate,
    unrelated no-fallback rule — a corrupt `board_rank == 1` row is never replaced by a
    lower one), while `fusion_leads` is a different question entirely: which kind wins
    among what is actually readable. Confirmed with the owner (OME-1916): `fusion_leads`
    must keep comparing the best READABLE row per kind, so it should still correctly
    report the fusion-vs-model comparison among the clean rows underneath, undistracted by
    `best_score`'s own null. A corrupt row must never count toward its kind's max, but it
    must also never silently suppress a genuine win by the OTHER kind.
    """
    assert catalog_client.portal is not None

    async def seed() -> None:
        await Benchmark.create(
            id="corrupt-top-model", display_name="Corrupt top model", revision="r1", case_count=10
        )
        conn = Tortoise.get_connection("default")
        dialect = conn.capabilities.dialect
        corrupted = await Score.create(
            benchmark_id="corrupt-top-model",
            spec_id="m-corrupt",
            benchmark_revision="r1",
            score=0.99,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "model"},
        )
        await conn.execute_query(
            "UPDATE scores SET ran_with_providers = ? WHERE id = ?"
            if dialect == "sqlite"
            else "UPDATE scores SET ran_with_providers = $1 WHERE id = $2",
            ["broken-json" if dialect == "sqlite" else '"broken-json"', str(corrupted.id)],
        )
        await Score.create(
            benchmark_id="corrupt-top-model",
            spec_id="m-clean",
            benchmark_revision="r1",
            score=0.6,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "model"},
        )
        await Score.create(
            benchmark_id="corrupt-top-model",
            spec_id="f-clean",
            benchmark_revision="r1",
            score=0.65,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "fusion"},
        )

    catalog_client.portal.call(seed)
    response = catalog_client.get("/v1/benchmarks/summary")
    assert response.status_code == 200
    row = next(b for b in response.json()["benchmarks"] if b["id"] == "corrupt-top-model")
    # best_score is null: _best_score only ever reads the board_rank == 1 row (the
    # corrupt 0.99 model row) and never falls back to a lower row.
    assert row["best_score"] is None
    # fusion_leads is still correctly computed from the readable rows underneath: the
    # clean fusion row (0.65) beats the clean model row (0.6), a genuine fusion win that
    # the corrupt top row must not suppress.
    assert row["fusion_leads"] is True


def test_fusion_leads_is_false_across_two_non_comparable_revisions_of_an_unpinned_benchmark(
    catalog_client: TestClient,
) -> None:
    """A benchmark with NO pinned `revision` (`benchmarks.revision IS NULL`, the legacy/
    non-Engine case, OME-775) lets rows from every historical `benchmark_revision` through
    `_ranked_candidates`'s WHERE clause together. Without revision scoping, a fusion score
    from one revision and a model score from a different, non-comparable revision would be
    compared directly. The fix scopes the per-kind max to the SAME `benchmark_revision` as
    the board's own top-ranked (`board_rank == 1`) candidate, so this out-of-scope model row
    must not count toward the comparison: only one kind ("fusion") is left in scope, and a
    fusion win requires both groups to be present.
    """
    assert catalog_client.portal is not None

    async def seed() -> None:
        # No `revision=` kwarg: `benchmarks.revision` is null.
        await Benchmark.create(id="unpinned", display_name="Unpinned", case_count=10)
        await Score.create(
            benchmark_id="unpinned",
            spec_id="f-rev1",
            benchmark_revision="rev-1",
            score=0.9,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "fusion"},
        )
        await Score.create(
            benchmark_id="unpinned",
            spec_id="m-rev2",
            benchmark_revision="rev-2",
            score=0.7,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "model"},
        )

    catalog_client.portal.call(seed)
    response = catalog_client.get("/v1/benchmarks/summary")
    assert response.status_code == 200
    row = next(b for b in response.json()["benchmarks"] if b["id"] == "unpinned")
    assert row["fusion_leads"] is False


def test_fusion_leads_is_true_across_two_candidates_sharing_one_revision_of_an_unpinned_benchmark(
    catalog_client: TestClient,
) -> None:
    """Mirror of the above: same unpinned-benchmark setup, but both the fusion and model
    rows share the SAME `benchmark_revision`, so they remain in scope for each other and the
    comparison must still report a genuine fusion win. Protects against the revision-scoping
    fix accidentally scoping too tightly (e.g. requiring a non-null revision to compare at
    all, rather than requiring the two rows' revisions to match each other).
    """
    assert catalog_client.portal is not None

    async def seed() -> None:
        await Benchmark.create(
            id="unpinned-same-rev", display_name="Unpinned same rev", case_count=10
        )
        await Score.create(
            benchmark_id="unpinned-same-rev",
            spec_id="f-rev1",
            benchmark_revision="rev-1",
            score=0.9,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "fusion"},
        )
        await Score.create(
            benchmark_id="unpinned-same-rev",
            spec_id="m-rev1",
            benchmark_revision="rev-1",
            score=0.7,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "model"},
        )

    catalog_client.portal.call(seed)
    response = catalog_client.get("/v1/benchmarks/summary")
    assert response.status_code == 200
    row = next(b for b in response.json()["benchmarks"] if b["id"] == "unpinned-same-rev")
    assert row["fusion_leads"] is True


def test_fusion_leads_is_false_when_the_top_row_has_a_null_revision_and_the_model_row_does_not(
    catalog_client: TestClient,
) -> None:
    """`_best_by_kind` scopes to `top_candidate[board_id].get("benchmark_revision")`, which
    can itself be `None` (a `Score.benchmark_revision` row is nullable). The scoping compare
    is `!=`, so a `None` top-row revision must only match ANOTHER `None`, never be treated as
    "no filter" (which would let every revision through) nor as "matches nothing" (which
    would always resolve False regardless of what is actually comparable). Here the top
    (fusion) row's `benchmark_revision` is `None` and the only model row is on `"rev-1"`:
    different revisions, including the `None` case, must not be compared.
    """
    assert catalog_client.portal is not None

    async def seed() -> None:
        # No `revision=` kwarg: `benchmarks.revision` is null, so both rows below clear
        # `_ranked_candidates`'s WHERE clause regardless of their own `benchmark_revision`.
        await Benchmark.create(id="null-rev-top", display_name="Null rev top", case_count=10)
        await Score.create(
            benchmark_id="null-rev-top",
            spec_id="f-null",
            benchmark_revision=None,
            score=0.9,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "fusion"},
        )
        await Score.create(
            benchmark_id="null-rev-top",
            spec_id="m-rev1",
            benchmark_revision="rev-1",
            score=0.7,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "model"},
        )

    catalog_client.portal.call(seed)
    response = catalog_client.get("/v1/benchmarks/summary")
    assert response.status_code == 200
    row = next(b for b in response.json()["benchmarks"] if b["id"] == "null-rev-top")
    assert row["fusion_leads"] is False


def test_fusion_leads_is_not_suppressed_by_an_unclassifiable_top_row_on_another_revision(
    catalog_client: TestClient,
) -> None:
    """The scoping fix's own target bug: the board's OVERALL top row (`board_rank == 1`,
    purely the single highest raw score) can be an "unknown"-kind row on a revision that
    has nothing to do with the fusion/model comparison. Here an unclassifiable row scores
    0.99 on `benchmark_revision="rev-2"` -- the single highest score on the board, so it IS
    `top_candidate` -- while a genuine fusion (0.9) and model (0.7) both live on
    `benchmark_revision="rev-1"`. Scoping to `top_candidate`'s revision (the old, buggy
    behavior) would exclude both the fusion and model rows, leaving `best_by_kind` empty
    and `fusion_leads` wrongly `False`. Scoping to the top-ranked CLASSIFIABLE row's revision
    instead (the fix) keeps `rev-1` in scope, so the genuine fusion win is still reported.
    `best_score` is unconditionally the single highest raw score and must still read 0.99,
    unaffected by which kind that row is.
    """
    assert catalog_client.portal is not None

    async def seed() -> None:
        # No `revision=` kwarg: `benchmarks.revision` is null, so rows from every historical
        # `benchmark_revision` clear `_ranked_candidates`'s WHERE clause together.
        await Benchmark.create(
            id="unclassifiable-top", display_name="Unclassifiable top", case_count=10
        )
        await Score.create(
            benchmark_id="unclassifiable-top",
            spec_id="u-rev2",
            benchmark_revision="rev-2",
            score=0.99,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "something-unrecognized"},
        )
        await Score.create(
            benchmark_id="unclassifiable-top",
            spec_id="f-rev1",
            benchmark_revision="rev-1",
            score=0.9,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "fusion"},
        )
        await Score.create(
            benchmark_id="unclassifiable-top",
            spec_id="m-rev1",
            benchmark_revision="rev-1",
            score=0.7,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "model"},
        )

    catalog_client.portal.call(seed)
    response = catalog_client.get("/v1/benchmarks/summary")
    assert response.status_code == 200
    row = next(b for b in response.json()["benchmarks"] if b["id"] == "unclassifiable-top")
    assert row["best_score"] == 0.99
    assert row["fusion_leads"] is True


def test_fusion_leads_is_true_when_the_top_row_and_the_only_model_row_share_a_null_revision(
    catalog_client: TestClient,
) -> None:
    """Mirror of the above: the top (fusion) row and the only model row both have
    `benchmark_revision=None`. Two legitimately revision-less legacy rows ARE comparable
    with each other — `None` must match `None`, not be excluded as "no revision at all".
    Protects against a fix that treats any `None` revision as automatically out of scope.
    """
    assert catalog_client.portal is not None

    async def seed() -> None:
        await Benchmark.create(id="null-rev-both", display_name="Null rev both", case_count=10)
        await Score.create(
            benchmark_id="null-rev-both",
            spec_id="f-null",
            benchmark_revision=None,
            score=0.9,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "fusion"},
        )
        await Score.create(
            benchmark_id="null-rev-both",
            spec_id="m-null",
            benchmark_revision=None,
            score=0.7,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "model"},
        )

    catalog_client.portal.call(seed)
    response = catalog_client.get("/v1/benchmarks/summary")
    assert response.status_code == 200
    row = next(b for b in response.json()["benchmarks"] if b["id"] == "null-rev-both")
    assert row["fusion_leads"] is True


def test_fusion_leads_scopes_to_the_smallest_board_rank_among_classifiable_rows(
    catalog_client: TestClient,
) -> None:
    """`_classifiable_scope_revisions` must pick the SMALLEST `board_rank` among
    classifiable rows, not the largest. Here the overall top score (0.9, rank 1) is
    `rev-1`'s fusion row, and `rev-2` holds a lower fusion (0.5) and a higher model
    (0.6). Scoping to `rev-1` is the only way `fusion_leads` reports its correct `True`:
    scoping to the largest classifiable rank would instead land on whichever revision
    happens to hold the worst-ranked row -- here `rev-2`, where the fusion (0.5) loses
    to the model (0.6) -- and the answer would wrongly flip to `False`.
    """
    assert catalog_client.portal is not None

    async def seed() -> None:
        # No `revision=` kwarg: `benchmarks.revision` is null, so rows from every
        # historical `benchmark_revision` clear `_ranked_candidates`'s WHERE clause
        # together.
        await Benchmark.create(id="rank-scope", display_name="Rank scope", case_count=10)
        await Score.create(
            benchmark_id="rank-scope",
            spec_id="f-rev1",
            benchmark_revision="rev-1",
            score=0.9,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "fusion"},
        )
        await Score.create(
            benchmark_id="rank-scope",
            spec_id="m-rev1",
            benchmark_revision="rev-1",
            score=0.7,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "model"},
        )
        await Score.create(
            benchmark_id="rank-scope",
            spec_id="m-rev2",
            benchmark_revision="rev-2",
            score=0.6,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "model"},
        )
        await Score.create(
            benchmark_id="rank-scope",
            spec_id="f-rev2",
            benchmark_revision="rev-2",
            score=0.5,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "fusion"},
        )

    catalog_client.portal.call(seed)
    response = catalog_client.get("/v1/benchmarks/summary")
    assert response.status_code == 200
    row = next(b for b in response.json()["benchmarks"] if b["id"] == "rank-scope")
    assert row["fusion_leads"] is True


def test_fusion_leads_excludes_an_unreadable_row_from_scope_selection(
    catalog_client: TestClient,
) -> None:
    """`_classifiable_scope_revisions` must skip a classifiable row whose score is
    unreadable (`_candidate_score(row) is None`), the same way `_best_by_kind` already
    does when picking per-kind maxes. Here the single highest raw score and smallest
    `board_rank` on the board belongs to a corrupted `rev-2` fusion row (0.99):
    classifiable by `candidate_kind` metadata, but its `ran_with_providers` cannot be
    decoded. If scope selection didn't exclude it, scope would wrongly lock to `rev-2`,
    which holds neither a real fusion nor a real model score, and `fusion_leads` would
    read `False` instead of the correct `True` from the clean `rev-1` fusion (0.9) vs.
    model (0.7).
    """
    assert catalog_client.portal is not None

    async def seed() -> None:
        # No `revision=` kwarg: `benchmarks.revision` is null.
        await Benchmark.create(
            id="unreadable-scope", display_name="Unreadable scope", case_count=10
        )
        conn = Tortoise.get_connection("default")
        dialect = conn.capabilities.dialect
        corrupted = await Score.create(
            benchmark_id="unreadable-scope",
            spec_id="f-corrupt-rev2",
            benchmark_revision="rev-2",
            score=0.99,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "fusion"},
        )
        await conn.execute_query(
            "UPDATE scores SET ran_with_providers = ? WHERE id = ?"
            if dialect == "sqlite"
            else "UPDATE scores SET ran_with_providers = $1 WHERE id = $2",
            ["broken-json" if dialect == "sqlite" else '"broken-json"', str(corrupted.id)],
        )
        await Score.create(
            benchmark_id="unreadable-scope",
            spec_id="f-rev1",
            benchmark_revision="rev-1",
            score=0.9,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "fusion"},
        )
        await Score.create(
            benchmark_id="unreadable-scope",
            spec_id="m-rev1",
            benchmark_revision="rev-1",
            score=0.7,
            total_questions=10,
            ran_with_providers=[],
            url4_expression="url4://test",
            metadata={"candidate_kind": "model"},
        )

    catalog_client.portal.call(seed)
    response = catalog_client.get("/v1/benchmarks/summary")
    assert response.status_code == 200
    row = next(b for b in response.json()["benchmarks"] if b["id"] == "unreadable-scope")
    assert row["fusion_leads"] is True
