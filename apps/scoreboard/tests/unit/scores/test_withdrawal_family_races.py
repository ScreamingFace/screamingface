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

from scoreboard.scores.models import Benchmark, Score
from tests.unit.scores.test_regrade_route import (
    SUBMITTER,
    _code,
    _post_regrade,
    _submit_source,
    _withdraw_score,
    client,
    cloudflare_app,
)
from tests.unit.test_owner_management_review import _wait_for_waiter

__all__ = ["client", "cloudflare_app"]

pytestmark = pytest.mark.asyncio

LATER_REVISION = "rev-3"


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


async def test_a_regrade_committing_first_is_withdrawn_with_the_run(
    client: AsyncClient, tortoise_database_url: str
) -> None:
    """The withdrawal waits on the original's lock, so it sees a re-grade that held it."""
    if not tortoise_database_url.startswith("postgres"):
        pytest.skip("requires PostgreSQL row locks")
    source_id = await _submit_source(client)
    first: Response = await _post_regrade(client, source_id)
    assert first.status_code == 201, first.text
    await Benchmark.filter(id="hle").update(revision=LATER_REVISION)
    second_id: list[str] = []
    regrading = asyncio.Event()

    async def hold_regrade_until_withdrawal_waits() -> None:
        async with in_transaction() as connection:
            second = await _post_regrade(client, source_id, benchmark_revision=LATER_REVISION)
            assert second.status_code == 201, second.text
            second_id.append(second.json()["id"])
            regrading.set()
            await _wait_for_waiter(connection)

    async with asyncio.TaskGroup() as group:
        group.create_task(hold_regrade_until_withdrawal_waits())
        await regrading.wait()
        await _withdraw_score(client, first.json()["id"], SUBMITTER)

    assert await Score.filter(withdrawn_at__isnull=True).count() == 0
    assert (await Score.get(id=second_id[0])).withdrawn_at is not None


async def test_a_regrade_waiting_on_a_withdrawal_is_refused(
    client: AsyncClient, tortoise_database_url: str
) -> None:
    """The re-grade reads its source under a lock, so it never inserts beside a withdrawal."""
    if not tortoise_database_url.startswith("postgres"):
        pytest.skip("requires PostgreSQL row locks")
    source_id = await _submit_source(client)
    withdrawing = asyncio.Event()

    async def hold_withdrawal_until_regrade_waits() -> None:
        async with in_transaction() as connection:
            await _withdraw_score(client, source_id, SUBMITTER)
            withdrawing.set()
            await _wait_for_waiter(connection)

    async with asyncio.TaskGroup() as group:
        group.create_task(hold_withdrawal_until_regrade_waits())
        await withdrawing.wait()
        copy: Response = await _post_regrade(client, source_id)

    assert (copy.status_code, _code(copy)) == (404, "unknown_score")
    assert await Score.filter(withdrawn_at__isnull=True).count() == 0
