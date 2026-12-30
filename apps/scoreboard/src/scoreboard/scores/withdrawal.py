"""Withdraw a run by its verified owner.

FEATURE: OME-1728 — owner withdrawal. Spec: docs/spec/2026-12-14-owner-submission-management.md.

A withdrawal covers the whole run: the named score, the score it was re-graded from, and every
re-grade of that original. Re-grades are flat (a re-grade of a re-grade is refused), so the family
is the original plus every row whose `regraded_from` is the original.

INVARIANT: one transaction and one timestamp for the family, and only the owner's rows change.
INVARIANT: the original is locked before the family is updated, so a re-grade inserted
concurrently either commits first and is withdrawn here, or waits and then sees a withdrawn
source and is refused (`ScoreStore._insert_regrade`).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import cast
from uuid import UUID

from tortoise.expressions import F, Q
from tortoise.transactions import in_transaction

from scoreboard.db import DEFAULT_CONNECTION
from scoreboard.scores.models import Score


async def withdraw_run(score_id: UUID, owner: str) -> bool:
    """Withdraw `owner`'s score `score_id` with its run. False when the owner has no such score.

    A score already withdrawn returns True and keeps its first timestamp.
    """
    async with in_transaction(connection_name=DEFAULT_CONNECTION) as connection:
        # WHY: withdrawing a run must not require decoding legacy cost or evidence fields.
        owned = (
            Score.filter(id=score_id, submitted_by=owner)
            .using_db(connection)
            .only("id", "regraded_from_id")
        )
        target = await owned.first()
        if target is None:
            return False
        original_id = _original_id(target)
        # INVARIANT: the original is always locked first, then the named score, so two
        # withdrawals in one family queue on the original instead of deadlocking. Both locks use a
        # model projection: `values()` drops the lock silently (`ScoreStore.metadata_row_query`).
        await (
            Score.filter(id=original_id).using_db(connection).only("id").select_for_update().first()
        )
        locked = await owned.select_for_update().first()
        if locked is None:
            return False
        # WHY re-read: deleting the original (staff `delete_scores`) sets `regraded_from` to NULL
        # while this waited. The named row is then its own original, and it is already locked.
        original_id = _original_id(locked)
        family = Score.filter(
            Q(id=original_id) | Q(regraded_from_id=original_id),
            submitted_by=owner,
            withdrawn_at__isnull=True,
        )
        # The recipe identity moves aside in the same statement, so another submitter may publish
        # the same result; `ScoreStore` still refuses the owner's retry by the released hash.
        await family.using_db(connection).update(
            withdrawn_at=datetime.now(UTC),
            released_content_hash=F("content_hash"),
            content_hash=None,
        )
    return True


def _original_id(score: Score) -> UUID:
    # WHY getattr: Tortoise adds the `_id` attribute of a foreign key at runtime (as in
    # `store._score_to_schema`).
    source_id = cast("UUID | None", getattr(score, "regraded_from_id"))
    return source_id or cast(UUID, score.id)
