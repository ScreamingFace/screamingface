"""An overlapping sync run must not invent a failure or retry for rows it did not mark."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from functools import partial

import pytest
from tortoise.queryset import UpdateQuery

from scoreboard import hubspot_sync
from scoreboard.crm.decisions import Stages, Target
from scoreboard.crm.port import CrmError, CrmSink
from scoreboard.hubspot_sync import SyncSummary, _process
from scoreboard.scores.models import HubSpotSyncRecord
from tests.unit.test_hubspot_sync_job import CONFIG, NOW, SOLO, FakeSink, _board, _score

pytestmark = pytest.mark.asyncio
LOGGER = "scoreboard.hubspot_sync"


async def _pending(spec: str) -> HubSpotSyncRecord:
    """Queue a known solo, so this test isolates failure handling from SOTA classification."""
    score = await _score("person@example.org", spec=spec, calls=SOLO)
    return await HubSpotSyncRecord.create(score_id=score.id, status="pending", sota_qualified=False)


async def _take_over(row: HubSpotSyncRecord, takeover: str) -> None:
    """Commit the other run's result without changing this run's previously read verdict."""
    rows = HubSpotSyncRecord.filter(id=row.id)
    if takeover == "sent":
        await rows.update(status="sent")
    else:
        await rows.update(sota_qualified=True)


def _take_over_before_update(
    monkeypatch: pytest.MonkeyPatch, take_over: Callable[[], Awaitable[None]]
) -> None:
    """Schedule the other run just before the real conditional failure update executes."""
    original_execute = UpdateQuery._execute

    async def execute(query: UpdateQuery) -> int:
        """Interleave a real competing write between the attempts read and conditional update."""
        if query.model is HubSpotSyncRecord and query.update_kwargs.get("status") == "failed":
            await take_over()
        return await original_execute(query)

    monkeypatch.setattr(UpdateQuery, "_execute", execute)


@pytest.mark.parametrize("when", ["before_read", "before_update"])
@pytest.mark.parametrize("takeover", ["sent", "new_verdict"])
@pytest.mark.parametrize("failure", ["error", "ambiguous_card"])
async def test_a_failure_after_takeover_does_not_claim_a_retry(
    tortoise_db: None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    when: str,
    takeover: str,
    failure: str,
) -> None:
    """Both failure paths ignore rows taken over before either database await completes."""
    await _board()
    row = await _pending("first")
    take_over = partial(_take_over, row, takeover)

    async def apply(
        sink: CrmSink, email: str, target: Target, stages: Stages, *, announce: bool = False
    ) -> str | None:
        """Finish the simulated HubSpot request after the competing run, if selected."""
        if when == "before_read":
            await take_over()
        if failure == "error":
            raise CrmError(503)
        return "ambiguous_card"

    monkeypatch.setattr(hubspot_sync, "_apply", apply)
    if when == "before_update":
        _take_over_before_update(monkeypatch, take_over)
    summary = SyncSummary()
    with caplog.at_level(logging.INFO, logger=LOGGER):
        await _process(FakeSink(), None, CONFIG, NOW, summary)

    await row.refresh_from_db()
    assert (row.status, row.sota_qualified) == (
        ("sent", False) if takeover == "sent" else ("pending", True)
    )
    assert (row.attempts, row.next_attempt_at, row.reason) == (0, None, None)
    assert summary.failed == 0
    assert [r.getMessage() for r in caplog.records if r.name == LOGGER] == []


@pytest.mark.parametrize("handled", [0, 1, 2])
async def test_failure_accounting_requires_at_least_one_remaining_row(
    tortoise_db: None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    handled: int,
) -> None:
    """Normal and partial-overlap failures retry once per person; complete takeover does not."""
    await _board()
    rows = [await _pending("first"), await _pending("second")]

    async def apply(
        sink: CrmSink, email: str, target: Target, stages: Stages, *, announce: bool = False
    ) -> str | None:
        """Another run handles some rows while this request is in flight, then it fails."""
        if handled:
            await HubSpotSyncRecord.filter(id__in=[r.id for r in rows[:handled]]).update(
                status="sent"
            )
        raise CrmError(503)

    monkeypatch.setattr(hubspot_sync, "_apply", apply)
    summary = SyncSummary()
    with caplog.at_level(logging.INFO, logger=LOGGER):
        await _process(FakeSink(), None, CONFIG, NOW, summary)

    for index, row in enumerate(rows):
        await row.refresh_from_db()
        expected = (
            ("sent", 0, None, None)
            if index < handled
            else ("failed", 1, NOW + timedelta(minutes=5), "hubspot_503")
        )
        assert (row.status, row.attempts, row.next_attempt_at, row.reason) == expected
    assert summary.failed == int(handled < len(rows))
    lines = [r.getMessage() for r in caplog.records if r.name == LOGGER]
    assert lines == (
        ["hubspot sync: one submitter failed (hubspot_503), next attempt 2026-11-20T12:05:00+00:00"]
        if handled < len(rows)
        else []
    )
