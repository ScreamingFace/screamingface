"""Cross-layer regressions for owner management, retained records and staff backups."""

import asyncio
import json
from datetime import datetime
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from tortoise import BaseDBAsyncClient, Tortoise
from tortoise.transactions import in_transaction

from scoreboard.delete_scores import delete_scores
from scoreboard.export_private_submissions import collect_submissions, format_jsonl_bytes
from scoreboard.purge_private_benchmark import PurgeRefused, export_sha256, purge_private_benchmark
from scoreboard.scores.models import Benchmark, IdempotencyKey, Score, ScoreMetadataEvent
from scoreboard.scores.schemas import ScoreSchema
from scoreboard.scores.store import _score_to_schema
from tests.unit import test_score_metadata_patch
from tests.unit.test_score_metadata_patch import ALICE, _as, _payload, _submit
from tests.unit.test_withdrawal_retries import _withdraw

client = test_score_metadata_patch.client
cloudflare_app = test_score_metadata_patch.cloudflare_app
pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("enable_owner_withdrawal")]


def _digest_mismatch(actual: str, expected: str) -> str:
    """The whole refusal `purge_private_benchmark` raises when the reviewed digest is stale."""
    return (
        f"database sha256 {actual} does not match saved export sha256 {expected}; "
        "nothing was purged"
    )


async def test_unverified_replay_cannot_clear_a_verified_fusion_note(
    client: AsyncClient, cloudflare_app: FastAPI
) -> None:
    fusion = {"candidate_kind": "fusion"}
    score_id = await _submit(client, metadata=fusion)
    patched = await client.patch(
        f"/v1/scores/{score_id}", headers=_as(ALICE), json={"variant_note": "Vote"}
    )
    assert patched.status_code == 200
    cloudflare_app.state.settings = cloudflare_app.state.settings.model_copy(
        update={"auth_mode": "disabled"}
    )
    # The existing row remains replayable when its saved note is unaffected.
    repeat = await client.post("/v1/scores", json=_payload(submitted_by=ALICE, metadata=fusion))
    assert repeat.status_code == 200 and repeat.json()["id"] == score_id
    changed = _payload(
        submitted_by=ALICE, metadata={"candidate_kind": "model"}, authors=["x@example.com"]
    )
    response = await client.post("/v1/scores", json=changed, headers={"Idempotency-Key": "new-key"})
    # A replay never writes the note, so it needs no verified sign-in (owner decision, 2026-12-24).
    assert response.status_code == 200
    row = await Score.get(id=score_id)
    assert row.variant_note == "Vote" and row.metadata == {"candidate_kind": "model"}
    assert row.authors == ["x@example.com"]
    # The note's PATCH, then the replay's authors correction; neither event changes the note.
    events = await ScoreMetadataEvent.filter(score_id=score_id).order_by("edited_at", "id")
    assert [event.new_variant_note for event in events] == ["Vote", "Vote"]
    assert await IdempotencyKey.exists(key="new-key")
    cloudflare_app.state.settings = cloudflare_app.state.settings.model_copy(
        update={"auth_mode": "cloudflare_headers"}
    )
    allowed = await client.post("/v1/scores", json=changed, headers=_as(ALICE))
    assert allowed.status_code == 200 and (await Score.get(id=score_id)).variant_note == "Vote"


@pytest.mark.parametrize("legacy_null_hash", [False, True])
async def test_unrelated_active_row_with_malformed_json_does_not_block_insert(
    client: AsyncClient, tortoise_database_url: str, legacy_null_hash: bool
) -> None:
    if not tortoise_database_url.startswith("sqlite"):
        pytest.skip("SQLite can contain malformed JSON text")
    score_id = await _submit(client, ran_with_providers=["old-provider"])
    if legacy_null_hash:
        await Score.filter(id=score_id).update(content_hash=None)
    await Tortoise.get_connection("default").execute_query(
        "UPDATE scores SET ran_with_providers = 'bad json', metadata = 'bad json'"
    )
    response = await client.post(
        "/v1/scores", json=_payload(ran_with_providers=["new-provider"]), headers=_as(ALICE)
    )
    assert response.status_code == 201


async def test_withdrawal_changes_staff_backup_and_invalidates_reviewed_digest(
    client: AsyncClient,
) -> None:
    score_id = await _submit(client)
    original = await collect_submissions("hle")
    active = format_jsonl_bytes(original)
    assert active == format_jsonl_bytes([_score_to_schema(await Score.get(id=score_id))])
    assert "withdrawn_at" not in json.loads(active)
    await _withdraw(client, score_id)
    current = await collect_submissions("hle")
    exported = json.loads(format_jsonl_bytes(current))
    assert (
        datetime.fromisoformat(exported.pop("withdrawn_at"))
        == (await Score.get(id=score_id)).withdrawn_at
    )
    assert exported == json.loads(active)
    assert "withdrawn_at" not in ScoreSchema.model_fields
    public_backup = await delete_scores(
        "hle", score_ids=[UUID(score_id)], expected=1, confirmed=False
    )
    assert public_backup.backup() == format_jsonl_bytes(current)
    await Benchmark.filter(id="hle").update(visibility="private")
    with pytest.raises(PurgeRefused) as refused:
        await purge_private_benchmark("hle", export_sha256(original), confirmed=True)
    assert str(refused.value) == _digest_mismatch(export_sha256(current), export_sha256(original))
    assert await Score.exists(id=score_id)
    await purge_private_benchmark("hle", export_sha256(current), confirmed=True)
    assert not await Benchmark.exists(id="hle")


async def _wait_for_waiter(connection: BaseDBAsyncClient) -> None:
    query = """
        SELECT 1 FROM pg_locks
        WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid))
    """
    async with asyncio.timeout(10):
        while not await connection.execute_query_dict(query):
            await asyncio.sleep(0.01)


async def test_unverified_replay_rechecks_note_after_waiting_for_its_row(
    client: AsyncClient, cloudflare_app: FastAPI, tortoise_database_url: str
) -> None:
    if not tortoise_database_url.startswith("postgres"):
        pytest.skip("requires PostgreSQL row locks")
    fusion = {"candidate_kind": "fusion"}
    score_id = await _submit(client, metadata=fusion)
    writing_note = asyncio.Event()

    async def hold_note_until_replay_waits() -> None:
        async with in_transaction() as connection:
            await Score.filter(id=score_id).using_db(connection).update(variant_note="Vote")
            writing_note.set()
            await _wait_for_waiter(connection)

    cloudflare_app.state.settings = cloudflare_app.state.settings.model_copy(
        update={"auth_mode": "disabled"}
    )
    async with asyncio.TaskGroup() as group:
        group.create_task(hold_note_until_replay_waits())
        await writing_note.wait()
        response = await client.post(
            "/v1/scores", json=_payload(submitted_by=ALICE, metadata={"candidate_kind": "model"})
        )
        # The replay waits for the note's writer, then keeps the note (owner decision, 2026-12-24).
        assert response.status_code == 200
    row = await Score.get(id=score_id)
    assert row.variant_note == "Vote" and row.metadata == {"candidate_kind": "model"}


async def test_staff_purge_waits_for_inflight_withdrawal_before_certifying_digest(
    client: AsyncClient, tortoise_database_url: str
) -> None:
    if not tortoise_database_url.startswith("postgres"):
        pytest.skip("requires PostgreSQL row locks")
    score_id = await _submit(client)
    await Benchmark.filter(id="hle").update(visibility="private")
    digest = export_sha256(await collect_submissions("hle"))
    withdrawing = asyncio.Event()

    async def hold_withdrawal_until_purge_waits() -> None:
        async with in_transaction() as connection:
            await _withdraw(client, score_id)
            withdrawing.set()
            await _wait_for_waiter(connection)

    async with asyncio.TaskGroup() as group:
        group.create_task(hold_withdrawal_until_purge_waits())
        await withdrawing.wait()
        with pytest.raises(PurgeRefused) as refused:
            await purge_private_benchmark("hle", digest, confirmed=True)
    actual = export_sha256(await collect_submissions("hle"))
    assert str(refused.value) == _digest_mismatch(actual, digest)
    assert (await Score.get(id=score_id)).withdrawn_at is not None
