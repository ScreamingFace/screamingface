"""The C14 prepared Router input write: one logical PUT and the receipt it must answer.

FEATURE: Unit 6 prepared Router inputs (C14).
``PUT /v1/router-inputs/{kind}/sha256/{hex}`` stores the exact bytes of one definition
(``application/json``) or question (``text/plain; charset=utf-8``) for the caller. The Engine
answers ``200`` with the closed receipt ``{contract, kind, sha256, size_bytes, expires_at}`` for a
new object and for one it already holds.
INVARIANT: the PUT is content-addressed, so it is replay-safe: the existing retry transport sends
it up to three times and the last attempt decides. Three is the count for the whole preparation:
the re-send that follows an Access login takes what is left of it, never a fresh three. It is
never an execution: no capability is minted and no ``URL4-Capability`` header is sent.
INVARIANT: only a receipt that passes every check yields a value; a malformed one is
``engine_contract_error``, a cut one may have been stored (``engine_unreachable``).
WHY a short-lived client per preparation: the Client's own session has no retry layer, and the
retry policy is not widened for its other calls; the Client's transport is lent, never closed.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, NoReturn

import httpx

from screamingface._core.retry import (
    _RETRYABLE_STATUS,
    RetryingAsyncTransport,
    RetryingTransport,
    _retry_after_seconds,
)
from screamingface._core.wire import _REPLAY_SAFE
from screamingface._engine.identity import engine_headers
from screamingface._engine.transport import _problem_parts
from screamingface._surface.prepared import INPUT_REF_CONTRACT, InputKind
from screamingface.errors import AuthenticationError, EngineUnavailableError, PlanningError

if TYPE_CHECKING:
    from collections.abc import Mapping

INPUTS_PATH = "/v1/router-inputs"
MEDIA_TYPES: Mapping[InputKind, str] = {
    "definition": "application/json",
    "question": "text/plain; charset=utf-8",
}
_RECEIPT_KEYS = frozenset({"contract", "kind", "sha256", "size_bytes", "expires_at"})
# WHY fullmatch on ASCII digits: the receipt's whole-second UTC form (C14); `$` would also match
# before a trailing newline, and `\d` would take any Unicode digit.
_EXPIRES_AT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_TIMEOUT = 30.0
_SENDS = 3


@dataclass(frozen=True, slots=True)
class Receipt:
    """A receipt that passed every check: the stored object's digest, size and expiry."""

    sha256: str
    size_bytes: int
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class InputsPort:
    """What a preparation uses of the Client: its origin, its caller auth and its transport."""

    engine_url: str
    auth: httpx.Auth
    transport: httpx.BaseTransport | None = None


@dataclass(frozen=True, slots=True)
class AsyncInputsPort:
    """The async twin of ``InputsPort``."""

    engine_url: str
    auth: httpx.Auth
    transport: httpx.AsyncBaseTransport | None = None


def put_input(port: InputsPort, kind: InputKind, raw: bytes) -> Receipt:
    """Store ``raw`` as one prepared ``kind`` and return its verified receipt."""

    hexdigest = _hex(raw)
    inner = httpx.HTTPTransport() if port.transport is None else _Lent(port.transport)
    with _client(port.engine_url, port.auth, _Budget(inner)) as http:
        try:
            response = http.put(
                _path(kind, hexdigest),
                content=raw,
                headers={"Content-Type": MEDIA_TYPES[kind]},
                extensions={_REPLAY_SAFE: True},
            )
        except _Spent as spent:
            response = spent.last
        except httpx.HTTPError as exc:
            _maybe_stored(port.engine_url, kind, exc)
    return _receipt(response, kind, hexdigest, len(raw))


async def put_input_async(port: AsyncInputsPort, kind: InputKind, raw: bytes) -> Receipt:
    """The async twin of ``put_input``."""

    hexdigest = _hex(raw)
    inner = httpx.AsyncHTTPTransport() if port.transport is None else _AsyncLent(port.transport)
    async with _async_client(port.engine_url, port.auth, _AsyncBudget(inner)) as http:
        try:
            response = await http.put(
                _path(kind, hexdigest),
                content=raw,
                headers={"Content-Type": MEDIA_TYPES[kind]},
                extensions={_REPLAY_SAFE: True},
            )
        except _Spent as spent:
            response = spent.last
        except httpx.HTTPError as exc:
            _maybe_stored(port.engine_url, kind, exc)
    return _receipt(response, kind, hexdigest, len(raw))


def _client(engine_url: str, auth: httpx.Auth, transport: httpx.BaseTransport) -> httpx.Client:
    return httpx.Client(
        base_url=engine_url,
        headers=engine_headers(),
        timeout=_TIMEOUT,
        auth=auth,
        transport=transport,
    )


def _async_client(
    engine_url: str, auth: httpx.Auth, transport: httpx.AsyncBaseTransport
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=engine_url,
        headers=engine_headers(),
        timeout=_TIMEOUT,
        auth=auth,
        transport=transport,
    )


class _Spent(Exception):
    """No PUT is left for a re-send, so the last answer sent decides the outcome.

    WHY not an ``httpx.HTTPError``: it is a signal between two layers, never a caller's error;
    the preparation catches it and reads ``last`` as it reads any other final answer.
    """

    def __init__(self, last: httpx.Response) -> None:
        super().__init__("no PUT is left for this preparation")
        self.last = last


class _Counted(httpx.BaseTransport):
    """The wire under the retry layer: it counts each PUT sent and keeps the last answer."""

    def __init__(self, inner: httpx.BaseTransport) -> None:
        self.inner = inner
        self.left = _SENDS
        self.last: httpx.Response | None = None

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.left -= 1
        self.last = self.inner.handle_request(request)
        return self.last


class _Budget(httpx.BaseTransport):
    """Three PUTs for one preparation, across every send its client asks for.

    WHY: the retry layer counts the attempts of one call, and an Access login sends the same
    request again as a second call, so each call gets a retry layer over what is left of three.
    INVARIANT: a re-send follows an answer, so ``last`` is set whenever nothing is left; that
    answer is then the last one, and nothing more is sent. It owns ``inner`` as the retry layer
    did: closing it closes a fresh transport, and a lent one ignores the close.
    """

    def __init__(self, inner: httpx.BaseTransport) -> None:
        self._sends = _Counted(inner)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        sends = self._sends
        last = sends.last
        if sends.left == 0 and last is not None:
            raise _Spent(last)
        return RetryingTransport(sends, attempts=sends.left).handle_request(request)

    def close(self) -> None:
        self._sends.inner.close()


class _AsyncCounted(httpx.AsyncBaseTransport):
    """The async twin of ``_Counted``."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self.inner = inner
        self.left = _SENDS
        self.last: httpx.Response | None = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.left -= 1
        self.last = await self.inner.handle_async_request(request)
        return self.last


class _AsyncBudget(httpx.AsyncBaseTransport):
    """The async twin of ``_Budget``."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._sends = _AsyncCounted(inner)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        sends = self._sends
        last = sends.last
        if sends.left == 0 and last is not None:
            raise _Spent(last)
        retrying = RetryingAsyncTransport(sends, attempts=sends.left)
        return await retrying.handle_async_request(request)

    async def aclose(self) -> None:
        await self._sends.inner.aclose()


class _Lent(httpx.BaseTransport):
    """The Client's own transport, lent to one preparation.

    INVARIANT: closing the preparation's client never closes it; its owner, the Client, does.
    """

    def __init__(self, inner: httpx.BaseTransport) -> None:
        self._inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        return self._inner.handle_request(request)

    def close(self) -> None:
        return None


class _AsyncLent(httpx.AsyncBaseTransport):
    """The async twin of ``_Lent``."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        return None


def _hex(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _path(kind: InputKind, hexdigest: str) -> str:
    return f"{INPUTS_PATH}/{kind}/sha256/{hexdigest}"


def _maybe_stored(engine_url: str, kind: InputKind, cause: httpx.HTTPError) -> NoReturn:
    """A cut answer or a lost connection: the Engine may hold the object or not."""

    raise EngineUnavailableError(
        f"Could not read the SF Engine's answer to storing the prepared {kind}; it may have been "
        "stored, and preparing it again returns its receipt while it is valid",
        engine_url=engine_url,
    ) from cause


def _receipt(response: httpx.Response, kind: InputKind, hexdigest: str, size: int) -> Receipt:
    if response.status_code == httpx.codes.OK:
        return _verified(response.content, kind, hexdigest, size)
    detail, code, problem = _problem_parts(response)
    status = response.status_code
    message = f"The SF Engine did not store the prepared {kind}: {detail}"
    if status in {401, 403}:
        raise AuthenticationError(message, code=code, status=status, permanent=True)
    if status in _RETRYABLE_STATUS or status >= 500:
        # WHY retryable: a capacity or edge answer outlived the retries; the SDK cannot tell
        # whether an earlier attempt was stored, and a later PUT returns its receipt if it was.
        # WHY the SDK's own code: the wire code diagnosed one attempt, and preparing again may
        # succeed whatever it said; the Engine's detail stays in the message.
        wait = _retry_after_seconds(response)
        details = None if wait is None else {"retry_after": wait}
        raise PlanningError(
            message, code="planning_failed", status=status, permanent=False, details=details
        )
    # 400, 413, 415, 422 and any other refusal: nothing is stored, and the same PUT cannot succeed.
    raise PlanningError(message, code=code, status=status, permanent=True, details=problem)


def _verified(body: bytes, kind: InputKind, hexdigest: str, size: int) -> Receipt:
    """The five keys once each, naming what was sent, with a whole-second UTC expiry."""

    try:
        document = json.loads(body, object_pairs_hook=_without_repeats)
    except (ValueError, RecursionError):
        document = None
    if (
        not isinstance(document, dict)
        or document.keys() != _RECEIPT_KEYS
        or document["contract"] != INPUT_REF_CONTRACT
        or document["kind"] != kind
        or document["sha256"] != f"sha256:{hexdigest}"
        # WHY `type(...) is int`: `True` and `1.0` compare equal to `1`.
        or type(document["size_bytes"]) is not int
        or document["size_bytes"] != size
    ):
        _contract_error(kind)
    return Receipt(document["sha256"], size, _expires_at(document["expires_at"], kind))


def _expires_at(value: object, kind: InputKind) -> datetime:
    if not isinstance(value, str) or _EXPIRES_AT.fullmatch(value) is None:
        _contract_error(kind)
    try:
        moment = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        _contract_error(kind)
    return moment.replace(tzinfo=UTC)


def _without_repeats(pairs: list[tuple[str, object]]) -> dict[str, object]:
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("repeated key")
    return dict(pairs)


def _contract_error(kind: InputKind) -> NoReturn:
    raise PlanningError(
        f"The SF Engine answered storing the prepared {kind} with a receipt that is not a "
        f"{INPUT_REF_CONTRACT} receipt for the bytes sent",
        code="engine_contract_error",
        permanent=True,
    )


__all__ = [
    "INPUTS_PATH",
    "MEDIA_TYPES",
    "AsyncInputsPort",
    "InputsPort",
    "Receipt",
    "RetryingAsyncTransport",
    "RetryingTransport",
    "put_input",
    "put_input_async",
]
