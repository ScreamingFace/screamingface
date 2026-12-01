"""Rule B fails closed when a board holds a run whose model calls cannot be read.

FEATURE: the SOTA flag is set once and never cleared. A run the scoreboard cannot classify
could be the strongest solo on its board, so no fusion on that board is flagged while it is
there (Opus review of #2074). STORY: as the program team, I never see a SOTA flag that a run we
could not read might have contradicted.
"""

from __future__ import annotations

import logging

import pytest

from scoreboard.hubspot_sync import run_sync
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

    assert (await _rows())[fusion.id].sota_qualified is False
    assert [r.getMessage() for r in caplog.records if r.name == LOGGER][:1] == [
        "hubspot sync: board mmlu has 1 run(s) whose model calls cannot be read; "
        "no SOTA flag is set on it",
    ]


async def test_a_board_where_every_run_reads_still_flags(tortoise_db: None) -> None:
    await _board()
    await _score("cy@uni.edu", spec="solo", score=0.70, calls=SOLO)
    fusion = await _score("ana@uni.edu", spec="fusion", score=0.80, calls=DUO)

    await run_sync(FakeSink(), CONFIG, now=NOW)

    assert (await _rows())[fusion.id].sota_qualified is True
