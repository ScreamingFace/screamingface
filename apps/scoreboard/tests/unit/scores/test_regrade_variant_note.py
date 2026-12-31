"""A re-grade carries the run's variant note onto the ranked board.

FEATURE: OME-1728 — variant note. Spec: docs/spec/2026-12-14-owner-submission-management.md.
STORY: as a submitter whose noted run is re-graded onto a new revision, the note still appears
beside the ranked name.

INVARIANT: a re-grade is the same run, so it keeps the run's note, as it keeps credit and paper.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient, Response

from scoreboard.scores.models import Score
from tests.unit.scores.test_regrade_route import (
    _post_regrade,
    _submit_source,
    client,
    cloudflare_app,
)

__all__ = ["client", "cloudflare_app"]

pytestmark = pytest.mark.asyncio


async def test_a_regrade_keeps_the_runs_variant_note(client: AsyncClient) -> None:
    source_id = await _submit_source(client)
    await Score.filter(id=source_id).update(variant_note="Majority vote")

    copy: Response = await _post_regrade(client, source_id)

    assert copy.status_code == 201, copy.text
    assert (await Score.get(id=copy.json()["id"])).variant_note == "Majority vote"


async def test_a_regrade_of_a_run_without_a_note_has_none(client: AsyncClient) -> None:
    source_id = await _submit_source(client)

    copy: Response = await _post_regrade(client, source_id)

    assert copy.status_code == 201, copy.text
    assert (await Score.get(id=copy.json()["id"])).variant_note is None
