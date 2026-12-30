"""Restore verified old-SDK cost claims by exact score ID (OME-1442).

Dry run by default. This is an operator-only command, never an API. It publishes only the
retained snapshot; the operator must first establish that its cache accounting is complete.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from tortoise.transactions import in_transaction

from .config import Settings
from .db import DEFAULT_CONNECTION, close_db, init_db
from .scores.cost_claims import CLAIM_FIELDS, RestorationRefused, claim_rows, read_claim
from .scores.models import Benchmark, Score
from .scores.store import record_prior_frontier_state


@dataclass(frozen=True)
class Restoration:
    rows: tuple[dict[str, str | None], ...]
    restored: bool


def _preview(row: Score, claim: dict[str, Decimal | None]) -> dict[str, str | None]:
    return {
        "id": str(row.id),
        **{
            field: None if value is None else format(value, ".6f") for field, value in claim.items()
        },
    }


async def restore_cost_claims(
    benchmark_id: str,
    score_ids: Sequence[UUID],
    *,
    expected: int,
    confirmed: bool = False,
) -> Restoration:
    if expected < 1 or len(score_ids) != expected or len(set(score_ids)) != expected:
        raise RestorationRefused("provide distinct score IDs matching a positive --expect count")
    async with in_transaction(DEFAULT_CONNECTION) as connection:
        # WHY: even previews must take the benchmark lock first. delete_scores locks scores
        # in a different order, and a private purge checks its export under this same lock.
        benchmark = (
            await Benchmark.filter(id=benchmark_id)
            .using_db(connection)
            .select_for_update()
            .only("id")
            .first()
        )
        if benchmark is None:
            raise RestorationRefused(f"unknown benchmark_id: {benchmark_id!r}")
        # INVARIANT: same row lock as replay enrichment. A concurrent corrected resubmission
        # either wins first and makes us refuse, or sees the complete cost and preserves it.
        rows = (
            await claim_rows("submitted_at", "models")
            .filter(benchmark_id=benchmark_id, id__in=score_ids)
            .using_db(connection)
            .order_by("id")
            .select_for_update()
        )
        if len(rows) != expected:
            raise RestorationRefused("selection does not match the benchmark and expected count")
        claims = [read_claim(row) for row in rows]
        preview = tuple(_preview(row, claim) for row, claim in zip(rows, claims, strict=True))
        if confirmed:
            for row, claim in zip(rows, claims, strict=True):
                restored: dict[str, object] = {**claim, "run_cost_status": "complete"}
                await record_prior_frontier_state(connection, row, restored)
                updated = (
                    await Score.filter(id=row.id)
                    .using_db(connection)
                    .update(
                        **restored,
                        enriched_at=datetime.now(UTC),
                        **dict.fromkeys(CLAIM_FIELDS),
                    )
                )
                if updated != 1:
                    raise RestorationRefused("selected score changed during restoration")
    return Restoration(preview, confirmed)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--benchmark", required=True)
    parser.add_argument("--id", dest="score_ids", action="append", type=UUID, required=True)
    parser.add_argument("--expect", type=int, required=True)
    parser.add_argument("--yes", action="store_true", help="Publish the verified retained costs.")
    return parser


async def _run(args: argparse.Namespace) -> Restoration:
    await init_db(Settings().database_url)
    try:
        return await restore_cost_claims(
            args.benchmark, args.score_ids, expected=args.expect, confirmed=args.yes
        )
    finally:
        await close_db()


def main(argv: Sequence[str] | None = None) -> None:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        result = asyncio.run(_run(args))
    except (LookupError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps({"restored": result.restored, "scores": result.rows}, indent=2))


if __name__ == "__main__":
    main()
