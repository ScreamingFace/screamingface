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


@pytest.mark.asyncio
async def test_slower_replica_cannot_put_new_cost_before_models(monkeypatch, tortoise_db):
    score_id = await _seed_bare()
    _on_day(monkeypatch, 3)
    await ScoreStore().submit(_submission(models=OPEN, cost=None))
    _on_day(monkeypatch, 2)
    await ScoreStore().submit(_submission(models=OPEN, cost="1"))

    [row] = await _history()
    replay = replay_frontier([row])
    members = await ScoreStore().frontier_member_models([score_id])
    trend = compute_frontier_openness([], replay, members, pinned=True).trend
    assert [(p.at, p.open_share) for p in trend] == [(T0 + timedelta(days=2), 1.0)]
    assert row.enriched_at == row.prior_states[-1].effective_at


@pytest.mark.asyncio
async def test_restoration_cannot_predate_a_previous_enrichment(tortoise_db):
    from scoreboard.restore_cost_claims import restore_cost_claims
    from tests.unit.scores.test_old_sdk_cost import submission

    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    score, _ = await store.submit(submission())
    later = datetime.now(UTC) + timedelta(days=1)
    await Score.filter(id=score.id).update(enriched_at=later, models=OPEN, benchmark_revision=REV)
    await restore_cost_claims("demo", [score.id], expected=1, confirmed=True)
    [row] = await store.frontier_history_inputs(
        "demo", registered_revision=REV, registered_case_count=100
    )
    assert row.enriched_at == row.prior_states[-1].effective_at == later
    assert replay_frontier([row]).steps[-1] == (later, frozenset({str(score.id)}))


@pytest.mark.asyncio
async def test_regrade_inherits_stages_added_after_loading_the_source(monkeypatch, tortoise_db):
    store = ScoreStore()
    source = await Score.get(id=await _seed_bare())
    other = _submission(models=["openrouter/openai/gpt-4o"], cost="2").model_copy(
        update={"spec_id": "closed", "url4_expression": "url4://closed", "score": 0.4}
    )
    closed = (await store.submit(other)).score.id
    await Score.filter(id=closed).update(submitted_at=T0 - timedelta(days=1))
    _on_day(monkeypatch, 3)
    await store.submit(_submission(models=None, cost="1"))
    _on_day(monkeypatch, 5)
    await store.submit(_submission(models=OPEN, cost="1"))

    await store.register_benchmark(BOARD, "Draco", revision="rev2", case_count=100)
    for original, base in [
        (source, _submission(models=OPEN, cost=None)),
        (await Score.get(id=closed), other),
    ]:
        replayed = base.model_copy(
            update={
                "benchmark_revision": "rev2",
                "metadata": {"benchmark_revision": "rev2"},
                "run_cost_usd": None,
                "run_cost_status": "partial",
            }
        )
        await store.regrade(original, replayed, regraded_by="admin@example.test")

    history = await store.frontier_history_inputs(
        BOARD, registered_revision="rev2", registered_case_count=100
    )
    replay = replay_frontier(history)
    members = await store.frontier_member_models(sorted(replay.member_ids))
    trend = compute_frontier_openness([], replay, members, pinned=True).trend
    assert [(p.at, p.open_share) for p in trend] == [
        (T0 - timedelta(days=1), 0.0),
        (T0 + timedelta(days=2), None),
        (T0 + timedelta(days=4), 1.0),
    ]
    assert [(s.effective_at, s.run_cost_usd) for s in history[1].prior_states] == [
        (T0, None),
        (T0 + timedelta(days=2), Decimal("1")),
    ]


@pytest.mark.asyncio
async def test_models_first_reported_by_regrade_are_not_backdated(monkeypatch, tortoise_db):
    score_id = await _seed_bare()
    store = ScoreStore()
    _on_day(monkeypatch, 3)
    await store.submit(_submission(models=None, cost="1"))
    await store.register_benchmark(BOARD, "Draco", revision="rev2", case_count=100)
    _on_day(monkeypatch, 5)
    replayed = _submission(models=OPEN, cost=None).model_copy(
        update={"benchmark_revision": "rev2", "metadata": {"benchmark_revision": "rev2"}}
    )
    await store.regrade(await Score.get(id=score_id), replayed, regraded_by="admin@example.test")

    [row] = await store.frontier_history_inputs(
        BOARD, registered_revision="rev2", registered_case_count=100
    )
    replay = replay_frontier([row])
    members = await store.frontier_member_models([row.source_id])
    trend = compute_frontier_openness([], replay, members, pinned=True).trend
    assert [(p.at, p.open_share) for p in trend] == [(T0 + timedelta(days=4), 1.0)]
    assert replay.steps[1] == (T0 + timedelta(days=2), frozenset({row.source_id}))
    [original] = await _history()
    assert len(original.prior_states) == 1
    assert original.enriched_at == T0 + timedelta(days=2)


@pytest.mark.asyncio
async def test_regrade_reads_current_and_prior_cost_after_source_lock(
    tortoise_db, tortoise_database_url
):
    import asyncio

    from tortoise import Tortoise

    from tests.unit.test_restore_cost_claims_postgres import _lock_score, _wait_until_blocked

    observer = Tortoise.get_connection("default")
    if observer.capabilities.dialect != "postgres":
        pytest.skip("requires PostgreSQL row locks")
    source = await Score.get(id=await _seed_bare())
    store = ScoreStore()
    await store.register_benchmark(BOARD, "Draco", revision="rev2", case_count=100)
    replayed = _submission(models=None, cost=None).model_copy(update={"benchmark_revision": "rev2"})
    changed_at = T0 + timedelta(days=2)
    async with asyncio.TaskGroup() as tasks:
        # WHY: hold only the source row. A board lock alone cannot serialize these reads.
        async with _lock_score(tortoise_database_url, source.id) as writer:
            tasks.create_task(store.regrade(source, replayed, regraded_by="admin@example.test"))
            await _wait_until_blocked(observer, writer.get_server_pid())
            await writer.execute(
                "INSERT INTO frontier_states (score_id, valid_from, had_models) "
                "VALUES ($1, $2, false)",
                source.id,
                T0,
            )
            await writer.execute(
                "UPDATE scores SET run_cost_status='complete', run_cost_usd=1, enriched_at=$2 "
                "WHERE id=$1",
                source.id,
                changed_at,
            )

    [row] = await store.frontier_history_inputs(
        BOARD, registered_revision="rev2", registered_case_count=100
    )
    assert row.run_cost_usd == Decimal("1")
    assert row.effective_at == changed_at
    [prior] = row.prior_states
    assert prior.effective_at == T0
    assert prior.run_cost_usd is None
