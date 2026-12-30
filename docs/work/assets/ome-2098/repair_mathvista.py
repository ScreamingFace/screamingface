"""One-time OME-2098 operation from inside the Scoreboard environment."""

import argparse
import asyncio
import json
import os
from pathlib import Path
from uuid import UUID

from tortoise.transactions import in_transaction

from scoreboard.db import DEFAULT_CONNECTION, close_db, init_db
from scoreboard.scores.models import Benchmark, Score
from scoreboard.scores.schemas import ScoreSubmission
from scoreboard.scores.store import _content_hash

BOARD = "inspect-mathvista"
REV = "126be76d042c445b"
OLD_REV = "ca4cd0f692d18f0e"


async def repair(plan, apply=False):
    if len(plan) != 15 or any(
        len({p[key] for p in plan}) != 15
        for key in ("source_id", "score_id", "new_label")
    ):
        raise ValueError(
            "Expected 15 distinct source scores, regrades and target labels"
        )
    report = []
    async with in_transaction(connection_name=DEFAULT_CONNECTION) as conn:
        boards = Benchmark.filter(id=BOARD).using_db(conn)
        board = await (boards.select_for_update() if apply else boards).get()
        if board.visibility != "public" or board.revision != REV:
            raise ValueError("MathVista visibility or revision changed")
        for p in sorted(plan, key=lambda x: x["score_id"]):
            rows = Score.filter(
                id__in=[UUID(p["source_id"]), UUID(p["score_id"])]
            ).using_db(conn)
            rows = rows.order_by("id")
            pair = {
                str(r.id): r
                for r in await (rows.select_for_update() if apply else rows)
            }
            source, row = pair[p["source_id"]], pair[p["score_id"]]
            if not (
                p["revision"] == REV == row.benchmark_revision
                and BOARD == row.benchmark_id == source.benchmark_id
                and source.benchmark_revision == OLD_REV
                and row.regraded_from_id == source.id
                and source.regraded_from_id is None
                and row.submitted_by == source.submitted_by
                and p["new_label"]
                == source.spec_id
                == p["old_label"] + "-with-explanation"
                and row.spec_id in (p["old_label"], source.spec_id)
                and not any(getattr(r, "withdrawn_at", None) for r in (source, row))
            ):
                raise ValueError(f"Unexpected score or source state for {row.id}")
            payload = ScoreSubmission(
                benchmark_id=BOARD,
                benchmark_revision=REV,
                spec_id=row.spec_id,
                url4_expression=row.url4_expression,
                score=float(row.score),
                total_questions=row.total_questions,
                ran_with_providers=row.ran_with_providers,
            )
            if _content_hash(payload) != row.content_hash:
                raise ValueError(
                    f"Cannot reproduce stored result identity for {row.id}"
                )
            new_hash = _content_hash(
                payload.model_copy(update={"spec_id": source.spec_id})
            )
            if (
                await Score.filter(content_hash=new_hash)
                .exclude(id=row.id)
                .using_db(conn)
                .exists()
            ):
                raise ValueError(f"Target identity already exists for {row.id}")
            report.append(
                dict(
                    score_id=str(row.id),
                    source_id=str(source.id),
                    before=row.spec_id,
                    after=source.spec_id,
                    old_hash=row.content_hash,
                    new_hash=new_hash,
                )
            )
            if apply and row.spec_id != source.spec_id:
                count = (
                    await Score.filter(
                        id=row.id, spec_id=p["old_label"], content_hash=row.content_hash
                    )
                    .using_db(conn)
                    .update(spec_id=source.spec_id, content_hash=new_hash)
                )
                if count != 1:
                    raise ValueError(f"Concurrent change for {row.id}")
    return report


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    await init_db(os.environ["SCOREBOARD_DATABASE_URL"])
    try:
        print(
            json.dumps(
                await repair(json.loads(args.manifest.read_text()), args.apply),
                indent=2,
            )
        )
    finally:
        await close_db()


if __name__ == "__main__":
    asyncio.run(main())
