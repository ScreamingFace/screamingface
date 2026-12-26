"""Edges of a withdrawn run's identity: the SDK's payload shape, and in-flight withdrawals.

FEATURE: OME-1728 — owner withdrawal. Spec: docs/spec/2026-12-14-owner-submission-management.md.
STORY: as a submitter who withdrew one run, my next different run still publishes, and a retry
that races my withdrawal never republishes it.

INVARIANT: a withdrawn row's `content_hash` is NULL, so legacy matching must not treat it as a
pre-hash row whose correct count it can recompute.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from httpx import AsyncClient
from tortoise.transactions import in_transaction

from scoreboard.scores.models import Benchmark, Score
from scoreboard.scores.store import ScoreStore
from tests.unit import test_score_metadata_patch
from tests.unit.test_owner_management_review import _wait_for_waiter
from tests.unit.test_score_metadata_patch import ALICE, BOB, _as, _payload

client = test_score_metadata_patch.client
cloudflare_app = test_score_metadata_patch.cloudflare_app

pytestmark = pytest.mark.asyncio


def _sdk_payload(**overrides: Any) -> dict[str, Any]:
    """The shape `screamingface` submits: no `correct_questions`."""
    payload = _payload(benchmark_revision="dataset-a", **overrides)
    del payload["correct_questions"]
    return payload


async def _withdraw(http: AsyncClient, score_id: str) -> None:
    response = await http.request(
        "DELETE", f"/v1/scores/{score_id}", headers=_as(ALICE), json={"confirmed": True}
    )
    assert response.status_code == 204, response.text


@pytest.mark.parametrize("second_providers", [["b"], ["b", "a"]])
async def test_a_different_run_after_a_withdrawal_publishes(
    client: AsyncClient, second_providers: list[str]
) -> None:
    first = await client.post(
        "/v1/scores", json=_sdk_payload(ran_with_providers=["a", "b"]), headers=_as(ALICE)
    )
    assert first.status_code == 201, first.text
    await _withdraw(client, first.json()["id"])

    second = await client.post(
        "/v1/scores", json=_sdk_payload(ran_with_providers=second_providers), headers=_as(ALICE)
    )

    assert second.status_code == 201, second.text
    assert await Score.filter(withdrawn_at__isnull=True).count() == 1


async def test_the_owners_retry_without_a_correct_count_is_still_gone(client: AsyncClient) -> None:
    first = await client.post("/v1/scores", json=_sdk_payload(), headers=_as(ALICE))
    assert first.status_code == 201, first.text
    await _withdraw(client, first.json()["id"])

    retry = await client.post("/v1/scores", json=_sdk_payload(), headers=_as(ALICE))

    assert retry.status_code == 410, retry.text


async def test_a_retry_racing_the_withdrawal_after_a_board_flip_is_gone(
    client: AsyncClient, tortoise_database_url: str
) -> None:
    if not tortoise_database_url.startswith("postgres"):
        pytest.skip("requires PostgreSQL row locks")
    await Benchmark.filter(id="hle").update(visibility="private")
    created = await client.post("/v1/scores", json=_payload(), headers=_as(ALICE))
    assert created.status_code == 201, created.text
    await Benchmark.filter(id="hle").update(visibility="public")
    withdrawing = asyncio.Event()

    async def hold_withdrawal_until_retry_waits() -> None:
        async with in_transaction() as connection:
            await _withdraw(client, created.json()["id"])
            withdrawing.set()
            await _wait_for_waiter(connection)

    async with asyncio.TaskGroup() as group:
        group.create_task(hold_withdrawal_until_retry_waits())
        await withdrawing.wait()
        retry = await client.post("/v1/scores", json=_payload(), headers=_as(ALICE))

    assert retry.status_code == 410, retry.text
    assert await Score.all().count() == 1


async def test_another_submitter_racing_the_withdrawal_publishes(
    client: AsyncClient, tortoise_database_url: str
) -> None:
    """Someone else's identical result is never answered 410 for a withdrawal they did not make."""
    if not tortoise_database_url.startswith("postgres"):
        pytest.skip("requires PostgreSQL row locks")
    created = await client.post("/v1/scores", json=_payload(), headers=_as(ALICE))
    assert created.status_code == 201, created.text
    withdrawing = asyncio.Event()

    async def hold_withdrawal_until_bob_waits() -> None:
        async with in_transaction() as connection:
            await _withdraw(client, created.json()["id"])
            withdrawing.set()
            await _wait_for_waiter(connection)

    async with asyncio.TaskGroup() as group:
        group.create_task(hold_withdrawal_until_bob_waits())
        await withdrawing.wait()
        bob = await client.post("/v1/scores", json=_payload(), headers=_as(BOB))

    assert bob.status_code == 201, bob.text
    assert (await Score.get(id=bob.json()["id"])).submitted_by == BOB


async def test_a_repost_of_the_withdrawn_runs_own_copy_is_refused(client: AsyncClient) -> None:
    """The frozen copy stays with the withdrawn run as its evidence (owner decision, 2026-12-26).

    Another submitter's own re-run carries its own copy and is accepted; reposting the withdrawn
    run's copy is not.
    """
    captured = _sdk_payload(
        capture_status="complete",
        frozen_copy_id="0192a1b2-c3d4-4e5f-8a9b-0c1d2e3f4a5b",
        answer_seed=42,
        case_digest="a" * 64,
    )
    first = await client.post("/v1/scores", json=captured, headers=_as(ALICE))
    assert first.status_code == 201, first.text
    await _withdraw(client, first.json()["id"])

    repost = await client.post("/v1/scores", json=captured, headers=_as(BOB))
    rerun = await client.post(
        "/v1/scores",
        json={**captured, "frozen_copy_id": "0192a1b2-c3d4-4e5f-8a9b-0c1d2e3f4a5c"},
        headers=_as(BOB),
    )

    assert (repost.status_code, repost.json()["detail"]["code"]) == (422, "frozen_copy_claimed")
    assert rerun.status_code == 201, rerun.text
    assert (await Score.get(id=rerun.json()["id"])).submitted_by == BOB


async def test_the_withdrawal_route_documents_its_refusals(client: AsyncClient) -> None:
    spec = (await client.get("/openapi.json")).json()

    operation = spec["paths"]["/v1/scores/{score_id}"]["delete"]

    assert set(operation["responses"]) == {"204", "401", "403", "404", "422", "503"}


async def test_a_duplicate_retry_racing_the_withdrawal_is_gone(
    client: AsyncClient, tortoise_database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A retry whose first lookup missed the run (it had not committed yet) still answers 410."""
    if not tortoise_database_url.startswith("postgres"):
        pytest.skip("requires PostgreSQL row locks")
    created = await client.post("/v1/scores", json=_payload(), headers=_as(ALICE))
    assert created.status_code == 201, created.text
    resolve = ScoreStore._resolve_owned
    missed: list[bool] = []

    async def miss_the_run_once(self: ScoreStore, *args: Any, **kwargs: Any) -> Any:
        # Emulates the retry's lookup running before the first submission committed.
        if not missed:
            missed.append(True)
            return None, None
        return await resolve(self, *args, **kwargs)

    monkeypatch.setattr(ScoreStore, "_resolve_owned", miss_the_run_once)
    withdrawing = asyncio.Event()

    async def hold_withdrawal_until_retry_waits() -> None:
        async with in_transaction() as connection:
            await _withdraw(client, created.json()["id"])
            withdrawing.set()
            await _wait_for_waiter(connection)

    async with asyncio.TaskGroup() as group:
        group.create_task(hold_withdrawal_until_retry_waits())
        await withdrawing.wait()
        retry = await client.post("/v1/scores", json=_payload(), headers=_as(ALICE))

    assert retry.status_code == 410, retry.text
    assert await Score.filter(withdrawn_at__isnull=True).count() == 0
