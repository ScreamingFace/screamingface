"""Dormant recognition of the prepared Router input capability (C12, Unit 6).

FEATURE: Router Recipe extension, capability gate (C12) for prepared Router inputs (C14).
INVARIANT defended:
- ``router-input-ref-v1`` is recognized only together with ``router-v1``, in either input order
  and beside ``classify-frozen-copy-v1``; discovery emits the configured set lexically sorted.
- Without ``router-v1`` it refuses startup on the env and the code seam, naming the base ID.
- The unset default stays ``[]``: no node advertises it until an operator configures it.
- Settings recognizes the very ID the prepared input store opens on.
- Near variants of the ID stay unrecognized, and a repeated ID is a duplicate.
"""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from screamingface_engine import config
from screamingface_engine.app import create_app
from screamingface_engine.config import Settings
from screamingface_engine.runs.prepared_inputs import PREPARED_INPUT_CAPABILITY_ID
from screamingface_engine.testing import InMemoryEventStream

_PATH = "/v1/capabilities"
_VAR = "URL4_CLOUD_ADVERTISED_CAPABILITIES"
_INPUT_REF = "router-input-ref-v1"
_PAIR_BODY = (
    b'{"object":"engine_capabilities","contract":"engine-capabilities-v1",'
    b'"capabilities":["router-input-ref-v1","router-v1"]}'
)
_WITH_REPLAY_BODY = (
    b'{"object":"engine_capabilities","contract":"engine-capabilities-v1",'
    b'"capabilities":["classify-frozen-copy-v1","router-input-ref-v1","router-v1"]}'
)
_ADMITTED_SETS = [
    pytest.param(["router-v1", _INPUT_REF], _PAIR_BODY, id="router-then-input-ref"),
    pytest.param([_INPUT_REF, "router-v1"], _PAIR_BODY, id="input-ref-then-router"),
    pytest.param(
        ["router-v1", "classify-frozen-copy-v1", _INPUT_REF],
        _WITH_REPLAY_BODY,
        id="with-replay",
    ),
    pytest.param(
        [_INPUT_REF, "classify-frozen-copy-v1", "router-v1"],
        _WITH_REPLAY_BODY,
        id="with-replay-reversed",
    ),
]


@pytest.fixture
def isolated_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """Process env without the capability setting, restored after the test."""
    monkeypatch.delenv(_VAR, raising=False)
    return monkeypatch


async def _discovery(app: FastAPI) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://engine.test"
    ) as client:
        return await client.get(_PATH)


def _assert_discovery(response: httpx.Response, expected_body: bytes) -> None:
    assert response.status_code == 200
    assert response.content == expected_body
    assert response.headers["cache-control"] == "private, no-store"


def test_the_prepared_input_store_id_is_recognized_and_off_by_default(
    isolated_env: pytest.MonkeyPatch,
) -> None:
    # INVARIANT: the store opens only for an advertised ID, so the ID Settings recognizes must be
    # the one the store gates on, and the default must advertise nothing.
    assert config.ROUTER_INPUT_REF_CAPABILITY_ID == PREPARED_INPUT_CAPABILITY_ID == _INPUT_REF
    assert PREPARED_INPUT_CAPABILITY_ID in config.RECOGNIZED_CAPABILITY_IDS
    assert Settings().advertised_capabilities == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("configured", "expected_body"), _ADMITTED_SETS)
async def test_env_admits_the_input_ref_id_with_router_v1(
    isolated_env: pytest.MonkeyPatch, configured: list[str], expected_body: bytes
) -> None:
    isolated_env.setenv(_VAR, json.dumps(configured))
    app = create_app(stream=InMemoryEventStream())
    _assert_discovery(await _discovery(app), expected_body)


@pytest.mark.asyncio
@pytest.mark.parametrize(("configured", "expected_body"), _ADMITTED_SETS)
async def test_code_seam_admits_the_input_ref_id_with_router_v1(
    isolated_env: pytest.MonkeyPatch, configured: list[str], expected_body: bytes
) -> None:
    settings = Settings(advertised_capabilities=list(configured))
    assert settings.advertised_capabilities == configured
    app = create_app(settings, stream=InMemoryEventStream())
    _assert_discovery(await _discovery(app), expected_body)


@pytest.mark.parametrize(
    "configured",
    [
        pytest.param([_INPUT_REF], id="input-ref-alone"),
        pytest.param(["classify-frozen-copy-v1", _INPUT_REF], id="input-ref-with-replay-only"),
    ],
)
def test_the_input_ref_id_without_router_v1_refuses_env_and_code_seam(
    isolated_env: pytest.MonkeyPatch, configured: list[str]
) -> None:
    # WHY the reason, not only the field: an unknown ID is refused too, for another reason.
    isolated_env.setenv(_VAR, json.dumps(configured))
    with pytest.raises(ValidationError) as env_refused:
        create_app(stream=InMemoryEventStream())
    assert "advertised_capabilities" in str(env_refused.value)
    assert "requires 'router-v1'" in str(env_refused.value)

    with pytest.raises(ValidationError) as code_refused:
        Settings(advertised_capabilities=configured)
    assert "advertised_capabilities" in str(code_refused.value)
    assert "requires 'router-v1'" in str(code_refused.value)


def test_the_input_ref_id_alone_is_named_in_the_refusal(isolated_env: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError) as refused:
        Settings(advertised_capabilities=[_INPUT_REF])
    assert f"capability {_INPUT_REF!r} requires 'router-v1'" in str(refused.value)


@pytest.mark.parametrize(
    ("configured", "reason"),
    [
        pytest.param(["router-v1", "router-input-ref-v2"], "unrecognized", id="other-version"),
        pytest.param(["router-v1", "router-input-ref"], "unrecognized", id="no-version"),
        pytest.param(["router-v1", "ROUTER-INPUT-REF-V1"], "unrecognized", id="uppercase"),
        pytest.param(["router-v1", " router-input-ref-v1"], "unrecognized", id="leading-space"),
        pytest.param(["router-v1", "router-input-ref-v1 "], "unrecognized", id="trailing-space"),
        pytest.param(["router-v1", _INPUT_REF, _INPUT_REF], "duplicate", id="duplicate"),
    ],
)
def test_near_variants_and_duplicates_of_the_input_ref_id_refuse(
    isolated_env: pytest.MonkeyPatch, configured: list[str], reason: str
) -> None:
    isolated_env.setenv(_VAR, json.dumps(configured))
    with pytest.raises(ValidationError) as env_refused:
        create_app(stream=InMemoryEventStream())
    assert reason in str(env_refused.value)

    with pytest.raises(ValidationError) as code_refused:
        Settings(advertised_capabilities=configured)
    assert reason in str(code_refused.value)
