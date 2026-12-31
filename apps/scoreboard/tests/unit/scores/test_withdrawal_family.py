"""A withdrawal takes the whole run off the board: the score, its source and every re-grade.

FEATURE: OME-1728 — owner withdrawal. Spec: docs/spec/2026-12-14-owner-submission-management.md.
STORY: as a submitter whose run was re-graded onto a new revision, withdrawing the run removes
it from the board, whichever of its scores I name.

INVARIANT: one withdrawal, one timestamp across the family; nobody else's score changes.
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient, Response

from scoreboard.scores.models import Benchmark, Score
from tests.unit.scores.test_regrade_route import (
    NEW_REVISION,
    SUBMITTER,
    _post_regrade,
    _submit_source,
    _withdraw_score,
    client,
    cloudflare_app,
)

__all__ = ["client", "cloudflare_app"]

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("enable_owner_withdrawal")]


async def _regraded(http: AsyncClient) -> tuple[str, str]:
    source_id = await _submit_source(http)
    copy: Response = await _post_regrade(http, source_id)
    assert copy.status_code == 201, copy.text
    return source_id, str(copy.json()["id"])


async def _board(http: AsyncClient) -> list[dict[str, Any]]:
    response = await http.get("/v1/leaderboard/hle")
    assert response.status_code == 200, response.text
    return list(response.json()["entries"])


async def _withdrawn_at(*score_ids: str) -> set[object]:
    return {(await Score.get(id=score_id)).withdrawn_at for score_id in score_ids}


async def test_withdrawing_the_source_takes_its_regrade_off_the_board(client: AsyncClient) -> None:
    source_id, copy_id = await _regraded(client)
    assert [(entry["benchmark_revision"], entry["score"]) for entry in await _board(client)] == [
        (NEW_REVISION, 0.75)
    ]

    await _withdraw_score(client, source_id, SUBMITTER)

    assert await _board(client) == []
    lookup = await client.get(f"/v1/public/scores/{copy_id}")
    assert lookup.status_code == 404
    stamps = await _withdrawn_at(source_id, copy_id)
    assert len(stamps) == 1 and None not in stamps


async def test_withdrawing_a_regrade_withdraws_its_source_too(client: AsyncClient) -> None:
    source_id, copy_id = await _regraded(client)

    await _withdraw_score(client, copy_id, SUBMITTER)

    stamps = await _withdrawn_at(source_id, copy_id)
    assert len(stamps) == 1 and None not in stamps
    assert (await client.get(f"/v1/public/scores/{source_id}")).status_code == 404


async def test_every_revision_of_the_run_is_withdrawn(client: AsyncClient) -> None:
    source_id, first_copy = await _regraded(client)
    await Benchmark.filter(id="hle").update(revision="rev-3")
    later: Response = await _post_regrade(client, source_id, benchmark_revision="rev-3", score=0.5)
    assert later.status_code == 201, later.text

    await _withdraw_score(client, first_copy, SUBMITTER)

    stamps = await _withdrawn_at(source_id, first_copy, str(later.json()["id"]))
    assert len(stamps) == 1 and None not in stamps


async def test_another_run_of_the_same_owner_is_untouched(client: AsyncClient) -> None:
    source_id, _ = await _regraded(client)
    other = await client.post(
        "/v1/scores",
        json={
            "benchmark_id": "hle",
            "benchmark_revision": NEW_REVISION,
            "spec_id": "spec-2",
            "url4_expression": "url4://benchmark/spec-2",
            "score": 0.25,
            "total_questions": 4,
            "ran_with_providers": ["openai"],
        },
        headers={"X-User-Email": SUBMITTER},
    )
    assert other.status_code == 201, other.text

    await _withdraw_score(client, source_id, SUBMITTER)

    assert (await Score.get(id=other.json()["id"])).withdrawn_at is None


async def test_a_repeated_withdrawal_keeps_the_first_timestamp(client: AsyncClient) -> None:
    source_id, copy_id = await _regraded(client)
    await _withdraw_score(client, source_id, SUBMITTER)
    first = await _withdrawn_at(source_id, copy_id)

    await _withdraw_score(client, copy_id, SUBMITTER)

    assert await _withdrawn_at(source_id, copy_id) == first


async def test_withdrawn_source_keeps_its_private_cost_claim(tortoise_db: None) -> None:
    from scoreboard.restore_cost_claims import RestorationRefused, restore_cost_claims
    from scoreboard.scores.store import ScoreStore
    from scoreboard.scores.withdrawal import withdraw_run
    from tests.unit.scores.test_old_sdk_cost import submission

    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo", revision="new")
    original, _ = await store.submit(submission().model_copy(update={"benchmark_revision": "old"}))
    source = await Score.get(id=original.id)
    assert await withdraw_run(source.id, "alice@example.test")
    with pytest.raises(RestorationRefused):
        await restore_cost_claims("demo", [source.id], expected=1, confirmed=True)
    result = await store.regrade(
        source,
        submission("0.1.2").model_copy(update={"benchmark_revision": "new"}),
        regraded_by="operator@example.test",
    )
    assert result is None
    retained = await Score.get(id=source.id)
    assert retained.claimed_run_cost_usd == 0
    assert retained.run_cost_usd is None
    assert retained.withdrawn_at is not None
