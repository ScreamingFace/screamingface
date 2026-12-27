"""An operator restores only explicitly reviewed, still-demoted claims (OME-1442)."""

from decimal import Decimal
from uuid import uuid4

import pytest

from scoreboard.restore_cost_claims import RestorationRefused, restore_cost_claims
from scoreboard.scores.models import Score
from scoreboard.scores.store import ScoreStore
from tests.unit.scores.test_old_sdk_cost import submission


@pytest.mark.asyncio
async def test_restore_dry_run_then_confirm(tortoise_db: None) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    score, _ = await store.submit(submission())
    preview = await restore_cost_claims("demo", [score.id], expected=1)
    assert not preview.restored
    assert preview.rows[0]["run_cost_usd"] == "0.000000"
    assert (await Score.get(id=score.id)).run_cost_status == "partial"
    result = await restore_cost_claims("demo", [score.id], expected=1, confirmed=True)
    assert result.restored
    row = await Score.get(id=score.id)
    assert row.run_cost_status == "complete"
    assert row.run_cost_usd == Decimal("0")
    assert row.cache_saved_cost_usd == Decimal("2")
    assert row.cache_saved_cost_archive_usd == Decimal("3")
    assert row.claimed_run_cost_usd is None
    assert row.claimed_cache_saved_cost_usd is None
    assert row.claimed_cache_saved_cost_archive_usd is None
    assert row.enriched_at is not None
    assert (await store.leaderboard("demo"))[0].run_cost_usd == Decimal("5")
    with pytest.raises(RestorationRefused):
        await restore_cost_claims("demo", [score.id], expected=1, confirmed=True)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "corruption",
    [
        {"claimed_run_cost_usd": None},
        {"run_cost_status": "complete"},
        {"run_cost_usd": Decimal("1")},
        {"cache_saved_cost_usd": Decimal("1")},
        {"claimed_run_cost_usd": Decimal("-1")},
        {"claimed_cache_saved_cost_archive_usd": Decimal("-2")},
    ],
)
async def test_invalid_claim_refuses_entire_selection(tortoise_db: None, corruption: dict) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    first, _ = await store.submit(submission())
    second, _ = await store.submit(submission().model_copy(update={"spec_id": "other"}))
    await Score.filter(id=second.id).update(**corruption)
    with pytest.raises(RestorationRefused):
        await restore_cost_claims("demo", [first.id, second.id], expected=2, confirmed=True)
    assert (await Score.get(id=first.id)).run_cost_status == "partial"


@pytest.mark.asyncio
async def test_exact_selection_required(tortoise_db: None) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    score, _ = await store.submit(submission())
    for board, ids, expected in (
        ("demo", [score.id, score.id], 2),
        ("demo", [score.id], 2),
        ("demo", [score.id, uuid4()], 2),
        ("other", [score.id], 1),
        ("demo", [], 0),
    ):
        with pytest.raises(RestorationRefused):
            await restore_cost_claims(board, ids, expected=expected, confirmed=True)
    assert (await Score.get(id=score.id)).run_cost_status == "partial"
