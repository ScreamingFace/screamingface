"""Public card summaries without the per-board ranking/frontier read fan-out."""

import logging
import math
from typing import Any, Literal

from pydantic import BaseModel, FiniteFloat, field_validator
from pypika_tortoise.analytics import RowNumber
from pypika_tortoise.enums import Order
from pypika_tortoise.queries import Query, QueryBuilder
from pypika_tortoise.terms import Case, Field, Function
from tortoise import Tortoise
from tortoise.exceptions import FieldError
from tortoise.expressions import Q
from tortoise.query_api import execute_pypika

from scoreboard.classification.candidate_kind import CandidateKindVerdict, classify_candidate_kind

from .baseline_store import BaselineStore
from .models import Benchmark, Score

logger = logging.getLogger(__name__)

ScoreStatus = Literal["near_ceiling", "below_90", "not_assessed"]


class BenchmarkSummary(BaseModel):
    id: str
    display_name: str
    description: str | None
    focus: str | None
    best_score: FiniteFloat | None
    case_count: int | None = None
    score_status: ScoreStatus = "not_assessed"
    # FEATURE: OME-1916 — does the best FUSION score on this benchmark beat the best
    # SOLO-MODEL score, classified only via `classify_candidate_kind` (OME-1852), never
    # inferred from spec_id/provider count. A benchmark with no fusion submission, or no
    # solo-model submission, cannot have a fusion win: it reads False, never True by
    # default. This is a direct max-vs-max comparison, independent of cost/Pareto standing
    # (OME-1282/OME-1852), which is a separate, already-shipped concept.
    fusion_leads: bool

    # INVARIANT: optional display facts must not break the whole catalogue when a
    # legacy value is unreadable. Match the portal's positive safe-integer guard.
    @field_validator("case_count", mode="before")
    @classmethod
    def usable_case_count(cls, value: Any) -> int | None:
        return value if type(value) is int and 0 < value < 2**53 else None

    @field_validator("score_status", mode="before")
    @classmethod
    def known_score_status(cls, value: Any) -> str:
        return (
            value
            if isinstance(value, str) and value in {"near_ceiling", "below_90"}
            else "not_assessed"
        )


def score_status(
    score: float | None, revision: Any, case_count: Any, total_questions: Any
) -> ScoreStatus:
    # WHY: revision + count are Engine-owned seed fields. Its CandidateResult contract
    # caps headline scores at 1; legacy boards lack that scope/scale guarantee. Do not
    # infer compatibility merely because a custom score happens to lie between 0 and 1.
    # Negative penalty-bearing scores remain meaningful below the threshold.
    if (
        not isinstance(revision, str)
        or not revision.strip()
        or BenchmarkSummary.usable_case_count(case_count) is None
        # SQLite can rank text or fractional totals above the registered count.
        # Require a complete integer count for the label without changing ranking.
        or type(total_questions) is not int
        or total_questions < case_count
        or score is None
        or not math.isfinite(score)
        or score > 1
    ):
        return "not_assessed"
    return "near_ceiling" if score >= 0.9 else "below_90"


class _Candidate(BaseModel):
    score: FiniteFloat
    ran_with_providers: list[str]


def _ranked_candidates() -> QueryBuilder:
    benchmarks, scores = Benchmark.get_table(), Score.get_table()
    # Match _build_leaderboard_query: newest best run per spec/revision,
    # then the earliest claim among tied specs. A corrupt selected row must
    # not be replaced with a lower row that top=1 would never have returned.
    per_spec = (
        RowNumber()
        .over(scores.benchmark_id, scores.spec_id, scores.benchmark_revision)
        .orderby(scores.score, order=Order.desc)
        .orderby(scores.submitted_at, order=Order.desc)
        .as_("spec_rank")
    )
    ranked = (
        Query.from_(scores)
        .where(scores.withdrawn_at.isnull())
        .join(benchmarks)
        .on(scores.benchmark_id == benchmarks.id)
        .where(benchmarks.revision.isnull() | (scores.benchmark_revision == benchmarks.revision))
        .where(benchmarks.case_count.isnull() | (scores.total_questions >= benchmarks.case_count))
        .select(
            scores.benchmark_id,
            scores.id.as_("source_id"),
            scores.submitted_by,
            scores.spec_id,
            scores.score,
            scores.total_questions,
            scores.ran_with_providers,
            scores.submitted_at,
            scores.metadata,
            scores.benchmark_revision,
            per_spec,
        )
        .as_("ranked")
    )
    per_board = (
        RowNumber()
        .over(ranked.benchmark_id)
        .orderby(ranked.score, order=Order.desc)
        .orderby(ranked.submitted_at, order=Order.asc)
        .as_("board_rank")
    )
    return (
        Query.from_(ranked)
        .where(ranked.spec_rank == 1)
        .select(
            ranked.benchmark_id,
            ranked.source_id,
            ranked.submitted_by,
            ranked.submitted_at,
            ranked.spec_id,
            ranked.score,
            ranked.total_questions,
            ranked.ran_with_providers,
            ranked.metadata,
            ranked.benchmark_revision,
            per_board,
        )
        .as_("candidates")
    )


def _candidate_score(row: dict[str, Any]) -> float | None:
    if row["spec_id"] is None:
        return None
    try:
        # Same ORM field decoder used by the detailed board's _to_python_rows.
        # Providers is its only non-nullable raw JSON/decimal field: unreadable
        # authors or costs degrade in place and must not hide a valid score.
        providers = Score._meta.fields_map["ran_with_providers"].to_python_value(
            row["ran_with_providers"]
        )
        return _Candidate(score=row["score"], ran_with_providers=providers).score
    except (ValueError, FieldError):
        logger.warning(
            "Unreadable catalog candidate on benchmark_id=%s spec_id=%s; serving no score",
            row["id"],
            row["spec_id"],
        )
        return None


def _row_candidate_kind(row: dict[str, Any]) -> CandidateKindVerdict:
    """A ranked candidate row's composition verdict, decoded the same fail-closed way
    `_candidate_score` decodes `ran_with_providers`: no candidate on this row, or
    unreadable `metadata`, is "unknown" — never a guess.
    """
    if row["spec_id"] is None:
        return "unknown"
    try:
        metadata = Score._meta.fields_map["metadata"].to_python_value(row["metadata"])
    except (ValueError, FieldError):
        logger.warning(
            "Unreadable candidate_kind metadata on benchmark_id=%s spec_id=%s; classifying unknown",
            row["id"],
            row["spec_id"],
        )
        return "unknown"
    return classify_candidate_kind(metadata)


def _fusion_leads_verdict(best_by_kind: dict[CandidateKindVerdict, float]) -> bool:
    """OME-1916's decided criterion: best fusion score beats best solo-model score, a
    direct max-vs-max comparison. Neither group present, or only one of the two, cannot
    be a fusion win.

    INTENTIONAL divergence from `_best_score`'s no-fallback rule (owner-confirmed,
    OME-1916): `_best_score` only ever reads the single `board_rank == 1` row, so a
    corrupt top row serves `best_score: null` with no fallback to a lower row — a corrupt
    selected row must not be replaced with a lower row that top=1 would never have
    returned. `fusion_leads` is answering a different question (which kind is winning
    among what is actually readable), so the per-kind max-tracking loop in
    `list_benchmark_summaries` below SKIPS any row `_candidate_score` can't read (corrupt
    `ran_with_providers`), regardless of its `board_rank`, and lets the next-readable row
    of that kind decide the max. A corrupt row — fusion or model, top-ranked or not — must
    never suppress a genuine fusion or model win among the readable candidates. See
    `test_fusion_leads_ignores_a_candidate_whose_score_is_unreadable_even_at_the_top` and
    its mirror case in `test_catalog_fusion_leads.py`.
    """
    fusion, model = best_by_kind.get("fusion"), best_by_kind.get("model")
    return fusion is not None and model is not None and fusion > model


async def _revalidate_visibility() -> set[str]:
    # INVARIANT: the last database await before publishing scores checks fresh
    # visibility, just like the detailed board. One bulk check, not one per row.
    rows = await Benchmark.filter(Q(visibility__isnull=True) | ~Q(visibility="private")).values(
        "id"
    )
    return {row["id"] for row in rows}


def _best_score(row: dict[str, Any], imported: dict[str, float]) -> float | None:
    candidates = [_candidate_score(row), imported.get(row["id"])]
    return max((score for score in candidates if score is not None), default=None)


def _classifiable_scope_revisions(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Per-board `benchmark_revision` of the top-ranked CLASSIFIABLE (fusion or model)
    candidate -- never the board's overall top_candidate (board_rank == 1 regardless of
    kind). `board_rank` is already a deterministic DB-computed ordering (score desc, then
    submitted_at asc for ties), so finding the smallest board_rank among classifiable rows
    needs no new column or Python-side tiebreak.
    """
    scope_rank: dict[str, int] = {}
    scope_revision: dict[str, Any] = {}
    for row in rows:
        kind = _row_candidate_kind(row)
        if kind == "unknown":
            continue
        if _candidate_score(row) is None:
            continue
        board_id = row["id"]
        rank = row["board_rank"]
        if board_id not in scope_rank or rank < scope_rank[board_id]:
            scope_rank[board_id] = rank
            scope_revision[board_id] = row["benchmark_revision"]
    return scope_revision


def _best_by_kind(
    rows: list[dict[str, Any]],
) -> dict[str, dict[CandidateKindVerdict, float]]:
    """Per-board, per-kind max score, scoped to the SAME `benchmark_revision` as the
    board's own top-ranked CLASSIFIABLE (fusion or model) candidate -- never to the
    board's overall top_candidate (board_rank == 1 regardless of kind), and never to
    `benchmarks.revision` directly (null for legacy/non-Engine benchmarks, OME-775). Using
    the overall top row would let an unrelated, unclassifiable row with a merely higher raw
    score on a different revision pick a scope that excludes the actual fusion/model
    candidates -- silently flipping a real win to False.
    """
    scope_revision = _classifiable_scope_revisions(rows)
    best_by_kind: dict[str, dict[CandidateKindVerdict, float]] = {}
    for row in rows:
        board_id = row["id"]
        if board_id not in scope_revision:
            continue
        if row["benchmark_revision"] != scope_revision[board_id]:
            continue
        kind = _row_candidate_kind(row)
        if kind == "unknown":
            continue
        score = _candidate_score(row)
        if score is None:
            continue
        per_board = best_by_kind.setdefault(board_id, {})
        if kind not in per_board or score > per_board[kind]:
            per_board[kind] = score
    return best_by_kind


def _sqlite_count(field: Field) -> Case:
    # SQLite can store invalid UTF-8 TEXT even in an integer column. Keep it out
    # of the result before the driver decodes it, without coercing it to a count.
    return Case(alias=field.name).when(Function("typeof", field) == "integer", field)


async def catalog_rows(
    *, include_imported: bool = False
) -> tuple[list[dict[str, Any]], dict[str, float]]:
    """One compact ranked projection, shared by catalogue and homepage reads."""
    benchmarks, candidates = Benchmark.get_table(), _ranked_candidates()
    connection = Tortoise.get_connection("default")
    case_count = benchmarks.case_count
    total_questions = candidates.total_questions
    revision = benchmarks.revision
    if connection.capabilities.dialect == "sqlite":
        case_count = _sqlite_count(case_count)
        total_questions = _sqlite_count(total_questions)
        # A registered board's ranked candidates already match its revision.
        # Reuse that text to avoid decoding a potentially unreadable registration.
        revision = Case().when(benchmarks.revision.notnull(), candidates.benchmark_revision)
    # WHY no `board_rank == 1` filter here (unlike before OME-1916): best_score still wants
    # only the single top-ranked candidate, but fusion_leads needs EVERY in-scope candidate
    # on the board to compare the fusion group's max against the model group's max. Reading
    # every rank in this one join — instead of a second query filtered to the top rank, or a
    # separate fusion/model query — keeps the summary endpoint at the two DB statements
    # `test_summary_uses_two_database_statements` pins (this join, then `_revalidate_visibility`
    # below): one more row per extra spec on a board, not one more statement.
    query = (
        Query.from_(benchmarks)
        .left_join(candidates)
        .on(candidates.benchmark_id == benchmarks.id)
        .select(
            benchmarks.id,
            benchmarks.display_name,
            benchmarks.description,
            benchmarks.focus,
            case_count,
            revision.as_("registered_revision"),
            candidates.board_rank,
            candidates.source_id,
            candidates.submitted_by,
            candidates.submitted_at,
            candidates.spec_id,
            candidates.score,
            total_questions,
            candidates.ran_with_providers,
            candidates.metadata,
            candidates.benchmark_revision,
        )
        .where(benchmarks.visibility.isnull() | (benchmarks.visibility != "private"))
        .orderby(benchmarks.id)
    )
    # Scope and score selection share a statement snapshot. One unreadable candidate
    # cannot fail the whole catalog.
    result = await execute_pypika(query, using_db=connection)
    imported = (
        await BaselineStore().best_ranked_scores(
            list(dict.fromkeys(row["id"] for row in result.rows))
        )
        if include_imported
        else {}
    )
    public_ids = await _revalidate_visibility()
    return [row for row in result.rows if row["id"] in public_ids], imported


def summaries_from_rows(
    rows: list[dict[str, Any]], imported: dict[str, float]
) -> list[BenchmarkSummary]:
    """Build the existing wire summaries without another database read."""
    board_order: list[str] = []
    top_candidate: dict[str, dict[str, Any]] = {}
    for row in rows:
        board_id = row["id"]
        if board_id not in top_candidate:
            board_order.append(board_id)
            top_candidate[board_id] = row  # placeholder; replaced below if a ranked row exists
        if row["board_rank"] == 1:
            top_candidate[board_id] = row
    # Second pass: see `_best_by_kind`.
    best_by_kind = _best_by_kind(rows)
    return [
        BenchmarkSummary.model_validate(
            {
                **top_candidate[board_id],
                "best_score": _best_score(top_candidate[board_id], imported),
                # INVARIANT: imports and historical references cannot assess reproducibility.
                "score_status": score_status(
                    _candidate_score(top_candidate[board_id]),
                    top_candidate[board_id].get("registered_revision"),
                    top_candidate[board_id].get("case_count"),
                    top_candidate[board_id].get("total_questions"),
                ),
                "fusion_leads": _fusion_leads_verdict(best_by_kind.get(board_id, {})),
            }
        )
        for board_id in board_order
    ]


async def list_benchmark_summaries(*, include_imported: bool = False) -> list[BenchmarkSummary]:
    rows, imported = await catalog_rows(include_imported=include_imported)
    return summaries_from_rows(rows, imported)
