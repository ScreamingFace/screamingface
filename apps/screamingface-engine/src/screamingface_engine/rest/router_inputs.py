"""``PUT /v1/router-inputs/{kind}/sha256/{hex}``: explicit preparation of one Router input (C14).

FEATURE: Unit 6 prepared Router inputs, explicit preparation.
STORY: as an SDK caller, I upload a Router definition or question once, and get back the receipt
that names it by its digest while it is valid.

INVARIANT (order): `request_owner` (401 ``identity_required``), then the dormant gate (400), then
the path (422), the media type (415) and a declared length over the kind cap (413). Each answers
before any body byte or store call; only then does the store answer.
INVARIANT: no node of this release opens the store, so every PUT that passes identity answers the
one dormant 400, with no body byte, no store call and no ``Retry-After``.
INVARIANT: every answer is its caller's alone (``PRIVATE_HEADERS``). Capacity and store refusals
carry no code; each other refusal is ``invalid_request`` or ``request_too_large``.
WHY not a `RunsRoute`: that boundary answers Runs off with 404 and reads the body before the
handler, and this PUT must answer its dormant 400 with no Run registry and no body byte read.
INVARIANT: a stalled body, or a client that left, ends with zero bytes on the Engine's own server
(`rest/closing_protocol.py`), after the store released the reservation; with
``Expect: 100-continue`` the client has had its interim 100 and gets no final answer. A server
that offers no close (`rest/close_unanswered.py`) gets the closing 503 instead.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

from screamingface_engine.auth.problem import ProblemException
from screamingface_engine.rest.capped_body import BodyTooLarge
from screamingface_engine.rest.close_unanswered import close_unanswered
from screamingface_engine.rest.runs_boundary import (
    INVALID_REQUEST,
    PRIVATE_HEADERS,
    REQUEST_TOO_LARGE,
    private_problems,
    problem,
    request_owner,
)
from screamingface_engine.rest.stopping import QUEUE_UNAVAILABLE_RETRY_AFTER_S
from screamingface_engine.runs.prepared_input_quota import CapacityRefused
from screamingface_engine.runs.prepared_inputs import (
    KIND_CAPS,
    BodyRejected,
    PreparedInputStore,
    StoredInput,
    StoreUnavailable,
)
from screamingface_engine.runs.records import OwnerKey
from screamingface_engine.world.router_prepared_input import InputKind

_logger = logging.getLogger(__name__)

router = APIRouter()

PATH: Final = "/v1/router-inputs/{kind}/sha256/{hexdigest}"
# WHY the ref contract: the receipt names what a `{contract, kind, sha256}` reference admits (C14).
RECEIPT_CONTRACT: Final = "router-input-ref-v1"
# WHY one fixed detail: it names no digest, caller, storage state or existence.
DORMANT_DETAIL: Final = "prepared Router inputs are not available on this Engine"
# The slow-sender bounds: idle without a body byte, and the whole body from the reservation.
IDLE_S: Final = 10.0
TOTAL_S: Final = 30.0

_HEX = re.compile(r"[0-9a-f]{64}")
_DIGITS = re.compile(r"[0-9]+")
_QUOTED_PAIR = re.compile(r"\\(.)")
# Each kind's media type, and whether it must name its charset (C14).
_MEDIA: Final[dict[InputKind, tuple[str, bool]]] = {
    "definition": ("application/json", False),
    "question": ("text/plain", True),
}
_UTF8: Final = ("charset", "utf-8")


def prepared_inputs(request: Request) -> PreparedInputStore:
    """The App's prepared input store, or the dormant 400 when there is none.

    WHY a dependency of its own: FastAPI solves dependencies before it validates the path, so the
    gate answers after identity and before any path, header or body check.
    """
    store: PreparedInputStore | None = getattr(request.app.state, "prepared_inputs", None)
    if store is None:
        raise problem(status=400, title="Bad Request", detail=DORMANT_DETAIL, code=INVALID_REQUEST)
    return store


@router.put(
    PATH,
    responses=private_problems(
        {
            400: "Prepared Router inputs are not available on this Engine.",
            401: "No verified caller identity.",
            413: "The body is longer than the kind's cap.",
            415: "Not the kind's media type.",
            422: "The path, or the body, is not a prepared Router input.",
            429: "The caller's prepared input capacity is full; see Retry-After.",
            503: "Shared capacity is full, the store did not answer, or the body stalled.",
        }
    ),
)
async def put_router_input(
    request: Request,
    kind: str,
    hexdigest: str,
    owner: Annotated[OwnerKey, Depends(request_owner)],
    store: Annotated[PreparedInputStore, Depends(prepared_inputs)],
) -> JSONResponse:
    """Store one prepared Router input for its caller, or answer the valid one (C14)."""
    input_kind, length = _checked_head(request, kind, hexdigest)
    cap = KIND_CAPS[input_kind]
    put = store.put_definition if input_kind == "definition" else store.put_question
    try:
        stored = await put(owner, hexdigest, length, _BodyReader(request, cap).read)
    except _REFUSALS as exc:
        if isinstance(exc, _UNREAD):
            # WHY the 503 below is still raised: on a closed connection the server drops it
            # unsent; a server that offers no close answers with it.
            close_unanswered(request.scope)
        raise _refusal(exc, cap) from None
    return JSONResponse(_receipt(stored), headers=PRIVATE_HEADERS)


def _checked_head(request: Request, kind: str, hexdigest: str) -> tuple[InputKind, int | None]:
    """The path (422), the media type (415), then a declared length over the cap (413).

    Returns:
        The kind, and the declared ``Content-Length`` (None when absent: the store reserves the
        kind cap).
    """
    if kind not in _MEDIA or _HEX.fullmatch(hexdigest) is None:
        raise problem(
            status=422,
            title="Unprocessable Content",
            detail="the path names no prepared Router input",
            code=INVALID_REQUEST,
        )
    input_kind: InputKind = "definition" if kind == "definition" else "question"
    # WHY every field line: Content-Type is a singleton field (RFC 9110 s5.3), so a request that
    # repeats it names no one media type.
    media = request.headers.getlist("content-type")
    if len(media) != 1 or not _media_accepted(input_kind, media[0]):
        raise problem(
            status=415,
            title="Unsupported Media Type",
            detail=f"a prepared {input_kind} is sent as its own media type",
            code=INVALID_REQUEST,
        )
    declared = request.headers.get("content-length")
    length = int(declared) if declared is not None and _DIGITS.fullmatch(declared) else None
    if length is not None and length > KIND_CAPS[input_kind]:
        raise _too_large(KIND_CAPS[input_kind])
    return input_kind, length


# What the store's PUT can refuse with; anything else is a bug, answered 500.
_REFUSALS = (
    CapacityRefused,
    BodyTooLarge,
    BodyRejected,
    StoreUnavailable,
    TimeoutError,
    ClientDisconnect,
)
# A body that stalled or whose client left: the connection ends with no answer where it can.
_UNREAD = (TimeoutError, ClientDisconnect)


def _refusal(exc: Exception, cap: int) -> ProblemException:
    match exc:
        case CapacityRefused():
            answer = _capacity_full(exc)
        case BodyTooLarge():
            answer = _too_large(cap)
        case BodyRejected():
            answer = problem(
                status=422, title="Unprocessable Content", detail=str(exc), code=INVALID_REQUEST
            )
        case StoreUnavailable():
            answer = _store_unavailable(exc)
        case _:
            # A stalled body (TimeoutError) or a client that left (ClientDisconnect).
            answer = _body_stalled()
    return answer


class _BodyReader:
    """The request body under its kind cap and the slow-sender bounds `IDLE_S` and `TOTAL_S`."""

    def __init__(self, request: Request, cap: int) -> None:
        self._request = request
        self._cap = cap

    async def read(self) -> bytes:
        """The whole body.

        INVARIANT: a chunk is counted before it is kept, so the chunk that crosses the cap is
        never kept, and nothing more is received after it.

        Raises:
            BodyTooLarge: past the cap.
            TimeoutError: no body byte for `IDLE_S`, or no whole body within `TOTAL_S`.
            ClientDisconnect: the client left.
        """
        loop = asyncio.get_running_loop()
        end = loop.time() + TOTAL_S
        chunks: list[bytes] = []
        size = 0
        # WHY one timer: its deadline is the sooner of the total bound and the idle bound, moved
        # on by each body byte (Starlette's stream yields no empty chunk).
        # INVARIANT: an absolute deadline (`timeout_at`, as `reschedule` takes), so the idle bound
        # runs before the first body byte too.
        async with asyncio.timeout_at(min(end, loop.time() + IDLE_S)) as limit:
            async for chunk in self._request.stream():
                size += len(chunk)
                if size > self._cap:
                    raise BodyTooLarge(f"the body exceeds the {self._cap}-byte cap")
                chunks.append(chunk)
                limit.reschedule(min(end, loop.time() + IDLE_S))
        return b"".join(chunks)


def _media_accepted(kind: InputKind, value: str) -> bool:
    """RFC 9110 s8.3.1, s5.6.6: the type, subtype and parameter names case-insensitive, a value
    a token or a quoted string. A question names exactly ``charset=utf-8``; a definition names
    nothing, or only that."""
    media, *parameters = value.split(";")
    expected, names_charset = _MEDIA[kind]
    if media.strip(" \t").lower() != expected:
        return False
    named = [_parameter(part) for part in parameters if part.strip(" \t")]
    return named == [_UTF8] if names_charset else named in ([], [_UTF8])


def _parameter(part: str) -> tuple[str, str] | None:
    """One ``name=value`` parameter, lowercased; None when its quoted value is malformed.

    WHY no check for a missing ``=``: its value is empty, so it never names ``charset=utf-8``.
    """
    name, _, value = part.strip(" \t").partition("=")
    if value.startswith('"'):
        if len(value) < 2 or not value.endswith('"'):
            return None
        value = _QUOTED_PAIR.sub(r"\1", value[1:-1])
    return name.lower(), value.lower()


def _receipt(stored: StoredInput) -> dict[str, object]:
    """The C14 receipt: its five keys in order; the expiry floored to the whole second, in UTC."""
    return {
        "contract": RECEIPT_CONTRACT,
        "kind": stored.kind,
        "sha256": f"sha256:{stored.sha256}",
        "size_bytes": stored.size_bytes,
        "expires_at": stored.expires_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def _too_large(cap: int) -> ProblemException:
    return problem(
        status=413,
        title="Content Too Large",
        detail=f"the body exceeds the {cap}-byte cap",
        code=REQUEST_TOO_LARGE,
    )


def _capacity_full(exc: CapacityRefused) -> ProblemException:
    """The caller's own ceiling is a 429, a shared one a 503."""
    status, title = (429, "Too Many Requests") if exc.principal else (503, "Service Unavailable")
    return ProblemException(
        status=status,
        title=title,
        detail="prepared Router input capacity is full; retry later",
        headers={"Retry-After": str(exc.retry_after), **PRIVATE_HEADERS},
    )


def _store_unavailable(exc: StoreUnavailable) -> ProblemException:
    """Retry in 5 s: a retry gets the receipt if a commit applied, or stores the input once."""
    # INVARIANT: the type only; a driver's text could carry the owner or the digest.
    _logger.warning("the prepared input store could not answer (%s)", type(exc).__name__)
    return ProblemException(
        status=503,
        title="Service Unavailable",
        detail="the prepared input store could not answer; retry",
        headers={"Retry-After": str(QUEUE_UNAVAILABLE_RETRY_AFTER_S), **PRIVATE_HEADERS},
    )


def _body_stalled() -> ProblemException:
    """A stalled body or a client that left: the store has released the reservation; nothing is
    visible.

    WHY ``Connection: close``: this connection's request body is unread, so it is not reused.
    """
    return ProblemException(
        status=503,
        title="Service Unavailable",
        detail="the request body did not arrive in time",
        headers={"Connection": "close", **PRIVATE_HEADERS},
    )


__all__ = [
    "DORMANT_DETAIL",
    "IDLE_S",
    "PATH",
    "RECEIPT_CONTRACT",
    "TOTAL_S",
    "prepared_inputs",
    "put_router_input",
    "router",
]
