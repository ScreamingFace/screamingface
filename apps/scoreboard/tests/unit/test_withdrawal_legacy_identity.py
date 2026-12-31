"""Withdrawal survives the score identity formats already present before migration 0031."""

import hashlib
import json
from typing import Any

import pytest
from httpx import AsyncClient

from scoreboard.scores.models import Benchmark, Score
from tests.unit import test_score_metadata_patch
from tests.unit.test_score_metadata_patch import ALICE, BOB, _as, _payload
from tests.unit.test_withdrawal_retries import _withdraw

client = test_score_metadata_patch.client
cloudflare_app = test_score_metadata_patch.cloudflare_app

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("enable_owner_withdrawal")]


def _binary_hash(payload: dict[str, Any], *, with_revision: bool) -> str:
    fields = (
        "benchmark_id",
        "spec_id",
        "url4_expression",
        "ran_with_providers",
        "correct_questions",
        "total_questions",
    )
    identity = {name: payload[name] for name in fields}
    identity["accuracy"] = payload["correct_questions"] / payload["total_questions"]
    if with_revision:
        identity["benchmark_revision"] = payload.get("benchmark_revision")
    return hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


async def _store_old_row(http: AsyncClient, payload: dict[str, Any], scheme: str) -> str:
    response = await http.post("/v1/scores", json=payload, headers=_as(ALICE))
    assert response.status_code == 201
    score_id = response.json()["id"]
    digest = None if scheme == "none" else _binary_hash(payload, with_revision=scheme == "revision")
    await Score.filter(id=score_id).update(
        content_hash=digest,
        benchmark_revision=payload.get("benchmark_revision") if scheme == "revision" else None,
    )
    return score_id


@pytest.mark.parametrize("scheme", ["none", "binary", "revision"])
@pytest.mark.parametrize("flip", [False, True])
async def test_same_legacy_result_cannot_be_republished(
    client: AsyncClient, scheme: str, flip: bool
) -> None:
    # Old clients could report a rounded accuracy. The hash used the canonical correct/total.
    payload = _payload(score=0.749, ran_with_providers=["b", "a"])
    if scheme == "revision":
        payload["benchmark_revision"] = "dataset-a"
    else:
        payload["metadata"] = {"benchmark_revision": "dataset-a"}
    score_id = await _store_old_row(client, payload, scheme)
    await _withdraw(client, score_id)
    if flip:
        await Benchmark.filter(id="hle").update(visibility="private")
    retry = dict(payload, metadata={}, benchmark_revision="dataset-a")
    del retry["correct_questions"]
    response = await client.post("/v1/scores", json=retry, headers=_as(ALICE))
    assert response.status_code == 410
    assert await Score.all().count() == 1


@pytest.mark.parametrize(
    ("changes", "owner"),
    [
        ({"benchmark_revision": "dataset-b"}, ALICE),
        ({"score": 0.74}, ALICE),
        ({"ran_with_providers": ["b", "a"]}, ALICE),
        ({"total_questions": 5}, ALICE),
        ({"url4_expression": "url4://benchmark/other"}, ALICE),
        ({"spec_id": "other"}, ALICE),
        ({}, BOB),
    ],
)
async def test_other_legacy_results_remain_eligible(
    client: AsyncClient, changes: dict[str, Any], owner: str
) -> None:
    payload = _payload(benchmark_revision="dataset-a", ran_with_providers=["a", "b"])
    score_id = await _store_old_row(client, payload, "revision")
    await _withdraw(client, score_id)
    response = await client.post("/v1/scores", json=payload | changes, headers=_as(owner))
    assert response.status_code == 201


async def test_active_legacy_result_keeps_existing_insert_behavior(client: AsyncClient) -> None:
    payload = _payload()
    await _store_old_row(client, payload, "binary")
    assert (await client.post("/v1/scores", json=payload, headers=_as(ALICE))).status_code == 201


async def test_modern_result_with_same_stored_providers_is_a_distinct_recipe(
    client: AsyncClient,
) -> None:
    payload = _payload(ran_with_providers=["wire-a"], models=["openai/model"])
    original = await client.post("/v1/scores", json=payload, headers=_as(ALICE))
    score_id = original.json()["id"]
    assert (await Score.get(id=score_id)).ran_with_providers == ["openai"]
    await _withdraw(client, score_id)
    next_run = dict(payload, ran_with_providers=["openai"])
    assert (await client.post("/v1/scores", json=next_run, headers=_as(ALICE))).status_code == 201
