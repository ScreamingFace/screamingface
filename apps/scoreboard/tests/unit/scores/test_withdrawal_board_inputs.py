"""A withdrawn run shapes no board figure: not the count, the Pareto inputs or the trend.

FEATURE: OME-1728 — owner withdrawal. Spec: docs/spec/2026-12-14-owner-submission-management.md.
STORY: as a submitter who withdrew a run, it no longer pushes other runs off the frontier.

INVARIANT: the three whole-board reads filter `withdrawn_at` themselves; the ranked table's filter
does not cover them.
"""

from __future__ import annotations

from typing import Any

import pytest

from scoreboard.scores.schemas import ScoreSubmission
from scoreboard.scores.store import ScoreStore
from scoreboard.scores.withdrawal import withdraw_run
from tests.unit.test_check_rollback_safety import ALICE, _register, _submission

pytestmark = pytest.mark.asyncio


REVISION = "rev-1"
SCOPE: dict[str, Any] = {"registered_revision": REVISION, "registered_case_count": None}


def _run(spec_id: str) -> ScoreSubmission:
    return _submission("board", spec_id).model_copy(update={"benchmark_revision": REVISION})


async def _board_figures(store: ScoreStore) -> tuple[int, int, int]:
    scope = SCOPE
    return (
        await store.leaderboard_count("board", **scope),
        len(await store.leaderboard_pareto_inputs("board", **scope)),
        len(await store.frontier_history_inputs("board", **scope)),
    )


async def test_a_withdrawn_run_leaves_every_board_figure(tortoise_db: None) -> None:
    store = ScoreStore()
    await _register(store, "board", "public")
    kept = await store.submit(_run("kept"), identity_verified=True)
    gone = await store.submit(_run("gone"), identity_verified=True)
    assert await _board_figures(store) == (2, 2, 2)

    assert await withdraw_run(gone.score.id, ALICE)

    assert await _board_figures(store) == (1, 1, 1)
    remaining = await store.leaderboard_pareto_inputs("board", **SCOPE)
    assert [entry.spec_id for entry in remaining] == [kept.score.spec_id]
