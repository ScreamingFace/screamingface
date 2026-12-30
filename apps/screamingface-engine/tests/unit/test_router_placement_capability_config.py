"""C12: placement recognition is independent of replay, prepared input and SyftHub."""

import json
import socket
from itertools import combinations, permutations

import httpx
import pytest
from _fakes import RecordingJobRunner
from fastapi import FastAPI
from pydantic import ValidationError

from screamingface_engine import config
from screamingface_engine.app import create_app
from screamingface_engine.auth.jwt import JwtCodec
from screamingface_engine.config import Settings
from screamingface_engine.local import create_local_app
from screamingface_engine.runs.prepared_input_serving import PreparedInputConfigError
from screamingface_engine.runs.prepared_wiring import check_fleet_switch
from screamingface_engine.testing import InMemoryEventStream

_VAR = "URL4_CLOUD_ADVERTISED_CAPABILITIES"
_BASE = "router-v1"
_PLACEMENT = "router-placement-v1"
_INPUT = "router-input-ref-v1"
_DEPENDENTS = (_PLACEMENT, _INPUT, "classify-frozen-copy-v1")
_SYFTHUB = "syfthub-source-v1"
_E4C = "e4c-branch-v1"
_IDS = (_BASE, *_DEPENDENTS, _SYFTHUB, _E4C)
_SETS = [group for size in range(len(_IDS) + 1) for group in combinations(_IDS, size)]


@pytest.fixture
def isolated(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.delenv(_VAR, raising=False)
    monkeypatch.delenv("URL4_CLOUD_PREPARED_INPUT_FLEET_ENABLED", raising=False)
    return monkeypatch


def _reject_on_both_seams(env: pytest.MonkeyPatch, ids: list[str], reason: str) -> None:
    env.delenv(_VAR, raising=False)
    with pytest.raises(ValidationError) as direct:
        Settings(advertised_capabilities=ids)
    env.setenv(_VAR, json.dumps(ids))
    with pytest.raises(ValidationError) as configured:
        Settings()
    for error in (direct.value, configured.value):
        assert "advertised_capabilities" in str(error)
        assert reason in str(error)


@pytest.mark.parametrize("ids", _SETS)
def test_router_capability_matrix(isolated: pytest.MonkeyPatch, ids: tuple[str, ...]) -> None:
    # INVARIANT: an unknown ID fails before dependency checks. SyftHub neither
    # supplies the Router base nor requires it.
    if _E4C in ids:
        _reject_on_both_seams(isolated, list(ids), f"unrecognized capability ID(s) ['{_E4C}']")
    elif _BASE not in ids and set(ids).intersection(_DEPENDENTS):
        first = min(set(ids).intersection(_DEPENDENTS))
        _reject_on_both_seams(isolated, list(ids), f"capability '{first}' requires '{_BASE}'")
    else:
        for order in permutations(ids):
            isolated.delenv(_VAR, raising=False)
            direct = Settings(advertised_capabilities=list(order))
            isolated.setenv(_VAR, json.dumps(order))
            assert (
                direct.advertised_capabilities == Settings().advertised_capabilities == list(order)
            )


@pytest.mark.parametrize("invalid", [_PLACEMENT.upper(), _PLACEMENT + " ", "router-placement-v2"])
def test_placement_matches_exactly(isolated: pytest.MonkeyPatch, invalid: str) -> None:
    _reject_on_both_seams(isolated, [_BASE, invalid], "unrecognized")


def test_duplicate_placement_is_not_collapsed(isolated: pytest.MonkeyPatch) -> None:
    _reject_on_both_seams(isolated, [_PLACEMENT, _BASE, _PLACEMENT], "duplicate")


async def _assert_discovery(app: FastAPI, ids: list[str]) -> None:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://engine.test"
    ) as client:
        response = await client.get("/v1/capabilities", headers={"If-None-Match": "*"})
    assert response.status_code == 200
    assert response.json() == {
        "object": "engine_capabilities",
        "contract": "engine-capabilities-v1",
        "capabilities": sorted(ids),
    }
    assert response.headers["cache-control"] == "private, no-store"
    assert "etag" not in response.headers and "last-modified" not in response.headers


def _unexpected_io(*args: object, **kwargs: object) -> None:
    pytest.fail("capability validation or discovery dialed out or minted a token")


@pytest.mark.asyncio
@pytest.mark.parametrize("ids", [[], [_PLACEMENT, _BASE], [_SYFTHUB, _BASE, *_DEPENDENTS]])
async def test_dormant_and_explicit_discovery(isolated: pytest.MonkeyPatch, ids: list[str]) -> None:
    isolated.setattr(socket.socket, "connect", _unexpected_io)
    isolated.setattr(socket, "create_connection", _unexpected_io)
    isolated.setattr(JwtCodec, "sign", _unexpected_io)
    runner = RecordingJobRunner()
    settings = Settings(advertised_capabilities=ids) if ids else Settings()
    await _assert_discovery(create_local_app(settings=settings, env={}), ids)
    if ids:
        isolated.setenv(_VAR, json.dumps(ids))
    app = create_app(stream=InMemoryEventStream(), job_runner=runner)
    await _assert_discovery(app, ids)
    isolated.setenv(_VAR, json.dumps([_PLACEMENT]))
    with pytest.raises(ValidationError, match="requires 'router-v1'"):
        create_app(stream=InMemoryEventStream(), job_runner=runner)
    assert runner.scheduled == [] and runner.stopped == []


def test_placement_does_not_replace_prepared_fleet_switch(isolated: pytest.MonkeyPatch) -> None:
    assert config._RUN_END_MARGIN_S == 3600.0
    pair = [_BASE, _PLACEMENT]
    check_fleet_switch(Settings(advertised_capabilities=pair), hosted=True)
    mixed = Settings(advertised_capabilities=[*pair, _INPUT])
    with pytest.raises(PreparedInputConfigError, match=_INPUT):
        check_fleet_switch(mixed, hosted=True)
    check_fleet_switch(mixed, hosted=False)
    enabled = Settings(advertised_capabilities=[*pair, _INPUT], prepared_input_fleet_enabled=True)
    check_fleet_switch(enabled, hosted=True)
