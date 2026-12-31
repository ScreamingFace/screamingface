"""Authenticated deployments must opt in before a submitter can withdraw a run."""

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from scoreboard.scores.models import Score
from tests.unit import test_score_metadata_patch
from tests.unit.test_score_metadata_patch import ALICE, _as, _submit

client = test_score_metadata_patch.client
cloudflare_app = test_score_metadata_patch.cloudflare_app


@pytest.fixture(autouse=True)
def use_default_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SCOREBOARD_OWNER_WITHDRAWAL_ENABLED", raising=False)


@pytest.mark.asyncio
async def test_default_keeps_delete_unavailable_and_notes_editable(
    client: AsyncClient, cloudflare_app: FastAPI
) -> None:
    assert not cloudflare_app.state.settings.owner_withdrawal_enabled
    score_id = await _submit(client)
    url = f"/v1/scores/{score_id}"
    spec = (await client.get("/openapi.json")).json()
    assert "delete" not in spec["paths"]["/v1/scores/{score_id}"]
    response = await client.request("DELETE", url, headers=_as(ALICE), json={"confirmed": True})
    assert response.status_code == 405
    assert (await Score.get(id=score_id)).withdrawn_at is None
    note = await client.patch(url, headers=_as(ALICE), json={"variant_note": "v2"})
    assert note.status_code == 200 and note.json()["variant_note"] == "v2"
