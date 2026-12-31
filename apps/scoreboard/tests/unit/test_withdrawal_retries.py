"""Owner withdrawal and submission retries through the authenticated scores API."""

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import AsyncClient
from tortoise.exceptions import OperationalError
from tortoise.transactions import in_transaction

from scoreboard.routes.scores import STORE_UNAVAILABLE_DETAIL
from scoreboard.scores.models import Benchmark, IdempotencyKey, Score
from tests.unit import test_score_metadata_patch
from tests.unit.test_score_metadata_patch import ALICE, BOB, _as, _payload, _submit

client = test_score_metadata_patch.client
cloudflare_app = test_score_metadata_patch.cloudflare_app

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("enable_owner_withdrawal")]


async def _withdraw(http: AsyncClient, score_id: str) -> None:
    response = await http.request(
        "DELETE", f"/v1/scores/{score_id}", headers=_as(ALICE), json={"confirmed": True}
    )
    assert response.status_code == 204


async def test_rejected_retry_leaves_fresh_key_available(client: AsyncClient) -> None:
    headers = {**_as(ALICE), "Idempotency-Key": "old"}
    original = await client.post("/v1/scores", json=_payload(), headers=headers)
    await _withdraw(client, original.json()["id"])
    fresh = {**_as(ALICE), "Idempotency-Key": "new"}
    rejected = await client.post("/v1/scores", json=_payload(), headers=fresh)
    assert rejected.status_code == 410
    assert not await IdempotencyKey.exists(key="new")
    other = _payload(spec_id="another")
    assert (await client.post("/v1/scores", json=other, headers=headers)).status_code == 410
    assert (await client.post("/v1/scores", json=other, headers=fresh)).status_code == 201


@pytest.mark.parametrize(("before", "after"), [("private", "public"), ("public", "private")])
async def test_same_owner_retry_remains_withdrawn_after_visibility_change(
    client: AsyncClient, before: str, after: str
) -> None:
    await Benchmark.filter(id="hle").update(visibility=before)
    headers = {**_as(ALICE), "Idempotency-Key": "retry"}
    original = await client.post("/v1/scores", json=_payload(), headers=headers)
    await _withdraw(client, original.json()["id"])
    await Benchmark.filter(id="hle").update(visibility=after)
    rejected = await client.post("/v1/scores", json=_payload(), headers=headers)
    assert rejected.status_code == 410
    assert await Score.all().count() == 1
    # Another participant can run this recipe; the owner can submit a different result.
    assert (await client.post("/v1/scores", json=_payload(), headers=_as(BOB))).status_code == 201
    other = _payload(score=0.5, correct_questions=2)
    assert (await client.post("/v1/scores", json=other, headers=_as(ALICE))).status_code == 201


async def test_withdrawal_returns_store_unavailable(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    score_id = await _submit(client)

    def unavailable(*args: Any, **kwargs: Any) -> None:
        raise OperationalError("connection lost")

    monkeypatch.setattr(Score, "filter", unavailable)
    response = await client.request(
        "DELETE", f"/v1/scores/{score_id}", headers=_as(ALICE), json={"confirmed": True}
    )
    assert response.status_code == 503
    assert response.json() == {"detail": STORE_UNAVAILABLE_DETAIL}


@pytest.mark.parametrize(("flipped", "legacy"), [(False, False), (True, False), (True, True)])
async def test_retry_waits_for_inflight_withdrawal_without_consuming_its_key(
    client: AsyncClient, tortoise_database_url: str, flipped: bool, legacy: bool
) -> None:
    if not tortoise_database_url.startswith("postgres"):
        pytest.skip("requires PostgreSQL row locks")
    score_id = await _submit(client)
    if legacy:
        await Score.filter(id=score_id).update(content_hash=None)
    if flipped:
        await Benchmark.filter(id="hle").update(visibility="private")
    locked = asyncio.Event()

    async def hold_withdrawal_until_retry_waits() -> None:
        async with in_transaction() as connection:
            await (
                Score.filter(id=score_id)
                .using_db(connection)
                .update(withdrawn_at=datetime.now(UTC))
            )
            locked.set()
            # Prove the retry reached the database and waited on this withdrawal.
            query = """
                SELECT 1 FROM pg_locks
                WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid))
            """
            async with asyncio.timeout(10):
                while not await connection.execute_query_dict(query):
                    await asyncio.sleep(0.01)

    async with asyncio.TaskGroup() as group:
        group.create_task(hold_withdrawal_until_retry_waits())
        await locked.wait()
        fresh = {**_as(ALICE), "Idempotency-Key": "fresh"}
        response = await client.post("/v1/scores", json=_payload(), headers=fresh)
    assert response.status_code == 410
    assert await IdempotencyKey.all().count() == 0
    assert await Score.all().count() == 1


@pytest.mark.parametrize(("visibility", "expected"), [("public", 403), ("private", 404)])
async def test_non_owner_withdrawal_of_a_row_with_unreadable_cost_preserves_privacy(
    client: AsyncClient, tortoise_database_url: str, visibility: str, expected: int
) -> None:
    if not tortoise_database_url.startswith("sqlite"):
        pytest.skip("only SQLite can store undecodable amounts")
    await Benchmark.filter(id="hle").update(visibility=visibility)
    score_id = await _submit(client)
    async with in_transaction() as connection:
        await connection.execute_query(
            "UPDATE scores SET cache_saved_cost_usd = ? WHERE id = ?", ["not-a-number", score_id]
        )

    result = await client.request(
        "DELETE", f"/v1/scores/{score_id}", headers=_as(BOB), json={"confirmed": True}
    )

    assert result.status_code == expected, result.text
    assert await Score.exists(id=score_id, withdrawn_at__isnull=True)


async def test_deadlocked_withdrawal_returns_private_503_and_can_be_retried(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from asyncpg import DeadlockDetectedError

    from scoreboard.routes.dependencies import PRIVATE_CACHE_HEADERS

    score_id = await _submit(client)

    def deadlock(*args: Any, **kwargs: Any) -> None:
        raise DeadlockDetectedError("deadlock detected")

    with monkeypatch.context() as patch:
        patch.setattr(Score, "filter", deadlock)
        response = await client.request(
            "DELETE", f"/v1/scores/{score_id}", headers=_as(ALICE), json={"confirmed": True}
        )

    assert response.status_code == 503
    assert response.json() == {"detail": STORE_UNAVAILABLE_DETAIL}
    for name, value in PRIVATE_CACHE_HEADERS.items():
        assert response.headers[name] == value
    assert await Score.exists(id=score_id, withdrawn_at__isnull=True)

    await _withdraw(client, score_id)
    assert await Score.exists(id=score_id, withdrawn_at__isnull=False)
