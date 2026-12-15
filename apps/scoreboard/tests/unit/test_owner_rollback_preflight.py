"""The rollback preflight reports every stored condition independently."""

from datetime import UTC, datetime

import pytest

from scoreboard.scores.models import Score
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
    verdict, code = await _run_against_the_test_database(monkeypatch)
    assert code == 1
    assert "1 stored variant note" in verdict
    assert "owner's unpublished text" not in verdict
    assert "SAFE" not in verdict
    if with_other_conditions:
        assert "1 private benchmark" in verdict
        assert "1 withdrawn submission" in verdict
        assert "cloudflare_headers" in verdict
