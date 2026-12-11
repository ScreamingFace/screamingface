"""The credential lane end to end: header -> scope -> /syfthub in local mode, and the token in no
log and no aigateway header (SyftHub route, plan U2, SC-3, SC-16, SC-18, SC-19, SC-20).

Offline throughout: the Hub and the Space are one `FakeHub` behind an `httpx.MockTransport`, and
aigateway is never called (the expressions name only `/syfthub`).

WHY the patched `build_syfthub_client`: local mode builds its worlds with no transport argument,
so the test wraps the real builder and hands it the fake's transport. The U1 review accepted this
seam; it adds no production seam.
"""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from syfthub.testing import FakeHub

from screamingface_engine import job_env
from screamingface_engine.auth import JwtCodec
from screamingface_engine.config import Settings
from screamingface_engine.local import create_local_app
from screamingface_engine.logs import APP_LOGGER
from screamingface_engine.request_scope import RequestScope, forwarded_headers
from screamingface_engine.runner.main import request_scope_from_env
from screamingface_engine.runner_queue import decode_message, encode_message
from screamingface_engine.world import connector, gateway_transport
from screamingface_engine.world.config import SyftHubSettings

TOKEN = "syfthub-pat-SECRET-7f3a"
# FakeHub().url is "https://hub.test", so the credential key is its host, as in test_syfthub_world.
HUB_HOST = "hub.test"
CREDS = {HUB_HOST: TOKEN}
SPACE = "https://alice.space.test"
EXPRESSION = "/syfthub(alice/notes)!'what happened'"
EXPECTED = "[1] (alice/notes) Doc\nDoc text"
MISSING = "syfthub_credential_missing"
IDENTITY = {"X-User-Email": "a@b.c"}
_WORLD = (
    '[aigateway]\nbase_url = "http://aigateway.test"\n'
    'default_route = "/anthropic/claude-haiku-4-5"\n'
)


def _header() -> str:
    """A well-formed URL4-Auth-Token value for the FakeHub host, carrying TOKEN."""
    payload = {
        "target_identity": HUB_HOST,
        "target_type": "http_source",
        "credential_type": "Bearer",
        "credential_value": TOKEN,
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"{HUB_HOST}:{encoded}"


def _fake_hub() -> FakeHub:
    fake = FakeHub()
    assert httpx.URL(fake.url).host == HUB_HOST
    fake.add_source("alice", "notes")
    fake.space("alice").reply(
        "notes",
        documents=[{"content": "Doc text", "score": 0.9, "metadata": {"title": "Doc"}}],
    )
    return fake


def _route_to(fake: FakeHub, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every SyftHub client the local worlds build talks to `fake`."""
    real = connector.build_syfthub_client

    def _build(
        settings: SyftHubSettings, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> httpx.AsyncClient | None:
        del transport  # production passes none; the fake replaces it
        return real(settings, transport=httpx.MockTransport(fake.handle))

    monkeypatch.setattr(connector, "build_syfthub_client", _build)


@asynccontextmanager
async def _local_client(
    tmp_path: Path, fake: FakeHub, settings: Settings
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    """The local App, started, with a client on it. Its env names the FakeHub and the Space."""
    path = tmp_path / "url4.toml"
    path.write_text(_WORLD, encoding="utf-8")
    env = {
        job_env.RUNNER_CONFIG: str(path),
        job_env.SYFTHUB_URL: fake.url,
        job_env.SYFTHUB_SPACE_URL: SPACE,
    }
    app = create_local_app(settings, env=env)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://app.test") as client:
            yield app, client


async def _eval(client: httpx.AsyncClient, headers: dict[str, str]) -> httpx.Response:
    """The local eval path: the shared node answers in the request."""
    return await client.get("/v1", params={"q": EXPRESSION}, headers=headers)


async def _run(
    client: httpx.AsyncClient, settings: Settings, topic: str, headers: dict[str, str]
) -> httpx.Response:
    """A sync run start: the in-process runner builds the run env, and the run reads its scope
    from that env (`request_scope_from_env`) before the world answers."""
    codec = JwtCodec(
        secret=settings.jwt_secret,
        iat_window_s=settings.iat_window_s,
        capability_lifetime_s=settings.capability_lifetime_s,
    )
    capability = codec.sign(topic, datetime.now(UTC))
    return await client.get(
        "/", params={"q": EXPRESSION}, headers={**headers, "URL4-Capability": capability}
    )


def _settings() -> Settings:
    return Settings(jwt_secret="s" * 32)


# --- SC-3: the queue message round trip ---------------------------------------------------------


def test_the_queue_message_credential_comes_back_in_the_run_scope() -> None:
    """SC-3: encode -> decode -> request_scope_from_env gives the same credential mapping."""
    env = decode_message(encode_message("t", "'hi'", 60, source_credentials=CREDS))

    assert request_scope_from_env(env).source_credentials == CREDS


# --- SC-16: the credential never reaches an aigateway header ------------------------------------


def test_the_mount_does_not_forward_the_credential_header() -> None:
    """SC-16 (a): forwarded_headers drops URL4-Auth-Token and keeps the verified identity."""
    out = forwarded_headers(
        [("URL4-Auth-Token", _header()), ("Cache-Control", "no-store")],
        verified_identity=IDENTITY,
    )

    assert all(name.lower() != "url4-auth-token" for name, _ in out)
    assert all(TOKEN not in value and _header() not in value for _, value in out)


def test_the_aigateway_headers_hold_only_the_identity() -> None:
    """SC-16 (b): the aigateway request headers hold the identity and never the credential."""
    scope = RequestScope(origin="run", identity_headers=IDENTITY, source_credentials=CREDS)

    headers = gateway_transport._headers(scope)  # noqa: SLF001 - the one header builder

    assert headers == IDENTITY
    assert all(TOKEN not in value for value in headers.values())


def test_the_upstream_headers_drop_the_credential_header() -> None:
    """SC-16 (c): job_env.upstream_headers keeps the identity and drops URL4-Auth-Token."""
    identity = {**IDENTITY, "URL4-Auth-Token": _header()}

    assert job_env.upstream_headers(identity, None) == IDENTITY


# --- SC-18: with the header, both local paths answer the documents ------------------------------


@pytest.mark.asyncio
async def test_the_local_eval_path_answers_the_documents_with_the_header(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SC-18 (sync path): GET /v1 with the header gives 200 and the Space documents."""
    fake = _fake_hub()
    _route_to(fake, monkeypatch)
    async with _local_client(tmp_path, fake, _settings()) as (_app, client):
        resp = await _eval(client, {"URL4-Auth-Token": _header()})

    assert resp.status_code == 200
    assert resp.text == EXPECTED


@pytest.mark.asyncio
async def test_a_local_run_answers_the_documents_with_the_header(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SC-18 (run path): a real sync `GET /?q=` start on the local App, with a signed capability.

    The preferred path of the task, not the `_env`/`_factory` fallback: the in-process runner
    writes the credential into the run env, and the run reads it back with
    `request_scope_from_env` before the world calls the FakeHub.
    """
    fake = _fake_hub()
    _route_to(fake, monkeypatch)
    settings = _settings()
    async with _local_client(tmp_path, fake, settings) as (_app, client):
        resp = await _run(client, settings, "t-syfthub", {"URL4-Auth-Token": _header()})

    assert resp.status_code == 200
    assert resp.text == EXPECTED
    assert any(call.path.endswith("/query") for call in fake.calls)


# --- SC-19: without the header, both paths fail before any Hub request ---------------------------


@pytest.mark.asyncio
async def test_the_local_eval_path_without_the_header_reports_the_missing_credential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SC-19 (sync path): no header gives syfthub_credential_missing and no Hub request."""
    fake = _fake_hub()
    _route_to(fake, monkeypatch)
    async with _local_client(tmp_path, fake, _settings()) as (_app, client):
        resp = await _eval(client, {})

    assert resp.status_code != 200
    assert resp.json()["error"]["code"] == MISSING
    assert fake.calls == []


@pytest.mark.asyncio
async def test_a_local_run_without_the_header_fails_with_the_missing_credential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SC-19 (run path): the run fails with syfthub_credential_missing, in the terminal frame
    and in the HTTP body (the code is an engine code, so the REST boundary shows it)."""
    fake = _fake_hub()
    _route_to(fake, monkeypatch)
    settings = _settings()
    async with _local_client(tmp_path, fake, settings) as (app, client):
        resp = await _run(client, settings, "t-no-cred", {})
        terminal = await app.state.stream.last_frame("t-no-cred")

    assert resp.status_code != 200
    assert resp.json()["code"] == MISSING
    assert TOKEN not in resp.text
    assert terminal is not None
    assert terminal.data.status == "failed"
    assert terminal.data.error.code == MISSING
    assert fake.calls == []


# --- SC-20: the token is in no log line --------------------------------------------------------


@pytest.mark.asyncio
async def test_the_local_paths_log_neither_the_token_nor_the_header(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """SC-20: at DEBUG, the SC-18 eval and run paths log neither TOKEN nor the header value."""
    fake = _fake_hub()
    _route_to(fake, monkeypatch)
    settings = _settings()
    caplog.set_level(logging.DEBUG)
    async with _local_client(tmp_path, fake, settings) as (_app, client):
        # WHY again after the build: create_local_app sets the engine logger to INFO.
        caplog.set_level(logging.DEBUG, logger=APP_LOGGER)
        evaluated = await _eval(client, {"URL4-Auth-Token": _header()})
        ran = await _run(client, settings, "t-log", {"URL4-Auth-Token": _header()})

    assert (evaluated.text, ran.text) == (EXPECTED, EXPECTED)
    # The capture is not empty: the run's own lines reached it.
    assert "run terminated" in caplog.text
    assert TOKEN not in caplog.text
    assert _header() not in caplog.text
