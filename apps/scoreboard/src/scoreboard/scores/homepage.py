"""One public homepage snapshot, with a final fresh privacy check."""

import math
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import TypeAdapter, ValidationError
from tortoise.expressions import Q

from . import catalog
from .baseline_store import BaselineStore
from .homepage_data import (
    HistoryRow,
    author_identities,
    history_rows,
    readable_history,
    recent_fusions,
)
from .homepage_schemas import HomepageResponse, HomepageTotals, LatestSubmission, ScoreHolder
from .models import Benchmark
from .store import ScoreStore

# Match the linked current board: community top=50, then merged displayed top 50.
CURRENT_BOARD_LIMIT = 50


def displayed_score(row: dict[str, Any]) -> float | None:
    # The detailed board retains non-finite numeric scores, serializes them as null,
    # and its stable displayed sort treats null as zero. Other unreadable rows are omitted.
    try:
        score = TypeAdapter(float).validate_python(row["score"])
    except ValidationError:
        return None
    return catalog._candidate_score({**row, "score": score if math.isfinite(score) else 0})


def current_ranks(rows: list[dict[str, Any]], imported: dict[str, list[float]]) -> dict[str, int]:
    ranks: dict[str, int] = {}
    counts: dict[str, int] = {}
    # Apply the SQL candidate window before decoding: unreadable rows consume a slot,
    # and later non-finite rows must not re-enter through the null-as-zero display sort.
    retained = [
        (row, score)
        for row in rows
        if row["board_rank"] is not None
        and row["board_rank"] <= CURRENT_BOARD_LIMIT
        and (score := displayed_score(row)) is not None
    ]
    for row, score in sorted(
        retained, key=lambda item: (item[0]["id"], -item[1], item[0]["board_rank"])
    ):
        counts[row["id"]] = counts.get(row["id"], 0) + 1
        # The portal's stable merged sort puts community rows before imported ties.
        ahead = sum(value > score for value in imported.get(row["id"], []))
        rank = counts[row["id"]] + ahead
        if rank <= CURRENT_BOARD_LIMIT:
            ranks[str(UUID(str(row["source_id"])))] = rank
    return ranks


def best_holders(rows: list[dict[str, Any]]) -> dict[str, ScoreHolder]:
    return {
        row["id"]: ScoreHolder(
            spec_id=row["spec_id"], submitted_by=row["submitted_by"], score=score
        )
        for row in rows
        if row["board_rank"] == 1 and (score := catalog._candidate_score(row)) is not None
    }


def established_record(row: HistoryRow, history: list[HistoryRow], board: dict[str, Any]) -> bool:
    if board["revision"] is not None and row.benchmark_revision != board["revision"]:
        return False
    if board["case_count"] is not None and row.total_questions < board["case_count"]:
        return False
    return all(
        other.score < row.score
        for other in history
        if other.id != row.id
        and other.benchmark_id == row.benchmark_id
        and other.benchmark_revision == row.benchmark_revision
        and other.submitted_at <= row.submitted_at
        and (board["case_count"] is None or other.total_questions >= board["case_count"])
    )


def totals(raw: list[dict[str, Any]], scored: int) -> HomepageTotals:
    authors: set[str] = set()
    timestamps: list[datetime] = []
    for row in raw:
        authors.update(author_identities(row))
        try:
            timestamps.append(TypeAdapter(datetime).validate_python(row["submitted_at"]))
        except ValidationError:
            pass  # WHY: an unreadable timestamp cannot claim to be the latest event.
    return HomepageTotals(
        benchmarks_with_scores=scored,
        submissions=len(raw),
        authors=len(authors),
        latest_result=max(timestamps, default=None),
    )


def latest_rows(
    history: list[HistoryRow],
    details: dict[str, dict[str, Any]],
    boards: dict[str, dict[str, Any]],
    ranks: dict[str, int],
) -> list[LatestSubmission]:
    return [
        LatestSubmission(
            id=str(row.id),
            spec_id=row.spec_id,
            benchmark_id=row.benchmark_id,
            benchmark_name=boards[row.benchmark_id]["display_name"],
            benchmark_revision=row.benchmark_revision,
            score=row.score,
            submitted_at=row.submitted_at,
            submitted_by=row.submitted_by,
            run_cost_usd=details[str(row.id)]["cost"],
            rank=ranks.get(str(row.id)),
            new_best=established_record(row, history, boards[row.benchmark_id]),
        )
        for row in history
        if str(row.id) in details and row.benchmark_id in boards
    ]


async def homepage() -> HomepageResponse:
    async with ScoreStore().read_snapshot():
        rows, _ = await catalog.catalog_rows()
        raw = await history_rows()
        history = readable_history(raw)
        details = await recent_fusions(history)
        imported = await BaselineStore().ranked_scores(
            list({row.benchmark_id for row in history if str(row.id) in details})
        )
        boards = await Benchmark.filter(
            Q(visibility__isnull=True) | ~Q(visibility="private")
        ).values("id", "display_name", "revision", "case_count")
    # INVARIANT: this is outside the snapshot and the final await. Every contribution,
    # including totals and holder names, is filtered before publication.
    public = await catalog._revalidate_visibility()
    rows = [row for row in rows if row["id"] in public]
    raw = [row for row in raw if row["benchmark_id"] in public]
    summaries = catalog.summaries_from_rows(rows, {})
    return HomepageResponse(
        benchmarks=summaries,
        best_holders=best_holders(rows),
        totals=totals(raw, sum(b.best_score is not None for b in summaries)),
        latest_submissions=latest_rows(
            history,
            details,
            {b["id"]: b for b in boards if b["id"] in public},
            current_ranks(rows, imported),
        ),
    )
