"""The connector sends Case files by blob reference, against a fake gateway (OME-1970 PR 7).

FEATURE: with ``[aigateway] blob_refs`` on, the Engine uploads each Case file once per run
(``PUT /v1/blobs/sha256/{digest}``) and every chat call carries ``blob:sha256/<hex>`` plus the
run's token in ``X-AIGW-Run-Token``. Off, every request is today's, byte for byte.
On the inline path, a Case too big for the gateway's body cap is refused when the Cases are
served, before any model call (decision 8).

The fake gateway (``case_file_gateway_support.FakeGateway``) stands in for aigateway's upload
route (`routes/blobs.py`) and chat route; it answers like them (201 with the type read from the
leading bytes, 422 for bytes that do not hash to the path's digest, 404 when it has no route).
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
import json
from pathlib import Path

import pytest
from case_file_gateway_support import (
    MODEL,
    PNG_BYTES,
    PNG_SHA256,
    PNG_URI,
    TOKEN_HEADER,
    FakeGateway,
    call_model,
    case_rows,
    endpoint,
    gateway_config,
    picture_case,
    serve_cases,
)

from screamingface_engine import job_env
from screamingface_engine.benchmarks import picture_admission
from screamingface_engine.runner.main import build_executor
from screamingface_engine.world import gateway_transport
from screamingface_engine.world.case_file_refs import message_bytes, run_case_files
from screamingface_engine.world.config import (
    AigatewaySection,
    ModelSpec,
    WorldConfig,
    WorldConfigError,
    parse_config,
)
from screamingface_engine.world.connector import _ModelEndpoint
from screamingface_engine.world.factory import _aigateway_config
from url4.core.errors import ResolutionError

pytestmark = pytest.mark.asyncio


async def test_flag_off_sends_todays_request_byte_for_byte() -> None:
    # INVARIANT: with the flag off a run's requests are exactly the pre-PR ones, run state bound
    # or not: no upload, no token header, the file inline.
    today = FakeGateway()
    async with today.client() as client:
        assert await call_model(endpoint(client), picture_case()) == "42"
    off = FakeGateway()
    async with off.client() as client:
        with run_case_files():
            assert await call_model(endpoint(client, blob_refs=False), picture_case()) == "42"

    (before,) = today.calls
    (after,) = off.calls
    assert off.uploads == []
    assert after.content == before.content
    assert dict(after.headers) == dict(before.headers)
    assert TOKEN_HEADER not in after.headers
    assert PNG_URI in after.content.decode()


async def test_one_upload_serves_a_fusions_members_and_synthesizer_with_the_runs_token() -> None:
    # STORY: as the operator of a 5-member Fusion on a picture Benchmark, the file crosses to the
    # gateway once per run; the 6 calls carry a few-byte reference instead of the base64.
    gateway = FakeGateway()
    async with gateway.client() as client:
        handler: _ModelEndpoint = endpoint(client, blob_refs=True)
        with run_case_files() as run:
            members: list[str] = await asyncio.gather(
                *(call_model(handler, picture_case()) for _ in range(5))
            )
            synthesis_context: str = json.dumps(
                {"input": picture_case(), "outputs": {f"member_{n}": "42" for n in range(1, 6)}}
            )
            synthesis: str = await call_model(handler, synthesis_context, "Synthesize.")

    assert members == ["42"] * 5 and synthesis == "42"
    (upload,) = gateway.uploads
    assert upload.method == "PUT"
    assert upload.url.path == f"/v1/blobs/sha256/{PNG_SHA256}"
    assert upload.content == PNG_BYTES
    assert upload.headers[TOKEN_HEADER] == run.token
    assert len(gateway.calls) == 6
    for call in gateway.calls:
        assert call.headers[TOKEN_HEADER] == run.token
        sent: str = call.content.decode()
        assert f"blob:sha256/{PNG_SHA256}" in sent
        # INVARIANT: no call carries the file's base64 once it travels by reference.
        assert PNG_URI not in sent


async def test_two_runs_upload_under_two_different_tokens() -> None:
    # INVARIANT (decision 3): another run never shares this run's token, so it cannot use this
    # run's file even when it knows the SHA-256; each run uploads its own copy.
    gateway = FakeGateway()
    async with gateway.client() as client:
        handler: _ModelEndpoint = endpoint(client, blob_refs=True)
        for _ in range(2):
            with run_case_files():
                await call_model(handler, picture_case())

    first, second = gateway.uploads
    assert first.headers[TOKEN_HEADER] != second.headers[TOKEN_HEADER]
    assert [call.headers[TOKEN_HEADER] for call in gateway.calls] == [
        first.headers[TOKEN_HEADER],
        second.headers[TOKEN_HEADER],
    ]


async def test_every_engine_run_mints_its_own_token() -> None:
    # INVARIANT (decision 3): the run path binds a fresh holder per run (`runner/executor.py`
    # `_drive`), so two runs of one executor never share a token; a text call carries it too.
    gateway = FakeGateway()
    config = WorldConfig(
        aigateway=AigatewaySection(
            base_url="http://aigateway.test",
            default_model=MODEL,
            models=(ModelSpec(id=MODEL, web_search=False),),
            blob_refs=True,
        )
    )
    async with gateway.client() as client:
        executor = build_executor({}, config, client=client)
        for _ in range(2):
            async for _frame in executor.execute(f"/{MODEL}('ctx')!'go'"):
                pass

    first, second = (call.headers[TOKEN_HEADER] for call in gateway.calls)
    assert first != second
    assert gateway.uploads == []


async def test_no_upload_route_sends_the_whole_run_inline() -> None:
    # STORY: as an Engine whose gateway predates the upload route, my run sends inline as today.
    gateway = FakeGateway(upload_status=404)
    async with gateway.client() as client:
        handler: _ModelEndpoint = endpoint(client, blob_refs=True)
        with run_case_files():
            await call_model(handler, picture_case())
            await call_model(handler, picture_case())

    # The path is chosen once: one upload try, then every call inline, with no token.
    assert len(gateway.uploads) == 1
    for call in gateway.calls:
        assert PNG_URI in call.content.decode()
        assert TOKEN_HEADER not in call.headers


async def test_a_refused_upload_fails_the_call_by_the_gateways_code_before_any_chat_call() -> None:
    # WHY permanent: a file over the 15,000,000-byte upload cap would be refused on every try,
    # and it is over the 12 MiB inline cap too, so there is no path that could carry it.
    gateway = FakeGateway(upload_status=413, upload_code="blob_too_large")
    async with gateway.client() as client:
        handler: _ModelEndpoint = endpoint(client, blob_refs=True)
        with run_case_files(), pytest.raises(ResolutionError) as refused:
            await call_model(handler, picture_case())

    assert refused.value.code == "blob_too_large"
    assert refused.value.permanent is True
    assert gateway.calls == []


async def test_an_upload_whose_bytes_do_not_hash_to_its_digest_is_refused_for_good() -> None:
    # INVARIANT: the fake refuses a mislabelled file as the real route does (422
    # blob_digest_mismatch), so every test here would go red on an Engine that labelled a file
    # with the wrong digest; and a mismatch is never retried, since it fails on every try.
    gateway = FakeGateway()
    wrong: str = hashlib.sha256(b"another file").hexdigest()
    async with gateway.client() as client:
        uploader = gateway_transport._GatewayUploader(client, "run-token")
        with pytest.raises(ResolutionError) as refused:
            await uploader.upload(wrong, PNG_BYTES)

    assert refused.value.code == "blob_digest_mismatch"
    assert refused.value.permanent is True
    assert len(gateway.uploads) == 1


async def test_the_inline_path_refuses_an_oversize_case_before_any_model_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # STORY (decision 8): with references off, a Case over the inline cap would get a 413 on
    # every call; the run is refused by name when its Cases are served, with nothing spent.
    monkeypatch.setattr(picture_admission, "INLINE_CASE_LIMIT_BYTES", 100)
    gateway = FakeGateway()
    with pytest.raises(ResolutionError) as refused:
        await serve_cases(gateway_config(), case_rows(10, 101, 100), "3", gateway)

    assert refused.value.code == "intent_error"
    assert refused.value.permanent is True
    assert "Case 2 is 101 bytes" in str(refused.value)
    assert "Case 3" not in str(refused.value)
    assert gateway.calls == [] and gateway.uploads == []


async def test_the_inline_cap_reads_only_the_selected_cases_and_spares_the_reference_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(picture_admission, "INLINE_CASE_LIMIT_BYTES", 100)
    rows: str = case_rows(10, 101)
    # Case 2 is not selected, so it can never be sent. (A count serves the whole booklet and
    # url4 cuts it, so the served bytes still hold Case 2.)
    assert await serve_cases(gateway_config(), rows, "1", FakeGateway()) == rows
    # On the reference path a request carries a few-byte reference, so the inline cap is moot.
    assert await serve_cases(gateway_config(blob_refs=True), rows, "2", FakeGateway()) == rows


async def test_the_inline_cap_is_the_gateways_default_body_cap_less_the_request_headroom() -> None:
    # WHY read from source: aigateway is a separate uv project, not installed here (the approach
    # of test_picture_case_limits_fit_the_gateway.py). If the gateway's cap moves, this fails.
    config: Path = Path(__file__).resolve().parents[4] / "apps/aigateway/src/aigateway/config.py"
    (default,) = [
        keyword.value
        for node in ast.walk(ast.parse(config.read_text()))
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.target.id == "max_request_bytes"
        and isinstance(node.value, ast.Call)
        for keyword in node.value.keywords
        if keyword.arg == "default"
    ]
    assert ast.unparse(default) == "12 * 1024 * 1024"
    assert picture_admission.GATEWAY_BODY_CAP_BYTES == 12 * 1024 * 1024
    assert picture_admission.INLINE_CASE_LIMIT_BYTES == 12 * 1024 * 1024 - 256 * 1024


async def test_the_flag_is_on_unless_url4_toml_or_the_chart_turns_it_off() -> None:
    # INVARIANT: on by default (owner, 2 Dec 2026, as the chart since PR 9); the chart's
    # AIGATEWAY_BLOB_REFS beats the file, as every deploy-time aigateway value does
    # (`config._apply_env`); a typo fails at startup.
    table: dict[str, object] = {"default_route": f"/{MODEL}"}
    default: WorldConfig = parse_config({"aigateway": table}, {})
    assert default.aigateway is not None and default.aigateway.blob_refs is True
    assert _aigateway_config(default.aigateway).blob_refs is True
    off: WorldConfig = parse_config({"aigateway": {**table, "blob_refs": False}}, {})
    assert off.aigateway is not None and off.aigateway.blob_refs is False
    assert _aigateway_config(off.aigateway).blob_refs is False
    chart_off: WorldConfig = parse_config(
        {"aigateway": table}, {job_env.AIGATEWAY_BLOB_REFS: "false"}
    )
    assert chart_off.aigateway is not None and chart_off.aigateway.blob_refs is False
    chart_on: WorldConfig = parse_config(
        {"aigateway": {**table, "blob_refs": False}}, {job_env.AIGATEWAY_BLOB_REFS: "true"}
    )
    assert chart_on.aigateway is not None and chart_on.aigateway.blob_refs is True
    with pytest.raises(WorldConfigError, match="AIGATEWAY_BLOB_REFS"):
        parse_config({"aigateway": table}, {job_env.AIGATEWAY_BLOB_REFS: "yes"})


async def test_a_run_turned_inline_refuses_a_call_over_the_inline_cap_by_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # STORY (review of #2212): a reference world serves Cases up to the 28,000,000-byte sealed
    # cap unchecked. If the gateway has no upload route the run turns inline, and such a Case
    # would meet the gateway's 413 on every call; each call is refused by name, before it is sent.
    monkeypatch.setattr(picture_admission, "INLINE_CASE_LIMIT_BYTES", len(PNG_URI) - 1)
    gateway = FakeGateway(upload_status=404)
    async with gateway.client() as client:
        handler: _ModelEndpoint = endpoint(client, blob_refs=True)
        with run_case_files():
            # Call 1 turns the run inline; call 2 finds it inline already. Both are refused.
            for _call in range(2):
                with pytest.raises(ResolutionError) as refused:
                    await call_model(handler, picture_case())
                assert refused.value.code == "intent_error"
                assert refused.value.permanent is True
                assert f"Case files are {len(PNG_URI):,} bytes inline" in str(refused.value)

    assert len(gateway.uploads) == 1
    assert gateway.calls == []


async def test_a_run_turned_inline_still_sends_a_call_at_the_inline_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Boundary: a call exactly at the cap fits, as at run admission (`>` refuses, `==` sends).
    # Its text counts with its picture (review of #2222): picture + 55 bytes of strings.
    at_cap: int = message_bytes(json.loads(picture_case())["messages"])
    monkeypatch.setattr(picture_admission, "INLINE_CASE_LIMIT_BYTES", at_cap)
    gateway = FakeGateway(upload_status=404)
    async with gateway.client() as client:
        handler: _ModelEndpoint = endpoint(client, blob_refs=True)
        with run_case_files():
            await call_model(handler, picture_case())

    assert len(gateway.calls) == 1
    assert PNG_URI in gateway.calls[0].content.decode()
