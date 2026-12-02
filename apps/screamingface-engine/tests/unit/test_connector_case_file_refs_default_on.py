"""A world that says nothing about blob references sends Case files by reference (OME-1970).

FEATURE (OME-1970, follow-up to PR 9): the Engine chart renders ``AIGATEWAY_BLOB_REFS=true``
since PR 9, and the Engine's own world config now defaults to the same, so a run with no env var
and no ``[aigateway] blob_refs`` key (``serve --local``, the local stack, a notebook) uploads each
Case file once and sends a reference, as a pod does. ``blob_refs = false`` in ``url4.toml`` or
``AIGATEWAY_BLOB_REFS=false`` still sends today's inline request, byte for byte.

Each world here goes through the production path a run takes: ``parse_config`` reads the
``[aigateway]`` table and the env, ``factory._aigateway_config`` turns the section into the
connector's config, and the connector's endpoint makes the call against ``FakeGateway``.
"""

from __future__ import annotations

import httpx
import pytest
from case_file_gateway_support import (
    MODEL,
    PNG_BYTES,
    PNG_SHA256,
    PNG_URI,
    TOKEN_HEADER,
    FakeGateway,
    call_model,
    endpoint,
    picture_case,
)

from screamingface_engine import job_env
from screamingface_engine.world.case_file_refs import run_case_files
from screamingface_engine.world.config import (
    AigatewaySection,
    WorldConfig,
    parse_config,
    routes_for,
)
from screamingface_engine.world.connector import AigatewayConfig, _ModelEndpoint
from screamingface_engine.world.factory import _aigateway_config

pytestmark = pytest.mark.asyncio

# The `[aigateway]` table of a local `url4.toml` that never mentions `blob_refs`.
_TABLE: dict[str, object] = {
    "default_route": f"/{MODEL}",
    "models": [{"id": MODEL, "web_search": False}],
}


def _parsed_endpoint(
    client: httpx.AsyncClient, table: dict[str, object], env: dict[str, str]
) -> _ModelEndpoint:
    """The endpoint a run gets from this ``[aigateway]`` table and env, as `build_world` does."""
    world: WorldConfig = parse_config({"aigateway": table}, env)
    assert world.aigateway is not None
    cfg: AigatewayConfig = _aigateway_config(world.aigateway)
    return _ModelEndpoint(
        http_client=client,
        cfg=cfg,
        routes=routes_for(cfg.models),
        tavily_http=None,
        tavily_api_key=None,
    )


async def test_a_world_with_no_key_and_no_env_var_sends_case_files_by_reference() -> None:
    # STORY: as a researcher running `serve --local` on EnigmaEval, whose Case 283 is 20,549,694
    # bytes (over the 12,320,768-byte inline cap), my run sends references like a pod does,
    # without setting AIGATEWAY_BLOB_REFS by hand.
    gateway = FakeGateway()
    async with gateway.client() as client:
        handler: _ModelEndpoint = _parsed_endpoint(client, _TABLE, {})
        with run_case_files() as run:
            assert await call_model(handler, picture_case()) == "42"

    (upload,) = gateway.uploads
    assert upload.url.path == f"/v1/blobs/sha256/{PNG_SHA256}"
    assert upload.content == PNG_BYTES
    (call,) = gateway.calls
    assert call.headers[TOKEN_HEADER] == run.token
    sent: str = call.content.decode()
    assert f"blob:sha256/{PNG_SHA256}" in sent
    # INVARIANT: once the default is on, the call carries the reference, never the base64.
    assert PNG_URI not in sent


async def test_a_section_built_without_the_flag_sends_by_reference_too() -> None:
    # WHY: the parse default and the section's own default must agree, or a world built in code
    # (the run-path tests, a notebook helper) would silently take the other path.
    section = AigatewaySection(base_url="http://aigateway.test", default_model=MODEL, models=())
    assert section.blob_refs is True
    assert _aigateway_config(section).blob_refs is True


@pytest.mark.parametrize(
    ("table", "env"),
    [
        pytest.param({**_TABLE, "blob_refs": False}, {}, id="url4.toml-blob_refs-false"),
        pytest.param(_TABLE, {job_env.AIGATEWAY_BLOB_REFS: "false"}, id="env-false"),
    ],
)
async def test_an_explicit_false_still_sends_todays_inline_request_byte_for_byte(
    table: dict[str, object], env: dict[str, str]
) -> None:
    # INVARIANT: turning references off by file or by env gives exactly the inline request the
    # connector sends with its own flag off (`test_flag_off_sends_todays_request_byte_for_byte`
    # pins that one to the pre-PR 7 wire): no upload, no token header, the file inline.
    today = FakeGateway()
    async with today.client() as client:
        with run_case_files():
            assert await call_model(endpoint(client, blob_refs=False), picture_case()) == "42"
    off = FakeGateway()
    async with off.client() as client:
        with run_case_files():
            assert await call_model(_parsed_endpoint(client, table, env), picture_case()) == "42"

    (before,) = today.calls
    (after,) = off.calls
    assert off.uploads == []
    assert after.content == before.content
    assert dict(after.headers) == dict(before.headers)
    assert TOKEN_HEADER not in after.headers
    assert PNG_URI in after.content.decode()
