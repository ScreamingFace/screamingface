"""Exercise the real operator command with its own database lifecycle."""

import asyncio
import json
from pathlib import Path

import pytest
from tortoise import Tortoise

from scoreboard.db import close_db, init_db
from scoreboard.restore_cost_claims import main
from scoreboard.scores.store import ScoreStore
from tests.unit.scores.test_old_sdk_cost import submission


def test_cli_preview_restore_and_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    url = f"sqlite://{tmp_path / 'claims.sqlite3'}"
    monkeypatch.setenv("SCOREBOARD_DATABASE_URL", url)

    async def seed() -> str:
        await init_db(url)
        try:
            await Tortoise.generate_schemas()
            store = ScoreStore()
            await store.register_benchmark(benchmark_id="demo", display_name="Demo")
            score, _ = await store.submit(submission())
            return str(score.id)
        finally:
            await close_db()

    score_id = asyncio.run(seed())
    args = ["--benchmark", "demo", "--id", score_id, "--expect", "1"]
    main(args)
    preview = json.loads(capsys.readouterr().out)
    assert preview == {
        "restored": False,
        "scores": [
            {
                "id": score_id,
                "run_cost_usd": "0.000000",
                "cache_saved_cost_usd": "2.000000",
                "cache_saved_cost_archive_usd": "3.000000",
            }
        ],
    }
    main([*args, "--yes"])
    assert json.loads(capsys.readouterr().out) == {**preview, "restored": True}
    with pytest.raises(SystemExit) as exc:
        main([*args, "--yes"])
    assert exc.value.code == 2
