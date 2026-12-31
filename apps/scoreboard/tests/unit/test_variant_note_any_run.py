"""Any run can carry a variant note, solo or fusion, and a replay never changes it.

FEATURE: OME-1728 — owner submission management; E30 moves a solo run's old name into the note
(docs/spec/2026-12-22-e30-model-registry.md §9.2). Spec: 2026-12-14-owner-submission-management.md.
STORY: as the owner of a single-model run, I can label it, and re-running it keeps my label.

INVARIANT: the note is owner-written; only PATCH by its verified owner sets or clears it.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from scoreboard.scores.models import Score
from tests.unit import test_score_metadata_patch
from tests.unit.test_score_metadata_patch import ALICE, _as, _payload, _submit

client = test_score_metadata_patch.client
cloudflare_app = test_score_metadata_patch.cloudflare_app
pytestmark = pytest.mark.asyncio

SOLO = {"candidate_kind": "model"}


@pytest.mark.parametrize("metadata", [SOLO, None])
async def test_the_owner_sets_and_clears_a_solo_runs_note(
    client: AsyncClient, metadata: dict[str, str] | None
) -> None:
    score_id = await _submit(client, metadata=metadata)
    url = f"/v1/scores/{score_id}"

    set_note = await client.patch(url, headers=_as(ALICE), json={"variant_note": "temperature 0"})
    assert set_note.status_code == 200, set_note.text
    assert set_note.json()["variant_note"] == "temperature 0"

    cleared = await client.patch(url, headers=_as(ALICE), json={"variant_note": None})
    assert cleared.status_code == 200, cleared.text
    assert (await Score.get(id=score_id)).variant_note is None


async def test_an_unverified_replay_keeps_a_solo_runs_note(
    client: AsyncClient, cloudflare_app: FastAPI
) -> None:
    score_id = await _submit(client, metadata=SOLO)
    patched = await client.patch(
        f"/v1/scores/{score_id}", headers=_as(ALICE), json={"variant_note": "temperature 0"}
    )
    assert patched.status_code == 200, patched.text
    cloudflare_app.state.settings = cloudflare_app.state.settings.model_copy(
        update={"auth_mode": "disabled"}
    )

    replay = await client.post("/v1/scores", json=_payload(submitted_by=ALICE, metadata=SOLO))

    assert replay.status_code == 200, replay.text
    assert replay.json()["id"] == score_id
    assert (await Score.get(id=score_id)).variant_note == "temperature 0"


async def test_a_replay_that_changes_the_candidate_kind_keeps_the_note(
    client: AsyncClient,
) -> None:
    score_id = await _submit(client, metadata={"candidate_kind": "fusion"})
    patched = await client.patch(
        f"/v1/scores/{score_id}", headers=_as(ALICE), json={"variant_note": "Vote"}
    )
    assert patched.status_code == 200, patched.text

    replay = await client.post("/v1/scores", json=_payload(metadata=SOLO), headers=_as(ALICE))

    assert replay.status_code == 200, replay.text
    row = await Score.get(id=score_id)
    assert (row.variant_note, row.metadata) == ("Vote", SOLO)


async def test_spec_history_shows_the_runs_note(client: AsyncClient) -> None:
    """The spec asks for the note in run history, beside the ranked board's."""
    score_id = await _submit(client)
    patched = await client.patch(
        f"/v1/scores/{score_id}", json={"variant_note": "Majority vote"}, headers=_as(ALICE)
    )
    assert patched.status_code == 200, patched.text

    history = await client.get("/v1/leaderboard/hle/history", params={"spec_id": "spec-1"})

    assert history.status_code == 200, history.text
    assert [(row["id"], row["variant_note"]) for row in history.json()["submissions"]] == [
        (score_id, "Majority vote")
    ]


async def test_replay_returns_the_note_saved_while_it_waited_to_update_the_paper(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typing import Any

    from scoreboard.scores.store import ScoreStore

    score_id = await _submit(client)
    confirm = ScoreStore._confirm_replayable_with_key

    async def patch_after_lookup(store: ScoreStore, *args: Any, **kwargs: Any) -> Score | None:
        patched = await client.patch(
            f"/v1/scores/{score_id}", headers=_as(ALICE), json={"variant_note": "Vote"}
        )
        assert patched.status_code == 200, patched.text
        return await confirm(store, *args, **kwargs)

    monkeypatch.setattr(ScoreStore, "_confirm_replayable_with_key", patch_after_lookup)
    paper = "https://example.test/paper"
    replay = await client.post("/v1/scores", json=_payload(paper_url=paper), headers=_as(ALICE))

    assert replay.status_code == 200, replay.text
    saved = await Score.get(id=score_id)
    assert (saved.paper_url, saved.variant_note) == (paper, "Vote")
    assert replay.json()["paper_url"] == paper
    assert replay.json().get("variant_note") == saved.variant_note


async def test_unverified_history_keeps_credit_edits_but_omits_past_notes(
    client: AsyncClient, cloudflare_app: FastAPI
) -> None:
    from scoreboard.scores.models import Benchmark

    await Benchmark.filter(id="hle").update(visibility="private")
    score_id = await _submit(client)
    path = f"/v1/scores/{score_id}"
    paper = "https://example.test/paper"
    for note in ("private note", None):
        change = await client.patch(
            path, headers=_as(ALICE), json={"variant_note": note, "paper_url": paper}
        )
        assert change.status_code == 200, change.text

    await Benchmark.filter(id="hle").update(visibility="public")
    history = f"{path}/metadata-events"
    owner = await client.get(history, headers=_as(ALICE))
    assert owner.status_code == 200
    for field in ("old_variant_note", "new_variant_note"):
        assert any(event.get(field) == "private note" for event in owner.json())

    cloudflare_app.state.settings = cloudflare_app.state.settings.model_copy(
        update={"auth_mode": "disabled"}
    )
    unverified = await client.get(history, headers=_as(ALICE))
    assert unverified.status_code == 200
    assert any(event["new_paper_url"] == paper for event in unverified.json())
    for event in unverified.json():
        assert "old_variant_note" not in event and "new_variant_note" not in event
