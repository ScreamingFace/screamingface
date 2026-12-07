"""A pending SOTA decision retains classifications learned by earlier retries (#2074)."""

from __future__ import annotations

import pytest

from scoreboard.crm.decisions import PROP_SOTA
from scoreboard.hubspot_sync import run_sync
from scoreboard.scores.models import Score
from tests.unit.test_hubspot_sync_job import (
    CONFIG,
    DUO,
    NOW,
    SOLO,
    FakeSink,
    _board,
    _rows,
    _score,
    _stored,
)

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize(
    ("first_calls", "first_score", "known_solo"),
    [(DUO, 0.90, True), (SOLO, 0.70, False)],
    ids=["learned-fusion", "learned-only-solo"],
)
async def test_a_retry_remembers_a_classified_rival_after_its_deletion(
    tortoise_db: None, first_calls: list[str], first_score: float, known_solo: bool
) -> None:
    """A third sync uses evidence learned by the second, even after the source row is gone."""
    await _board()
    first = await _score("rival@lab.org", spec="first-unknown", score=first_score)
    last = await _score("other@lab.org", spec="last-unknown", score=0.85)
    if known_solo:
        await _score("solo@lab.org", spec="solo", score=0.70, calls=SOLO)
    fusion = await _score("person@example.org", spec="fusion", score=0.80, calls=DUO)
    sink = FakeSink()
    await run_sync(sink, CONFIG, now=NOW)
    assert (await _rows())[fusion.id].sota_qualified is None

    await Score.filter(id=first.id).update(url4_expression=_stored(first_calls))
    await run_sync(sink, CONFIG, now=NOW)
    assert (await _rows())[fusion.id].sota_qualified is None

    await Score.filter(id=first.id).delete()
    await Score.filter(id=last.id).update(url4_expression=_stored(DUO))
    sink.writes.clear()
    await run_sync(sink, CONFIG, now=NOW)

    row = (await _rows())[fusion.id]
    assert (row.sota_qualified, row.status, row.sota_snapshot) == (True, "sent", None)
    assert any(
        isinstance(properties, dict) and properties.get(PROP_SOTA) == "true"
        for _, _, properties in sink.writes
    )


async def test_a_retry_keeps_the_candidates_known_shape(tortoise_db: None) -> None:
    """A later unreadable expression cannot undo an already established fusion classification."""
    await _board()
    last = await _score("rival@lab.org", spec="unknown", score=0.90)
    await _score("solo@lab.org", spec="solo", score=0.70, calls=SOLO)
    fusion = await _score("person@example.org", spec="fusion", score=0.80, calls=DUO)
    await run_sync(FakeSink(), CONFIG, now=NOW)
    assert (await _rows())[fusion.id].sota_qualified is None

    await Score.filter(id=fusion.id).update(url4_expression="url4://unreadable")
    await Score.filter(id=last.id).update(url4_expression=_stored(DUO))
    await run_sync(FakeSink(), CONFIG, now=NOW)

    assert (await _rows())[fusion.id].sota_qualified is True


async def test_a_dry_run_rolls_back_learned_snapshot_progress(tortoise_db: None) -> None:
    """The new checkpoint remains part of the existing dry-run rollback transaction."""
    await _board()
    first = await _score("rival@lab.org", spec="first-unknown", score=0.90)
    await _score("other@lab.org", spec="last-unknown", score=0.85)
    await _score("solo@lab.org", spec="solo", score=0.70, calls=SOLO)
    fusion = await _score("person@example.org", spec="fusion", score=0.80, calls=DUO)
    sink = FakeSink()
    await run_sync(sink, CONFIG, now=NOW)
    before = (await _rows())[fusion.id].sota_snapshot
    await Score.filter(id=first.id).update(url4_expression=_stored(DUO))
    sink.writes.clear()

    await run_sync(sink, CONFIG, now=NOW, dry_run=True)

    assert (await _rows())[fusion.id].sota_snapshot == before
    assert sink.writes == []
    await run_sync(sink, CONFIG, now=NOW)
    assert str(first.id) not in (await _rows())[fusion.id].sota_snapshot["unknown"]
