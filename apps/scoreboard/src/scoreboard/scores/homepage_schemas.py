"""Compact public homepage DTOs; no recipe, metadata or full identity escapes."""

from datetime import datetime

from pydantic import BaseModel, FiniteFloat

from .catalog import BenchmarkSummary
from .schemas import RunCostUsd, SubmittedBy


class ScoreHolder(BaseModel):
    spec_id: str
    submitted_by: SubmittedBy
    score: FiniteFloat


class LatestSubmission(ScoreHolder):
    id: str
    benchmark_id: str
    benchmark_name: str
    benchmark_revision: str | None
    submitted_at: datetime
    run_cost_usd: RunCostUsd
    rank: int | None
    new_best: bool


class HomepageTotals(BaseModel):
    benchmarks_with_scores: int
    submissions: int
    authors: int
    latest_result: datetime | None


class HomepageResponse(BaseModel):
    benchmarks: list[BenchmarkSummary]
    best_holders: dict[str, ScoreHolder]
    totals: HomepageTotals
    latest_submissions: list[LatestSubmission]
