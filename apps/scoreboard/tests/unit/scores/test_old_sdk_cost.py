"""Old SDK cost claims stay out of public costs until corrected (OME-1442)."""

from decimal import Decimal

import pytest

from scoreboard.export_private_submissions import format_jsonl_bytes
from scoreboard.scores.models import Score
from scoreboard.scores.pareto import compute_pareto_frontier_ids
from scoreboard.scores.schemas import ClientInfo, ScoreSubmission
from scoreboard.scores.store import ScoreStore, _score_to_schema


def submission(version: str | None = "0.1.1.post9", name: str = "screamingface") -> ScoreSubmission:
    return ScoreSubmission(
        benchmark_id="demo",
        spec_id="model",
        url4_expression="url4://benchmark/demo/model",
        submitted_by="alice@example.test",
        score=0.75,
        total_questions=100,
        ran_with_providers=["openrouter"],
        run_cost_status="complete",
        run_cost_usd=Decimal("0"),
        cache_saved_cost_usd=Decimal("2"),
        cache_saved_cost_archive_usd=Decimal("3"),
        client=ClientInfo(name=name, version=version),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("version", ["0.1.1", "0.1.1.post9", "0.1.2rc1", "", "nonsense", None])
async def test_old_client_cost_is_private(tortoise_db: None, version: str | None) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    stored, _ = await store.submit(submission(version))
    assert stored.run_cost_status == "partial"
    assert stored.run_cost_usd is None
    assert stored.cache_saved_cost_usd is None
    assert stored.cache_saved_cost_archive_usd is None
    row = await Score.get(id=stored.id)
    assert row.claimed_run_cost_usd == Decimal("0")
    assert row.claimed_cache_saved_cost_usd == Decimal("2")
    assert row.claimed_cache_saved_cost_archive_usd == Decimal("3")
    entries = await store.leaderboard("demo")
    assert len(entries) == 1
    assert entries[0].score == 0.75
    assert entries[0].run_cost_usd is None
    pareto_inputs = await store.leaderboard_pareto_inputs(
        "demo", registered_revision=None, registered_case_count=None
    )
    assert compute_pareto_frontier_ids(pareto_inputs) == set()


@pytest.mark.asyncio
@pytest.mark.parametrize("version", ["0.1.2", "0.1.2.post1", "0.1.2+local", "0.10.0"])
async def test_current_client_cost_stays_complete(tortoise_db: None, version: str | None) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    stored, _ = await store.submit(submission(version))
    row = await Score.get(id=stored.id)
    assert stored.run_cost_status == "complete"
    assert stored.run_cost_usd == Decimal("0")
    assert row.claimed_run_cost_usd is None


@pytest.mark.asyncio
@pytest.mark.parametrize("client", [None, ClientInfo(name="other", version="invalid")])
async def test_other_clients_unchanged(tortoise_db: None, client: ClientInfo | None) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    stored, _ = await store.submit(submission().model_copy(update={"client": client}))
    assert stored.run_cost_status == "complete"
    assert stored.run_cost_usd == Decimal("0")


@pytest.mark.asyncio
async def test_same_owner_new_client_clears_claim_atomically(tortoise_db: None) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    original, _ = await store.submit(submission())
    replay = submission("0.1.2").model_copy(update={"run_cost_usd": Decimal("7")})
    corrected, created = await store.submit(replay)
    assert not created
    assert corrected.id == original.id
    assert corrected.run_cost_status == "complete"
    assert corrected.run_cost_usd == Decimal("7")
    assert corrected.cache_saved_cost_usd == Decimal("2")
    assert corrected.cache_saved_cost_archive_usd == Decimal("3")
    row = await Score.get(id=original.id)
    assert row.claimed_run_cost_usd is None
    assert row.claimed_cache_saved_cost_usd is None
    assert row.claimed_cache_saved_cost_archive_usd is None
    assert row.enriched_at is not None


@pytest.mark.asyncio
async def test_old_replay_does_not_demote_published_cost(tortoise_db: None) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    original, _ = await store.submit(submission("0.1.2"))
    replay, _ = await store.submit(submission())
    assert replay.id == original.id
    assert replay.run_cost_status == "complete"
    assert replay.run_cost_usd == Decimal("0")
    assert (await Score.get(id=original.id)).claimed_run_cost_usd is None


@pytest.mark.asyncio
async def test_claim_never_changes_export_bytes(tortoise_db: None) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    stored, _ = await store.submit(submission())
    row = await Score.get(id=stored.id)
    before = format_jsonl_bytes((_score_to_schema(row),))
    await Score.filter(id=row.id).update(claimed_run_cost_usd=Decimal("99"))
    after = format_jsonl_bytes((_score_to_schema(await Score.get(id=row.id)),))
    assert before == after


@pytest.mark.asyncio
async def test_old_replay_preserves_first_claim(tortoise_db: None) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    original, _ = await store.submit(submission())
    await store.submit(submission().model_copy(update={"run_cost_usd": Decimal("9")}))
    row = await Score.get(id=original.id)
    assert row.run_cost_status == "partial"
    assert row.claimed_run_cost_usd == Decimal("0")
    assert row.enriched_at is None


@pytest.mark.asyncio
async def test_another_owner_cannot_publish_claim(tortoise_db: None) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    original, _ = await store.submit(submission())
    replay, created = await store.submit(
        submission("0.1.2").model_copy(update={"submitted_by": "bob@example.test"})
    )
    assert not created
    assert replay.id == original.id
    assert replay.run_cost_status == "partial"
    assert (await Score.get(id=original.id)).claimed_run_cost_usd == Decimal("0")


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [None, "partial", "unavailable"])
async def test_unpriced_costs_keep_current_replay_rules(
    tortoise_db: None, status: str | None
) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    unpriced = submission().model_copy(
        update={
            "run_cost_status": status,
            "run_cost_usd": None,
            "cache_saved_cost_usd": None,
            "cache_saved_cost_archive_usd": None,
        }
    )
    original, _ = await store.submit(unpriced)
    replay, _ = await store.submit(submission())
    row = await Score.get(id=original.id)
    assert replay.run_cost_usd is None
    assert row.run_cost_status == ("partial" if status is None else status)
    assert row.claimed_run_cost_usd == (Decimal("0") if status is None else None)


@pytest.mark.asyncio
async def test_legacy_published_cost_cannot_be_demoted(tortoise_db: None) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo")
    original, _ = await store.submit(submission("0.1.2"))
    await Score.filter(id=original.id).update(run_cost_status=None, run_cost_usd=Decimal("9"))
    replay, _ = await store.submit(submission())
    assert replay.run_cost_status == "complete"
    assert replay.run_cost_usd == Decimal("9")
    assert (await Score.get(id=original.id)).claimed_run_cost_usd is None


@pytest.mark.asyncio
@pytest.mark.parametrize("source_version,replay_version", [("0.1.1", "0.1.2"), ("0.1.2", "0.1.1")])
async def test_regrade_keeps_source_cost_and_claim_together(
    tortoise_db: None,
    source_version: str,
    replay_version: str,
) -> None:
    store = ScoreStore()
    await store.register_benchmark(benchmark_id="demo", display_name="Demo", revision="new")
    original, _ = await store.submit(
        submission(source_version).model_copy(update={"benchmark_revision": "old"})
    )
    source = await Score.get(id=original.id)
    result = await store.regrade(
        source,
        submission(replay_version).model_copy(update={"benchmark_revision": "new"}),
        regraded_by="operator@example.test",
    )
    assert result is not None
    regraded = await Score.get(id=result.id)
    assert regraded.run_cost_usd == source.run_cost_usd
    assert regraded.run_cost_status == source.run_cost_status
    assert regraded.claimed_run_cost_usd == source.claimed_run_cost_usd
    assert regraded.claimed_cache_saved_cost_usd == source.claimed_cache_saved_cost_usd
    assert (
        regraded.claimed_cache_saved_cost_archive_usd == source.claimed_cache_saved_cost_archive_usd
    )
