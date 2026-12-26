"""Narrow activity reads: history for totals, metadata/cost only in newest-first batches."""

import logging
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, FiniteFloat, TypeAdapter, ValidationError
from pypika_tortoise.queries import Query
from pypika_tortoise.terms import Case
from tortoise import Tortoise
from tortoise.exceptions import FieldError
from tortoise.query_api import execute_pypika

from scoreboard.classification.candidate_kind import classify_candidate_kind

from .catalog import _revalidate_visibility
from .models import Benchmark, BenchmarkRevision, Score
from .schemas import _author_identity
from .store import _serve_reproduction_cost, _to_python_rows

logger = logging.getLogger(__name__)


class HistoryRow(BaseModel):
    id: UUID
    benchmark_id: str
    spec_id: str
    benchmark_revision: str | None
    score: FiniteFloat
    total_questions: int
    required_questions: int | None
    submitted_at: datetime
    submitted_by: str | None
    ran_with_providers: list[str]


def decode_json(name: str, raw: Any) -> Any:
    try:
        return Score._meta.fields_map[name].to_python_value(raw)
    except (ValueError, FieldError):
        logger.warning("Unreadable %s in homepage activity", name)
        return None


async def history_rows() -> list[dict[str, Any]]:
    scores, boards = Score.get_table(), Benchmark.get_table()
    revisions = BenchmarkRevision.get_table()
    # WHY a census: author credits are JSON, not a normalized author table. Read only
    # the columns needed for totals and record history, never recipes/models/metadata.
    fields = [scores[name] for name in HistoryRow.model_fields if name != "required_questions"]
    # WHY: old exams can have a different size. Use today's count only for the current
    # scope (including unversioned boards), and never guess an unknown historical size.
    required = (
        Case()
        .when(
            boards.revision.isnull() | (boards.revision == scores.benchmark_revision),
            boards.case_count,
        )
        .else_(revisions.case_count)
    )
    query = (
        Query.from_(scores)
        .where(scores.withdrawn_at.isnull())
        .join(boards)
        .on(scores.benchmark_id == boards.id)
        .left_join(revisions)
        .on(
            (scores.benchmark_id == revisions.benchmark_id)
            & (scores.benchmark_revision == revisions.revision)
        )
        .select(*fields, scores.authors, required.as_("required_questions"))
        .where(boards.visibility.isnull() | (boards.visibility != "private"))
    )
    result = await execute_pypika(query, using_db=Tortoise.get_connection("default"))
    public = await _revalidate_visibility()
    return [row for row in result.rows if row["benchmark_id"] in public]


def author_identities(row: dict[str, Any]) -> set[str]:
    authors = decode_json("authors", row["authors"])
    try:
        names = TypeAdapter(list[str] | None).validate_python(authors)
    except ValidationError:
        logger.warning("Unreadable author credit in homepage activity")
        names = None
    if names is None:
        names = [row["submitted_by"]] if row["submitted_by"] else []
    return {_author_identity(name) for name in names if name.strip()}


def readable_history(raw: list[dict[str, Any]]) -> list[HistoryRow]:
    result = []
    for row in raw:
        try:
            result.append(
                HistoryRow.model_validate(
                    {
                        **row,
                        "ran_with_providers": decode_json(
                            "ran_with_providers", row["ran_with_providers"]
                        ),
                    }
                )
            )
        except ValidationError:
            logger.warning("Unreadable homepage submission id=%s; omitting result", row["id"])
    return sorted(result, key=lambda row: (row.submitted_at, str(row.id)), reverse=True)


async def recent_fusions(history: list[HistoryRow]) -> dict[str, dict[str, Any]]:
    # INVARIANT: OME-2176 — partial evaluations cannot consume one of the four slots.
    # Capture/pricing status and ungraded cases do not measure full benchmark coverage.
    history = [
        row
        for row in history
        if row.required_questions is None or row.total_questions >= row.required_questions
    ]
    result: dict[str, dict[str, Any]] = {}
    for start in range(0, len(history), 64):
        batch = history[start : start + 64]
        scores = Score.get_table()
        ids = [Score._meta.fields_map["id"].to_db_value(row.id, Score) for row in batch]
        query = (
            Query.from_(scores)
            .where(scores.withdrawn_at.isnull())
            .select(
                scores.id,
                scores.spec_id,
                scores.metadata,
                scores.run_cost_usd,
                scores.run_cost_status,
                scores.cache_saved_cost_usd,
                scores.cache_saved_cost_archive_usd,
            )
            .where(scores.id.isin(ids))
        )
        rows = (await execute_pypika(query, using_db=Tortoise.get_connection("default"))).rows
        decoded = {str(UUID(str(row["id"]))): row for row in _to_python_rows(rows)}
        for item in batch:
            row = decoded.get(str(item.id))
            if (
                row is not None
                and classify_candidate_kind(decode_json("metadata", row["metadata"])) == "fusion"
            ):
                row["cost"] = _serve_reproduction_cost(row)
                result[str(item.id)] = row
            if len(result) == 4:
                return result
    return result
