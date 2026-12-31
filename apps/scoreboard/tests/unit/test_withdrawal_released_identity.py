"""A withdrawal releases the run's recipe identity, so others may publish the same result.

FEATURE: OME-1728 — owner withdrawal. Spec: docs/spec/2026-12-14-owner-submission-management.md.
STORY: as a participant who reproduced a result its first owner withdrew, I can publish mine.

INVARIANT: the owner's own retry of a withdrawn run still answers 410, on either visibility.
WHY a separate column: the stored providers are derived from the routes, the hash uses the wire
value, so the hash cannot be recomputed from the row. Withdrawal moves it aside instead.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from scoreboard.scores.models import Benchmark, Score
from tests.unit import test_score_metadata_patch
from tests.unit.test_score_metadata_patch import ALICE, BOB, _as, _payload

client = test_score_metadata_patch.client
cloudflare_app = test_score_metadata_patch.cloudflare_app

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("enable_owner_withdrawal")]


async def _submit_and_withdraw(http: AsyncClient, visibility: str = "public") -> Score:
    await Benchmark.filter(id="hle").update(visibility=visibility)
    created = await http.post("/v1/scores", json=_payload(), headers=_as(ALICE))
    assert created.status_code == 201, created.text
    hash_before = (await Score.get(id=created.json()["id"])).content_hash
    withdrawn = await http.request(
        "DELETE", f"/v1/scores/{created.json()['id']}", headers=_as(ALICE), json={"confirmed": True}
    )
    assert withdrawn.status_code == 204, withdrawn.text
    row = await Score.get(id=created.json()["id"])
    assert (row.content_hash, row.released_content_hash) == (None, hash_before)
    return row


async def test_another_submitter_may_publish_the_withdrawn_result(client: AsyncClient) -> None:
    withdrawn = await _submit_and_withdraw(client)

    response = await client.post("/v1/scores", json=_payload(), headers=_as(BOB))

    assert response.status_code == 201, response.text
    stored = await Score.get(id=response.json()["id"])
    assert (stored.submitted_by, stored.content_hash) == (BOB, withdrawn.released_content_hash)


@pytest.mark.parametrize("visibility", ["public", "private"])
async def test_the_owners_retry_of_a_released_run_is_still_gone(
    client: AsyncClient, visibility: str
) -> None:
    await _submit_and_withdraw(client, visibility)

    response = await client.post("/v1/scores", json=_payload(), headers=_as(ALICE))

    assert response.status_code == 410, response.text
    assert await Score.all().count() == 1


@pytest.mark.parametrize(("before", "after"), [("public", "private"), ("private", "public")])
async def test_the_owners_retry_is_gone_after_the_board_changes_visibility(
    client: AsyncClient, before: str, after: str
) -> None:
    await _submit_and_withdraw(client, before)
    await Benchmark.filter(id="hle").update(visibility=after)

    response = await client.post("/v1/scores", json=_payload(), headers=_as(ALICE))

    assert response.status_code == 410, response.text


async def test_the_owners_retry_replays_the_other_submitters_score(client: AsyncClient) -> None:
    """Once someone else holds the public recipe, the owner's retry is the usual public replay."""
    await _submit_and_withdraw(client)
    bob = await client.post("/v1/scores", json=_payload(), headers=_as(BOB))
    assert bob.status_code == 201, bob.text

    retry = await client.post("/v1/scores", json=_payload(), headers=_as(ALICE))

    assert retry.status_code == 200, retry.text
    assert retry.json()["id"] == bob.json()["id"]
    assert await Score.filter(submitted_by=ALICE, withdrawn_at__isnull=True).count() == 0


async def test_a_repeated_withdrawal_keeps_the_released_identity(client: AsyncClient) -> None:
    row = await _submit_and_withdraw(client)

    again = await client.request(
        "DELETE", f"/v1/scores/{row.id}", headers=_as(ALICE), json={"confirmed": True}
    )

    assert again.status_code == 204
    reread = await Score.get(id=row.id)
    assert (reread.content_hash, reread.released_content_hash) == (
        None,
        row.released_content_hash,
    )


async def test_the_owners_retry_is_gone_when_stored_providers_differ_from_the_wire(
    client: AsyncClient,
) -> None:
    # WHY: the row stores providers derived from `models` ("anthropic"); the hash reads the wire
    # list ("openrouter"). A check that compares stored fields would let this retry through.
    routed = _payload(ran_with_providers=["openrouter"], models=["anthropic/claude-x"])
    created = await client.post("/v1/scores", json=routed, headers=_as(ALICE))
    assert created.status_code == 201, created.text
    assert (await Score.get(id=created.json()["id"])).ran_with_providers == ["anthropic"]
    withdrawn = await client.request(
        "DELETE", f"/v1/scores/{created.json()['id']}", headers=_as(ALICE), json={"confirmed": True}
    )
    assert withdrawn.status_code == 204, withdrawn.text

    retry = await client.post("/v1/scores", json=routed, headers=_as(ALICE))

    assert retry.status_code == 410, retry.text
    assert await Score.all().count() == 1
