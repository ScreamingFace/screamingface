"""One retry key acknowledges its winning score, including races with a content replay."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from tortoise import Tortoise
from tortoise.transactions import in_transaction

from scoreboard.scores.models import Benchmark, IdempotencyKey, Score
from scoreboard.scores.store import ScoreStore
from tests.unit import test_score_metadata_patch
from tests.unit.test_owner_management_review import _wait_for_waiter
from tests.unit.test_score_metadata_patch import ALICE, BOB, _as, _payload, _submit

client = test_score_metadata_patch.client
cloudflare_app = test_score_metadata_patch.cloudflare_app
pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("enable_owner_withdrawal")]

PAPER = "https://example.test/attempted-change"


def _key(owner: str) -> dict[str, str]:
    return {**_as(owner), "Idempotency-Key": "race"}


async def _winner(http: AsyncClient) -> str:
    posted = await http.post("/v1/scores", json=_payload(benchmark_id="other"), headers=_key(BOB))
    assert posted.status_code == 201, posted.text
    return posted.json()["id"]


@pytest.mark.parametrize("kind", ["public", "private", "withdrawn"])
async def test_key_bound_after_content_lookup_goes_through_normal_replay_access(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    candidate = await _submit(client)
    await Benchmark.create(id="other", display_name="Other")
    winner_id = None
    original = ScoreStore._confirm_replayable_with_key

    async def concurrent_winner(store: ScoreStore, *args: Any, **kwargs: Any) -> Any:
        nonlocal winner_id
        if winner_id is None:
            winner_id = await _winner(client)
            if kind == "withdrawn":
                response = await client.request(
                    "DELETE", f"/v1/scores/{winner_id}", json={"confirmed": True}, headers=_as(BOB)
                )
                assert response.status_code == 204
            if kind == "private":
                await Benchmark.filter(id="other").update(visibility="private")
        return await original(store, *args, **kwargs)

    monkeypatch.setattr(ScoreStore, "_confirm_replayable_with_key", concurrent_winner)
    replay = await client.post("/v1/scores", json=_payload(paper_url=PAPER), headers=_key(ALICE))
    # A key won by another submitter is ignored (owner decision, 2026-12-24): the caller's own
    # content match replays, whatever became of the winner.
    assert replay.status_code == 200 and replay.json()["id"] == candidate, replay.text
    # Only the caller's own content match may be edited.
    assert (await Score.get(id=candidate)).paper_url == PAPER
    assert (await Score.get(id=winner_id)).paper_url is None
    assert str((await (await IdempotencyKey.get(key="race")).score).id) == winner_id


@pytest.mark.parametrize("expired", [False, True])
async def test_fresh_or_expired_key_binds_to_the_successful_content_replay(
    client: AsyncClient, expired: bool
) -> None:
    candidate = await _submit(client)
    if expired:
        await Benchmark.create(id="other", display_name="Other")
        await _winner(client)
        await IdempotencyKey.filter(key="race").update(
            expires_at=datetime.now(UTC) - timedelta(seconds=1)
        )
    first = await client.post("/v1/scores", json=_payload(paper_url=PAPER), headers=_key(ALICE))
    second = await client.post(
        "/v1/scores", json=_payload(spec_id="different"), headers=_key(ALICE)
    )
    assert first.status_code == second.status_code == 200
    assert first.json()["id"] == second.json()["id"] == candidate
    assert (await Score.get(id=candidate)).paper_url == PAPER


async def test_racing_insert_on_another_board_wins_before_replay_mutates_content(
    client: AsyncClient, tortoise_database_url: str
) -> None:
    if not tortoise_database_url.startswith("postgres"):
        pytest.skip("requires independent concurrent transactions")
    candidate = await _submit(client)
    await Benchmark.create(id="other", display_name="Other")
    bound = asyncio.Event()

    async def commit_when_replay_waits_on_unique_key() -> str:
        async with in_transaction() as connection:
            winner_id = await _winner(client)
            bound.set()
            await _wait_for_waiter(connection)
            return winner_id

    async with asyncio.TaskGroup() as group:
        winner = group.create_task(commit_when_replay_waits_on_unique_key())
        await bound.wait()
        result = await client.post(
            "/v1/scores", json=_payload(paper_url=PAPER), headers=_key(ALICE)
        )
    # A key won by another submitter stays theirs, and the caller's own content match replays
    # (owner decision, 2026-12-24).
    assert result.status_code == 200 and result.json()["id"] == candidate
    assert (await Score.get(id=candidate)).paper_url == PAPER
    assert str((await (await IdempotencyKey.get(key="race")).score).id) == winner.result()


async def test_typed_legacy_revision_and_providers_do_not_need_old_metadata(
    client: AsyncClient, tortoise_database_url: str
) -> None:
    if not tortoise_database_url.startswith("sqlite"):
        pytest.skip("SQLite can contain malformed JSON text")
    original = await _submit(client, benchmark_revision="rev", ran_with_providers=["old"])
    await Score.filter(id=original).update(content_hash=None, withdrawn_at=datetime.now(UTC))
    await Tortoise.get_connection("default").execute_query("UPDATE scores SET metadata='bad json'")
    for providers, expected in [(["new"], 201), (["old"], 410)]:
        response = await client.post(
            "/v1/scores",
            headers=_as(ALICE),
            json=_payload(benchmark_revision="rev", ran_with_providers=providers),
        )
        assert response.status_code == expected


async def _delete(score_id: str) -> None:
    from uuid import UUID

    from scoreboard.delete_scores import delete_scores

    ids = [UUID(score_id)]
    selection = await delete_scores("hle", score_ids=ids, expected=1)
    await delete_scores(
        "hle", score_ids=ids, expected=1, confirmed=True, expected_sha256=selection.sha256()
    )


@pytest.mark.parametrize("withdraw", [False, True], ids=["staff-delete", "owner-withdraw"])
async def test_replacement_is_edited_only_after_reserving_its_retry_key(
    withdraw: bool, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scoreboard.routes.scores import CONCURRENT_UPDATE_DETAIL
    from tests.unit.test_withdrawal_retries import _withdraw

    first = await _submit(client, owner=ALICE)
    confirm = ScoreStore._confirm_replayable_with_key
    replacement = None

    async def replace_before_lock(store: ScoreStore, *args: Any, **kwargs: Any) -> Score | None:
        nonlocal replacement
        monkeypatch.setattr(ScoreStore, "_confirm_replayable_with_key", confirm)
        if withdraw:
            await _withdraw(client, first)
        else:
            await _delete(first)
        replacement = await _submit(client, owner=BOB)
        return await confirm(store, *args, **kwargs)

    monkeypatch.setattr(ScoreStore, "_confirm_replayable_with_key", replace_before_lock)
    headers = _key(BOB)
    body = _payload(paper_url=PAPER)
    raced = await client.post("/v1/scores", json=body, headers=headers)
    assert raced.status_code == 409, raced.text
    assert raced.json()["detail"] == CONCURRENT_UPDATE_DETAIL
    assert (await Score.get(id=replacement)).paper_url is None

    retry = await client.post("/v1/scores", json=body, headers=headers)
    changed = await client.post("/v1/scores", json=_payload(spec_id="second"), headers=headers)
    assert retry.status_code == changed.status_code == 200
    assert retry.json()["id"] == changed.json()["id"] == replacement
    assert (await Score.get(id=replacement)).paper_url == PAPER
