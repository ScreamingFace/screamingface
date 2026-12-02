"""Rule B fails closed when a board holds a run whose model calls cannot be read.

FEATURE: the SOTA flag is set once and never cleared. A run the scoreboard cannot classify
could be the strongest solo on its board, so no fusion on that board is flagged while it is
there (Opus review of #2074). STORY: as the program team, I never see a SOTA flag that a run we
could not read might have contradicted.
"""

from __future__ import annotations

import logging

import pytest

from scoreboard.crm.decisions import PROP_SOTA
from scoreboard.hubspot_sync import run_sync
from scoreboard.scores.models import Score
from tests.unit.test_hubspot_sync_job import CONFIG, DUO, NOW, SOLO, FakeSink, _board, _rows, _score

pytestmark = pytest.mark.asyncio

LOGGER = "scoreboard.hubspot_sync"


async def test_an_unreadable_top_run_withholds_the_flag(
    tortoise_db: None, caplog: pytest.LogCaptureFixture
) -> None:
    await _board()
    await _score("rival@lab.org", spec="unreadable", score=0.95)  # its url4 reads as nothing
    await _score("cy@uni.edu", spec="solo", score=0.70, calls=SOLO)
    fusion = await _score("ana@uni.edu", spec="fusion", score=0.80, calls=DUO)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        await run_sync(FakeSink(), CONFIG, now=NOW)

    assert (await _rows())[fusion.id].sota_qualified is None  # undecided, not lost
    lines = [r.getMessage() for r in caplog.records if r.name == LOGGER]
    assert lines[:2] == [
        "hubspot sync: board mmlu has 1 run(s) whose model calls cannot be read; "
        "no SOTA flag is set on it",
        # The fusion waits on its board, the unreadable run on itself.
        "hubspot sync: 2 SOTA verdict(s) wait on runs that cannot be read",
    ]


async def test_a_board_where_every_run_reads_still_flags(tortoise_db: None) -> None:
    await _board()
    await _score("cy@uni.edu", spec="solo", score=0.70, calls=SOLO)
    fusion = await _score("ana@uni.edu", spec="fusion", score=0.80, calls=DUO)

    await run_sync(FakeSink(), CONFIG, now=NOW)

    assert (await _rows())[fusion.id].sota_qualified is True


async def test_a_withheld_verdict_is_decided_once_the_unreadable_run_is_gone(
    tortoise_db: None,
) -> None:
    # Third review of #2074: the verdict used to be fixed at queue time, so the flag was lost.
    await _board()
    blocker = await _score("rival@lab.org", spec="unreadable", score=0.95)
    await _score("cy@uni.edu", spec="solo", score=0.70, calls=SOLO)
    fusion = await _score("ana@uni.edu", spec="fusion", score=0.80, calls=DUO)
    sink = FakeSink()
    await run_sync(sink, CONFIG, now=NOW)
    assert (await _rows())[fusion.id].status == "sent"

    await Score.filter(id=blocker.id).delete()
    sink.writes.clear()
    await run_sync(sink, CONFIG, now=NOW)

    row = (await _rows())[fusion.id]
    assert (row.sota_qualified, row.status) == (True, "sent")
    # Only the reopened person is written again, and their card now carries the flag.
    cards = [write[2] for write in sink.writes if write[0] in ("create_card", "update_card")]
    assert [card.get(PROP_SOTA) for card in cards] == ["true"]
