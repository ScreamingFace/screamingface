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
