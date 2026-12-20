"""The inline sf.Router call's one execution GET on the Engine root, ``GET /?q=`` (C13, C16).

Stage 1 - ``root_path``: the origin-form target the GET sends, refused before any request when the
    final encoded ``path?query`` (the Engine URL's path prefix included) passes 16 KiB.
Stage 2 - ``send``: one GET carrying the capability (and, for capture or replay, its mode header),
    never marked safe to replay, read with a bound.
Stage 3 - the answer: a ``200`` body is the run's result; a ``202``, or an answer that may never
    have come from the Engine (a lost connection after the send, an edge 5xx), is ``Pending`` and
    is recovered from the same capability's events; an Engine problem raises its own error.

The SyftHub test call (`source_fetch.py`, PD44) sends the same one GET with its token header
(`extra_headers`) and names itself in each text (`label`).

INVARIANT: the execution GET is paid and is sent exactly once. Nothing here re-sends it: the auth
layer re-sends only a request marked safe to replay, and an ``EngineGet`` never marks one.
INVARIANT: "no live provider call was made" is said only for the Engine's own structured
replay refusal of a replay call, and "did not run" only for its ``run_canceled`` refusal of a
call that uses a prepared input (C14); every other answer keeps the may-have-billed wording.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, NoReturn
from urllib.parse import urlsplit

import httpx

from screamingface.errors import (
    AuthenticationError,
    EngineUnavailableError,
    ExecutionError,
    PlanningError,
    RouterResultError,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from screamingface._engine.direct_get import EngineGet

# WHY one constant: each Router error text names the call with this label, so they stay equal.
_ROUTER_LABEL: Final = "sf.Router"
#: The Engine's limit on a root ``GET /?q=`` target (C16); one byte more answers 414.
#: WHY 16 KiB (OME-2196): the Engine raised its limit from 8 KiB, and this copy follows it. An
#: Engine from before that change answers its own 414 above 8,192 bytes; no run starts.
ROOT_TARGET_LIMIT_BYTES = 16 * 1024
CAPABILITY_HEADER = "URL4-Capability"
#: The Engine's request headers for a capture run and for a replay of a sealed copy.
CAPTURE_HEADER = "X-Capture"
REPLAY_HEADER = "X-Replay-Frozen-Copy"
#: The Engine's structured refusals of a replay, in the SDK's confirmed words.
_REPLAY_REFUSED = {
    "frozen_copy_miss": (
        "The sf.Router replay did not match the pinned cache; no live provider call was made"
    ),
    "frozen_copy_unavailable": (
        "The sf.Router replay could not read the pinned cache; no live provider call was made"
    ),
}
#: WHY 8 MiB: the root inlines a spilled result whole, and a Router answer is one Model's text.
_READ_LIMIT_BYTES = 8 * 1024 * 1024
_CHUNK_BYTES = 65536
#: WHY 15 s over the Engine's 30 s synchronous wait: at its bound the root answers `202`, and the
#: margin lets that answer arrive instead of a client timeout.
_TIMEOUT = httpx.Timeout(30.0, read=45.0)
#: The transport failures raised before the request left the client.
_NEVER_SENT: tuple[type[httpx.TransportError], ...] = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
)
_PROBLEM = "application/problem+json"
#: The root's answer for a run whose spilled result is gone (`rest/routes._result_response`).
_ARTIFACT_GONE = "Result artifact unavailable"
_REFUSED_BEFORE_RUN = frozenset({400, 414})
#: WHY the SDK's own words for the root's 503: the Engine's detail advises a retry, which holds
#: for the Engine's own topic, while asking again mints a new one. The detail stays in `details`.
_UNCONFIRMED = "the SF Engine answered HTTP 503 and did not confirm whether the run started"
#: The Engine's C14 codes on a call that uses a prepared input: a start it could not confirm
#: (`503`), and a stop that won before admission and before any publish (`409`).
_START_UNCONFIRMED = "start_unconfirmed"
_RUN_CANCELED = "run_canceled"


@dataclass(frozen=True)
class Pending:
    """The run's outcome is on the capability's events: ``accepted`` when the root said `202`
    (the run exists), else the answer was lost and the run may or may not exist."""

    accepted: bool


def root_path(engine_url: str, expression: str, *, label: str = _ROUTER_LABEL) -> str:
    """``/?q=<expression>``, refused when its final encoded target passes the Engine's limit.

    WHY measured through httpx on the whole target: it percent-encodes the query as it is sent, and
    the Engine counts the bytes of ``path?query`` as they travelled. The Engine URL's path prefix
    travels in the target too, so it is counted.
    """

    path = "/?" + str(httpx.QueryParams({"q": expression}))
    prefix = urlsplit(engine_url).path.rstrip("/")
    size = len(httpx.URL(prefix + path).raw_path)
    if size > ROOT_TARGET_LIMIT_BYTES:
        # INVARIANT: the refusal carries counts only, never the expression: it holds the question.
        raise PlanningError(
            f"The {label} call is {size} bytes once encoded; the SF Engine takes at most "
            f"{ROOT_TARGET_LIMIT_BYTES}",
            code="uri_too_long",
            permanent=True,
            details={"encoded_bytes": size, "limit_bytes": ROOT_TARGET_LIMIT_BYTES},
            hint=f"Shorten the question or the {label}'s text. Quotes, newlines and non-ASCII "
            "text take several bytes per character once encoded.",
        )
    return path


def send(
    get: EngineGet,
    engine_url: str,
    path: str,
    token: str,
    *,
    capture: bool = False,
    pinned_cache: str | None = None,
    extra_headers: Mapping[str, str] | None = None,
    label: str = _ROUTER_LABEL,
    prepared: bool = False,
) -> bytes | Pending:
    """The run's result body, or ``Pending`` when it must be read from the capability's events.

    ``extra_headers`` are sent with the GET, and ``label`` names the call in each error text.
    ``prepared`` says that the call reads a prepared input by reference, so the Engine's C14
    answers keep their meaning (C13).
    """

    # WHY the capability is set last: an extra header can never replace it.
    headers = {**(extra_headers or {}), CAPABILITY_HEADER: token}
    if capture:
        headers[CAPTURE_HEADER] = "true"
    if pinned_cache is not None:
        headers[REPLAY_HEADER] = pinned_cache
    try:
        with get(path, headers=headers, timeout=_TIMEOUT) as response:
            status, answered = response.status_code, response.headers
            body = read_bounded(response, label=label)
    except _NEVER_SENT as exc:
        raise EngineUnavailableError(
            f"Could not reach the SF Engine to run the {label}", engine_url=engine_url
        ) from exc
    except httpx.HTTPError:
        # WHY not an error: the request left the client, so the run may exist and go on.
        return Pending(accepted=False)
    replay = pinned_cache is not None
    return _answer(status, answered, body, replay=replay, prepared=prepared, label=label)


def read_bounded(response: httpx.Response, *, label: str = _ROUTER_LABEL) -> bytes:
    """The answer's body, refused once it passes the read limit."""

    chunks: list[bytes] = []
    received = 0
    for chunk in response.iter_bytes(chunk_size=_CHUNK_BYTES):
        received += len(chunk)
        if received > _READ_LIMIT_BYTES:
            raise RouterResultError(
                f"The {label} answer passed the {_READ_LIMIT_BYTES} byte read limit",
                code="result_too_large",
                run_id=None,
                status=response.status_code,
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _answer(
    status: int, headers: httpx.Headers, body: bytes, *, replay: bool, prepared: bool, label: str
) -> bytes | Pending:
    if status == 200:
        return body
    if status == 202:
        return Pending(accepted=True)
    problem = _problem(headers, body)
    if _unconfirmed(status, problem, prepared=prepared):
        return Pending(accepted=False)
    if problem is None:
        _refused(status, f"HTTP {status}", None, {}, label=label)
    detail = _text(problem, "detail") or f"HTTP {status}"
    code = _text(problem, "code")
    if prepared and (status, code) == (409, _RUN_CANCELED):
        _not_run(problem, label=label)
    _refused(status, detail, code, problem, replay=replay, label=label)


def _unconfirmed(status: int, problem: dict[str, object] | None, *, prepared: bool) -> bool:
    """Whether the run may exist though the answer does not say it does, so it is followed."""

    if problem is None:
        # WHY followed: an edge answered for an Engine it could not reach in time; the root
        # may have received the call and started the run.
        return status >= 500
    # WHY only by reference (C13, C14): the Engine names an unconfirmed start of a prepared call;
    # any other structured 503 never proves that nothing started, and is not followed.
    return prepared and (status, _text(problem, "code")) == (503, _START_UNCONFIRMED)


def _not_run(problem: dict[str, object], *, label: str) -> NoReturn:
    """A prepared call the Engine stopped before admission and before any publish (C13, C14).

    INVARIANT: said only for a call that reads a prepared input: on any other call the same code
    can follow a queue publish, so there it keeps the may-have-billed wording.
    """

    raise ExecutionError(
        f"The {label} call did not run: it was stopped before the SF Engine admitted it, so it "
        "was not billed",
        code=_RUN_CANCELED,
        status=409,
        permanent=True,
        details=problem,
        hint="Asking again starts a new call.",
        trace_id=_text(problem, "trace_id"),
    )


def _refused(
    status: int,
    detail: str,
    code: str | None,
    problem: dict[str, object],
    *,
    replay: bool = False,
    label: str = _ROUTER_LABEL,
) -> NoReturn:
    """The root's refusal as the SDK error of its kind; the problem document is its details."""

    details = problem or None
    if status in (401, 403):
        raise AuthenticationError(
            f"The SF Engine refused the {label} call: {detail}",
            code=code,
            status=status,
            permanent=True,
            details=details,
        )
    if status == 404 and problem.get("title") == _ARTIFACT_GONE:
        raise RouterResultError(
            f"The {label} call finished, but its result could not be read: {detail}; asking "
            "again would run it again",
            code="result_unavailable",
            run_id=None,
            status=status,
            details=details,
        )
    if status in _REFUSED_BEFORE_RUN:
        raise PlanningError(
            f"The SF Engine refused the {label} call before it ran: {detail}",
            code=code,
            status=status,
            permanent=True,
            details=details,
        )
    if replay and code in _REPLAY_REFUSED:
        # WHY its own words: the Engine refused the replay before any provider call, and its
        # structured code proves the call ran in replay mode.
        raise ExecutionError(
            _REPLAY_REFUSED[code],
            code=code,
            status=status,
            permanent=True,
            details=details,
            trace_id=_text(problem, "trace_id"),
        )
    # INVARIANT: the GET was sent, so the run may have started and billed; asking again runs it
    # again. Never retryable, whatever the problem says: its own permanence stays in the details.
    shown = _UNCONFIRMED if status == 503 else detail
    raise ExecutionError(
        f"The {label} call failed ({shown}); it may have run and been billed, and asking "
        "again would run it again",
        code=code,
        status=status,
        permanent=True,
        details=details,
        trace_id=_text(problem, "trace_id"),
    )


def _problem(headers: httpx.Headers, body: bytes) -> dict[str, object] | None:
    """The Engine's RFC 9457 document, when the answer is one."""

    if headers.get("content-type", "").split(";", 1)[0].strip().casefold() != _PROBLEM:
        return None
    try:
        document: object = json.loads(body)
    except (ValueError, RecursionError):
        return None
    return document if isinstance(document, dict) else None


def _text(problem: dict[str, object], key: str) -> str | None:
    value = problem.get(key)
    return value if isinstance(value, str) else None


__all__ = [
    "CAPABILITY_HEADER",
    "CAPTURE_HEADER",
    "REPLAY_HEADER",
    "ROOT_TARGET_LIMIT_BYTES",
    "Pending",
    "read_bounded",
    "root_path",
    "send",
]
