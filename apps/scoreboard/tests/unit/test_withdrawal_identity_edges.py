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

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("enable_owner_withdrawal")]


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


@pytest.mark.parametrize("retry_author", [ALICE, BOB])
async def test_a_replay_resolved_before_the_owner_withdraws_is_gone(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, retry_author: str
) -> None:
    """Even unchanged credit takes the locked update path when the retry supplies authors."""
    created = await client.post("/v1/scores", json=_payload(authors=[ALICE]), headers=_as(ALICE))
    assert created.status_code == 201, created.text
    score_id = created.json()["id"]
    resolve = ScoreStore._resolve_owned

    async def withdraw_after_lookup(self: ScoreStore, *args: Any, **kwargs: Any) -> Any:
        match = await resolve(self, *args, **kwargs)
        await _withdraw(client, score_id)
        return match

    monkeypatch.setattr(ScoreStore, "_resolve_owned", withdraw_after_lookup)
    retry = await client.post(
        "/v1/scores", json=_payload(authors=[retry_author]), headers=_as(ALICE)
    )

    assert retry.status_code == 410, retry.text
    row = await Score.get(id=score_id)
    assert row.content_hash is None and row.released_content_hash is not None
    assert row.authors == [ALICE]


async def test_a_released_hash_cannot_authorize_an_edit_to_a_different_active_result(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = await client.post("/v1/scores", json=_payload(authors=[ALICE]), headers=_as(ALICE))
    assert created.status_code == 201, created.text
    score_id = created.json()["id"]
    resolve = ScoreStore._resolve_owned

    async def change_identity(self: ScoreStore, *args: Any, **kwargs: Any) -> Any:
        match = await resolve(self, *args, **kwargs)
        row, _ = match
        assert row is not None
        await Score.filter(id=score_id).update(
            content_hash="f" * 64, released_content_hash=row.content_hash
        )
        return match

    monkeypatch.setattr(ScoreStore, "_resolve_owned", change_identity)
    retry = await client.post("/v1/scores", json=_payload(authors=[BOB]), headers=_as(ALICE))

    assert retry.status_code == 409, retry.text
    assert (await Score.get(id=score_id)).authors == [ALICE]


async def test_the_owner_can_withdraw_a_run_with_an_unreadable_saving(
    client: AsyncClient, tortoise_database_url: str
) -> None:
    if not tortoise_database_url.startswith("sqlite"):
        pytest.skip("only SQLite can store undecodable amounts")
    created = await client.post("/v1/scores", json=_payload(), headers=_as(ALICE))
    assert created.status_code == 201, created.text
    score_id = created.json()["id"]
    digest = (await Score.get(id=score_id)).content_hash
    # WHY: a legacy SQLite row may contain text that the API would reject today.
    async with in_transaction() as connection:
        await connection.execute_query(
            "UPDATE scores SET cache_saved_cost_usd = ? WHERE id = ?", ["not-a-number", score_id]
        )

    await _withdraw(client, score_id)

    row = await Score.filter(id=score_id).only("withdrawn_at", "released_content_hash").get()
    assert row.withdrawn_at is not None
    assert row.released_content_hash == digest


@pytest.mark.parametrize(("caller", "expected"), [(ALICE, 410), (BOB, 201)])
async def test_key_to_withdrawn_run_never_requires_decoding_its_cost(
    client: AsyncClient, tortoise_database_url: str, caller: str, expected: int
) -> None:
    if not tortoise_database_url.startswith("sqlite"):
        pytest.skip("only SQLite can store undecodable amounts")
    key = {"Idempotency-Key": "legacy"}
    created = await client.post("/v1/scores", json=_payload(), headers={**_as(ALICE), **key})
    assert created.status_code == 201, created.text
    score_id = created.json()["id"]
    async with in_transaction() as connection:
        await connection.execute_query(
            "UPDATE scores SET cache_saved_cost_usd = ? WHERE id = ?", ["not-a-number", score_id]
        )
    await _withdraw(client, score_id)

    result = await client.post("/v1/scores", json=_payload(), headers={**_as(caller), **key})

    assert result.status_code == expected, result.text
    assert await ScoreStore().get_by_idempotency_key("legacy") is None


async def test_a_replay_lost_to_withdrawal_leaves_the_key_for_the_callers_insert(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await client.post("/v1/scores", json=_payload(), headers=_as(ALICE))
    assert first.status_code == 201, first.text
    resolve = ScoreStore._resolve_owned

    async def withdraw_after_lookup(self: ScoreStore, *args: Any, **kwargs: Any) -> Any:
        match = await resolve(self, *args, **kwargs)
        monkeypatch.setattr(ScoreStore, "_resolve_owned", resolve)
        await _withdraw(client, first.json()["id"])
        return match

    monkeypatch.setattr(ScoreStore, "_resolve_owned", withdraw_after_lookup)
    key = {"Idempotency-Key": "fresh"}
    bob = {**_as(BOB), **key}
    created = await client.post("/v1/scores", json=_payload(), headers=bob)
    assert created.status_code == 201, created.text
    changed = _payload(spec_id="another")
    retry = await client.post("/v1/scores", json=changed, headers=bob)
    alice = await client.post("/v1/scores", json=changed, headers={**_as(ALICE), **key})

    assert retry.status_code == 200, retry.text
    assert retry.json()["id"] == created.json()["id"]
    assert alice.status_code == 201, alice.text


@pytest.mark.parametrize("captured", [False, True])
async def test_owner_withdrawal_between_insert_conflict_and_second_lookup_is_gone(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, captured: bool
) -> None:
    payload = _sdk_payload()
    if captured:
        payload.update(
            capture_status="complete",
            frozen_copy_id="0192a1b2-c3d4-4e5f-8a9b-0c1d2e3f4a5b",
            case_digest="a" * 64,
        )
    created = await client.post("/v1/scores", json=payload, headers=_as(ALICE))
    assert created.status_code == 201, created.text
    resolve = ScoreStore._resolve_owned
    calls = 0

    async def withdraw_after_conflict(self: ScoreStore, *args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            # The first read ran before the winning insert committed.
            return None, None
        await _withdraw(client, created.json()["id"])
        return await resolve(self, *args, **kwargs)

    monkeypatch.setattr(ScoreStore, "_resolve_owned", withdraw_after_conflict)
    retry = await client.post("/v1/scores", json=payload, headers=_as(ALICE))

    assert retry.status_code == 410, retry.text
    assert await Score.filter(withdrawn_at__isnull=True).count() == 0


@pytest.mark.parametrize("captured", [False, True])
async def test_competing_withdrawal_after_insert_conflict_allows_retry_unless_copy_claimed(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, captured: bool
) -> None:
    payload = _sdk_payload()
    if captured:
        payload.update(
            capture_status="complete",
            frozen_copy_id="0192a1b2-c3d4-4e5f-8a9b-0c1d2e3f4a5b",
            case_digest="a" * 64,
        )
    created = await client.post("/v1/scores", json=payload, headers=_as(ALICE))
    assert created.status_code == 201, created.text
    resolve = ScoreStore._resolve_owned
    calls = 0

    async def withdraw_after_conflict(self: ScoreStore, *args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            return None, None
        monkeypatch.setattr(ScoreStore, "_resolve_owned", resolve)
        await _withdraw(client, created.json()["id"])
        return await resolve(self, *args, **kwargs)

    monkeypatch.setattr(ScoreStore, "_resolve_owned", withdraw_after_conflict)
    result = await client.post("/v1/scores", json=payload, headers=_as(BOB))

    if captured:
        assert result.status_code == 422, result.text
        assert result.json()["detail"]["code"] == "frozen_copy_claimed"
    else:
        assert result.status_code == 409, result.text
        retry = await client.post("/v1/scores", json=payload, headers=_as(BOB))
        assert retry.status_code == 201, retry.text
        assert (await Score.get(id=retry.json()["id"])).submitted_by == BOB


@pytest.mark.parametrize("column", ["metadata", "ran_with_providers"])
@pytest.mark.parametrize("withdrawn", [False, True])
async def test_unreadable_legacy_identity_blocks_only_a_possible_withdrawn_retry(
    client: AsyncClient, tortoise_database_url: str, column: str, withdrawn: bool
) -> None:
    if not tortoise_database_url.startswith("sqlite"):
        pytest.skip("SQLite can contain malformed JSON text")
    created = await client.post("/v1/scores", json=_payload(), headers=_as(ALICE))
    assert created.status_code == 201, created.text
    score_id = created.json()["id"]
    await Score.filter(id=score_id).update(content_hash=None, benchmark_revision=None)
    async with in_transaction() as connection:
        await connection.execute_query(
            f"UPDATE scores SET {column} = ? WHERE id = ?", ["bad json", score_id]
        )
    if withdrawn:
        await _withdraw(client, score_id)

    retry = await client.post("/v1/scores", json=_payload(), headers=_as(ALICE))

    assert retry.status_code == (410 if withdrawn else 201), retry.text
    if withdrawn:
        other = await client.post("/v1/scores", json=_payload(), headers=_as(BOB))
        assert other.status_code == 201, other.text


async def test_an_earlier_withdrawal_does_not_explain_an_unrelated_insert_failure(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tortoise.exceptions import IntegrityError

    created = await client.post("/v1/scores", json=_sdk_payload(), headers=_as(ALICE))
    assert created.status_code == 201, created.text
    await _withdraw(client, created.json()["id"])

    async def fail_insert(**kwargs: Any) -> None:
        raise IntegrityError("unrelated constraint")

    monkeypatch.setattr(Score, "create", fail_insert)
    result = await client.post("/v1/scores", json=_sdk_payload(), headers=_as(BOB))

    assert result.status_code == 503, result.text
