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

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("enable_owner_withdrawal")]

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


async def test_regrade_loses_insert_then_credited_owner_withdraws_the_conflicting_result(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tortoise.exceptions import IntegrityError

    from scoreboard.scores.schemas import ScoreSubmission
    from scoreboard.scores.store import ScoreStore
    from tests.unit.scores.test_regrade_route import NEW_REVISION, WITHDRAWAL_REFUSAL, _as, _payload

    source_id = await _submit_source(client)
    rerun = await client.post(
        "/v1/scores",
        json=_payload(benchmark_revision=NEW_REVISION, score=0.75, frozen_copy_id=None),
        headers=_as(SUBMITTER),
    )
    assert rerun.status_code == 201, rerun.text
    insert = ScoreStore._insert_regrade

    async def withdraw_after_clash(
        store: ScoreStore, submission: ScoreSubmission, kwargs: dict[str, object]
    ) -> Score | None:
        try:
            return await insert(store, submission, kwargs)
        except IntegrityError:
            # The conflicting run releases its hash after rollback, before recovery reads it.
            await _withdraw_score(client, rerun.json()["id"], SUBMITTER)
            raise

    monkeypatch.setattr(ScoreStore, "_insert_regrade", withdraw_after_clash)
    result = await _post_regrade(client, source_id)

    assert result.status_code == 409, result.text
    assert result.json()["detail"] == WITHDRAWAL_REFUSAL
    assert not await Score.exists(regraded_from_id=source_id)
    assert await Score.exists(id=source_id, withdrawn_at__isnull=True)


async def test_regraders_own_withdrawal_cannot_mask_an_unrelated_insert_error(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tortoise.exceptions import IntegrityError

    from scoreboard.scores.store import ScoreStore
    from tests.unit.scores.test_regrade_route import NEW_REVISION, REGRADER, _as, _payload

    source_id = await _submit_source(client)
    other = await client.post(
        "/v1/scores",
        json=_payload(benchmark_revision=NEW_REVISION, score=0.75, frozen_copy_id=None),
        headers=_as(REGRADER),
    )
    assert other.status_code == 201, other.text
    await _withdraw_score(client, other.json()["id"], REGRADER)

    async def fail_insert(*args: object) -> None:
        raise IntegrityError("unrelated constraint")

    monkeypatch.setattr(ScoreStore, "_insert_regrade", fail_insert)
    result = await _post_regrade(client, source_id)

    assert result.status_code == 503, result.text
    assert not await Score.exists(regraded_from_id=source_id)


async def _patch_source_credit(client: AsyncClient, source_id: str, note: str | None) -> None:
    from tests.unit.scores.test_regrade_route import _as

    paper = "https://example.test/paper"
    changes = {
        "authors": [SUBMITTER] if note else [SUBMITTER, "bob@example.test"],
        "authors_metadata": {SUBMITTER: {"full_name": "Alice"}} if note else None,
        "paper_url": paper if note else None,
        "paper_metadata": {"title": "Voting", "url": paper} if note else None,
        "variant_note": note,
    }
    response = await client.patch(f"/v1/scores/{source_id}", json=changes, headers=_as(SUBMITTER))
    assert response.status_code == 200, response.text


@pytest.mark.parametrize(("before", "after"), [(None, "Vote"), ("Vote", None)])
async def test_regrade_uses_the_note_from_its_locked_source(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, before: str | None, after: str | None
) -> None:
    from uuid import UUID

    from scoreboard.routes import scores
    from scoreboard.scores.schemas import ScoreSubmission

    source_id = await _submit_source(client)
    fields = ("authors", "authors_metadata", "paper_url", "paper_metadata", "variant_note")
    if before is not None:
        await _patch_source_credit(client, source_id, before)
    read_source = scores._regrade_source

    async def patch_after_lookup(selected: UUID, submission: ScoreSubmission) -> Score:
        source = await read_source(selected, submission)
        await _patch_source_credit(client, source_id, after)
        return source

    monkeypatch.setattr(scores, "_regrade_source", patch_after_lookup)
    result = await _post_regrade(client, source_id)

    assert result.status_code == 201, result.text
    assert result.json().get("variant_note") == after
    assert result.json().get("paper_url") == ("https://example.test/paper" if after else None)
    source = await Score.get(id=source_id)
    expected = {field: getattr(source, field) for field in fields}
    copy = await Score.get(id=result.json()["id"])
    assert copy.variant_note == after
    assert {field: getattr(copy, field) for field in fields} == expected
    # Later edits still belong to the named score alone.
    await _patch_source_credit(client, source_id, before)
    unchanged = await Score.get(id=copy.id)
    assert {field: getattr(unchanged, field) for field in fields} == expected


async def test_regrade_can_retry_when_another_owner_withdraws_after_the_insert_conflict(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tortoise.exceptions import IntegrityError

    from scoreboard.scores.schemas import ScoreSubmission
    from scoreboard.scores.store import ScoreStore
    from tests.unit.scores.test_regrade_route import NEW_REVISION, OUTSIDER, _as, _payload

    source_id = await _submit_source(client)
    other = await client.post(
        "/v1/scores",
        json=_payload(benchmark_revision=NEW_REVISION, score=0.75, frozen_copy_id=None),
        headers=_as(OUTSIDER),
    )
    assert other.status_code == 201, other.text
    insert = ScoreStore._insert_regrade

    async def withdraw_after_clash(
        store: ScoreStore, submission: ScoreSubmission, kwargs: dict[str, object]
    ) -> Score | None:
        try:
            return await insert(store, submission, kwargs)
        except IntegrityError:
            await _withdraw_score(client, other.json()["id"], OUTSIDER)
            raise

    monkeypatch.setattr(ScoreStore, "_insert_regrade", withdraw_after_clash)
    result = await _post_regrade(client, source_id)

    # The SDK treats an uncoded 409 as retryable. A coded withdrawal would stop it.
    assert result.status_code == 409, result.text
    assert isinstance(result.json()["detail"], str)
    retry = await _post_regrade(client, source_id)
    assert retry.status_code == 201, retry.text
    assert retry.json()["regraded_from"] == source_id
    assert (await Score.get(id=retry.json()["id"])).submitted_by == SUBMITTER
