"""The `/syfthub` route: search one source of the configured Syft Space with the caller's token.

FEATURE (SyftHub route, spec docs/spec/2026-12-03-syfthub-search-route.md, plan unit U1): an
expression calls `/syfthub(owner/slug)!'query';limit=5` like any other route. The context is one
source id, the intent is the query, and the answer is the documents as one text (spec D2, D3).

INVARIANT (spec D5): this is the ONLY module that imports `syfthub`. The SDK's gaps (no total time
limit, redirects on, a token read from the environment) are closed here and nowhere else.

INVARIANT (spec D6.4, owner decision N5): the token is plain text, read from the request scope
for each call and sent only to the configured Hub. No error text and no log line of this module
holds it: each refusal has a fixed text, and each SDK error is replaced `from None`.

FEATURE (spec D16.2, plan PD28): a query that is a candidate-input envelope is read as the text of
its last user message; only the query view changes.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping, Sequence
from typing import Final

import httpx
from syfthub import (
    AsyncHub,
    AuthError,
    Document,
    Options,
    Results,
    Retry,
    SourceNotFound,
    SyftHubError,
    ValidationError,
)

from screamingface_engine import job_env
from screamingface_engine.benchmarks.candidate_input import (
    CandidateInputError,
    ContentPart,
    parse_candidate_input,
)
from screamingface_engine.request_scope import current_scope
from screamingface_engine.source_credentials import (
    SOURCE_AUTH_HEADER,
    SYFTHUB_CREDENTIAL_MISSING,
    SYFTHUB_CREDENTIAL_REFUSED,
    SYFTHUB_ROUTE,
)
from screamingface_engine.world.config import SyftHubSettings, url_origin
from screamingface_engine.world.refused_key_stop import note_source_refusal
from screamingface_engine.world.web_tools import truncate_tool_result
from url4.core.errors import ResolutionError
from url4.peer.server import Request, Url4Node

TIME_LIMIT_S = 45.0  # spec D10: the SDK has no total limit and an expression run has no deadline
RESULT_CAP_BYTES = 32_768  # spec D3
RETRY_ATTEMPTS = 2  # spec D10
DEFAULT_LIMIT = 5
MAX_LIMIT = 20
# WHY the client's own timeouts: the SDK ignores `Options.timeout` for an injected client (D5).
_CLIENT_TIMEOUT = httpx.Timeout(30.0, connect=5.0)

REQUEST_INVALID = "syfthub_request_invalid"
FROZEN_COPY_UNSUPPORTED = "syfthub_frozen_copy_unsupported"
UNCONFIGURED = "syfthub_unconfigured"
CREDENTIAL_MISSING: Final = SYFTHUB_CREDENTIAL_MISSING
CREDENTIAL_REFUSED: Final = SYFTHUB_CREDENTIAL_REFUSED
SOURCE_UNAVAILABLE = "syfthub_source_unavailable"
UNAVAILABLE = "syfthub_unavailable"

_SOURCE_ID = re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+")
_LIMIT = re.compile(r"[0-9]{1,2}")
# WHY a text prefix (plan PD12): the SDK keeps a Hub status only in the text, and a 403 (access
# denied) and a 5xx share one exception type. tests/unit/test_syfthub_route.py pins the text.
_HUB_FORBIDDEN = "Hub returned 403"

__all__ = [
    "CREDENTIAL_MISSING",
    "CREDENTIAL_REFUSED",
    "DEFAULT_LIMIT",
    "FROZEN_COPY_UNSUPPORTED",
    "MAX_LIMIT",
    "REQUEST_INVALID",
    "RESULT_CAP_BYTES",
    "RETRY_ATTEMPTS",
    "SOURCE_UNAVAILABLE",
    "TIME_LIMIT_S",
    "UNAVAILABLE",
    "UNCONFIGURED",
    "OriginGuardTransport",
    "SyftHubEndpoint",
    "SyftHubOriginRefused",
    "SyftHubPaymentRefused",
    "build_syfthub_client",
    "format_documents",
    "install_syfthub_source",
]


class SyftHubOriginRefused(Exception):
    """A request to an origin that is neither the Hub nor the configured Space (spec D7).

    WHY not an `httpx.HTTPError`: the SDK retries those and reports them as a network failure,
    which the route would call transient. A refused origin is permanent.
    """


class SyftHubPaymentRefused(Exception):
    """A request to the pay route of the Hub (spec D11): the route makes no payment.

    WHY not an `httpx.HTTPError`: the same reason as for `SyftHubOriginRefused`.
    """


# The Hub route that pays a Space's payment challenge from the caller's wallet (the SDK's
# `pay_mpp`). tests/unit/test_syfthub_route.py pins that the SDK uses this path.
_PAY_ROUTE = "/wallet/pay"


class OriginGuardTransport(httpx.AsyncBaseTransport):
    """The client rule of spec D7: only the Hub origin and the configured Space origin.

    WHY in the client and not one check of the source: the SDK reads the source from the Hub two
    times, and the publisher controls the Space address, so a check on the first read can pass
    and then change. The transport sees every request.

    INVARIANT (spec D11): no request goes to the pay route of the Hub. WHY here and not only the
    `Source.free` check of the route: the SDK pays on each Space reply of 402 with a challenge,
    and it does not read the listed price. A source that becomes paid after the check, or a
    Space that asks a payment for a free source, would charge the caller's wallet. WHY not a
    zero budget on the SDK session: its budget is one cap for each currency, and a currency
    with no cap always pays.
    """

    def __init__(self, inner: httpx.AsyncBaseTransport, origins: frozenset[str]) -> None:
        self._inner = inner
        self._origins = origins

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if url_origin(str(request.url)) not in self._origins:
            raise SyftHubOriginRefused("the request goes to an origin that is not permitted")
        if request.url.path.rstrip("/").endswith(_PAY_ROUTE):
            raise SyftHubPaymentRefused("the route makes no payment")
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


def build_syfthub_client(
    settings: SyftHubSettings, *, transport: httpx.AsyncBaseTransport | None = None
) -> httpx.AsyncClient | None:
    """The world's one SyftHub client, or None when no Space origin is configured (PD14).

    ``transport`` is a test seam; production leaves it None.
    """
    if settings.space_url is None:
        return None
    origins = frozenset({url_origin(settings.hub_url), url_origin(settings.space_url)})
    inner = transport if transport is not None else httpx.AsyncHTTPTransport()
    return httpx.AsyncClient(
        transport=OriginGuardTransport(inner, origins),
        # WHY: the SDK's own client follows redirects (F21); a redirect is a new origin.
        follow_redirects=False,
        # WHY: with an environment proxy, httpx adds a proxy mount that goes around the guard.
        trust_env=False,
        timeout=_CLIENT_TIMEOUT,
    )


class SyftHubEndpoint:
    """The `/syfthub` handler. It holds no caller state (F5): the token comes from the scope."""

    def __init__(
        self,
        settings: SyftHubSettings,
        client: httpx.AsyncClient | None,
        *,
        time_limit_s: float = TIME_LIMIT_S,
    ) -> None:
        self._settings = settings
        self._client = client
        self._time_limit_s = time_limit_s

    async def __call__(self, context: str, intent: str, params: Mapping[str, str]) -> str:
        # INVARIANT (spec D4): the checks run in the order of the failure table, and the first
        # that fails answers. Every refusal before the search makes no HTTP call.
        source_id, query, limit = _checked_request(context, intent, params)
        scope = current_scope()
        if scope.capture or scope.replay_frozen_copy is not None:
            # WHY (spec D9, owner decision A8): a captured result would let any holder of the copy
            # id read a private source with no token, and a replay never calls the live service.
            raise _permanent(
                FROZEN_COPY_UNSUPPORTED,
                "the /syfthub route does not support frozen copy capture or replay",
            )
        space_url = self._settings.space_url
        if self._client is None or space_url is None:
            raise _permanent(
                UNCONFIGURED,
                f"the /syfthub route is not configured: {job_env.SYFTHUB_SPACE_URL} is not set",
            )
        token = self._settings.credential(scope.source_credentials)
        # FEATURE (plan PD29, spec D16.6): a credential refusal is recorded on the open Case, so
        # a benchmark run stops at the first Case with the route code. Outside a Case the record
        # does nothing (a chat run, the run route: SC-35 stays).
        if not token:
            note_source_refusal(CREDENTIAL_MISSING)
            raise _permanent(
                CREDENTIAL_MISSING,
                f"the request has no {SOURCE_AUTH_HEADER} credential for the SyftHub Hub",
            )
        try:
            async with asyncio.timeout(self._time_limit_s):
                results = await self._search(
                    self._client, space_url, token, source_id, query, limit
                )
        # WHY ValueError, KeyError and TypeError: the SDK reads a Hub or Space body with
        # `response.json()` and indexes it with no shape check. A non-JSON body raises a
        # ValueError, a missing key a KeyError, a JSON list where a mapping is due a TypeError.
        # Each is an answer that cannot be read: transient, and its text is replaced like any
        # SDK error, so the module INVARIANT holds.
        except (
            SyftHubOriginRefused,
            SyftHubPaymentRefused,
            SyftHubError,
            TimeoutError,
            httpx.HTTPError,
            ValueError,
            KeyError,
            TypeError,
        ) as exc:
            error = _failure(source_id, exc)
            if error.code == CREDENTIAL_REFUSED:
                note_source_refusal(CREDENTIAL_REFUSED)
            # WHY `from None`: a logged traceback would print the SDK's text and the Hub's detail.
            raise error from None
        return _answer(source_id, results)

    async def _search(
        self,
        client: httpx.AsyncClient,
        space_url: str,
        token: str,
        source_id: str,
        query: str,
        limit: int,
    ) -> Results:
        # INVARIANT (spec D5): the Hub URL and a non-empty token are always given. With no token
        # the SDK reads SYFTHUB_TOKEN and SYFTHUB_URL from the process: a silent service token.
        options = Options(http_client=client, retry=Retry(attempts=RETRY_ATTEMPTS))
        async with AsyncHub(self._settings.hub_url, token=token, options=options) as hub:
            source = await hub.sources.get(source_id)
            if source.space_url is None or url_origin(source.space_url) != url_origin(space_url):
                raise _permanent(
                    SOURCE_UNAVAILABLE,
                    _source_unavailable(source_id, "not on the configured Space"),
                )
            if not source.free:
                # WHY before the search (spec D11): for a paid source the SDK reads wallets and can
                # pay from the caller's wallet with the caller's token.
                raise _permanent(SOURCE_UNAVAILABLE, _source_unavailable(source_id, "not free"))
            return await hub.search(query, [source], limit=limit).execute()


def _checked_request(context: str, intent: str, params: Mapping[str, str]) -> tuple[str, str, int]:
    """The source id, the query and the limit (spec D2), or a permanent REQUEST_INVALID refusal."""
    source_id = context.strip()
    if _SOURCE_ID.fullmatch(source_id) is None or _has_dot_segment(source_id):
        raise _permanent(REQUEST_INVALID, "the /syfthub source must be one owner/slug id")
    query = intent.strip()
    if not query:
        raise _permanent(REQUEST_INVALID, "the /syfthub query must not be empty")
    query = _query_text(query)
    if set(params) - {"limit"}:
        raise _permanent(REQUEST_INVALID, "the /syfthub route takes only the limit param")
    raw = params.get("limit")
    if raw is None:
        return source_id, query, DEFAULT_LIMIT
    if _LIMIT.fullmatch(raw) is None or not 1 <= int(raw) <= MAX_LIMIT:
        raise _permanent(
            REQUEST_INVALID, f"the /syfthub limit must be a whole number from 1 to {MAX_LIMIT}"
        )
    return source_id, query, int(raw)


def _query_text(query: str) -> str:
    """The text the Hub gets for `query` (spec D16.2, plan PD28).

    FEATURE: a chat run and a benchmark Case with messages give `$input` as a candidate-input
    envelope (JSON). The Hub gets the text of the last user message, never the JSON.
    WHY: without this rule the Hub gets the conversation as JSON, and for a Case with a picture
    it gets the picture as base64 text. A picture never goes to the Hub.
    INVARIANT: plain text, also text that starts with `{`, goes with no change. A refusal has a
    fixed text and never repeats the query.
    The text is stripped, as a plain query is, so one question gives one Hub query in both forms.
    """
    try:
        messages = parse_candidate_input(query)
    except CandidateInputError:
        raise _permanent(
            REQUEST_INVALID,
            "the /syfthub query is a candidate-input envelope that cannot be read",
        ) from None
    if messages is None:
        return query
    last_user = next((m for m in reversed(messages) if m["role"] == "user"), None)
    text = ("" if last_user is None else _message_text(last_user["content"])).strip()
    if not text:
        raise _permanent(REQUEST_INVALID, "the /syfthub query envelope has no user text")
    return text


def _message_text(content: str | list[ContentPart]) -> str:
    """The message text: a string as it is, or the text parts joined with a line break."""
    if isinstance(content, str):
        return content
    texts: list[str] = []
    for part in content:
        if part["type"] == "text":
            texts.append(part["text"])
    return "\n".join(texts)


def _has_dot_segment(source_id: str) -> bool:
    """True when the owner or the slug is `.` or `..`.

    WHY: the regex of spec D2 accepts them, and httpx resolves dot segments in the Hub path,
    so `../users` would send the caller's token to a different Hub path.
    """
    return any(part in (".", "..") for part in source_id.split("/"))


def _answer(source_id: str, results: Results) -> str:
    """The documents text, or the row's failure: the SDK says if it is retryable (spec D4)."""
    row = results.rows[0]  # one named source gives one row
    if row.ok:
        return format_documents(source_id, results.chunks)
    why = row.reason.value if row.reason is not None else row.outcome.value
    if row.retryable:
        raise _transient(source_id, why)
    raise _permanent(SOURCE_UNAVAILABLE, _source_unavailable(source_id, why))


def format_documents(source_id: str, chunks: Sequence[tuple[str, Document]]) -> str:
    """Numbered blocks, best score first, cut at RESULT_CAP_BYTES (spec D3).

    INVARIANT: the same Space reply gives the same bytes; the order is the SDK's order.
    """
    if not chunks:
        return f"No documents found in {source_id}."
    blocks: list[str] = []
    for number, (_path, document) in enumerate(chunks, start=1):
        title = _text(document.metadata, "title")
        heading = f"[{number}] ({source_id})"
        lines = [f"{heading} {title}" if title else heading]
        url = _text(document.metadata, "url")
        if url:
            lines.append(f"URL: {url}")
        published = _text(document.metadata, "published")
        if published:
            lines.append(f"Published: {published}")
        lines.append(document.content)
        blocks.append("\n".join(lines))
    # WHY the end is cut: the best documents are first, so the cut removes the weakest ones.
    return truncate_tool_result("\n\n".join(blocks), RESULT_CAP_BYTES)


def _text(metadata: Mapping[str, object], key: str) -> str | None:
    """A metadata value only when it is non-empty text: the SDK defines no standard (spec D3)."""
    value = metadata.get(key)
    return value if isinstance(value, str) and value.strip() else None


def _failure(source_id: str, exc: Exception) -> ResolutionError:  # noqa: PLR0911 - one exit per outcome
    """An SDK, transport or time-limit failure as the route reports it (spec D4, plan PD12)."""
    if isinstance(exc, AuthError):
        return _permanent(CREDENTIAL_REFUSED, "the SyftHub Hub refused the credential")
    if isinstance(exc, ValidationError):
        # WHY permanent (spec D4): the SDK raises it for a Hub 422 and for a value it refuses
        # itself; the same request can never succeed, so a `;retry=N` must not resend it.
        return _permanent(
            REQUEST_INVALID, "the SyftHub Hub refused the /syfthub request as invalid"
        )
    reason = _source_refusal(exc)
    if reason is not None:
        return _permanent(SOURCE_UNAVAILABLE, _source_unavailable(source_id, reason))
    return _transient(source_id, "the Hub or the Space failed or did not answer in time")


_PERMANENT_REFUSALS: Final[tuple[tuple[type[Exception], str], ...]] = (
    (SyftHubOriginRefused, "not on the configured Space"),
    (SyftHubPaymentRefused, "not free"),
    (SourceNotFound, "not found"),
)


def _source_refusal(exc: Exception) -> str | None:
    """Why the source is refused for good, or None for a transient failure."""
    for kind, reason in _PERMANENT_REFUSALS:
        if isinstance(exc, kind):
            return reason
    forbidden = isinstance(exc, SyftHubError) and str(exc).startswith(_HUB_FORBIDDEN)
    return "access denied" if forbidden else None


def _source_unavailable(source_id: str, reason: str) -> str:
    return f"the SyftHub source {source_id} is unavailable: {reason}"


def _permanent(code: str, message: str) -> ResolutionError:
    return ResolutionError(message, code=code, permanent=True)


def _transient(source_id: str, why: str) -> ResolutionError:
    return ResolutionError(
        f"SyftHub did not answer for {source_id}: {why}", code=UNAVAILABLE, permanent=False
    )


def install_syfthub_source(
    node: Url4Node, settings: SyftHubSettings, client: httpx.AsyncClient | None
) -> None:
    """Register `/syfthub` on a gateway world node; `factory` calls it after the direct-mount
    snapshot, so the route is never a direct mount (spec D1). A taken route raises url4's
    `ValueError`, which `factory` turns into `WorldConfigError`.
    """
    endpoint = SyftHubEndpoint(settings, client)

    async def handle(request: Request) -> str:
        return await endpoint(request.context, request.intent, request.params)

    node.endpoint(SYFTHUB_ROUTE)(handle)
