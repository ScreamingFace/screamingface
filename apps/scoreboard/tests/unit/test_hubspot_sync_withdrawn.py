"""The HubSpot sync skips withdrawn scores (OME-1728).

FEATURE: OME-1728 — owner withdrawal. Spec: docs/spec/2026-12-14-owner-submission-management.md.
STORY: as a submitter who withdrew a run, it does not reach the program team's card: it is not
queued, not counted in my submissions and does not move my last-active date.

INVARIANT: withdrawal is re-checked right before any HubSpot write, like a board going private.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from scoreboard.crm.decisions import PROP_COUNT
from scoreboard.hubspot_sync import run_sync
from scoreboard.scores.models import HubSpotSyncRecord, Score
from tests.unit.test_hubspot_sync_job import CONFIG, NOW, FakeSink, _board, _rows, _score

pytestmark = pytest.mark.asyncio

WITHDRAWN_AT = datetime(2026, 11, 15, 9, 0, tzinfo=UTC)


async def test_a_withdrawn_score_is_skipped_with_a_reason(tortoise_db: None) -> None:
    await _board()
    row = await _score("ana@uni.edu")
    await Score.filter(id=row.id).update(withdrawn_at=WITHDRAWN_AT)
    sink = FakeSink()

    summary = await run_sync(sink, CONFIG, now=NOW)

    assert {key: (r.status, r.reason) for key, r in (await _rows()).items()} == {
        row.id: ("skipped", "withdrawn")
    }
    assert sink.writes == []
    assert summary.waiting == 0


async def test_a_score_withdrawn_after_queueing_is_skipped_before_the_write(
    tortoise_db: None,
) -> None:
    await _board()
    row = await _score("ana@uni.edu")
    await HubSpotSyncRecord.create(score_id=row.id, status="pending")
    await Score.filter(id=row.id).update(withdrawn_at=WITHDRAWN_AT)
    sink = FakeSink()

    summary = await run_sync(sink, CONFIG, now=NOW)

    record = (await _rows())[row.id]
    assert (record.status, record.reason) == ("skipped", "withdrawn")
    assert sink.writes == []
    assert summary.skipped == 1


async def test_a_withdrawn_score_leaves_the_count_and_the_last_active_date(
    tortoise_db: None,
) -> None:
    await _board()
    kept = await _score("ana@uni.edu", spec="r1", day=3)
    withdrawn = await _score("ana@uni.edu", spec="r2", day=9)
    await HubSpotSyncRecord.create(score_id=withdrawn.id, status="sent")
    await Score.filter(id=withdrawn.id).update(withdrawn_at=WITHDRAWN_AT)
    sink = FakeSink()

    await run_sync(sink, CONFIG, now=NOW)

    assert (await _rows())[kept.id].status == "sent"
    [last_active] = [write for write in sink.writes if write[0] == "set_last_active"]
    assert last_active[2] == date(2026, 11, 3)
    [card] = [write for write in sink.writes if write[0] == "create_card"]
    assert card[2][PROP_COUNT] == "1"


async def test_without_a_sink_a_withdrawn_score_is_not_counted_as_waiting(
    tortoise_db: None,
) -> None:
    """With no HubSpot token nothing is queued, so the waiting count reads unseen scores."""
    await _board()
    await _score("ana@uni.edu")
    withdrawn = await _score("bo@uni.edu")
    await Score.filter(id=withdrawn.id).update(withdrawn_at=WITHDRAWN_AT)

    summary = await run_sync(None, CONFIG, now=NOW)

    assert summary.waiting == 1


async def test_waiting_excludes_queued_scores_withdrawn_before_sync(tortoise_db: None) -> None:
    await _board()
    active = await _score("ana@uni.edu")
    withdrawn = await _score("bo@uni.edu")
    for row in (active, withdrawn):
        await HubSpotSyncRecord.create(score_id=row.id, status="pending")
    await Score.filter(id=withdrawn.id).update(withdrawn_at=WITHDRAWN_AT)

    summary = await run_sync(None, CONFIG, now=NOW)

    assert summary.waiting == 1
