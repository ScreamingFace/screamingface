"""The credential lane, part 3: the run producer and the sync producer read the caller's source
credential (SyftHub route, plan U2, PD11, SC-3, SC-9)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx
import pytest
from starlette.datastructures import Headers

from screamingface_engine import job_env
from screamingface_engine.config import Settings
from screamingface_engine.local import create_local_app
from screamingface_engine.request_scope import request_scope_from_headers
from screamingface_engine.runner.main import RunnerConfigError, request_scope_from_env
from screamingface_engine.source_credentials import (
    SourceCredentialError,
    source_credentials_to_env,
)

TOKEN = "syfthub-pat-SECRET-7f3a"
CREDS = {"hub.test": TOKEN}
BAD = "hub.test:@@@!!"


def _header(host: str = "hub.test", token: str = TOKEN) -> str:
    """A well-formed ``URL4-Auth-Token`` value for one host."""
    payload = {
        "target_identity": host,
        "target_type": "http_source",
        "credential_type": "Bearer",
        "credential_value": token,
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")
    return f"{host}:{encoded}"


def test_the_run_producer_reads_the_credential_into_the_scope() -> None:
    """SC-3: the run producer reads the source credential from the env key into the scope."""
    scope = request_scope_from_env(source_credentials_to_env(CREDS))

    assert scope.source_credentials == CREDS


def test_a_run_without_the_key_has_no_credential() -> None:
    """SC-3: a run whose env has no source credential key has an empty credential mapping."""
    assert request_scope_from_env({}).source_credentials == {}


@pytest.mark.parametrize(
    "stored",
    [
        "not json " + TOKEN,
        f'["{TOKEN}"]',
        f'{{"hub.test": ["{TOKEN}"]}}',
        '{"hub.test": ""}',
    ],
)
def test_a_malformed_credential_env_refuses_the_run_without_its_value(stored: str) -> None:
    """SC-3: a malformed credential env value refuses the run, names the key, never the value."""
    with pytest.raises(RunnerConfigError, match="URL4_CLOUD_SOURCE_CREDENTIALS") as exc:
        request_scope_from_env({job_env.SOURCE_CREDENTIALS: stored})

    assert TOKEN not in str(exc.value)


def test_the_sync_producer_reads_the_credential_from_the_request_headers() -> None:
    """SC-9: the sync producer reads the URL4-Auth-Token header, from a Starlette view or a dict."""
    raw = Headers(raw=[(b"url4-auth-token", _header().encode())])

    assert request_scope_from_headers(raw).source_credentials == CREDS
    assert request_scope_from_headers({"URL4-Auth-Token": _header()}).source_credentials == CREDS
    assert request_scope_from_headers({}).source_credentials == {}


def test_the_sync_producer_refuses_a_malformed_or_repeated_header() -> None:
    """SC-9: a malformed header, or one sent twice, refuses the sync request."""
    with pytest.raises(SourceCredentialError):
        request_scope_from_headers({"URL4-Auth-Token": BAD})

    repeated = Headers(
        raw=[
            (b"url4-auth-token", _header().encode()),
            (b"url4-auth-token", _header().encode()),
        ]
    )
    with pytest.raises(SourceCredentialError):
        request_scope_from_headers(repeated)


def _write_world(tmp_path: Path) -> Path:
    """The same one-route world file that tests/unit/test_run_path_fixes.py writes."""
    path = tmp_path / "url4.toml"
    path.write_text(
        '[aigateway]\nbase_url = "http://aigateway.test"\n'
        'default_route = "/anthropic/claude-haiku-4-5"\n',
        encoding="utf-8",
    )
    return path


@pytest.mark.asyncio
async def test_the_local_eval_path_refuses_a_malformed_header_with_400(tmp_path: Path) -> None:
    """SC-9: the local eval path answers 400 malformed_header and never echoes the header value."""
    app = create_local_app(
        Settings(jwt_secret="s" * 32),
        env={job_env.RUNNER_CONFIG: str(_write_world(tmp_path))},
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://app.test") as client:
            resp = await client.get(
                "/v1",
                params={"q": "'hello'"},
                headers={"URL4-Auth-Token": BAD},
            )

    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "malformed_header"
    assert "@@@" not in resp.text


@pytest.mark.asyncio
async def test_the_local_eval_path_accepts_a_valid_header(tmp_path: Path) -> None:
    """SC-9: the local eval path accepts a well-formed header and answers the query."""
    app = create_local_app(
        Settings(jwt_secret="s" * 32),
        env={job_env.RUNNER_CONFIG: str(_write_world(tmp_path))},
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://app.test") as client:
            resp = await client.get(
                "/v1",
                params={"q": "'hello'"},
                headers={"URL4-Auth-Token": _header()},
            )

    assert resp.status_code == 200
    assert resp.text == "hello"
