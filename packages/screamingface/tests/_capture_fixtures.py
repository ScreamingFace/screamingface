"""Shared values of the inline sf.Router capture and replay tests (C13).

FEATURE: inline capture and pinned replay (C13, Unit 6). ``route_answer(router, question,
capture=True)`` and ``pinned_cache=<copy>`` read the run's capture summary from the same
capability's events, attached before the one root GET and drained by one reader thread.

- ``Stream`` is one opened topic socket a reader thread drains while the test's thread may close
  it; an empty script blocks the read for its timeout, as a quiet socket does. Its ``socket``
  keeps every timeout the client sets on the connection's own socket.
- ``Streams`` stands in for ``websockets.sync.client.connect``: one scripted stream per open,
  each open's options kept, and ``WS /ws`` written to the Engine log when it opens.
- ``Clock`` is a fake monotonic clock that a scripted frame moves when it is read.
"""

from __future__ import annotations

import json
import threading
import time
import warnings
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import pytest
from _inline_router_fixtures import QUESTION, Root, client, frame
from _router_capability_fixtures import FROZEN_ID, ROUTER_ID, document
from websockets.exceptions import ConnectionClosedOK

import screamingface as sf

COPY = "0f3c2a1e-7b5d-4c9a-8e2f-1a2b3c4d5e6f"
OTHER_COPY = "a201f1da-2ea4-540d-b9bb-76a77737334b"
OPENED = "WS /ws"
CLEARED: tuple[object, ...] = (None, None, ())
MISSING_WARNING = (
    "the Engine did not confirm capture for this sf.Router call; the Router outcome is "
    "preserved, but it cannot be assumed reproducible"
)
MALFORMED_WARNING = (
    "the Engine returned malformed capture metadata for this sf.Router call; the Router outcome "
    "is preserved, but capture is not certified"
)
MISS_MESSAGE = "The sf.Router replay did not match the pinned cache; no live provider call was made"
UNAVAILABLE_MESSAGE = (
    "The sf.Router replay could not read the pinned cache; no live provider call was made"
)
NON_BILLING = "no live provider call was made"
READER = "screamingface-router-events"

type Item = str | BaseException | Callable[[], str | BaseException]


class AfterRun(Root):
    """The root Engine fake advertising ``router-v1`` and ``classify-frozen-copy-v1``; with
    ``after``, the root answers only once that stream's frames were read, as a synchronous
    answer comes after the run wrote its events."""

    def __init__(self, *roots: Any, rows: object = (), after: Stream | None = None) -> None:
        super().__init__(rows, *roots, capabilities=(document(ROUTER_ID, FROZEN_ID),))
        self.after = after

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.after is not None and request.method == "GET" and "q" in request.url.params:
            assert self.after.drained.wait(5.0), "the run's frames were never read"
        return super().__call__(request)


def recording_engine(*roots: Any, rows: object = (), after: Stream | None = None) -> AfterRun:
    """The root Engine fake for capture and replay calls (see ``AfterRun``)."""

    return AfterRun(*roots, rows=rows, after=after)


def log(sequence: int, attributes: dict[str, object]) -> str:
    """A run log frame, as the Engine writes its run summary."""

    data = {
        "severity_number": 9,
        "severity_text": "INFO",
        "body": "summary",
        "attributes": attributes,
    }
    return frame("log", sequence, data)


def summary(sequence: int = 2, **capture: object) -> str:
    """The run summary log: ``capture`` keys are written as ``capture.<key>``, next to a cache
    counter that is not capture metadata."""

    attributes: dict[str, object] = {"cache.hits": 1}
    attributes.update({f"capture.{key}": value for key, value in capture.items()})
    return log(sequence, attributes)


def sealed(
    copy: str | None = COPY, status: str = "complete", sequence: int = 2, **reasons: object
) -> str:
    """A capture summary: its copy, its status and one count per partial reason."""

    capture: dict[str, object] = {} if copy is None else {"frozen_copy_id": copy}
    capture["status"] = status
    capture.update({f"partial.{reason}": count for reason, count in reasons.items()})
    return summary(sequence, **capture)


def replayed(copy: str = COPY, sequence: int = 2) -> str:
    """A replay run's summary: only the copy it replayed."""

    return summary(sequence, replay=copy)


class RawSocket:
    """The socket under a ``Stream``: keeps every timeout the client sets on it."""

    def __init__(self) -> None:
        self.timeouts: list[float | None] = []

    def settimeout(self, value: float | None) -> None:
        self.timeouts.append(value)


class Stream:
    """One opened topic socket, safe to read on one thread while another closes it."""

    def __init__(self, frames: Iterable[Item] = ()) -> None:
        self.frames: deque[Item] = deque(frames)
        self.socket = RawSocket()
        self.sent: list[dict[str, Any]] = []
        self.close_timeout: float | None = 2.0
        self.closed_with: list[float | None] = []
        self.drained = threading.Event()
        self._closed = threading.Event()
        if not self.frames:
            self.drained.set()

    def send(self, message: str) -> None:
        self.sent.append(json.loads(message))

    def recv(self, timeout: float | None = None) -> str:
        if self._closed.is_set():
            raise ConnectionClosedOK(None, None)
        if self.frames:
            item = self.frames.popleft()
            if not self.frames:
                self.drained.set()
            if callable(item):
                item = item()
            if isinstance(item, BaseException):
                raise item
            return item
        if self._closed.wait(timeout):
            raise ConnectionClosedOK(None, None)
        raise TimeoutError("no frame")

    def close(self) -> None:
        self.closed_with.append(self.close_timeout)
        self._closed.set()

    def __enter__(self) -> Stream:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def attached_from(self) -> object:
        """The ``from_sequence`` of the stream's one attach frame."""

        (attach,) = self.sent
        assert attach["type"] == "ai.url4.attach"
        return attach["data"]["from_sequence"]


class Streams:
    """``websockets.sync.client.connect``: each open takes the next scripted stream, or raises
    the next scripted exception (a refused open once the script is spent)."""

    def __init__(self, *opens: Stream | BaseException, log: list[str] | None = None) -> None:
        self.opens = list(opens)
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.log = log

    def __call__(self, uri: str, **options: Any) -> Stream:
        self.calls.append((uri, options))
        if self.log is not None:
            self.log.append(OPENED)
        item = self.opens.pop(0) if self.opens else ConnectionRefusedError("no stream")
        if isinstance(item, BaseException):
            raise item
        return item


def install_streams(monkeypatch: pytest.MonkeyPatch) -> list[Streams]:
    """Route every topic socket open to ``holder[0]``; recovery reattaches without a delay."""

    from screamingface._engine import topic_events

    holder: list[Streams] = [Streams()]
    monkeypatch.setattr(topic_events.sync_ws, "connect", lambda uri, **kw: holder[0](uri, **kw))
    monkeypatch.setattr(topic_events, "reconnect_delay", lambda *args, **kwargs: 0.0)
    return holder


class Clock:
    """A fake monotonic clock; ``at`` makes a scripted item move it when the item is read."""

    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def at(self, moment: float, item: str | BaseException) -> Callable[[], str | BaseException]:
        def deliver() -> str | BaseException:
            self.now = moment
            return item

        return deliver


def readers() -> list[threading.Thread]:
    """The capture reader threads still alive."""

    return [t for t in threading.enumerate() if t.name == READER and t.is_alive()]


def readers_end(within: float = 2.0) -> bool:
    """Whether every capture reader thread ends within ``within`` seconds: a reader cut at the
    deadline is fenced off the progress and ends on its own once its last read returns."""

    until = time.monotonic() + within
    while readers() and time.monotonic() < until:
        time.sleep(0.01)
    return not readers()


@contextmanager
def advisories(promote: bool = False) -> Iterator[list[str]]:
    """Every ``EvaluationWarning`` text; with ``promote`` the category is an error."""

    found: list[str] = []
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always")
        if promote:
            warnings.simplefilter("error", sf.EvaluationWarning)
        try:
            yield found
        finally:
            found.extend(
                str(w.message) for w in seen if issubclass(w.category, sf.EvaluationWarning)
            )


def route(
    engine: Root,
    profile: object,
    question: str = QUESTION,
    *,
    promote: bool = False,
    **modes: Any,
) -> tuple[object, list[str]]:
    """The call's answer or the error it raised, and every ``EvaluationWarning`` it emitted."""

    outcome: object
    with client(engine) as session, advisories(promote) as seen:
        call: Any = session.route_answer
        try:
            outcome = call(profile, question, **modes)
        except Exception as raised:  # noqa: BLE001 - the tests read what was raised
            outcome = raised
    assert readers() == [], "a capture reader outlived the call"
    return outcome, seen


def fields(outcome: object) -> tuple[object, ...]:
    """The three capture fields of a ``RouterAnswer`` or ``RouterExecutionError``."""

    names = ("pinned_cache", "capture_status", "capture_partial_reasons")
    return tuple(getattr(outcome, name) for name in names)


def mode_headers(engine: Root) -> dict[str, str]:
    """The capture and replay headers the one root GET carried."""

    (request,) = engine.root_requests
    names = ("x-capture", "x-replay-frozen-copy")
    return {k: v for k, v in request.headers.items() if k.lower() in names}
