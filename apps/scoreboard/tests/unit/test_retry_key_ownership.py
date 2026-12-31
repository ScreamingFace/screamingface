"""A retry key counts only when it leads to the caller's own score on the same board.

FEATURE: OME-1728 — owner withdrawal. Spec: docs/spec/2026-12-14-owner-submission-management.md.
STORY: as a participant whose client reuses a retry key someone else used first, my submission is
stored as mine; it is neither replaced by their score nor refused because they withdrew theirs.

INVARIANT: a key leading anywhere else is ignored, and it stays bound to its first score.
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient

from scoreboard.scores.models import Benchmark, IdempotencyKey, Score
from scoreboard.scores.store import ScoreStore
from tests.unit import test_score_metadata_patch
from tests.unit.test_score_metadata_patch import ALICE, BOB, _as, _payload

client = test_score_metadata_patch.client
cloudflare_app = test_score_metadata_patch.cloudflare_app
pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("enable_owner_withdrawal")]

KEY = "shared-key"


def _with_key(owner: str) -> dict[str, str]:
    return {**_as(owner), "Idempotency-Key": KEY}


async def _bind(http: AsyncClient, owner: str, **overrides: Any) -> str:
    response = await http.post("/v1/scores", json=_payload(**overrides), headers=_with_key(owner))
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def _key_target() -> str:
    return str((await (await IdempotencyKey.get(key=KEY)).score).id)


@pytest.mark.parametrize("withdrawn", [False, True])
async def test_another_submitters_key_is_ignored(client: AsyncClient, withdrawn: bool) -> None:
    bobs = await _bind(client, BOB, spec_id="bobs-spec")
    if withdrawn:
        response = await client.request(
            "DELETE", f"/v1/scores/{bobs}", json={"confirmed": True}, headers=_as(BOB)
        )
        assert response.status_code == 204

    alices = await client.post("/v1/scores", json=_payload(), headers=_with_key(ALICE))

    assert alices.status_code == 201, alices.text
    assert (await Score.get(id=alices.json()["id"])).submitted_by == ALICE
    assert await _key_target() == bobs


async def test_another_submitters_key_on_another_board_is_ignored(client: AsyncClient) -> None:
    await Benchmark.create(id="other", display_name="Other")
    bobs = await _bind(client, BOB, benchmark_id="other")

    alices = await client.post("/v1/scores", json=_payload(), headers=_with_key(ALICE))

    assert alices.status_code == 201, alices.text
    assert await _key_target() == bobs


async def test_the_callers_own_key_on_another_board_is_ignored(client: AsyncClient) -> None:
    await Benchmark.create(id="other", display_name="Other")
    first = await _bind(client, ALICE, benchmark_id="other")

    second = await client.post("/v1/scores", json=_payload(), headers=_with_key(ALICE))

    assert second.status_code == 201, second.text
    assert second.json()["id"] != first
    assert await _key_target() == first


async def test_the_callers_own_key_on_the_same_board_replays_the_original(
    client: AsyncClient,
) -> None:
    first = await _bind(client, ALICE)

    changed = await client.post(
        "/v1/scores", json=_payload(spec_id="changed"), headers=_with_key(ALICE)
    )

    assert changed.status_code == 200, changed.text
    assert changed.json()["id"] == first


async def test_a_key_bound_by_someone_else_during_the_insert_stays_theirs(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = ScoreStore._resolve_owned
    bobs: list[str] = []
    started: list[bool] = []

    async def bob_binds_first(store: ScoreStore, *args: Any, **kwargs: Any) -> Any:
        if not started:
            started.append(True)  # the injected submit calls this method too
            bobs.append(await _bind(client, BOB, spec_id="bobs-spec"))
        return await original(store, *args, **kwargs)

    monkeypatch.setattr(ScoreStore, "_resolve_owned", bob_binds_first)

    alices = await client.post("/v1/scores", json=_payload(), headers=_with_key(ALICE))

    assert alices.status_code == 201, alices.text
    assert (await Score.get(id=alices.json()["id"])).submitted_by == ALICE
    assert await _key_target() == bobs[0]


async def test_a_key_bound_by_the_caller_during_the_insert_replays_that_score(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = ScoreStore._resolve_owned
    firsts: list[str] = []
    started: list[bool] = []

    async def own_retry_binds_first(store: ScoreStore, *args: Any, **kwargs: Any) -> Any:
        if not started:
            started.append(True)  # the injected submit calls this method too
            firsts.append(await _bind(client, ALICE, spec_id="first"))
        return await original(store, *args, **kwargs)

    monkeypatch.setattr(ScoreStore, "_resolve_owned", own_retry_binds_first)

    second = await client.post("/v1/scores", json=_payload(), headers=_with_key(ALICE))

    assert second.status_code == 200, second.text
    assert second.json()["id"] == firsts[0]
    assert await Score.all().count() == 1


async def test_a_private_key_won_on_another_board_stays_with_its_first_score(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await Benchmark.filter(id="hle").update(visibility="private")
    await Benchmark.create(id="other", display_name="Other", visibility="private")
    resolve = ScoreStore._resolve_owned
    first_id = None

    async def first_board_wins(store: ScoreStore, *args: Any, **kwargs: Any) -> Any:
        nonlocal first_id
        # The second board saw the key free before the first board committed its binding.
        monkeypatch.setattr(ScoreStore, "_resolve_owned", resolve)
        first_id = await _bind(client, ALICE)
        return await resolve(store, *args, **kwargs)

    monkeypatch.setattr(ScoreStore, "_resolve_owned", first_board_wins)
    second_id = await _bind(client, ALICE, benchmark_id="other")
    retry = await client.post(
        "/v1/scores", json=_payload(spec_id="changed"), headers=_with_key(ALICE)
    )

    assert retry.status_code == 200, retry.text
    assert retry.json()["id"] == first_id != second_id
    assert await Score.all().count() == 2
