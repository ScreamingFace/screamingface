"""Regression cases for handling old SDK claims (OME-1442)."""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from tortoise import Tortoise

from scoreboard.restore_cost_claims import RestorationRefused, _build_parser, restore_cost_claims
from scoreboard.scores.models import Score
from scoreboard.scores.store import ScoreStore
from tests.unit.scores.test_old_sdk_cost import submission


@pytest.mark.asyncio
async def test_regrade_does_not_backdate_restored_cost(tortoise_db: None) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo", revision="new")
    original, _ = await store.submit(submission().model_copy(update={"benchmark_revision": "old"}))
    submitted = datetime(2025, 1, 1, tzinfo=UTC)
    await Score.filter(id=original.id).update(submitted_at=submitted)
    await restore_cost_claims("demo", [original.id], expected=1, confirmed=True)
    source = await Score.get(id=original.id)
    await store.regrade(
        source,
        submission("0.1.2").model_copy(update={"benchmark_revision": "new"}),
        regraded_by="operator@example.test",
    )
    (row,) = await store.frontier_history_inputs(
        "demo", registered_revision="new", registered_case_count=None
    )
    assert row.run_cost_usd == Decimal("5")
    assert row.submitted_at == submitted
    assert row.effective_at == source.enriched_at


@pytest.mark.parametrize("flag", ["--y", "--ye"])
def test_restore_requires_literal_confirmation(flag: str) -> None:
    args = ["--benchmark", "demo", "--id", str(uuid4()), "--expect", "1"]
    with pytest.raises(SystemExit) as exc:
        _build_parser().parse_args([*args, flag])
    assert exc.value.code == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["-0.0000001", "0.0000001", "not-a-number"])
async def test_restore_refuses_corrupt_sqlite_claim_before_rounding(
    tortoise_db: None, bad: str
) -> None:
    connection = Tortoise.get_connection("default")
    if connection.capabilities.dialect != "sqlite":
        pytest.skip("SQLite stores decimal fields as text")
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    score, _ = await store.submit(submission())
    await connection.execute_query(
        "UPDATE scores SET claimed_cache_saved_cost_usd = ? WHERE id = ?", [bad, str(score.id)]
    )
    with pytest.raises(RestorationRefused):
        await restore_cost_claims("demo", [score.id], expected=1, confirmed=True)
    assert await Score.filter(id=score.id, run_cost_status="partial").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "version,status",
    [
        ("x" * 65, "partial"),
        ("\x00", "partial"),
        ("\ud800", "partial"),
        ("0.1.2+" + "a" * 64, "complete"),
    ],
)
async def test_unstorable_sdk_version_is_omitted_after_cost_classification(
    tortoise_db: None, version: str, status: str
) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    score, _ = await store.submit(submission(version))
    assert score.client_version is None
    assert score.run_cost_status == status


@pytest.mark.asyncio
async def test_oversized_numeric_sdk_version_cannot_publish_on_replay(tortoise_db: None) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    original, _ = await store.submit(submission("invalid"))
    replay, created = await store.submit(submission("1" * 4301))
    assert not created
    assert replay.id == original.id
    assert replay.client_version == "invalid"
    assert replay.run_cost_status == "partial"
    assert (await Score.get(id=original.id)).claimed_run_cost_usd == Decimal("0")


@pytest.mark.asyncio
async def test_regrade_cannot_make_a_corrupt_sqlite_claim_restorable(tortoise_db: None) -> None:
    connection = Tortoise.get_connection("default")
    if connection.capabilities.dialect != "sqlite":
        pytest.skip("SQLite stores decimal fields as text")
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo", revision="new")
    original, _ = await store.submit(submission().model_copy(update={"benchmark_revision": "old"}))
    await connection.execute_query(
        "UPDATE scores SET claimed_run_cost_usd = ? WHERE id = ?", ["0.0000001", str(original.id)]
    )
    with pytest.raises(RestorationRefused):
        await restore_cost_claims("demo", [original.id], expected=1, confirmed=True)
    result = await store.regrade(
        await Score.get(id=original.id),
        submission().model_copy(update={"benchmark_revision": "new"}),
        regraded_by="operator@example.test",
    )
    assert result is not None
    with pytest.raises(RestorationRefused):
        await restore_cost_claims("demo", [result.id], expected=1, confirmed=True)
    row = await Score.get(id=result.id)
    assert row.run_cost_status == "partial"
    assert row.claimed_run_cost_usd is None
    assert row.claimed_cache_saved_cost_usd is None
    assert row.claimed_cache_saved_cost_archive_usd is None
