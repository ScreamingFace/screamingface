"""The HTTP receipt and leaderboard expose only the effective cost, never its private claim."""

import httpx
import pytest

from scoreboard.config import Settings
from scoreboard.main import create_app
from scoreboard.scores.cost_claims import CLAIM_FIELDS
from scoreboard.scores.store import ScoreStore
from tests.unit.scores.test_old_sdk_cost import submission


@pytest.mark.asyncio
async def test_old_sdk_receipt_and_board_hide_claim(tortoise_db: None) -> None:
    await ScoreStore().register_benchmark(benchmark_id="demo", display_name="Demo")
    app = create_app(Settings(database_url="sqlite://:memory:", cors_origins=[]))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/v1/scores", json=submission().model_dump(mode="json"))
        assert response.status_code == 201
        receipt = response.json()
        assert receipt["run_cost_status"] == "partial"
        assert receipt["run_cost_usd"] is None
        assert not set(CLAIM_FIELDS).intersection(receipt)
        board = await client.get("/v1/leaderboard/demo")
        assert board.status_code == 200
        entry = board.json()["entries"][0]
        assert entry["score"] == 0.75
        assert entry["run_cost_usd"] is None
        assert not set(CLAIM_FIELDS).intersection(entry)
        replay = await client.post("/v1/scores", json=submission("0.1.2").model_dump(mode="json"))
        assert replay.status_code == 200
        assert replay.json()["run_cost_status"] == "complete"
        assert not set(CLAIM_FIELDS).intersection(replay.json())
