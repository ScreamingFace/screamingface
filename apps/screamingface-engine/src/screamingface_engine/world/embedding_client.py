"""The embedding server client of the similarity vote: one port and its OpenAI-compatible adapter.

FEATURE: OME-2183 unit 3, contracts C2. The similarity route sends the normalized voter texts to
an OpenAI-compatible embedding server (``POST {base}/v1/embeddings``) and gets one vector for each
text, with the token count and the cost when the server gives them.

WHY a port: the route reaches the server only through ``EmbeddingClient`` (C10); a new wire is a
new adapter, and the route tests use a fake of the port.

INVARIANT: the key is only in the Authorization header of the request: never in a repr, a message,
a log or a result. The module writes no log line. It never reads the body of a reply that is not
200, and it never puts the text of an httpx exception in a message.
"""

from __future__ import annotations

import asyncio
import math
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol, cast

import httpx

from screamingface_engine.combine.ports import loads_bounded
from screamingface_engine.world.errors import RunnerRequestError

EMBEDDING_UNAVAILABLE = "embedding_unavailable"
EMBEDDING_INPUT_TOO_LONG = "embedding_input_too_long"
EMBEDDING_TOO_MANY_INPUTS = "embedding_too_many_inputs"
EMBEDDING_REFUSED = "embedding_refused"
EMBEDDING_MODEL_UNKNOWN = "embedding_model_unknown"
EMBEDDING_BAD_RESPONSE = "embedding_bad_response"

EMBEDDINGS_PATH = "/v1/embeddings"
ATTEMPT_TIMEOUT_S = 30.0
RETRY_DELAY_S = 0.5
# WHY 8 MiB (P16): sixteen texts of 3072 numbers each are near 1.1 MB (L5); a larger body is not
# an embedding reply.
MAX_REPLY_BYTES = 8 * 1024 * 1024
# WHY these bounds: the server is not trusted (SC-S7). A real call costs more than 1e-30 USD and
# less than 1e7 USD; the bounds keep the plain decimal text short (canonical_decimal, the
# SIMILARITY_RESULT and the frozen copy) and float(cost) finite (SignalAccounting and the Budget
# read it; an inf is read as unpriced, which breaks SC-S18).
_MIN_COST_EXPONENT = -30
_MAX_COST_EXPONENT = 6
_MAX_COST_DIGITS = 40
# WHY 2**53: a float holds each int below 2**53 exactly, and the route writes the count as a
# float in SignalAccounting.
_MAX_TOKENS = 2**53

_RETRY_AFTER = re.compile(r"[0-9]+(\.[0-9]+)?")


class EmbeddingCallError(RunnerRequestError):
    """A failed embedding call: one stable code, permanent or not, and the HTTP status if any."""

    def __init__(
        self, message: str, *, code: str, permanent: bool, status: int | None = None
    ) -> None:
        super().__init__(message, code=code, permanent=permanent)
        self.status = status


@dataclass(frozen=True, slots=True)
class EmbeddingReply:
    """The checked reply of one embedding call."""

    # One vector for each input text, in input order.
    vectors: tuple[tuple[float, ...], ...]
    prompt_tokens: int | None
    # INVARIANT: an exact Decimal from the reply text, never a float (L3).
    cost: Decimal | None
    attempts: int
    latency_ms: int


class EmbeddingClient(Protocol):
    """The port: one vector for each text.

    ``deadline`` is a ``time.monotonic()`` instant, or None for no deadline.
    """

    async def embed(
        self, model: str, texts: Sequence[str], *, deadline: float | None
    ) -> EmbeddingReply: ...


def _bad_response(rule: str, status: int | None = 200) -> EmbeddingCallError:
    return EmbeddingCallError(
        f"the embedding server reply is not valid: {rule}",
        code=EMBEDDING_BAD_RESPONSE,
        permanent=True,
        status=status,
    )


def _unavailable(message: str, status: int | None) -> EmbeddingCallError:
    return EmbeddingCallError(message, code=EMBEDDING_UNAVAILABLE, permanent=False, status=status)


@dataclass(frozen=True, slots=True)
class _Retryable:
    """A failure that one more attempt can fix, and the delay before that attempt."""

    error: EmbeddingCallError
    delay: float


def _attempt_timeout(deadline: float | None) -> float:
    if deadline is None:
        return ATTEMPT_TIMEOUT_S
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _unavailable("no time is left for an embedding call", None)
    return min(ATTEMPT_TIMEOUT_S, remaining)


def _retry_after(value: str | None) -> float | None:
    """The delay a 429 asks for; None when the server asks for more than one attempt may take."""
    if value is None or not _RETRY_AFTER.fullmatch(value.strip()):
        return RETRY_DELAY_S
    seconds = float(value.strip())
    return seconds if seconds <= ATTEMPT_TIMEOUT_S else None


def _status_failure(status: int, retry_after: str | None) -> _Retryable:
    """The failure of a reply that is not 200: a retryable one is returned, the others raised."""
    if status == 404:
        raise EmbeddingCallError(
            "the embedding server does not know the model (HTTP 404)",
            code=EMBEDDING_MODEL_UNKNOWN,
            permanent=True,
            status=404,
        )
    if status == 413:
        raise EmbeddingCallError(
            "an answer is too long for the embedding server (HTTP 413)",
            code=EMBEDDING_INPUT_TOO_LONG,
            permanent=True,
            status=413,
        )
    if status == 429:
        error = _unavailable("the embedding server is not available (HTTP 429)", 429)
        delay = _retry_after(retry_after)
        if delay is None:
            raise error
        return _Retryable(error, delay)
    if 400 <= status <= 499:
        raise EmbeddingCallError(
            f"the embedding server refused the request (HTTP {status})",
            code=EMBEDDING_REFUSED,
            permanent=True,
            status=status,
        )
    if 500 <= status <= 599:
        error = _unavailable(f"the embedding server is not available (HTTP {status})", status)
        return _Retryable(error, RETRY_DELAY_S)
    raise _bad_response(f"the reply status (HTTP {status})", status)


async def _read_capped(response: httpx.Response) -> bytes:
    chunks: list[bytes] = []
    size = 0
    try:
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            if size > MAX_REPLY_BYTES:
                raise _bad_response("the reply body is larger than 8 MiB")
            chunks.append(chunk)
    except httpx.DecodingError:
        # WHY from None: the httpx text can hold a header value, and the module never puts httpx
        # text in a message.
        raise _bad_response("the reply body encoding") from None
    return b"".join(chunks)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _vector(raw: object) -> tuple[float, ...]:
    if not isinstance(raw, list):
        raise _bad_response("a vector is not a list")
    items = cast(list[object], raw)
    if not items:
        raise _bad_response("a vector is empty")
    numbers: list[float] = []
    for item in items:
        if not (_is_int(item) or isinstance(item, Decimal)):
            raise _bad_response("a vector item is not a number")
        try:
            number = float(cast(int | Decimal, item))
        except OverflowError as exc:
            raise _bad_response("a vector number is not finite") from exc
        if not math.isfinite(number):
            raise _bad_response("a vector number is not finite")
        numbers.append(number)
    norm = math.fsum(x * x for x in numbers)
    if not (norm > 0 and math.isfinite(norm)):
        raise _bad_response("a vector has no direction")
    return tuple(numbers)


def _vectors(raw: object, count: int) -> tuple[tuple[float, ...], ...]:
    """The vectors in index order (L1); each row has a distinct index in [0, count)."""
    if not isinstance(raw, list) or len(cast(list[object], raw)) != count:
        raise _bad_response("the number of vectors")
    by_index: dict[int, tuple[float, ...]] = {}
    for row in cast(list[object], raw):
        if not isinstance(row, dict):
            raise _bad_response("a row is not an object")
        fields = cast(dict[str, Any], row)
        index = fields.get("index")
        if not _is_int(index) or not 0 <= cast(int, index) < count or index in by_index:
            raise _bad_response("the row indexes")
        by_index[cast(int, index)] = _vector(fields.get("embedding"))
    vectors = tuple(by_index[index] for index in range(count))
    if len({len(vector) for vector in vectors}) > 1:
        raise _bad_response("the vector lengths")
    return vectors


def _usage(raw: object) -> tuple[int | None, Decimal | None]:
    """The token count and the cost; unknown usage keys are ignored (L3)."""
    if raw is None:
        return None, None
    if not isinstance(raw, dict):
        raise _bad_response("the usage")
    usage = cast(dict[str, Any], raw)
    tokens = usage.get("prompt_tokens")
    if tokens is not None and not (_is_int(tokens) and 0 <= tokens < _MAX_TOKENS):
        raise _bad_response("the token count")
    if "cost" not in usage:
        return tokens, None
    return tokens, _cost(usage["cost"])


def _cost(cost: object) -> Decimal:
    """The reply cost: an exact Decimal in the bounds of a real call."""
    if not (_is_int(cost) or isinstance(cost, Decimal)):
        raise _bad_response("the reply cost")
    amount = Decimal(cast(int | Decimal, cost))
    if amount < 0:
        raise _bad_response("the reply cost")
    if amount == 0:
        # WHY: a zero such as 0e-1000000000 would make canonical_decimal write a billion zeros;
        # this also writes -0.0 as 0.
        return Decimal(0)
    exponent_ok = _MIN_COST_EXPONENT <= amount.adjusted() <= _MAX_COST_EXPONENT
    if not exponent_ok or len(amount.as_tuple().digits) > _MAX_COST_DIGITS:
        raise _bad_response("the reply cost")
    return amount


def _parse_reply(
    body: bytes, count: int
) -> tuple[tuple[tuple[float, ...], ...], int | None, Decimal | None]:
    """Check a 200 body. Unknown top-level keys are ignored; "model" is not read (L2)."""
    try:
        decoded = loads_bounded(body.decode("utf-8"), unique_keys=True, parse_float=Decimal)
    except (UnicodeDecodeError, ValueError) as exc:
        raise _bad_response("the body is not one JSON object") from exc
    if not isinstance(decoded, dict):
        raise _bad_response("the body is not one JSON object")
    reply = cast(dict[str, Any], decoded)
    vectors = _vectors(reply.get("data"), count)
    tokens, cost = _usage(reply.get("usage"))
    return vectors, tokens, cost


class OpenAIEmbeddingClient:
    """The adapter for the OpenAI embeddings wire (OpenAI, OpenRouter, a self-hosted server)."""

    __slots__ = ("_api_key", "_sleep", "_transport", "_url")

    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._url = base_url.rstrip("/") + EMBEDDINGS_PATH
        self._api_key = api_key
        self._transport = transport
        self._sleep = sleep

    def __repr__(self) -> str:
        return f"OpenAIEmbeddingClient(url={self._url!r})"

    async def embed(
        self, model: str, texts: Sequence[str], *, deadline: float | None
    ) -> EmbeddingReply:
        body = {"model": model, "input": list(texts), "encoding_format": "float"}
        # WHY no other header: the server can be a third party (no X-User-Email, no traceparent).
        headers = {} if self._api_key is None else {"Authorization": f"Bearer {self._api_key}"}
        elapsed = 0.0
        # WHY a client for each call: the server is a third party, so it shares no pool, no
        # default header and no identity with the aigateway client; one call makes at most two
        # requests.
        async with httpx.AsyncClient(transport=self._transport) as client:
            for attempt in (1, 2):
                timeout = _attempt_timeout(deadline)
                started = time.monotonic()
                try:
                    outcome = await self._attempt(client, body, headers, timeout)
                finally:
                    elapsed += time.monotonic() - started
                if isinstance(outcome, bytes):
                    vectors, tokens, cost = _parse_reply(outcome, len(texts))
                    return EmbeddingReply(
                        vectors=vectors,
                        prompt_tokens=tokens,
                        cost=cost,
                        attempts=attempt,
                        latency_ms=round(elapsed * 1000),
                    )
                no_time = deadline is not None and deadline - time.monotonic() <= outcome.delay
                if attempt == 2 or no_time:
                    raise outcome.error
                await self._sleep(outcome.delay)
        raise RuntimeError("the embedding attempt loop ended with no reply and no error")

    async def _attempt(
        self,
        client: httpx.AsyncClient,
        body: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> bytes | _Retryable:
        """One request: the body of a 200 reply, a retryable failure, or a raised permanent one."""
        try:
            # WHY an asyncio timeout too: httpx applies a Timeout to each phase, so only an
            # asyncio timeout bounds the whole attempt (as gateway_transport._post_attempt).
            async with asyncio.timeout(timeout):
                async with client.stream(
                    "POST", self._url, json=body, headers=headers, timeout=httpx.Timeout(timeout)
                ) as response:
                    if response.status_code == 200:
                        return await _read_capped(response)
                    return _status_failure(
                        response.status_code, response.headers.get("Retry-After")
                    )
        except (TimeoutError, httpx.TransportError) as exc:
            # WHY a fixed text: the httpx message can hold the URL, a proxy or a header value.
            # TimeoutError is the builtin that asyncio.timeout raises, not an httpx timeout.
            text = "the embedding server did not answer"
            if isinstance(exc, TimeoutError):
                text += " in time"
            return _Retryable(_unavailable(text, None), RETRY_DELAY_S)


__all__ = [
    "ATTEMPT_TIMEOUT_S",
    "EMBEDDINGS_PATH",
    "EMBEDDING_BAD_RESPONSE",
    "EMBEDDING_INPUT_TOO_LONG",
    "EMBEDDING_MODEL_UNKNOWN",
    "EMBEDDING_REFUSED",
    "EMBEDDING_TOO_MANY_INPUTS",
    "EMBEDDING_UNAVAILABLE",
    "MAX_REPLY_BYTES",
    "RETRY_DELAY_S",
    "EmbeddingCallError",
    "EmbeddingClient",
    "EmbeddingReply",
    "OpenAIEmbeddingClient",
]
