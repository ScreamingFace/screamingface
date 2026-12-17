"""The credential lane, part 5: the chat path reads URL4-Auth-Token (SyftHub route, plan U2,
SC-7)."""

from __future__ import annotations

import base64
import json
from typing import Any

import pytest
from _chat_app import EMAIL, answered, body, chat_app, ended, error, post
from _chat_world import chat_store, ingest_chat_input
from _syfthub_benchmark import BenchmarkGateway, syfthub_world
from syfthub.testing import FakeHub

from screamingface_engine.request_scope import RequestScope, request_scope
from screamingface_engine.rest.chat_errors import FIXED_MESSAGES
from screamingface_engine.world.chat_turn import chat_run_scope, chat_turn_target
from url4.peer import dispatch_direct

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


@pytest.mark.asyncio
async def test_the_chat_path_schedules_the_run_with_the_credential() -> None:
    """SC-7: a chat request with a valid header schedules its run with the caller's credential."""
    ca = chat_app(answered())
    resp = await post(ca.app, body(), headers={**EMAIL, "URL4-Auth-Token": _header()})

    assert resp.status_code == 200
    assert ca.runner.scheduled[0]["source_credentials"] == CREDS


@pytest.mark.asyncio
async def test_the_chat_path_without_the_header_has_no_credential() -> None:
    """SC-7: a chat request without the header schedules its run with no credential."""
    ca = chat_app(answered())
    await post(ca.app, body())

    assert ca.runner.scheduled[0]["source_credentials"] is None


@pytest.mark.asyncio
async def test_the_chat_path_refuses_a_malformed_header_before_any_work() -> None:
    """SC-7: a malformed header gives 400 malformed_header, with no input record and no run."""
    ca = chat_app(answered())
    resp = await post(ca.app, body(), headers={**EMAIL, "URL4-Auth-Token": BAD})

    assert resp.status_code == 400
    assert error(resp)["code"] == "malformed_header"
    assert error(resp)["message"] == FIXED_MESSAGES["malformed_header"]
    assert ca.runner.attempted == []
    assert ca.objects.objects == {}
    assert "@@@" not in resp.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "code", ["syfthub_credential_missing", "syfthub_credential_refused", "syfthub_unconfigured"]
)
async def test_the_chat_path_gives_the_code_of_a_failed_source_call(code: str) -> None:
    """SC-35: a chat run that the route fails gives the code of the route to the chat caller.

    WHY a test: the `sf` client shows this code to its user, so the chat path must keep it and
    must not replace it with `internal_error`.
    """
    text = "the request has no URL4-Auth-Token credential for the SyftHub Hub"
    ca = chat_app(ended("failed", code, message=text, permanent=True))
    resp = await post(ca.app, body())

    assert resp.status_code == 502
    assert error(resp)["code"] == code
    assert error(resp)["message"] == text
    assert resp.headers["x-should-retry"] == "false"


async def _chat_turn_to_hub(fake: FakeHub, history: list[dict[str, Any]], recipe: str) -> None:
    """One chat turn of `recipe` on `history`, on a world with the route and a mock aigateway."""
    async with syfthub_world(fake, BenchmarkGateway(), space="https://nasa.space.test") as node:
        scope = RequestScope(origin="run", source_credentials=CREDS)
        ref, reader = ingest_chat_input(chat_store()[0], history)
        with request_scope(scope), chat_run_scope(reader):
            await dispatch_direct(node, chat_turn_target(ref, recipe))


@pytest.mark.asyncio
async def test_a_chat_run_sends_the_last_user_message_to_the_hub() -> None:
    """SC-36: a chat run with `/syfthub(nasa/news)!'$input'` gives the Hub the last user message,
    and not the JSON of the conversation (plan PD28, spec D16.2, F28).
    """
    fake = FakeHub()
    fake.add_source("nasa", "news")
    fake.space("nasa").reply(
        "news", documents=[{"content": "Doc text", "score": 0.9, "metadata": {"title": "Doc"}}]
    )
    history = [
        {"role": "user", "content": "first question"},
        {"role": "assistant", "content": "an earlier answer"},
        {"role": "user", "content": "what launched today"},
    ]
    await _chat_turn_to_hub(fake, history, "/syfthub(nasa/news)!'$input'")

    queries = [c.json_body for c in fake.calls if c.path.endswith("/query")]
    assert len(queries) == 1
    assert queries[0]["messages"] == "what launched today"
    assert "schema" not in queries[0]["messages"]
    assert "first question" not in queries[0]["messages"]
