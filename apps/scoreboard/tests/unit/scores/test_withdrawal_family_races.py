"""A withdrawal racing a staff delete of the run's original still withdraws what remains.

FEATURE: OME-1728 — owner withdrawal. Spec: docs/spec/2026-12-14-owner-submission-management.md.
STORY: as a submitter withdrawing a re-grade while staff delete its original, the 204 I get is true.

INVARIANT: the family is decided from the named row as locked, not as first read: deleting the
original sets the re-grade's `regraded_from` to NULL.
"""

from __future__ import annotations

import asyncio

import pytest
from httpx import AsyncClient, Response
from tortoise.transactions import in_transaction

from scoreboard.scores.models import Score
from tests.unit.scores.test_regrade_route import (
    SUBMITTER,
    _post_regrade,
    _submit_source,
    _withdraw_score,
    client,
    cloudflare_app,
)
from tests.unit.test_owner_management_review import _wait_for_waiter

__all__ = ["client", "cloudflare_app"]

pytestmark = pytest.mark.asyncio


async def test_a_withdrawal_racing_a_delete_of_the_original_withdraws_the_regrade(
    client: AsyncClient, tortoise_database_url: str
) -> None:
    if not tortoise_database_url.startswith("postgres"):
        pytest.skip("requires PostgreSQL row locks")
    source_id = await _submit_source(client)
    copy: Response = await _post_regrade(client, source_id)
    assert copy.status_code == 201, copy.text
    deleting = asyncio.Event()

    async def hold_delete_until_withdrawal_waits() -> None:
        async with in_transaction() as connection:
            await Score.filter(id=source_id).using_db(connection).delete()
            deleting.set()
            await _wait_for_waiter(connection)

    async with asyncio.TaskGroup() as group:
        group.create_task(hold_delete_until_withdrawal_waits())
        await deleting.wait()
        await _withdraw_score(client, copy.json()["id"], SUBMITTER)

    assert (await Score.get(id=copy.json()["id"])).withdrawn_at is not None
