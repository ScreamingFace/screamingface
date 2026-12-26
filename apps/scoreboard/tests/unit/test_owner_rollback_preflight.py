"""The rollback preflight reports every stored condition independently."""

from datetime import UTC, datetime

import pytest

from scoreboard import check_rollback_safety
from scoreboard.scores.models import Score, ScoreMetadataEvent
from scoreboard.scores.store import ScoreStore
from tests.unit.test_check_rollback_safety import (
    _register,
    _run_against_the_test_database,
    _submission,
)

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("with_other_conditions", [False, True])
async def test_stored_note_requires_compatible_replay_writers(
    tortoise_db: None, monkeypatch: pytest.MonkeyPatch, with_other_conditions: bool
) -> None:
    store = ScoreStore()
    await _register(store, "board", "private" if with_other_conditions else "public")
    result = await store.submit(_submission("board", "spec"), identity_verified=True)
    await Score.filter(id=result.score.id).update(
        variant_note="owner's unpublished text",
        withdrawn_at=datetime.now(UTC) if with_other_conditions else None,
    )
    found = await check_rollback_safety.stored_conditions()
    expected = (1, 1, 1) if with_other_conditions else (0, 0, 1)
    assert (len(found.boards), found.withdrawn, found.notes) == expected
    verdict, code = await _run_against_the_test_database(monkeypatch)
    assert code == 1
    # Built from the counts alone, so the verdict cannot carry the note's text.
    assert verdict == check_rollback_safety.format_verdict(
        found.boards,
        running_version=check_rollback_safety.running_version(),
        withdrawn=found.withdrawn,
        notes=found.notes,
    )


async def test_a_cleared_note_in_the_edit_history_is_still_counted(
    tortoise_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ScoreStore()
    await _register(store, "board", "public")
    result = await store.submit(_submission("board", "spec"), identity_verified=True)
    await ScoreMetadataEvent.create(
        score_id=result.score.id, edited_by="alice", source="patch", old_variant_note="Vote"
    )

    found = await check_rollback_safety.stored_conditions()

    assert (len(found.boards), found.withdrawn, found.notes) == (0, 0, 1)
    _, code = await _run_against_the_test_database(monkeypatch)
    assert code == 1


async def test_the_override_reports_the_notes_it_will_drop(
    tortoise_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An allowed downgrade names the notes it drops instead of saying none were found."""
    store = ScoreStore()
    await _register(store, "board", "public")
    result = await store.submit(_submission("board", "spec"), identity_verified=True)
    await Score.filter(id=result.score.id).update(variant_note="Vote")
    monkeypatch.setenv(check_rollback_safety.NOTES_OVERRIDE, "1")

    found = await check_rollback_safety.stored_conditions()
    verdict, code = await _run_against_the_test_database(monkeypatch)

    assert (found.notes, found.notes_dropped, code) == (0, 1, 0)
    assert verdict.splitlines() == [
        "SAFE: no private boards or withdrawn submissions were found.",
        "1 stored variant note(s) will be dropped: SCOREBOARD_0030_DROP_VARIANT_NOTES=1 is set.",
    ]


async def test_notes_are_counted_once_per_run(
    tortoise_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A noted run with several edits is one run with a note, not one note per edit."""
    store = ScoreStore()
    await _register(store, "board", "public")
    result = await store.submit(_submission("board", "spec"), identity_verified=True)
    await Score.filter(id=result.score.id).update(variant_note="Vote")
    for _ in range(3):
        await ScoreMetadataEvent.create(
            score_id=result.score.id,
            edited_by="alice",
            source="patch",
            old_variant_note="Vote",
            new_variant_note="Vote",
        )

    assert (await check_rollback_safety.stored_conditions()).notes == 1


async def test_a_refused_verdict_still_names_the_notes_it_will_drop(
    tortoise_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ScoreStore()
    await _register(store, "board", "private")
    result = await store.submit(_submission("board", "spec"), identity_verified=True)
    await Score.filter(id=result.score.id).update(variant_note="Vote")
    monkeypatch.setenv(check_rollback_safety.NOTES_OVERRIDE, "1")

    verdict, code = await _run_against_the_test_database(monkeypatch)

    assert code == 1
    assert (
        "1 stored variant note(s) will be dropped: SCOREBOARD_0030_DROP_VARIANT_NOTES=1 is set."
        in verdict.splitlines()
    )
