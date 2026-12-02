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
from scoreboard.crm.port import CrmError
from scoreboard.hubspot_sync import (
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_SENT,
    _due_rows,
    _mark,
    _record_verdict,
    run_sync,
)
from scoreboard.scores.models import HubSpotSyncRecord, Score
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
        "a fusion scoring at or below the best of them waits",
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

    # The parser learns to read the blocker: it was another fusion, so not a solo to beat.
    await Score.filter(id=blocker.id).update(url4_expression=_stored(DUO))
    sink.writes.clear()
    await run_sync(sink, CONFIG, now=NOW)

    rows = await _rows()
    row = rows[fusion.id]
    assert (row.sota_qualified, row.status) == (True, "sent")
    # The blocker read as a fusion beats the solo too: both reopened people get the flag.
    assert rows[blocker.id].sota_qualified is True
    cards = [write[2] for write in sink.writes if write[0] in ("create_card", "update_card")]
    assert [card.get(PROP_SOTA) for card in cards] == ["true", "true"]


@pytest.mark.parametrize(
    ("solo", "unreadable", "verdict"),
    [
        (0.90, 0.50, False),  # loses to a readable solo: decided, an unreadable run can't help
        (0.70, 0.95, None),  # beats every readable solo, but the unreadable run scores higher
        (0.70, 0.80, None),  # a tie with the unreadable run is not a safe win
        (0.70, 0.50, True),  # the unreadable run scores lower: it can't be the solo it loses to
    ],
)
async def test_only_an_unreadable_run_that_could_beat_the_fusion_holds_the_verdict(
    tortoise_db: None, solo: float, unreadable: float, verdict: bool | None
) -> None:
    # Fourth review of #2074: any unreadable run used to hold every verdict on its board, and a
    # losing fusion held that way could later be flagged.
    await _board()
    await _score("rival@lab.org", spec="unreadable", score=unreadable)
    await _score("cy@uni.edu", spec="solo", score=solo, calls=SOLO)
    fusion = await _score("ana@uni.edu", spec="fusion", score=0.80, calls=DUO)

    await run_sync(FakeSink(), CONFIG, now=NOW)

    assert (await _rows())[fusion.id].sota_qualified is verdict


async def test_a_recheck_leaves_a_failed_rows_backoff_alone(tortoise_db: None) -> None:
    await _board()
    blocker = await _score("rival@lab.org", spec="unreadable", score=0.95)
    await _score("cy@uni.edu", spec="solo", score=0.70, calls=SOLO)
    fusion = await _score("ana@uni.edu", spec="fusion", score=0.80, calls=DUO)
    sink = FakeSink()
    sink.fail_for["ana@uni.edu"] = CrmError(503)
    await run_sync(sink, CONFIG, now=NOW)
    failed = (await _rows())[fusion.id]
    assert (failed.status, failed.sota_qualified) == ("failed", None)

    await Score.filter(id=blocker.id).update(url4_expression=_stored(DUO))
    sink.writes.clear()
    await run_sync(sink, CONFIG, now=NOW)  # still inside the backoff window

    row = (await _rows())[fusion.id]
    assert (row.sota_qualified, row.status, row.next_attempt_at) == (
        True,
        "failed",
        failed.next_attempt_at,
    )
    # The failed person waits out the backoff: nothing is written for them yet.
    for_ana = [
        write
        for write in sink.writes
        if write[2] == "ana@uni.edu"
        or (isinstance(write[2], dict) and write[2].get("dealname") == "ana@uni.edu")
    ]
    assert for_ana == []


async def test_a_run_marks_only_the_rows_and_verdicts_it_read(tortoise_db: None) -> None:
    # Fourth review of #2074: an overlapping run that decides a verdict after this run read it
    # must not see that row marked sent by this run, which never wrote the flag.
    await _board()
    first = await _score("ana@uni.edu", spec="r1", calls=SOLO)
    second = await _score("ana@uni.edu", spec="r2", calls=DUO)
    await HubSpotSyncRecord.create(score_id=first.id, status=STATUS_PENDING, sota_qualified=False)
    await HubSpotSyncRecord.create(score_id=second.id, status=STATUS_PENDING, sota_qualified=None)
    due = await _due_rows(None, "ana@uni.edu")

    await HubSpotSyncRecord.filter(score_id=second.id).update(sota_qualified=True)
    late = await _score("ana@uni.edu", spec="r3", calls=SOLO)
    await HubSpotSyncRecord.create(score_id=late.id, status=STATUS_PENDING, sota_qualified=False)
    await _mark(None, due, status=STATUS_SENT, reason=None, now=NOW)

    rows = await _rows()
    assert [rows[s.id].status for s in (first, second, late)] == ["sent", "pending", "pending"]


async def test_a_zero_score_from_an_unreadable_run_still_holds_a_tying_fusion(
    tortoise_db: None,
) -> None:
    # #2074 review, 2026-12-02: `best or -inf` read a 0.0 as missing, so a fusion that only tied
    # an unreadable run at 0 was flagged.
    await _board()
    await _score("rival@lab.org", spec="unreadable", score=0.0)
    await _score("cy@uni.edu", spec="solo", score=-0.5, calls=SOLO)
    fusion = await _score("ana@uni.edu", spec="fusion", score=0.0, calls=DUO)

    await run_sync(FakeSink(), CONFIG, now=NOW)

    assert (await _rows())[fusion.id].sota_qualified is None


async def test_an_unreadable_run_that_could_be_the_only_solo_holds_the_verdict(
    tortoise_db: None,
) -> None:
    # #2074 review, 2026-12-02: with no readable solo the verdict was recorded False, so when the
    # rival later read as solo (a parser upgrade), the fusion that beat it never got its flag.
    await _board()
    rival = await _score("rival@lab.org", spec="unreadable", score=0.7)
    fusion = await _score("ana@uni.edu", spec="fusion", score=0.8, calls=DUO)
    sink = FakeSink()
    await run_sync(sink, CONFIG, now=NOW)
    assert (await _rows())[fusion.id].sota_qualified is None

    await Score.filter(id=rival.id).update(url4_expression=_stored(SOLO))
    sink.writes.clear()
    await run_sync(sink, CONFIG, now=NOW)

    assert (await _rows())[fusion.id].sota_qualified is True
    cards = [write[2] for write in sink.writes if write[0] in ("create_card", "update_card")]
    assert [card.get(PROP_SOTA) for card in cards] == ["true"]


@pytest.mark.parametrize(
    ("status_now", "verdict", "stored"),
    [
        (STATUS_SENT, True, (True, STATUS_PENDING)),  # marked sent meanwhile: queued again
        (STATUS_PENDING, True, (True, STATUS_PENDING)),
        (STATUS_FAILED, True, (True, STATUS_FAILED)),  # backoff kept
        (STATUS_SENT, False, (False, STATUS_SENT)),
    ],
)
async def test_a_verdict_is_stored_against_the_rows_current_status(
    tortoise_db: None, status_now: str, verdict: bool, stored: tuple[bool, str]
) -> None:
    # #2074 review, 2026-12-02: the re-check used the status it had read earlier; a row another
    # run marked sent in between got True without its flag ever being written.
    await _board()
    score = await _score("ana@uni.edu", spec="fusion", calls=DUO)
    row = await HubSpotSyncRecord.create(score_id=score.id, status=status_now, sota_qualified=None)

    await _record_verdict(None, row.id, verdict)

    after = (await _rows())[score.id]
    assert (after.sota_qualified, after.status) == stored


async def test_a_blocker_deleted_before_it_could_be_read_closes_the_verdict(
    tortoise_db: None,
) -> None:
    # Whether the fusion beat it when it was queued can never be known: no flag (fail closed).
    await _board()
    blocker = await _score("rival@lab.org", spec="unreadable", score=0.95)
    await _score("cy@uni.edu", spec="solo", score=0.70, calls=SOLO)
    fusion = await _score("ana@uni.edu", spec="fusion", score=0.80, calls=DUO)
    await run_sync(FakeSink(), CONFIG, now=NOW)

    await Score.filter(id=blocker.id).delete()
    await run_sync(FakeSink(), CONFIG, now=NOW)

    assert (await _rows())[fusion.id].sota_qualified is False


async def test_a_waiting_verdict_is_decided_against_the_board_it_was_queued_on(
    tortoise_db: None,
) -> None:
    # #2074 review, 2026-12-02: a fusion at 0.8 whose only rival (0.9) could not be read did not
    # qualify either way. A solo at 0.5 submitted later, then the rival read as a fusion, made
    # the re-check award the old entry a lasting flag.
    await _board()
    rival = await _score("rival@lab.org", spec="unreadable", score=0.9)
    fusion = await _score("ana@uni.edu", spec="fusion", score=0.8, calls=DUO)
    await run_sync(FakeSink(), CONFIG, now=NOW)
    assert (await _rows())[fusion.id].sota_qualified is False  # either way it did not qualify

    later = await _score("late@lab.org", spec="late-solo", score=0.5, calls=SOLO)
    await Score.filter(id=rival.id).update(url4_expression=_stored(DUO))
    await run_sync(FakeSink(), CONFIG, now=NOW)

    rows = await _rows()
    assert (rows[fusion.id].sota_qualified, rows[later.id].sota_qualified) == (False, False)


async def test_a_later_solo_cannot_take_back_a_waiting_win(tortoise_db: None) -> None:
    # The mirror case: the only rival (0.7) could not be read; once it reads as a solo, the fusion
    # (0.8) beat it when queued. A stronger solo submitted afterwards must not change that.
    await _board()
    rival = await _score("rival@lab.org", spec="unreadable", score=0.7)
    fusion = await _score("ana@uni.edu", spec="fusion", score=0.8, calls=DUO)
    await run_sync(FakeSink(), CONFIG, now=NOW)
    assert (await _rows())[fusion.id].sota_qualified is None

    await _score("late@lab.org", spec="late-solo", score=0.85, calls=SOLO)
    await Score.filter(id=rival.id).update(url4_expression=_stored(SOLO))
    await run_sync(FakeSink(), CONFIG, now=NOW)

    assert (await _rows())[fusion.id].sota_qualified is True
