"""The inline sf.Router call's outcome, read from its capability's events (C13).

FEATURE: the inline Router entry (C13, Unit 6). STORY: as a researcher on a flaky connection, a
call whose answer was lost on the way back, or that outlived the root's synchronous wait, still
returns its answer, and is never run (or billed) a second time to get it.

The root GET schedules its run on the capability's topic. ``recover`` opens the same token's
``/ws?ticket=`` stream, attaches (from the first frame, or after the last one it saw), and reads
the run's result and terminal frames. A dropped stream, or a transient error notice on it,
reattaches within ``RECOVERY_BUDGET_S``.

INVARIANT: nothing here sends the execution GET; recovery only reads.
INVARIANT: when the stream cannot give the outcome, the call fails as not retryable
(``router_outcome_unknown``): it may have run and billed, and asking again would run it again. A
sign-in that fails while the stream is opened ends it the same way, the sign-in error its cause.
INVARIANT: a terminal frame is never a confirmed diagnosis: neither its message (it may be
provider text) nor its code reaches the error, which is ``execution_failed``. The run failure
is never retryable, whatever permanence it carries. The one exception is a ``stopped`` frame of a
call that reads a prepared input (C14): it is ``cancelled``, still in the SDK's own words.
INVARIANT: recovery may continue from a capture reader's progress; the first run log that
carries capture metadata is kept as the run's summary, nothing else of the logs.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
import ssl
import time
import uuid
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import quote, urlsplit, urlunsplit

import httpx
from websockets.exceptions import InvalidStatus, WebSocketException
from websockets.sync import client as sync_ws
from websockets.typing import Subprotocol

from screamingface._core.wire import _REPLAY_SAFE
from screamingface._engine.reconnect import _RecoveryWindow, reconnect_delay
from screamingface._engine.root_get import CAPABILITY_HEADER, read_bounded
from screamingface.errors import AuthenticationError, ExecutionError, RouterResultError

#: How long one outage of the stream may last before the outcome is unknown.
RECOVERY_BUDGET_S = 90.0
#: WHY a bound only after an uncertain answer: a lost GET may never have reached the Engine, and
#: then the topic stays empty forever. A `202` says the run exists, so a queued run is waited for.
UNSEEN_RUN_S = 120.0
_BASE_DELAY_S = 0.5
_SUBPROTOCOL = Subprotocol("cloudevents.json")
#: Above the largest frame the topic sends: a result carrying its 1 MiB inline body.
_MAX_FRAME_BYTES = 8 * 1024 * 1024
_KEEPALIVE_PING_S = 20.0
OPEN_TIMEOUT_S = 30.0
_CLOSE_TIMEOUT_S = 2.0
_ARTIFACT_TIMEOUT = httpx.Timeout(30.0)
_RUN_FRAMES = frozenset({"started", "log", "span", "cost.usage", "result", "terminated"})
#: The bridge's final notice: the run finished and its stream is gone (OME-1019).
_RECLAIMED = "stream_reclaimed"
_CAPTURE = "capture."
#: More capture keys than any summary holds: a longer one is kept cut, and so malformed.
_CAPTURE_KEYS = 16
_ARTIFACT_ID = re.compile(r"[0-9a-f]{64}")

type Socket = Callable[[], AbstractContextManager[Any]]


class Opener(Protocol):
    """Opens the topic stream; ``open_timeout`` bounds the opening handshake."""

    def __call__(self, open_timeout: float = OPEN_TIMEOUT_S) -> AbstractContextManager[Any]: ...


class _Interrupted(Exception):
    """The stream ended, or reported a transient error, before the run's terminal frame."""


class _Ended(Exception):
    """The stream can never give the outcome: the ticket was refused, the stream is gone, or
    no frame of the run came after an answer that may never have reached the Engine."""


@dataclass
class _Progress:
    """What the run's frames said so far: never the frames themselves."""

    last: int | None = None
    seen_run: bool = False
    result: Mapping[str, Any] | None = None
    terminal: Mapping[str, Any] | None = None
    capture: Mapping[str, object] | None = None


def events_url(engine_url: str, token: str) -> str:
    """The capability's topic stream, under the Engine URL's path prefix."""

    parts = urlsplit(engine_url)
    scheme = "wss" if parts.scheme == "https" else "ws"
    path = parts.path.rstrip("/") + "/ws"
    return urlunsplit((scheme, parts.netloc, path, f"ticket={quote(token, safe='')}", ""))


def socket(
    url: str, headers: Callable[[], Mapping[str, str]], ssl_context: ssl.SSLContext | None
) -> Opener:
    """Opens the topic stream with the Run stream's socket options.

    WHY ``headers`` is read at each open: a reattach after a sign-in sends the fresh headers.
    """

    def open_socket(open_timeout: float = OPEN_TIMEOUT_S) -> AbstractContextManager[Any]:
        return sync_ws.connect(
            url,
            subprotocols=[_SUBPROTOCOL],
            additional_headers=dict(headers()),
            open_timeout=open_timeout,
            close_timeout=_CLOSE_TIMEOUT_S,
            ping_interval=_KEEPALIVE_PING_S,
            max_size=_MAX_FRAME_BYTES,
            ssl=ssl_context,
        )

    return open_socket


def recover(
    open_socket: Socket,
    redeem: Callable[[Mapping[str, Any]], bytes],
    *,
    accepted: bool,
    progress: _Progress | None = None,
    prepared: bool = False,
) -> bytes:
    """The run's result body, read from its events; raises the run's own failure.

    ``progress`` continues what a reader already saw: the follow attaches after its last frame,
    and opens nothing when it already holds the terminal. ``prepared``: the call reads a prepared
    input, so its terminal frame reports the Engine's durable terminal decision.
    """

    progress = _follow(open_socket, progress or _Progress(), accepted=accepted)
    terminal = progress.terminal or {}
    status = terminal.get("status")
    if status != "succeeded":
        raise _terminal_failure(status, prepared=prepared)
    result = progress.result
    if result is None:
        raise RouterResultError(
            "The sf.Router call succeeded, but its result is no longer on its events; asking "
            "again would run it again",
            code="result_unavailable",
            run_id=None,
        )
    body = result.get("body")
    return body.encode() if isinstance(body, str) else redeem(result.get("artifact") or {})


def _follow(open_socket: Socket, progress: _Progress, *, accepted: bool) -> _Progress:
    started = time.monotonic()
    recovery = _RecoveryWindow(RECOVERY_BUDGET_S, started_at=started)
    unseen_until = None if accepted else started + UNSEEN_RUN_S
    while progress.terminal is None:
        try:
            _read(open_socket, progress, recovery, unseen_until)
        except (InvalidStatus, _Ended, AuthenticationError) as exc:
            # WHY a sign-in failure too: the GET was sent, so it is not the refusal of a call
            # that never ran, and a sign-in does not come back within the recovery budget.
            raise _unknown() from exc
        except (_Interrupted, WebSocketException, OSError) as exc:
            _wait(recovery, exc)
    return progress


def _read(
    open_socket: Socket, progress: _Progress, recovery: _RecoveryWindow, unseen: float | None
) -> None:
    with open_socket() as connection:
        recovery.connected(time.monotonic())
        connection.send(_attach(progress.last))
        while progress.terminal is None:
            _take(progress, _frame(connection, progress, unseen))


def _frame(connection: Any, progress: _Progress, unseen: float | None) -> Mapping[str, Any]:
    timeout = None if progress.seen_run or unseen is None else max(0.0, unseen - time.monotonic())
    try:
        message = connection.recv(timeout=timeout)
    except TimeoutError:
        if timeout is None:
            raise
        raise _Ended("no frame of the run arrived") from None
    return _cloud_event(message)


def _cloud_event(message: str | bytes) -> Mapping[str, Any]:
    """One frame as a CloudEvent; raises ``_Interrupted`` for anything else."""

    try:
        event: object = json.loads(message)
    except (ValueError, RecursionError):
        event = None
    if not isinstance(event, dict):
        raise _Interrupted("a frame that is not a CloudEvent")
    return event


def _take(progress: _Progress, event: Mapping[str, Any]) -> None:
    """Keep what ``event`` says of the run; an error frame raises ``_Ended`` or ``_Interrupted``."""

    kind = str(event.get("type", "")).removeprefix("ai.url4.")
    data = event.get("data")
    if kind == "error":
        code = data.get("code") if isinstance(data, dict) else None
        raise (_Ended if code == _RECLAIMED else _Interrupted)(f"stream error {code}")
    if kind not in _RUN_FRAMES:
        return
    progress.seen_run = True
    progress.last = _sequence(event.get("sequence"), progress.last)
    if kind == "result" and isinstance(data, dict):
        progress.result = data
    elif kind == "terminated" and isinstance(data, dict):
        progress.terminal = data
    elif kind == "log" and progress.capture is None and isinstance(data, dict):
        progress.capture = _capture(data.get("attributes"))


def _capture(attributes: object) -> Mapping[str, object] | None:
    """A log's capture metadata, or None when it carries none."""

    if not isinstance(attributes, dict):
        return None
    keys = (k for k in attributes if isinstance(k, str) and k.startswith(_CAPTURE))
    kept = {key: attributes[key] for key in itertools.islice(keys, _CAPTURE_KEYS + 1)}
    return kept or None


def _sequence(value: object, last: int | None) -> int | None:
    try:
        sequence = int(str(value))
    except ValueError:
        return last
    return sequence if last is None else max(last, sequence)


def _attach(last: int | None) -> str:
    """The attach frame: the bridge subscribes only once it arrives."""

    return json.dumps(
        {
            "specversion": "1.0",
            "type": "ai.url4.attach",
            "id": uuid.uuid4().hex,
            "source": "/screamingface/client",
            "data": {"from_sequence": None if last is None else last + 1},
        }
    )


def _wait(recovery: _RecoveryWindow, exc: Exception) -> None:
    """Sleep before the next attach, or end the recovery once this outage is over budget."""

    now = time.monotonic()
    deadline = recovery.failed(now)
    if now >= deadline:
        raise _unknown() from exc
    delay = reconnect_delay(recovery.attempts, _BASE_DELAY_S)
    recovery.attempts += 1
    time.sleep(min(delay, deadline - now))


def _unknown() -> ExecutionError:
    return ExecutionError(
        "The sf.Router call's answer was lost, and its events could not say how it ended. It "
        "may have run and been billed; asking again would run it again",
        code="router_outcome_unknown",
        permanent=True,
    )


def _terminal_failure(status: object, *, prepared: bool) -> ExecutionError:
    """The run's failure as read from its stream: coarse, with no code and no message.

    WHY coarse: a terminal on this stream carries no confirmation of what its code
    means, so a replay refusal's code read here could claim a non-billing outcome nobody vouched
    for; and its message may be provider text.

    WHY a prepared call's ``stopped`` is ``cancelled``: for a call that reads a prepared input the
    Engine appends the terminal frame only for its durable terminal decision (C14), so this frame
    reports a committed stop, the outcome the pending GET answers ``409 cancelled`` for. It gets
    that answer's code and permanence in the SDK's own words: no HTTP status (none was received)
    and nothing of the frame.
    """

    # INVARIANT: never retryable, whatever permanence the frame carries: the run went on after
    # the GET was sent, and asking again would start (and bill) another one.
    if prepared and status == "stopped":
        return ExecutionError(
            "The sf.Router call was cancelled before it answered; it may have run and been "
            "billed, and asking again would run it again",
            code="cancelled",
            permanent=True,
        )
    return ExecutionError(
        "The sf.Router call ended without an answer; it may have run and been billed, and asking "
        "again would run it again",
        code="execution_failed",
        permanent=True,
    )


def redeemer(http: httpx.Client, token: str) -> Callable[[Mapping[str, Any]], bytes]:
    """Redeems a spilled result's ticket with the same capability, checked against it."""

    def redeem(ticket: Mapping[str, Any]) -> bytes:
        artifact_id, size, digest = ticket.get("id"), ticket.get("size_bytes"), ticket.get("sha256")
        if not (isinstance(artifact_id, str) and _ARTIFACT_ID.fullmatch(artifact_id)):
            raise _unreadable("result_unavailable", "its result ticket names no artifact")
        body = _fetch(http, token, artifact_id)
        if len(body) != size or hashlib.sha256(body).hexdigest() != digest:
            raise _unreadable("result_integrity_mismatch", "its result is not the one it spilled")
        return body

    return redeem


def _fetch(http: httpx.Client, token: str, artifact_id: str) -> bytes:
    # WHY replay-safe: reading an artifact changes nothing, so the auth layer may send it again
    # after a sign-in.
    # INVARIANT: the run finished and may have billed, so every failure here is a result error,
    # a sign-in that lapsed included; an error answer is never read as the result.
    try:
        with http.stream(
            "GET",
            f"/artifacts/{artifact_id}",
            headers={CAPABILITY_HEADER: token},
            timeout=_ARTIFACT_TIMEOUT,
            extensions={_REPLAY_SAFE: True},
        ) as response:
            status = response.status_code
            if status != 200:
                raise _unreadable(
                    "result_unavailable", f"its result answered HTTP {status}", status
                )
            return read_bounded(response)
    except httpx.HTTPError as exc:
        raise _unreadable("result_unavailable", "its result could not be fetched") from exc
    except AuthenticationError as exc:
        raise _unreadable(
            "result_unavailable", "its result could not be fetched", exc.status
        ) from exc


def _unreadable(code: str, reason: str, status: int | None = None) -> RouterResultError:
    return RouterResultError(
        f"The sf.Router call finished, but {reason}; asking again would run it again",
        code=code,
        run_id=None,
        status=status,
    )


__all__ = [
    "OPEN_TIMEOUT_S",
    "RECOVERY_BUDGET_S",
    "UNSEEN_RUN_S",
    "Opener",
    "events_url",
    "recover",
    "redeemer",
    "socket",
]
