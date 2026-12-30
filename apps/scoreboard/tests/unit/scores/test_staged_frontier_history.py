from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from scoreboard.scores import store as store_module
from scoreboard.scores.frontier import compute_frontier_openness, replay_frontier
from scoreboard.scores.models import Score
from scoreboard.scores.store import ScoreStore
from tests.unit.scores.test_frontier_enrichment import BOARD, OPEN, REV, T0, _seed_bare, _submission


def _on_day(monkeypatch, day):
    class ReplayClock(datetime):
        @classmethod
        def now(cls, tz=UTC):
            return T0 + timedelta(days=day - 1)

    monkeypatch.setattr(store_module, "datetime", ReplayClock)


async def _history():
    return await ScoreStore().frontier_history_inputs(
        BOARD, registered_revision=REV, registered_case_count=100
    )


@pytest.mark.asyncio
async def test_models_arriving_after_cost_preserve_earlier_frontier(monkeypatch, tortoise_db):
    score_id = await _seed_bare()
    await Score.filter(id=score_id).update(run_cost_usd=Decimal("1"))
    other = _submission(models=["openrouter/openai/gpt-4o"], cost="2").model_copy(
        update={"spec_id": "closed", "url4_expression": "url4://closed", "score": 0.4}
    )
    closed = (await ScoreStore().submit(other)).score.id
    await Score.filter(id=closed).update(submitted_at=T0 - timedelta(days=1))
    _on_day(monkeypatch, 5)
    await ScoreStore().submit(_submission(models=OPEN, cost=None))

    replay = replay_frontier(await _history())
    assert replay.steps[1] == (T0, frozenset({score_id}))
    members = await ScoreStore().frontier_member_models(sorted(replay.member_ids))
    trend = compute_frontier_openness([], replay, members, pinned=True).trend
    assert [(p.at, p.open_share) for p in trend] == [
        (T0 - timedelta(days=1), 0.0),
        (T0, None),
        (T0 + timedelta(days=4), 1.0),
    ]


@pytest.mark.asyncio
async def test_status_only_repair_does_not_move_legacy_cost(monkeypatch, tortoise_db):
    score_id = await _seed_bare()
    await Score.filter(id=score_id).update(run_cost_usd=Decimal("1"))
    _on_day(monkeypatch, 5)
    await ScoreStore().submit(_submission(models=None, cost="1"))
    assert (await Score.get(id=score_id)).run_cost_status == "complete"
    assert replay_frontier(await _history()).steps == ((T0, frozenset({score_id})),)


@pytest.mark.asyncio
async def test_cost_then_models_arrive_on_separate_days(monkeypatch, tortoise_db):
    score_id = await _seed_bare()
    _on_day(monkeypatch, 3)
    await ScoreStore().submit(_submission(models=None, cost="1"))
    _on_day(monkeypatch, 5)
    await ScoreStore().submit(_submission(models=OPEN, cost="1"))
    replay = replay_frontier(await _history())
    assert replay.steps == (
        (T0, frozenset()),
        (T0 + timedelta(days=2), frozenset({score_id})),
        (T0 + timedelta(days=4), frozenset({score_id})),
    )
    members = await ScoreStore().frontier_member_models(sorted(replay.member_ids))
    trend = compute_frontier_openness([], replay, members, pinned=True).trend
    assert [(point.at, point.open_share) for point in trend] == [(T0 + timedelta(days=4), 1.0)]


@pytest.mark.asyncio
async def test_restoring_a_demoted_claim_keeps_the_unpriced_period(tortoise_db):
    from scoreboard.restore_cost_claims import restore_cost_claims
    from scoreboard.scores.models import FrontierState
    from tests.unit.scores.test_old_sdk_cost import submission

    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    score, _ = await store.submit(submission())
    await Score.filter(id=score.id).update(submitted_at=T0)
    await restore_cost_claims("demo", [score.id], expected=1)
    assert not await FrontierState.exists(score_id=score.id)
    await restore_cost_claims("demo", [score.id], expected=1, confirmed=True)
    state = await FrontierState.get(score_id=score.id)
    assert state.valid_from == T0
    assert state.cost is None
    assert (await store.leaderboard("demo"))[0].run_cost_usd == Decimal("5")
