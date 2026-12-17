"""The credential lane, part 7: POST /runs keeps the caller's source credential in the Run row,
and no run API body shows it (SyftHub route, plan U2, SC-10, SC-11, SC-12, SC-15, SC-20)."""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from run_registry_support import (
    DATABASES,
    Registry,
    open_registry,
    postgres_server,  # noqa: F401  (a fixture the Postgres parameter requests)
)
from test_runs_routes import ALICE, BODY, _Engine

from screamingface_engine.artifacts.run_results import FilesystemRunResultStore
from screamingface_engine.logs import APP_LOGGER
from screamingface_engine.runs.models import Run

TOKEN = "syfthub-pat-SECRET-7f3a"
COMPACT = '{"hub.test":"syfthub-pat-SECRET-7f3a"}'
BAD = "hub.test:@@@!!"
HEADER = "URL4-Auth-Token"


def _header(token: str = TOKEN) -> str:
    """A well-formed URL4-Auth-Token value for hub.test, carrying `token`."""
    payload = {
        "target_identity": "hub.test",
        "target_type": "http_source",
        "credential_type": "Bearer",
        "credential_value": token,
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"hub.test:{encoded}"


@pytest_asyncio.fixture(params=DATABASES)
async def registry(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Registry]:
    async for opened in open_registry(request, tmp_path):
        yield opened


@pytest.mark.asyncio
async def test_post_runs_stores_the_credential_in_the_run_row(registry: Registry) -> None:
    """SC-10: the Run row keeps the credential as its compact JSON text."""
    engine = _Engine(registry)

    resp = await engine.create(headers={**ALICE, HEADER: _header()})

    assert resp.status_code == 201
    assert (await Run.get(id=resp.json()["id"])).source_credentials == COMPACT


@pytest.mark.asyncio
async def test_post_runs_without_the_header_leaves_the_column_null(registry: Registry) -> None:
    """SC-10: a Run registered without the header has no credential in its row."""
    engine = _Engine(registry)

    resp = await engine.create()

    assert resp.status_code == 201
    assert (await Run.get(id=resp.json()["id"])).source_credentials is None


@pytest.mark.asyncio
@pytest.mark.parametrize("repeated", [False, True], ids=["malformed-value", "repeated-header"])
async def test_post_runs_refuses_a_malformed_header_and_registers_nothing(
    registry: Registry, tmp_path: Path, repeated: bool
) -> None:
    """SC-11: a malformed or repeated header gives 400 malformed_header; no Run and no context
    is stored, and the refusal does not echo the header value."""
    engine = _Engine(registry)
    engine.app.state.run_results = FilesystemRunResultStore(tmp_path / "results")

    if repeated:
        resp = await engine.client.post(
            "/runs",
            json={**BODY, "context": "ctx"},
            headers=[
                *ALICE.items(),
                (HEADER, _header()),
                (HEADER, _header()),
            ],
        )
    else:
        resp = await engine.create(headers={**ALICE, HEADER: BAD}, context="ctx")

    assert resp.status_code == 400
    assert resp.json()["code"] == "malformed_header"
    assert resp.headers["Cache-Control"] == "private, no-store"
    assert await Run.all().count() == 0
    assert not [p for p in (tmp_path / "results").rglob("*") if p.is_file()]
    assert "@@@" not in resp.text


@pytest.mark.asyncio
async def test_a_second_post_with_the_same_client_key_does_not_change_the_stored_credential(
    registry: Registry,
) -> None:
    """SC-12: a repeated client_key answers the first Run, and its stored credential stays."""
    engine = _Engine(registry)

    first = await engine.create(headers={**ALICE, HEADER: _header()})
    second = await engine.create(headers={**ALICE, HEADER: _header(token="other-token")})

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert (await Run.get(id=first.json()["id"])).source_credentials == COMPACT


@pytest.mark.asyncio
async def test_no_run_api_body_shows_the_token_or_the_column(registry: Registry) -> None:
    """SC-15: the POST, the list, the Run and its summary answers show neither the token nor
    the column name."""
    engine = _Engine(registry)
    created = await engine.create(headers={**ALICE, HEADER: _header()})
    run_id = created.json()["id"]

    answers = [
        created,
        await engine.client.get("/runs", headers=ALICE),
        await engine.client.get(f"/runs/{run_id}", headers=ALICE),
        await engine.client.get(f"/runs/{run_id}?view=summary", headers=ALICE),
    ]

    for resp in answers:
        assert TOKEN not in resp.text
        assert "source_credentials" not in resp.text


@pytest.mark.asyncio
async def test_post_runs_logs_no_token(
    registry: Registry, caplog: pytest.LogCaptureFixture
) -> None:
    """SC-20: no log record of the create shows the token."""
    # Any record a deployment could emit, and more.
    caplog.set_level(logging.INFO)
    # WHY: the DB driver logs its bound parameters only at DEBUG, on its own logger, and no
    # deployment routes that logger to an output; the Engine's own tree is captured at DEBUG.
    caplog.set_level(logging.DEBUG, logger=APP_LOGGER)
    engine = _Engine(registry)

    resp = await engine.create(headers={**ALICE, HEADER: _header()})

    assert resp.status_code == 201
    assert TOKEN not in caplog.text


@pytest.mark.asyncio
async def test_the_openapi_names_the_malformed_header_refusal() -> None:
    """SC-11: the OpenAPI answer for POST /runs names the malformed_header refusal."""
    engine = _Engine(None)

    responses = engine.app.openapi()["paths"]["/runs"]["post"]["responses"]

    assert "malformed_header" in responses["400"]["description"]
