"""The `/syfthub` handler: its checks, its answer and its failure codes (SyftHub route).

FEATURE: SyftHub route, plan unit U1, tests SR-7 to SR-24
(spec docs/spec/2026-12-03-syfthub-search-route.md).

WHY the handler is called directly: these checks are about the handler; the world wiring is in
test_syfthub_world.py.

INVARIANT: every refusal before the search makes no HTTP call.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

import httpx
import pytest
import syfthub
from frozen_copy_support import capture_scope, replay_scope
from syfthub import AsyncHub, Options, SyftHubError
from syfthub.testing import FakeHub

from screamingface_engine import job_env
from screamingface_engine.error_text import ENGINE_ERROR_CODES
from screamingface_engine.request_scope import RequestScope, request_scope
from screamingface_engine.world.config import SyftHubSettings
from screamingface_engine.world.syfthub_source import (
    CREDENTIAL_MISSING,
    CREDENTIAL_REFUSED,
    FROZEN_COPY_UNSUPPORTED,
    REQUEST_INVALID,
    RESULT_CAP_BYTES,
    SOURCE_UNAVAILABLE,
    TIME_LIMIT_S,
    UNAVAILABLE,
    UNCONFIGURED,
    SyftHubEndpoint,
    SyftHubOriginRefused,
    SyftHubPaymentRefused,
    build_syfthub_client,
)
from screamingface_engine.world.web_tools import truncate_tool_result
from url4.core.errors import ResolutionError

pytestmark = pytest.mark.asyncio

TOKEN = "syfthub-pat-SECRET-7f3a"
HUB = "https://hub.test"
SPACE = "https://alice.space.test"
SETTINGS = SyftHubSettings(hub_url=HUB, space_url=SPACE)
CREDS = {"hub.test": TOKEN}
Handler = Callable[[httpx.Request], Any]  # sync or async MockTransport handler


def _fake(documents: list[dict[str, Any]] | None = None) -> FakeHub:
    fake = FakeHub()
    fake.add_source("alice", "notes")
    if documents is None:
        documents = [{"content": "Doc text", "score": 0.9, "metadata": {"title": "Doc"}}]
    fake.space("alice").reply("notes", documents=documents)
    return fake


def _scope(**fields: Any) -> RequestScope:
    return RequestScope(origin="run", source_credentials=CREDS, **fields)


class _NoCall:
    """A transport handler that records each request; a refusal must leave it empty."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(500)


async def _call(
    handler: Handler,
    context: str = "alice/notes",
    intent: str = "what happened",
    params: dict[str, str] | None = None,
    *,
    scope: RequestScope | None = None,
    settings: SyftHubSettings = SETTINGS,
    time_limit_s: float = TIME_LIMIT_S,
) -> str:
    client = build_syfthub_client(settings, transport=httpx.MockTransport(handler))
    endpoint = SyftHubEndpoint(settings, client, time_limit_s=time_limit_s)
    try:
        with request_scope(scope if scope is not None else _scope()):
            return await endpoint(context, intent, params or {})
    finally:
        if client is not None:
            await client.aclose()


async def _refusal(handler: Handler, **kwargs: Any) -> ResolutionError:
    with pytest.raises(ResolutionError) as caught:
        await _call(handler, **kwargs)
    return caught.value


def _hub_source_answers(
    fake: FakeHub, answer: Callable[[httpx.Request], httpx.Response]
) -> Handler:
    """The fake, except that the Hub's read of alice/notes gets `answer`."""

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/endpoints/public/alice/notes":
            return answer(request)
        return fake.handle(request)

    return handle


def _connect_error(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("boom", request=request)


def _hub_403(fake: FakeHub) -> Handler:
    return _hub_source_answers(fake, lambda r: httpx.Response(403, json={"detail": "private"}))


def _hub_422(fake: FakeHub) -> Handler:
    return _hub_source_answers(fake, lambda r: httpx.Response(422, json={"detail": "bad path"}))


def _space_403(fake: FakeHub) -> Handler:
    fake.space("alice").reject("notes", status=403, outcome="access_denied")
    return fake.handle


def _space_429(fake: FakeHub) -> Handler:
    fake.space("alice").reject("notes", status=429, outcome="rate_limited")
    return fake.handle


def _hub_500(fake: FakeHub) -> Handler:
    return _hub_source_answers(fake, lambda r: httpx.Response(500, json={"detail": "down"}))


def _hub_429(fake: FakeHub) -> Handler:
    return _hub_source_answers(fake, lambda r: httpx.Response(429, json={"detail": "slow"}))


def _hub_network_error(fake: FakeHub) -> Handler:
    return _hub_source_answers(fake, _connect_error)


def _queries(fake: FakeHub) -> list[Any]:
    return [c.json_body for c in fake.calls if c.path.endswith("/query")]


def _refused_fake() -> FakeHub:
    fake = FakeHub(users={"alice": "pw"})
    fake.add_source("alice", "notes")
    fake.space("alice").reply("notes", documents=[{"content": "x"}])
    return fake


@pytest.mark.parametrize(
    ("context", "intent", "params"),
    [
        ("alice/notes\nbob/news", "q", {}),
        ("/alice/notes", "q", {}),
        ("", "q", {}),
        ("   ", "q", {}),
        ("alice", "q", {}),
        ("alice/notes/x", "q", {}),
        ("../users", "q", {}),
        ("alice/..", "q", {}),
        ("./.", "q", {}),
        ("alice/.", "q", {}),
        ("alice/notes", "", {}),
        ("alice/notes", "   ", {}),
        ("alice/notes", "q", {"top": "3"}),
        ("alice/notes", "q", {"limit": "0"}),
        ("alice/notes", "q", {"limit": "21"}),
        ("alice/notes", "q", {"limit": "x"}),
    ],
)
async def test_a_malformed_request_is_refused_before_any_call(
    context: str, intent: str, params: dict[str, str]
) -> None:
    """SR-7: a bad source id, query, param or limit is refused with no call."""
    handler = _NoCall()
    err = await _refusal(handler, context=context, intent=intent, params=params)
    assert err.code == REQUEST_INVALID
    assert err.permanent is True
    assert handler.requests == []


async def test_white_space_around_the_source_and_the_query_is_removed() -> None:
    """SR-7: the source id and the query lose the white space at both ends."""
    fake = _fake()
    result = await _call(fake.handle, context="  alice/notes \n", intent="  what happened  ")
    assert "[1] (alice/notes)" in result
    assert _queries(fake)[0]["messages"] == "what happened"


@pytest.mark.parametrize(
    "scope",
    [capture_scope(source_credentials=CREDS), replay_scope(source_credentials=CREDS)],
)
async def test_a_capture_or_replay_run_is_refused_with_no_call(scope: RequestScope) -> None:
    """SR-8: a capture run and a replay run are refused with no HTTP call."""
    handler = _NoCall()
    err = await _refusal(handler, scope=scope)
    assert err.code == FROZEN_COPY_UNSUPPORTED
    assert err.permanent is True
    assert handler.requests == []


async def test_no_space_url_is_refused_as_unconfigured_with_no_call() -> None:
    """SR-9: with no Space URL the route is refused as unconfigured, with no HTTP call."""
    handler = _NoCall()
    err = await _refusal(handler, settings=SyftHubSettings(hub_url=HUB))
    assert err.code == UNCONFIGURED
    assert err.permanent is True
    assert job_env.SYFTHUB_SPACE_URL in str(err)
    assert handler.requests == []


@pytest.mark.parametrize(
    "scope",
    [
        RequestScope(origin="run"),
        RequestScope(origin="run", source_credentials={"other.test": TOKEN}),
    ],
)
async def test_no_credential_for_the_hub_host_is_refused_with_no_call(scope: RequestScope) -> None:
    """SR-10: no credential, or one for another host, is refused with no HTTP call."""
    handler = _NoCall()
    err = await _refusal(handler, scope=scope)
    assert err.code == CREDENTIAL_MISSING
    assert err.permanent is True
    assert handler.requests == []


@pytest.mark.parametrize(
    ("context", "scope", "settings", "expected"),
    [
        ("", capture_scope(), SyftHubSettings(hub_url=HUB), REQUEST_INVALID),
        ("alice/notes", capture_scope(), SyftHubSettings(hub_url=HUB), FROZEN_COPY_UNSUPPORTED),
        ("alice/notes", RequestScope(origin="run"), SyftHubSettings(hub_url=HUB), UNCONFIGURED),
        ("alice/notes", RequestScope(origin="run"), SETTINGS, CREDENTIAL_MISSING),
    ],
)
async def test_the_checks_run_in_the_order_of_the_failure_table(
    context: str, scope: RequestScope, settings: SyftHubSettings, expected: str
) -> None:
    """SR-11: the first failing check of the failure table answers, with no HTTP call."""
    handler = _NoCall()
    err = await _refusal(handler, context=context, scope=scope, settings=settings)
    assert err.code == expected
    assert handler.requests == []


async def test_a_search_returns_numbered_blocks_best_score_first() -> None:
    """SR-12: the result is numbered blocks, best score first, with URL and Published when set."""
    fake = _fake(
        [
            {"content": "Low text", "score": 0.2, "metadata": {"title": "Low"}},
            {
                "content": "High text",
                "score": 0.9,
                "metadata": {
                    "title": "High",
                    "url": "https://news.test/1",
                    "published": "2026-12-01",
                },
            },
            {"content": "Mid text", "score": 0.5, "metadata": {"url": 7, "published": None}},
        ]
    )
    result = await _call(fake.handle)
    assert result == (
        "[1] (alice/notes) High\n"
        "URL: https://news.test/1\n"
        "Published: 2026-12-01\n"
        "High text\n\n"
        "[2] (alice/notes)\n"
        "Mid text\n\n"
        "[3] (alice/notes) Low\n"
        "Low text"
    )


async def test_the_hub_gets_the_callers_token_and_the_space_does_not() -> None:
    """SR-12: the Hub calls carry the caller's token; the Space call carries the satellite token."""
    fake = _fake()
    seen: list[tuple[str, str | None]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, request.headers.get("Authorization")))
        return fake.handle(request)

    await _call(handle)
    hub_auth = [auth for host, auth in seen if host == "hub.test"]
    space_auth = [auth for host, auth in seen if host == "alice.space.test"]
    assert hub_auth and all(auth == f"Bearer {TOKEN}" for auth in hub_auth)
    assert space_auth and all(TOKEN not in (auth or "") for auth in space_auth)


async def test_no_documents_is_a_one_line_success() -> None:
    """SR-13: a search with no documents gives one line, not an error."""
    result = await _call(_fake([]).handle)
    assert result == "No documents found in alice/notes."


async def test_a_long_result_is_cut_at_the_cap_with_the_mark_at_the_end() -> None:
    """SR-14: a result above the cap is cut, and the truncation mark is at the end."""
    fake = _fake([{"content": "x" * 20000, "score": 0.9}, {"content": "y" * 20000, "score": 0.5}])
    result = await _call(fake.handle)
    marker = truncate_tool_result("z" * 100, 50).lstrip("z")
    assert len(result.encode("utf-8")) <= RESULT_CAP_BYTES
    assert result.endswith(marker)
    assert result.startswith("[1] (alice/notes)\n" + "x")
    assert "[2] (alice/notes)" in result


@pytest.mark.parametrize(
    ("params", "expected"),
    [({}, 5), ({"limit": "3"}, 3), ({"limit": "20"}, 20)],
)
async def test_the_limit_reaches_the_space_and_the_default_is_five(
    params: dict[str, str], expected: int
) -> None:
    """SR-15: the limit reaches the Space; without one the limit is five."""
    fake = _fake()
    await _call(fake.handle, params=params)
    assert _queries(fake)[0]["limit"] == expected


async def test_the_same_space_reply_gives_the_same_bytes() -> None:
    """SR-16: the same Space reply gives the same bytes on every call."""
    fake = _fake()
    first = await _call(fake.handle)
    second = await _call(fake.handle)
    assert first.encode() == second.encode()


async def test_a_source_on_a_different_space_is_refused_with_no_request_to_it() -> None:
    """SR-17: a source on another Space is refused, and no request goes to that Space."""
    fake = _fake()
    fake.add_source("bob", "news")
    fake.space("bob").reply("news", documents=[{"content": "b"}])
    err = await _refusal(fake.handle, context="bob/news")
    assert err.code == SOURCE_UNAVAILABLE
    assert err.permanent is True
    assert "not on the configured Space" in str(err)
    assert not any(c.host == "bob.space.test" for c in fake.calls)


async def test_a_source_that_is_not_free_is_refused_with_no_search_and_no_wallet_call() -> None:
    """SR-18: a paid source is refused before the search, with no wallet call."""
    fake = _fake()
    fake.add_source("alice", "paid", price=0.01)
    err = await _refusal(fake.handle, context="alice/paid")
    assert err.code == SOURCE_UNAVAILABLE
    assert err.permanent is True
    assert "not free" in str(err)
    assert not any(c.host == "alice.space.test" for c in fake.calls)
    assert not any(c.path == "/api/v1/wallet/pay" for c in fake.calls)


async def test_a_refused_token_is_a_permanent_credential_refusal() -> None:
    """SR-19: the Hub refuses the token, which is a permanent credential refusal."""
    err = await _refusal(_refused_fake().handle)
    assert err.code == CREDENTIAL_REFUSED
    assert err.permanent is True


@pytest.mark.parametrize(
    ("context", "make"),
    [
        ("alice/none", lambda fake: fake.handle),
        ("alice/notes", _hub_403),
        ("alice/notes", _space_403),
    ],
)
async def test_a_missing_source_or_an_access_refusal_is_permanent(
    context: str, make: Callable[[FakeHub], Handler]
) -> None:
    """SR-20: a source not found, or an access refusal, is permanent."""
    fake = _fake()
    err = await _refusal(make(fake), context=context)
    assert err.code == SOURCE_UNAVAILABLE
    assert err.permanent is True


@pytest.mark.parametrize(
    "make",
    [_hub_500, _hub_429, _hub_network_error, _space_429],
)
async def test_a_hub_failure_a_network_error_or_a_rate_limit_is_transient(
    make: Callable[[FakeHub], Handler],
) -> None:
    """SR-20: a Hub failure, a network error or a rate limit is transient."""
    err = await _refusal(make(_fake()))
    assert err.code == UNAVAILABLE
    assert err.permanent is False


async def test_a_hub_422_is_a_permanent_invalid_request() -> None:
    """SR-20: the Hub refuses the request as invalid (422), which is permanent and is never
    retried."""
    err = await _refusal(_hub_422(_fake()))
    assert err.code == REQUEST_INVALID
    assert err.permanent is True
    assert "bad path" not in str(err)
    assert TOKEN not in str(err)


def test_each_route_code_is_an_engine_code_that_the_rest_boundary_shows() -> None:
    """Spec D4: a caller of the run route must see the reason. The REST boundary shows only a
    code in ENGINE_ERROR_CODES, so each code of this route is in that set."""
    codes = {
        REQUEST_INVALID,
        FROZEN_COPY_UNSUPPORTED,
        UNCONFIGURED,
        CREDENTIAL_MISSING,
        CREDENTIAL_REFUSED,
        SOURCE_UNAVAILABLE,
        UNAVAILABLE,
    }
    assert codes <= ENGINE_ERROR_CODES
    assert {code for code in ENGINE_ERROR_CODES if code.startswith("syfthub_")} == codes


async def test_no_access_to_the_space_is_a_permanent_source_refusal() -> None:
    """SR-20: the Hub gives no Space token (400, no access). The SDK reports a failed source
    row, and the route refuses the source for good. It is not an invalid request."""
    fake = _fake()

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            return httpx.Response(400, json={"detail": "no access to alice"})
        return fake.handle(request)

    err = await _refusal(handle)
    assert err.code == SOURCE_UNAVAILABLE
    assert err.permanent is True
    assert TOKEN not in str(err)


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(lambda r: httpx.Response(200, text="not json"), id="not-json"),
        pytest.param(lambda r: httpx.Response(200, json=[1, 2]), id="json-list"),
    ],
)
async def test_an_unreadable_hub_answer_is_transient(
    answer: Callable[[httpx.Request], httpx.Response],
) -> None:
    """SR-20: a Hub answer the SDK cannot read is the transient failure, not a raw exception."""
    err = await _refusal(_hub_source_answers(_fake(), answer))
    assert err.code == UNAVAILABLE
    assert err.permanent is False


async def test_the_pinned_sdk_text_starts_with_hub_returned_403() -> None:
    """PD12: with the pinned SDK 2.0.0rc1, a Hub 403 is a SyftHubError whose text starts with
    `Hub returned 403`."""
    assert syfthub.__version__ == "2.0.0rc1"
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(403, json={"detail": "private"}))
    )
    hub = AsyncHub(HUB, token=TOKEN, options=Options(http_client=client))
    try:
        with pytest.raises(SyftHubError) as caught:
            await hub.sources.get("alice/notes")
        assert str(caught.value).startswith("Hub returned 403")
    finally:
        await client.aclose()
        await hub.aclose()


async def test_a_space_that_does_not_answer_is_transient_after_the_time_limit() -> None:
    """SR-21: a Space that does not answer in time gives the transient failure."""
    fake = _fake()

    async def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "alice.space.test":
            await asyncio.Event().wait()
        return fake.handle(request)

    err = await _refusal(handle, time_limit_s=0.05)
    assert err.code == UNAVAILABLE
    assert err.permanent is False


async def test_the_client_refuses_a_request_to_a_third_origin() -> None:
    """SR-22: the client refuses a third origin with no request; the Hub and the Space pass."""
    seen = _NoCall()
    client = build_syfthub_client(SETTINGS, transport=httpx.MockTransport(seen))
    assert client is not None
    try:
        with pytest.raises(SyftHubOriginRefused):
            await client.get("https://third.test/x")
        assert seen.requests == []
        await client.get(HUB + "/x")
        await client.get(SPACE + "/x")
        assert len(seen.requests) == 2
    finally:
        await client.aclose()


@pytest.mark.parametrize("origin", [HUB, SPACE])
async def test_the_client_does_not_follow_a_redirect(origin: str) -> None:
    """SR-22: the client does not follow a redirect, from the Hub or from the Space."""
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(302, headers={"Location": "https://third.test/next"})

    client = build_syfthub_client(SETTINGS, transport=httpx.MockTransport(handle))
    assert client is not None
    try:
        response = await client.get(origin + "/start")
    finally:
        await client.aclose()
    assert response.status_code == 302
    assert len(requests) == 1
    assert all(r.url.host != "third.test" for r in requests)


async def test_a_source_moved_to_a_third_space_on_the_second_read_is_refused() -> None:
    """SR-22: a source that names a third Space on its second read is refused."""
    fake = _fake()
    moved = {
        **fake.sources["alice/notes"],
        "connect": [{"type": "http", "enabled": True, "config": {"url": "https://evil.test"}}],
    }
    reads = 0
    hosts: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal reads
        hosts.append(request.url.host)
        if request.url.path == "/api/v1/endpoints/public/alice/notes":
            reads += 1
            if reads >= 2:
                return httpx.Response(200, json=moved)
        return fake.handle(request)

    err = await _refusal(handle)
    assert err.code == SOURCE_UNAVAILABLE
    assert err.permanent is True
    assert reads >= 2
    assert "evil.test" not in hosts


async def test_the_sdk_environment_token_is_never_used(monkeypatch: pytest.MonkeyPatch) -> None:
    """SR-23: a token in the process environment is never used; no credential gives a refusal."""
    monkeypatch.setenv("SYFTHUB_TOKEN", "env-token")
    monkeypatch.setenv("SYFTHUB_URL", HUB)
    handler = _NoCall()
    err = await _refusal(handler, scope=RequestScope(origin="run"))
    assert err.code == CREDENTIAL_MISSING
    assert handler.requests == []


async def test_the_token_is_in_no_error_text_and_no_log_record(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """SR-24: the token is in no error text and no log record; the SDK logs, so the test bites."""
    caplog.set_level(logging.DEBUG)
    fake = _fake()
    await _call(fake.handle)
    errors = [
        await _refusal(_refused_fake().handle),
        await _refusal(fake.handle, context="alice/none"),
        await _refusal(_hub_403(fake)),
        await _refusal(_hub_500(fake)),
        await _refusal(_hub_network_error(fake)),
    ]
    for err in errors:
        assert TOKEN not in str(err)
        assert TOKEN not in repr(err)
    assert TOKEN not in caplog.text
    assert all(TOKEN not in record.getMessage() for record in caplog.records)
    assert len(caplog.records) > 0


# --- SR-25 to SR-29: the query of a candidate-input envelope (plan U8, PD28) ---------------------


def _envelope(
    messages: list[dict[str, Any]], schema: str = "screamingface.candidate-input.v1"
) -> str:
    return json.dumps({"schema": schema, "messages": messages})


async def test_a_v1_envelope_sends_the_last_user_message() -> None:
    """SR-25: a v1 envelope gives the Hub the text of its last user message, not the JSON."""
    env = _envelope(
        [
            {"role": "user", "content": "first question"},
            {"role": "assistant", "content": "an answer"},
            {"role": "user", "content": "second question"},
        ]
    )
    fake = _fake()
    await _call(fake.handle, intent=env)
    assert _queries(fake)[0]["messages"] == "second question"


async def test_an_envelope_query_is_stripped_like_a_plain_query() -> None:
    """SR-25 (whitespace): the envelope text is stripped as a plain query is (PD28)."""
    env = _envelope([{"role": "user", "content": "  what happened \n"}])
    fake = _fake()
    await _call(fake.handle, intent=env)
    assert _queries(fake)[0]["messages"] == "what happened"


async def test_a_v2_envelope_sends_only_the_text_parts() -> None:
    """SR-26: a v2 envelope gives the Hub the text parts only, joined with a line break."""
    env = json.dumps(
        {
            "schema": "screamingface.candidate-input.v2",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "part one"},
                        {
                            "type": "image_url",
                            "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="},
                        },
                        {
                            "type": "file",
                            "file": {"file_data": "data:application/pdf;base64,JVBERi0="},
                        },
                        {"type": "text", "text": "part two"},
                    ],
                }
            ],
        }
    )
    fake = _fake()
    await _call(fake.handle, intent=env)
    query = _queries(fake)[0]["messages"]
    assert query == "part one\npart two"
    assert "base64" not in query
    assert "iVBOR" not in query


@pytest.mark.parametrize(
    "env",
    [
        _envelope(
            [
                {"role": "system", "content": "s"},
                {"role": "assistant", "content": "a"},
            ]
        ),
        json.dumps(
            {
                "schema": "screamingface.candidate-input.v2",
                "messages": [
                    {"role": "user", "content": "older"},
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image_url",
                                "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="},
                            }
                        ],
                    },
                ],
            }
        ),
        _envelope([{"role": "user", "content": "   "}]),
    ],
)
async def test_an_envelope_with_no_user_text_is_refused_with_no_call(env: str) -> None:
    """SR-27: an envelope with no text in its last user message is refused, with no Hub call."""
    handler = _NoCall()
    err = await _refusal(handler, intent=env)
    assert err.code == REQUEST_INVALID
    assert err.permanent
    assert handler.requests == []


@pytest.mark.parametrize(
    "text",
    ["what happened", "{not json", '{"a": 1}', '{"schema": "other.v1", "messages": []}', "[1, 2]"],
)
async def test_plain_text_goes_with_no_change(text: str) -> None:
    """SR-28: plain text, also text that starts with a brace, goes to the Hub unchanged."""
    fake = _fake()
    await _call(fake.handle, intent=text)
    assert _queries(fake)[0]["messages"] == text


@pytest.mark.parametrize(
    "env",
    [
        '{"schema":"screamingface.candidate-input.v9","messages":[{"role":"user","content":"q"}]}',
        '{"schema":"screamingface.candidate-input.v1","messages":[]}',
        '{"schema":"screamingface.candidate-input.v1","messages":[{"role":"tool","content":"q"}]}',
    ],
)
async def test_an_envelope_that_the_parser_refuses_is_invalid(env: str) -> None:
    """SR-29: an envelope that the candidate-input parser refuses is REQUEST_INVALID, no call."""
    handler = _NoCall()
    err = await _refusal(handler, intent=env)
    assert err.code == REQUEST_INVALID
    assert handler.requests == []
    assert env not in str(err)


# --- review round of 2026-12-15: no payment (spec D11) ---


async def test_a_payment_challenge_of_the_space_is_refused_with_no_wallet_call() -> None:
    """Spec D11: the Hub lists the source as free, but the Space asks for a payment (a 402 with a
    challenge). The SDK answers such a challenge with `POST /wallet/pay` and the caller's token,
    and it does not read the listed price. The route makes no payment."""
    fake = FakeHub()
    fake.add_source("alice", "notes")
    fake.space("alice").reply("notes", documents=[{"content": "Doc text"}], mpp_price=0.05)

    err = await _refusal(fake.handle)

    assert (err.code, err.permanent) == (SOURCE_UNAVAILABLE, True)
    assert "not free" in str(err)
    assert not any(c.path == "/api/v1/wallet/pay" for c in fake.calls)


@pytest.mark.parametrize("path", ["/api/v1/wallet/pay", "/wallet/pay", "/api/v1/wallet/pay/"])
async def test_the_client_refuses_the_pay_route_of_the_hub_with_no_request(path: str) -> None:
    """Spec D11: the client of the route cannot pay, whatever the SDK decides."""
    seen = _NoCall()
    client = build_syfthub_client(SETTINGS, transport=httpx.MockTransport(seen))
    assert client is not None
    try:
        with pytest.raises(SyftHubPaymentRefused):
            await client.post(HUB + path, json={})
        assert seen.requests == []
    finally:
        await client.aclose()


async def test_a_credential_key_with_the_default_port_is_the_same_hub() -> None:
    """A caller that writes the Hub host with the default port of the scheme (`hub.test:443`)
    names the same Hub, so the route finds the token."""
    scope = RequestScope(origin="run", source_credentials={"hub.test:443": TOKEN})

    assert "Doc text" in await _call(_fake().handle, scope=scope)
