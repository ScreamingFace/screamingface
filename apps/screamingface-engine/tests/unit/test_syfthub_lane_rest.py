"""The credential lane, part 4: the run route and the mount calls read URL4-Auth-Token
(SyftHub route, plan U2, SC-5, SC-6, SC-20)."""

from __future__ import annotations

import base64
import json
import logging
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from _fakes import FixedGate, RecordingJobRunner
from fastapi import FastAPI
from httpx import ASGITransport
from test_mount_routes import EMAIL, _app, _client, _error, _ok

from screamingface_engine.app import create_app
from screamingface_engine.auth import JwtCodec
from screamingface_engine.config import Settings
from screamingface_engine.testing import InMemoryEventStream

SECRET = "syfthub-lane-rest-secret"
WINDOW_S = 60
LIFETIME_S = 58_800
T0 = datetime(2026, 12, 5, 9, 0, 0, tzinfo=UTC)
TOKEN = "syfthub-pat-SECRET-7f3a"
CREDS = {"hub.test": TOKEN}
BAD = "hub.test:@@@!!"


def _header() -> str:
    """A well-formed URL4-Auth-Token value for hub.test, carrying TOKEN."""
    payload = {
        "target_identity": "hub.test",
        "target_type": "http_source",
        "credential_type": "Bearer",
        "credential_value": TOKEN,
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"hub.test:{encoded}"


class _CredentialRunner(RecordingJobRunner):
    """Records the source credential the route hands the port. A subclass, as `_fakes` asks."""

    def __init__(self) -> None:
        super().__init__()
        self.credentials: list[Any] = []

    async def schedule(self, topic: str, url4: str, deadline_s: int, **kwargs: Any) -> str:
        self.credentials.append(kwargs.get("source_credentials"))
        return await super().schedule(topic, url4, deadline_s, **kwargs)


async def _start(
    runner: RecordingJobRunner, topic: str, headers: list[tuple[str, str]]
) -> httpx.Response:
    app: FastAPI = create_app(
        Settings(jwt_secret=SECRET, iat_window_s=WINDOW_S),
        stream=InMemoryEventStream(),
        job_runner=runner,
        clock=lambda: T0,
        interest=FixedGate(),
    )
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.get(
            "/",
            params={"q": "gpt(hi)"},
            headers=[
                (
                    "URL4-Capability",
                    JwtCodec(
                        secret=SECRET, iat_window_s=WINDOW_S, capability_lifetime_s=LIFETIME_S
                    ).sign(topic, T0),
                ),
                ("Prefer", "respond-async"),
                *headers,
            ],
        )


@pytest.mark.asyncio
async def test_the_run_route_schedules_the_run_with_the_credential() -> None:
    """SC-5: a well-formed header reaches the job runner as the source credential."""
    runner = _CredentialRunner()

    resp = await _start(runner, "cred-ok", [("URL4-Auth-Token", _header())])

    assert resp.status_code == 202
    assert runner.credentials == [CREDS]


@pytest.mark.asyncio
async def test_the_run_route_schedules_a_run_without_a_header_with_no_credential() -> None:
    """SC-5: no header is a normal run, with no source credential."""
    runner = _CredentialRunner()

    resp = await _start(runner, "cred-absent", [])

    assert resp.status_code == 202
    assert runner.credentials == [None]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "headers",
    [
        [("URL4-Auth-Token", BAD)],
        [("URL4-Auth-Token", _header()), ("URL4-Auth-Token", _header())],
    ],
    ids=["malformed", "repeated"],
)
async def test_the_run_route_refuses_a_malformed_header_and_schedules_nothing(
    headers: list[tuple[str, str]],
) -> None:
    """SC-5: a malformed or repeated header is a 400 malformed_header, and no run is queued."""
    runner = _CredentialRunner()

    resp = await _start(runner, "cred-bad", headers)

    assert resp.status_code == 400
    assert resp.json()["code"] == "malformed_header"
    assert runner.scheduled == []
    assert TOKEN not in resp.text
    assert "@@@" not in resp.text


@pytest.mark.asyncio
async def test_the_run_route_logs_no_token(caplog: pytest.LogCaptureFixture) -> None:
    """SC-20: a successful start logs neither the token nor the header value."""
    caplog.set_level(logging.DEBUG)
    runner = _CredentialRunner()

    resp = await _start(runner, "cred-log", [("URL4-Auth-Token", _header())])

    assert resp.status_code == 202
    assert TOKEN not in caplog.text
    assert _header() not in caplog.text


@pytest.mark.asyncio
async def test_a_mount_call_carries_the_credential_and_only_the_verified_identity() -> None:
    """SC-6: the mount run gets the credential; no other caller header reaches the run."""
    app, runner = _app(_ok("x"))
    headers = {
        **EMAIL,
        "URL4-Auth-Token": _header(),
        "Cookie": "s=1",
        "Authorization": "Bearer t",
    }
    async with _client(app) as client:
        resp = await client.get("/v1/chat/completions?q=(a)!b", headers=headers)

    assert resp.status_code == 200
    (run,) = runner.scheduled
    assert run["source_credentials"] == CREDS
    assert run["identity"] == {"X-User-Email": EMAIL["X-User-Email"]}
    flat = json.dumps({k: v for k, v in run.items() if k != "source_credentials"}, default=str)
    assert "Bearer t" not in flat
    assert "s=1" not in flat
    assert TOKEN not in flat


@pytest.mark.asyncio
async def test_a_mount_call_without_the_header_has_no_credential() -> None:
    """SC-6: a mount call without the header carries no source credential."""
    app, runner = _app(_ok("x"))
    async with _client(app) as client:
        resp = await client.get("/v1/chat/completions?q=(a)!b", headers=EMAIL)

    assert resp.status_code == 200
    (run,) = runner.scheduled
    assert run["source_credentials"] is None


@pytest.mark.asyncio
async def test_a_mount_call_with_a_malformed_header_is_400_and_queues_nothing() -> None:
    """SC-6: a malformed header is a 400 malformed_header before anything is queued."""
    app, runner = _app(_ok("x"))
    async with _client(app) as client:
        resp = await client.get(
            "/v1/chat/completions?q=(a)!b", headers={**EMAIL, "URL4-Auth-Token": BAD}
        )

    assert resp.status_code == 400
    assert _error(resp)["code"] == "malformed_header"
    assert runner.scheduled == []
    assert "@@@" not in resp.text
