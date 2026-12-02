"""Classification capture through the live route and frozen-copy store."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from aigateway.core.frozen_copy.store import FrozenCopySealed, FrozenCopyStore, request_digest
from aigateway.routes import classifications
from tests.unit.test_frozen_copy_support import (
    ATTEMPT_HEADER,
    BINDING_HEADER,
    CAPTURE_HEADER,
    CASE_A,
    COPY_HEADER,
    OCCURRENCE_HEADER,
    account_id_of,
    classification_call_key,
    seal_copy,
    seed_copy,
    stored_entries,
)

PATH = "/v1/classifications"
BODY = {"model": "anthropic/test-classifier", "input": "a clear answer"}
ANSWER = {"model": BODY["model"], "scores": [{"label": "positive", "score": 1.0}]}
SECRET = "synthetic-test-credential"


@pytest.fixture
def capture_route(authenticated_client: TestClient, monkeypatch: pytest.MonkeyPatch):
    app = authenticated_client.app
    assert isinstance(app, FastAPI)
    plugin = app.state.providers.get("anthropic")
    assert plugin is not None
    contracts = ("text", "choice")
    entry = SimpleNamespace(model_name=BODY["model"], input_contracts=contracts, limits=None)
    monkeypatch.setattr(plugin, "register_classifiers", lambda: [entry])
    monkeypatch.setattr(classifications, "permits", Mock(return_value=True))
    auth = SimpleNamespace(headers={"Authorization": f"Bearer {SECRET}", "X-Provider-Key": SECRET})
    access = SimpleNamespace(
        resolve=AsyncMock(), auth_mode=Mock(), authorize=AsyncMock(return_value=auth)
    )
    monkeypatch.setattr(classifications, "provider_access_for", lambda _app: access)
    dispatch = AsyncMock(return_value=ANSWER)
    monkeypatch.setattr(classifications, "dispatch_classification", dispatch)
    return authenticated_client, dispatch


def _headers(copy_id: str, *, binding: str = "router_2", attempt: int | None = 2) -> dict[str, str]:
    return {COPY_HEADER: copy_id, **classification_call_key(CASE_A, 3, binding, attempt)}


def test_capture_stores_only_the_snapshot_under_the_exact_call_identity(capture_route) -> None:
    client, dispatch = capture_route
    copy = seed_copy(client, account_id_of(client), [], seal=False)
    for binding, attempt in (("router_2", 2), ("router_3", 2), ("router_2", None)):
        headers = _headers(copy, binding=binding, attempt=attempt)
        response = client.post(PATH, json=BODY, headers=headers)
        assert (response.status_code, response.json()) == (200, ANSWER)
        assert response.headers.get(CAPTURE_HEADER) == "stored"

    live = dispatch.await_args.args[-1]
    assert live["api_key"] == SECRET
    assert live["extra_headers"] == {"X-Provider-Key": SECRET}
    rows = stored_entries(client, copy)
    keys = [("router_2", 2), ("router_3", 2), ("router_2", None)]
    assert len(rows) == len(keys)
    for row, (binding, attempt) in zip(rows, keys, strict=True):
        assert (row["kind"], row["case_key"], row["occurrence"]) == ("classify", CASE_A, 3)
        assert (row["request"], row["response"], row["status_code"]) == (BODY, ANSWER, 200)
        assert row["digest"] == request_digest("classify", BODY, attempt, binding=binding)
        assert SECRET not in repr(row)

    seal_copy(client, copy)
    path = f"/v1/frozen-copies/{copy}/classifications"
    replay = client.post(path, json=BODY, headers=_headers(copy))
    assert replay.status_code == 200
    assert {field: replay.json()[field] for field in ANSWER} == ANSWER
    assert dispatch.await_count == 3


def test_choice_snapshot_is_independent_of_the_provider_body(capture_route) -> None:
    client, dispatch = capture_route
    copy = seed_copy(client, account_id_of(client), [], seal=False)
    body = {
        "model": BODY["model"],
        "input": {
            "contract": "classification-choice-input-v1",
            "text": "a clear answer",
            "instructions": "select a label",
            "options": [{"label": "positive", "description": "a clear response"}],
        },
    }

    async def classify(*args: Any) -> dict[str, Any]:
        args[-1]["input"]["options"][0]["description"] = "dispatch-local change"
        return ANSWER

    dispatch.side_effect = classify
    response = client.post(PATH, json=body, headers=_headers(copy))
    assert response.headers.get(CAPTURE_HEADER) == "stored"
    (row,) = stored_entries(client, copy)
    assert row["request"] == body


def test_unmarked_call_does_no_capture_io(capture_route, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = capture_route
    store = Mock(side_effect=AssertionError("unmarked call opened capture store"))
    monkeypatch.setattr(classifications, "frozen_copy_store_for", store)
    monkeypatch.setattr(FrozenCopyStore, "get", AsyncMock(side_effect=AssertionError("lookup")))
    monkeypatch.setattr(FrozenCopyStore, "capture", AsyncMock(side_effect=AssertionError("insert")))

    response = client.post(PATH, json=BODY, headers=classification_call_key())
    assert (response.status_code, response.json()) == (200, ANSWER)
    assert CAPTURE_HEADER not in response.headers
    store.assert_not_called()
    # An absent status is read as missing by the capture consumer.
    assert response.headers.get(CAPTURE_HEADER, "missing") == "missing"


@pytest.mark.parametrize(
    "problem", ["binding", "attempt", "occurrence", "uuid", "unknown", "owner", "sealed"]
)
def test_refused_capture_keeps_the_live_answer(
    capture_route, provisioned_user_factory, problem: str
) -> None:
    client, dispatch = capture_route
    owner = account_id_of(client)
    if problem == "owner":
        owner = UUID(provisioned_user_factory("other-classifier-caller")["id"])
    copy = seed_copy(client, owner, [], seal=problem == "sealed")
    headers = _headers(copy)
    if problem == "binding":
        headers[BINDING_HEADER] = "router_01"
    elif problem == "attempt":
        headers[ATTEMPT_HEADER] = "1"
    elif problem == "occurrence":
        headers.pop(OCCURRENCE_HEADER)
    elif problem in {"uuid", "unknown"}:
        headers[COPY_HEADER] = "bad-id" if problem == "uuid" else str(uuid4())

    response = client.post(PATH, json=BODY, headers=headers)
    assert (response.status_code, response.json()) == (200, ANSWER)
    assert response.headers.get(CAPTURE_HEADER) == "refused"
    assert stored_entries(client, copy) == []
    dispatch.assert_awaited_once()


def test_provider_refusal_is_recorded_before_dispatch(capture_route, monkeypatch) -> None:
    client, dispatch = capture_route
    copy = seed_copy(client, account_id_of(client), [], seal=False)
    monkeypatch.setattr(classifications, "permits", Mock(return_value=False))

    response = client.post(PATH, json=BODY, headers=_headers(copy))
    assert response.status_code == 400
    assert response.headers.get(CAPTURE_HEADER) == "stored"
    (row,) = stored_entries(client, copy)
    assert (row["status_code"], row["response"]) == (400, response.json())
    dispatch.assert_not_awaited()


@pytest.mark.parametrize("stage", ["get", "capture", "sealed-race"])
def test_store_failure_does_not_replace_the_live_answer(capture_route, monkeypatch, caplog, stage):
    client, _ = capture_route
    copy = seed_copy(client, account_id_of(client), [], seal=False)
    error = FrozenCopySealed() if stage == "sealed-race" else RuntimeError(SECRET)
    method = "capture" if stage == "sealed-race" else stage
    monkeypatch.setattr(FrozenCopyStore, method, AsyncMock(side_effect=error))

    response = client.post(PATH, json=BODY, headers=_headers(copy))
    assert (response.status_code, response.json()) == (200, ANSWER)
    outcome = "refused" if stage == "sealed-race" else "failed"
    assert response.headers.get(CAPTURE_HEADER) == outcome
    assert stored_entries(client, copy) == []
    assert SECRET not in caplog.text


@pytest.mark.parametrize("status", [429, 499, 503])
def test_http_error_capture_preserves_detail_and_retry_after(capture_route, status: int) -> None:
    client, dispatch = capture_route
    copy = seed_copy(client, account_id_of(client), [], seal=False)
    detail: dict[str, Any] = {"code": "provider_error", "message": "test response"}
    dispatch.side_effect = HTTPException(status, detail=detail, headers={"rEtRy-AfTeR": "7"})

    response = client.post(PATH, json=BODY, headers=_headers(copy))
    assert (response.status_code, response.json(), response.headers["retry-after"]) == (
        status,
        {"detail": detail},
        "7",
    )
    rows = stored_entries(client, copy)
    if status == 499:
        assert response.headers.get(CAPTURE_HEADER) == "failed"
        assert rows == []
    else:
        assert response.headers.get(CAPTURE_HEADER) == "stored"
        (row,) = rows
        assert row["status_code"] == status
        assert row["response"] == {"detail": detail, "headers": {"Retry-After": "7"}}


def test_unexpected_error_is_recorded_as_the_sanitized_app_error(capture_route) -> None:
    client, dispatch = capture_route
    dispatch.side_effect = RuntimeError(SECRET)
    copy = seed_copy(client, account_id_of(client), [], seal=False)
    # Use the running app with its existing connection; only ASGI exception re-raise is disabled.
    client._transport.raise_server_exceptions = False
    response = client.post(PATH, json=BODY, headers=_headers(copy))
    assert response.status_code == 500
    assert response.headers.get(CAPTURE_HEADER) == "stored"
    (row,) = stored_entries(client, copy)
    assert row["status_code"] == 500
    assert row["response"] == {
        "detail": {
            "code": "gateway_internal_error",
            "message": "The gateway hit an unexpected error.",
        }
    }
    assert SECRET not in response.text
