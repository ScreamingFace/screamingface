"""Release-specific C12 Router capability configuration and discovery (Unit 6).

FEATURE: Router Recipe extension, capability gate (C12). This release keeps the default
``Settings.advertised_capabilities`` dormant (``[]``) while recognizing the explicit first-Router
capability sets: ``["router-v1"]`` and ``["router-v1", "classify-frozen-copy-v1"]`` (in either
input order, emitted lexically sorted).
INVARIANT defended:
- Unset default remains ``[]`` and serves the wire-identical dormant ``engine-capabilities-v1``
  document with ``Cache-Control: private, no-store`` and no validator (no ETag/Last-Modified).
- Dependent capability ``classify-frozen-copy-v1`` requires base ``router-v1``.
- Duplicate IDs, unknown IDs, deferred IDs (``router-input-ref-v1``, ``router-placement-v1``,
  ``e4c-branch-v1``), whitespace/case variants, and non-array/malformed/null/non-string inputs
  refuse startup on both env and code seams without I/O, token minting, or scheduling.
"""

from __future__ import annotations

import json
import socket
from collections.abc import Mapping
from typing import Any

import httpx
import pytest
from _fakes import RecordingJobRunner
from fastapi import FastAPI
from pydantic import ValidationError

from screamingface_engine.app import create_app
from screamingface_engine.auth.jwt import JwtCodec
from screamingface_engine.config import (
    RECOGNIZED_CAPABILITY_IDS,
    SYFTHUB_SOURCE_CAPABILITY_ID,
    Settings,
)
from screamingface_engine.local import create_local_app
from screamingface_engine.testing import InMemoryEventStream

_PATH = "/v1/capabilities"
_VAR = "URL4_CLOUD_ADVERTISED_CAPABILITIES"
_DORMANT_BODY = (
    b'{"object":"engine_capabilities","contract":"engine-capabilities-v1","capabilities":[]}'
)
_ROUTER_ONLY_BODY = (
    b'{"object":"engine_capabilities","contract":"engine-capabilities-v1",'
    b'"capabilities":["router-v1"]}'
)
_ROUTER_AND_REPLAY_BODY = (
    b'{"object":"engine_capabilities","contract":"engine-capabilities-v1",'
    b'"capabilities":["classify-frozen-copy-v1","router-v1"]}'
)


@pytest.fixture
def isolated_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """Process env without the capability setting, restored after the test."""
    monkeypatch.delenv(_VAR, raising=False)
    return monkeypatch


async def _get(
    app: FastAPI, path: str = _PATH, *, headers: Mapping[str, str] | None = None
) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://engine.test"
    ) as client:
        return await client.get(path, headers=headers)


def _assert_capabilities_response(response: httpx.Response, expected_body: bytes) -> None:
    assert response.status_code == 200
    assert response.content == expected_body
    assert response.headers["content-type"] == "application/json"
    assert response.headers["cache-control"] == "private, no-store"
    assert "etag" not in response.headers
    assert "last-modified" not in response.headers
    parsed = json.loads(response.content)
    assert list(parsed) == ["object", "contract", "capabilities"]
    ids = parsed["capabilities"]
    assert ids == sorted(set(ids))


# --- dormant default and allowed explicit sets --------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("configured", "expected_body"),
    [
        pytest.param(None, _DORMANT_BODY, id="unset-default-dormant"),
        pytest.param("[]", _DORMANT_BODY, id="explicit-empty"),
        pytest.param(" [ ] ", _DORMANT_BODY, id="explicit-empty-spaced"),
        pytest.param('["router-v1"]', _ROUTER_ONLY_BODY, id="router-only"),
        pytest.param(' [ "router-v1" ] ', _ROUTER_ONLY_BODY, id="router-only-spaced"),
        pytest.param(
            '["router-v1", "classify-frozen-copy-v1"]',
            _ROUTER_AND_REPLAY_BODY,
            id="router-then-replay-emitted-lexically",
        ),
        pytest.param(
            '["classify-frozen-copy-v1", "router-v1"]',
            _ROUTER_AND_REPLAY_BODY,
            id="replay-then-router-emitted-lexically",
        ),
    ],
)
async def test_env_configuration_admits_exact_allowed_sets_in_lexical_order(
    isolated_env: pytest.MonkeyPatch, configured: str | None, expected_body: bytes
) -> None:
    if configured is not None:
        isolated_env.setenv(_VAR, configured)
    app = create_app(stream=InMemoryEventStream())
    _assert_capabilities_response(await _get(app), expected_body)


def test_default_settings_stays_dormant_empty_list(isolated_env: pytest.MonkeyPatch) -> None:
    assert Settings().advertised_capabilities == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("configured", "expected_body"),
    [
        pytest.param([], _DORMANT_BODY, id="empty"),
        pytest.param(["router-v1"], _ROUTER_ONLY_BODY, id="router-only"),
        pytest.param(
            ["router-v1", "classify-frozen-copy-v1"],
            _ROUTER_AND_REPLAY_BODY,
            id="router-then-replay",
        ),
        pytest.param(
            ["classify-frozen-copy-v1", "router-v1"],
            _ROUTER_AND_REPLAY_BODY,
            id="replay-then-router",
        ),
    ],
)
async def test_code_seam_admits_exact_allowed_sets_and_copies_input(
    isolated_env: pytest.MonkeyPatch, configured: list[str], expected_body: bytes
) -> None:
    caller_list = list(configured)
    settings = Settings(advertised_capabilities=caller_list)
    caller_list.append("router-placement-v1")
    app = create_app(settings, stream=InMemoryEventStream())
    _assert_capabilities_response(await _get(app), expected_body)


@pytest.mark.asyncio
async def test_local_app_serves_dormant_default_and_configured_pair(
    isolated_env: pytest.MonkeyPatch,
) -> None:
    dormant_app = create_local_app(settings=Settings(), env={})
    _assert_capabilities_response(await _get(dormant_app), _DORMANT_BODY)

    paired_settings = Settings(advertised_capabilities=["router-v1", "classify-frozen-copy-v1"])
    paired_app = create_local_app(settings=paired_settings, env={})
    _assert_capabilities_response(await _get(paired_app), _ROUTER_AND_REPLAY_BODY)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({"If-None-Match": "*"}, id="if-none-match-any"),
        pytest.param({"If-None-Match": '"0"'}, id="if-none-match-tag"),
        pytest.param({"If-Modified-Since": "Fri, 01 Jan 2100 00:00:00 GMT"}, id="if-modified"),
        pytest.param({"X-User-Email": "reader@example.com"}, id="edge-identity"),
    ],
)
async def test_configured_discovery_stays_uncached_under_conditional_headers(
    isolated_env: pytest.MonkeyPatch, headers: Mapping[str, str]
) -> None:
    isolated_env.setenv(_VAR, '["router-v1", "classify-frozen-copy-v1"]')
    app = create_app(stream=InMemoryEventStream())
    _assert_capabilities_response(await _get(app, headers=headers), _ROUTER_AND_REPLAY_BODY)


# --- zero I/O on valid discovery and invalid startup refusal ------------------------------------


@pytest.mark.asyncio
async def test_configured_discovery_mints_schedules_and_dials_nothing(
    isolated_env: pytest.MonkeyPatch,
) -> None:
    signed: list[str] = []
    dialed: list[object] = []

    def _sign(self: JwtCodec, topic: str, now: object) -> str:
        signed.append(topic)
        return "token"

    def _dial(*args: object, **kwargs: object) -> None:
        dialed.append(args)
        raise OSError("discovery dialed out")

    isolated_env.setattr(JwtCodec, "sign", _sign)
    isolated_env.setattr(socket, "create_connection", _dial)
    isolated_env.setattr(socket.socket, "connect", _dial)
    isolated_env.setenv(_VAR, '["router-v1", "classify-frozen-copy-v1"]')
    runner = RecordingJobRunner()
    app = create_app(stream=InMemoryEventStream(), job_runner=runner)

    _assert_capabilities_response(await _get(app), _ROUTER_AND_REPLAY_BODY)
    assert signed == []
    assert dialed == []
    assert runner.scheduled == []
    assert runner.stopped == []


@pytest.mark.parametrize(
    "configured",
    [
        pytest.param('["classify-frozen-copy-v1"]', id="dependent-without-base"),
        pytest.param('["router-v1", "router-v1"]', id="duplicate"),
        pytest.param('["router-placement-v1"]', id="deferred"),
        pytest.param("null", id="null"),
        pytest.param("[", id="malformed"),
    ],
)
def test_invalid_startup_refuses_without_io_mint_or_schedule(
    isolated_env: pytest.MonkeyPatch, configured: str
) -> None:
    signed: list[str] = []
    dialed: list[object] = []

    def _sign(self: JwtCodec, topic: str, now: object) -> str:
        signed.append(topic)
        return "token"

    def _dial(*args: object, **kwargs: object) -> None:
        dialed.append(args)
        raise OSError("config validation dialed out")

    isolated_env.setattr(JwtCodec, "sign", _sign)
    isolated_env.setattr(socket, "create_connection", _dial)
    isolated_env.setattr(socket.socket, "connect", _dial)
    isolated_env.setenv(_VAR, configured)
    runner = RecordingJobRunner()

    with pytest.raises(ValidationError) as refused:
        create_app(stream=InMemoryEventStream(), job_runner=runner)

    assert "advertised_capabilities" in str(refused.value)
    assert signed == []
    assert dialed == []
    assert runner.scheduled == []
    assert runner.stopped == []


# --- dependency edge, duplicates, deferred/unknown IDs, malformed/non-string inputs -------------


def test_dependent_capability_without_base_refuses_env_and_code_seam(
    isolated_env: pytest.MonkeyPatch,
) -> None:
    isolated_env.setenv(_VAR, '["classify-frozen-copy-v1"]')
    with pytest.raises(ValidationError) as env_refused:
        create_app(stream=InMemoryEventStream())
    env_msg = str(env_refused.value)
    assert "advertised_capabilities" in env_msg
    assert "classify-frozen-copy-v1" in env_msg
    assert "router-v1" in env_msg
    assert "requires" in env_msg

    with pytest.raises(ValidationError) as code_refused:
        Settings(advertised_capabilities=["classify-frozen-copy-v1"])
    code_msg = str(code_refused.value)
    assert "advertised_capabilities" in code_msg
    assert "classify-frozen-copy-v1" in code_msg
    assert "router-v1" in code_msg
    assert "requires" in code_msg


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(["router-v1", "router-v1"], id="duplicate-router"),
        pytest.param(["router-v1", "router-v1", "router-v1"], id="triple-router"),
        pytest.param(
            ["classify-frozen-copy-v1", "classify-frozen-copy-v1"],
            id="duplicate-replay",
        ),
        pytest.param(
            ["router-v1", "classify-frozen-copy-v1", "router-v1"],
            id="duplicate-router-in-pair",
        ),
        pytest.param(
            ["classify-frozen-copy-v1", "router-v1", "classify-frozen-copy-v1"],
            id="duplicate-replay-in-pair",
        ),
        pytest.param(["unknown-v1", "unknown-v1"], id="duplicate-unknown"),
    ],
)
def test_duplicate_ids_refuse_env_and_code_seam(
    isolated_env: pytest.MonkeyPatch, raw: list[str]
) -> None:
    isolated_env.setenv(_VAR, json.dumps(raw))
    with pytest.raises(ValidationError) as env_refused:
        create_app(stream=InMemoryEventStream())
    assert "advertised_capabilities" in str(env_refused.value)
    assert "duplicate" in str(env_refused.value)

    with pytest.raises(ValidationError) as code_refused:
        Settings(advertised_capabilities=raw)
    assert "advertised_capabilities" in str(code_refused.value)
    assert "duplicate" in str(code_refused.value)


_REFUSED_UNRECOGNIZED_SETS = [
    pytest.param(["router-input-ref-v1"], id="deferred-input-ref"),
    pytest.param(["router-v1", "router-input-ref-v1"], id="deferred-input-ref-with-base"),
    pytest.param(
        ["router-v1", "classify-frozen-copy-v1", "router-input-ref-v1"],
        id="deferred-input-ref-with-pair",
    ),
    pytest.param(["router-placement-v1"], id="deferred-placement"),
    pytest.param(["router-v1", "router-placement-v1"], id="deferred-placement-with-base"),
    pytest.param(
        ["router-v1", "classify-frozen-copy-v1", "router-placement-v1"],
        id="deferred-placement-with-pair",
    ),
    pytest.param(["e4c-branch-v1"], id="deferred-e4c-branch"),
    pytest.param(["router-v1", "e4c-branch-v1"], id="deferred-e4c-branch-with-base"),
    pytest.param(
        ["router-v1", "classify-frozen-copy-v1", "e4c-branch-v1"],
        id="deferred-e4c-branch-with-pair",
    ),
    pytest.param(["unknown-v1"], id="unknown"),
    pytest.param(["router-v1", "unknown-v1"], id="unknown-with-base"),
    pytest.param([""], id="empty-string"),
    pytest.param([" "], id="blank-string"),
    pytest.param(["\t"], id="tab-string"),
    pytest.param(["router-v1", ""], id="empty-string-with-base"),
    pytest.param([" router-v1"], id="leading-space"),
    pytest.param(["router-v1 "], id="trailing-space"),
    pytest.param(["router-v1\n"], id="trailing-newline"),
    pytest.param(["classify-frozen-copy-v1 "], id="replay-trailing-space"),
    pytest.param(["ROUTER-V1"], id="uppercase"),
    pytest.param(["Router-v1"], id="mixed-case"),
]


@pytest.mark.parametrize("raw", _REFUSED_UNRECOGNIZED_SETS)
def test_unrecognized_and_deferred_ids_refuse_env_and_code_seam(
    isolated_env: pytest.MonkeyPatch, raw: list[str]
) -> None:
    isolated_env.setenv(_VAR, json.dumps(raw))
    with pytest.raises(ValidationError) as env_refused:
        create_app(stream=InMemoryEventStream())
    assert "advertised_capabilities" in str(env_refused.value)
    assert "unrecognized" in str(env_refused.value)

    with pytest.raises(ValidationError) as code_refused:
        Settings(advertised_capabilities=raw)
    assert "advertised_capabilities" in str(code_refused.value)
    assert "unrecognized" in str(code_refused.value)


_REFUSED_RAW_ENV = [
    pytest.param("", id="empty-text"),
    pytest.param("   ", id="blank-text"),
    pytest.param("[", id="malformed"),
    pytest.param('["router-v1",]', id="trailing-comma"),
    pytest.param("router-v1", id="bare-id"),
    pytest.param("['router-v1']", id="single-quoted"),
    pytest.param("null", id="null"),
    pytest.param("{}", id="object"),
    pytest.param('{"router-v1": true}', id="object-with-id"),
    pytest.param('"router-v1"', id="json-string"),
    pytest.param('""', id="json-empty-string"),
    pytest.param("1", id="number"),
    pytest.param("true", id="boolean-true"),
    pytest.param("false", id="boolean-false"),
    pytest.param("[1]", id="number-element"),
    pytest.param("[null]", id="null-element"),
    pytest.param("[true]", id="boolean-element"),
    pytest.param("[{}]", id="object-element"),
    pytest.param('[["router-v1"]]', id="nested-array"),
    pytest.param('["router-v1", 1]', id="mixed-number-element"),
    pytest.param('["router-v1", null]', id="mixed-null-element"),
    pytest.param('["router-v1", true]', id="mixed-boolean-element"),
]


@pytest.mark.parametrize("configured", _REFUSED_RAW_ENV)
def test_non_array_malformed_and_non_string_env_values_refuse_startup(
    isolated_env: pytest.MonkeyPatch, configured: str
) -> None:
    isolated_env.setenv(_VAR, configured)
    with pytest.raises(ValidationError) as refused:
        create_app(stream=InMemoryEventStream())
    assert "advertised_capabilities" in str(refused.value)


_REFUSED_CODE_SEAM_TYPES: list[Any] = [
    pytest.param(None, id="none"),
    pytest.param(1, id="int"),
    pytest.param(True, id="bool"),
    pytest.param({}, id="empty-dict"),
    pytest.param({"router-v1": True}, id="dict"),
    pytest.param(set(), id="empty-set"),
    pytest.param({"router-v1"}, id="set"),
    pytest.param((), id="empty-tuple"),
    pytest.param(("router-v1",), id="tuple"),
    pytest.param(b'["router-v1"]', id="bytes-json"),
    pytest.param([b"router-v1"], id="bytes-element"),
    pytest.param(["router-v1", b"classify-frozen-copy-v1"], id="mixed-bytes-element"),
    pytest.param([1], id="int-element"),
    pytest.param([True], id="bool-element"),
    pytest.param([None], id="none-element"),
    pytest.param([["router-v1"]], id="nested-list"),
]


@pytest.mark.parametrize("raw", _REFUSED_CODE_SEAM_TYPES)
def test_non_array_and_non_string_code_seam_values_refuse(raw: Any) -> None:
    with pytest.raises(ValidationError) as refused:
        Settings(advertised_capabilities=raw)
    assert "advertised_capabilities" in str(refused.value)


# --- syfthub-source-v1 (SyftHub route, plan U8, PD30, CAP-1 and CAP-2; spec D16.6) ----------------
# WHY an operator advertises it: an id is a claim of the deployment. The Engine does not advertise
# it by itself; the default `[]` is pinned by the dormant tests above.

_SYFTHUB_ONLY_BODY = (
    b'{"object":"engine_capabilities","contract":"engine-capabilities-v1",'
    b'"capabilities":["syfthub-source-v1"]}'
)
_ROUTER_AND_SYFTHUB_BODY = (
    b'{"object":"engine_capabilities","contract":"engine-capabilities-v1",'
    b'"capabilities":["router-v1","syfthub-source-v1"]}'
)


def test_the_syfthub_id_is_recognized_with_no_dependency() -> None:
    """CAP-1: the settings accept syfthub-source-v1 alone, with no dependency."""
    assert SYFTHUB_SOURCE_CAPABILITY_ID == "syfthub-source-v1"
    assert SYFTHUB_SOURCE_CAPABILITY_ID in RECOGNIZED_CAPABILITY_IDS
    assert Settings(advertised_capabilities=["syfthub-source-v1"]).advertised_capabilities == [
        "syfthub-source-v1"
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("configured", "expected_body"),
    [
        pytest.param('["syfthub-source-v1"]', _SYFTHUB_ONLY_BODY, id="syfthub-only"),
        pytest.param(
            '["syfthub-source-v1", "router-v1"]',
            _ROUTER_AND_SYFTHUB_BODY,
            id="syfthub-then-router-emitted-lexically",
        ),
    ],
)
async def test_env_configuration_admits_the_syfthub_id(
    isolated_env: pytest.MonkeyPatch, configured: str, expected_body: bytes
) -> None:
    """CAP-1 and CAP-2: the env admits the id, and discovery lists it."""
    isolated_env.setenv(_VAR, configured)
    app = create_app(stream=InMemoryEventStream())
    _assert_capabilities_response(await _get(app), expected_body)


@pytest.mark.asyncio
async def test_the_local_app_lists_the_syfthub_id_when_advertised(
    isolated_env: pytest.MonkeyPatch,
) -> None:
    """CAP-2: the local app lists the id when it is advertised."""
    app = create_local_app(settings=Settings(advertised_capabilities=["syfthub-source-v1"]), env={})
    _assert_capabilities_response(await _get(app), _SYFTHUB_ONLY_BODY)


@pytest.mark.parametrize(
    "unknown",
    ["syfthub-source-v2", "syfthub-v1", "SYFTHUB-SOURCE-V1", " syfthub-source-v1"],
)
def test_near_variants_of_the_syfthub_id_are_refused(
    isolated_env: pytest.MonkeyPatch, unknown: str
) -> None:
    """CAP-1: an unknown id is refused as before."""
    isolated_env.setenv(_VAR, json.dumps([unknown]))
    with pytest.raises(ValidationError) as env_refused:
        create_app(stream=InMemoryEventStream())
    assert "unrecognized" in str(env_refused.value)

    with pytest.raises(ValidationError) as code_refused:
        Settings(advertised_capabilities=[unknown])
    assert "unrecognized" in str(code_refused.value)
