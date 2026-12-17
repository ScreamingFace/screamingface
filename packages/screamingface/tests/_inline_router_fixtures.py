"""Shared values of the inline sf.Router GET tests (C13, C12, C16, C17): Routers, catalogue
rows, the root Engine fake and its event socket.

FEATURE: the inline Router entry (C13, Unit 6). ``client.route_answer(router, question)`` checks
the call locally, reads the Engine's capabilities and (for a scoring classifier) its classifier
catalogue, bounds the final root target, mints one capability and sends one root ``GET /?q=``.
A lost answer is recovered from the same capability's ``/ws?ticket=`` stream.

- ``Root`` is the capability Engine fake plus ``GET /v1/classifiers``, ``POST /token``,
  ``GET /?q=`` and ``GET /artifacts/{id}``; it logs every request.
- ``Sockets`` stands in for ``websockets.sync.client.connect``: one scripted socket per open.
- The run port raises ``Reached`` if anything touches the Runs lifecycle.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import pytest
from _router_capability_fixtures import ENGINE_URL, ROUTER_ID, Engine, Port, document
from _router_envelopes import decision, envelope

import screamingface as sf

QUESTION = "Write a function that reverses a list"
SCORER = "standin/laya"
CLASSIFIERS = "GET /v1/classifiers"
MODELS = "GET /v1/models"
MINT = "POST /token"
ROOT = "GET /"
TOKEN = "cap.token-1"
ANSWER = "def reverse(xs): return xs[::-1]"
LIMIT = 16 * 1024
_CANDIDATES = {"general": {"model": "provider/general"}, "code": {"model": "provider/code"}}
_DESCRIBED = {
    "general": {"model": "provider/general", "description": "Anything else"},
    "code": {"model": "provider/code", "description": "Programming questions"},
}
INSTRUCTIONS = "Pick the candidate that fits the question."


def scoring_router() -> sf.Router:
    """A fixed-label scoring classifier: the ``text`` contract."""

    return sf.Router(
        classifier=sf.ScoringClassifier(SCORER),
        policy=sf.RoutingPolicy(match="best"),
        select="one",
        candidates=_CANDIDATES,
        name="scored",
    )


def choice_router() -> sf.Router:
    """A scoring classifier with instructions: the ``choice`` contract."""

    return sf.Router(
        classifier=sf.ScoringClassifier(SCORER, instructions=INSTRUCTIONS),
        policy=sf.RoutingPolicy(match="best"),
        select="one",
        candidates=_DESCRIBED,
        name="chosen",
    )


def regex_router() -> sf.Router:
    return sf.Router(
        classifier=sf.RegexClassifier([("code", r"\bfunction\b"), ("general", r".")]),
        policy=sf.RoutingPolicy(match="exact"),
        select="one",
        candidates=_CANDIDATES,
        name="matched",
    )


def model_router(general: sf.Model) -> sf.Router:
    """A selector Router whose ``general`` candidate is ``general``."""

    return sf.Router(
        classifier=sf.LLMClassifier("provider/selector", labels=["general", "code"]),
        policy=sf.RoutingPolicy(match="exact"),
        select="one",
        candidates={"general": {"model": general}, "code": {"model": "provider/code"}},
        name="modeled",
    )


def subset_router() -> sf.Router:
    return sf.Router(
        classifier=sf.LLMClassifier("provider/selector", labels=["general", "code"]),
        policy=sf.RoutingPolicy(match="exact"),
        select="all",
        candidates=_CANDIDATES,
        synthesizer="provider/general",
        quorum="all",
        name="subset",
    )


def text_row(**limits: object) -> dict[str, object]:
    """A usable C7 text row whose ``max_text_chars`` takes QUESTION exactly."""

    bounds = {"max_labels": 2, "max_label_bytes": 7, "max_text_chars": len(QUESTION), **limits}
    return {
        "id": SCORER,
        "input_contracts": ["text"],
        "limits": {"contract": "classifier-limits-v1", **bounds},
    }


def choice_row(**limits: object) -> dict[str, object]:
    """A usable C7 choice row whose every bound takes ``choice_router()`` and QUESTION exactly."""

    bounds = {
        "max_labels": 2,
        "max_label_bytes": 7,
        "max_text_chars": len(QUESTION),
        "max_options": 2,
        "max_description_chars": len("Programming questions"),
        "max_instructions_chars": len(INSTRUCTIONS),
        **limits,
    }
    return {
        "id": SCORER,
        "input_contracts": ["choice"],
        "limits": {"contract": "classifier-limits-v1", **bounds},
    }


def answered(answer: str = ANSWER) -> httpx.Response:
    """The root's synchronous 200: an answered `router-answer.v1` envelope."""

    return httpx.Response(200, text=envelope(decision(), answer))


def problem(status: int, **fields: object) -> httpx.Response:
    """An Engine RFC 9457 problem answer."""

    body = {"type": "about:blank", "title": "Problem", "status": status, **fields}
    return httpx.Response(
        status, content=json.dumps(body), headers={"content-type": "application/problem+json"}
    )


type Answer = httpx.Response | Exception


class Root(Engine):
    """The Engine routes the inline Router GET reads, each logged as ``METHOD /path``.

    ``rows`` answers ``GET /v1/classifiers`` (a list, or a scripted response or exception);
    ``roots`` answers each root ``GET /?q=`` in turn; ``artifacts`` maps an artifact id to its
    answer. An exception is raised as the transport would raise it.
    """

    def __init__(
        self,
        rows: object = (),
        *roots: Answer,
        capabilities: tuple[Answer, ...] = (),
        artifacts: dict[str, Answer] | None = None,
        token: Answer | None = None,
    ) -> None:
        super().__init__(*(capabilities or (document(ROUTER_ID),)))
        self.rows = list(rows) if isinstance(rows, tuple) else rows
        self.roots = list(roots)
        self.artifacts = artifacts or {}
        self.token = token
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        scripted = self._scripted(request)
        if scripted is None:
            return super().__call__(request)
        return _answer(scripted, lambda rows: {"object": "list", "data": rows})

    def _scripted(self, request: httpx.Request) -> object | None:
        path = request.url.path
        routes: list[tuple[bool, str, Any]] = [
            (path == "/v1/classifiers", CLASSIFIERS, lambda: self.rows),
            (
                path == "/token",
                MINT,
                lambda: self.token or httpx.Response(200, json={"token": TOKEN}),
            ),
            (
                request.method == "GET" and "q" in request.url.params,
                ROOT,
                lambda: self.roots.pop(0),
            ),
            (
                path.startswith("/artifacts/"),
                f"GET {path}",
                lambda: self.artifacts[path.removeprefix("/artifacts/")],
            ),
        ]
        for matches, label, answer in routes:
            if matches:
                self.log.append(label)
                return answer()
        return None

    @property
    def root_requests(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == "GET" and "q" in r.url.params]


def _answer(value: object, wrap: Any) -> httpx.Response:
    if isinstance(value, Exception):
        raise value
    if isinstance(value, httpx.Response):
        return value
    return httpx.Response(200, json=wrap(value))


def frame(kind: str, sequence: int | None, data: dict[str, object]) -> str:
    """One CloudEvent of the topic's stream, as the Engine bridge writes it."""

    event: dict[str, object] = {
        "specversion": "1.0",
        "id": f"e{sequence}",
        "source": "/trace/t",
        "subject": "topic-1",
        "type": f"ai.url4.{kind}",
        "datacontenttype": "application/json",
        "data": data,
    }
    if sequence is not None:
        event.update(sequence=str(sequence), sequencetype="Integer")
    return json.dumps(event)


def started(sequence: int = 1) -> str:
    return frame("started", sequence, {"url4": "/x"})


def heartbeat() -> str:
    return frame("heartbeat", None, {})


def result(body: str, sequence: int = 2) -> str:
    return frame("result", sequence, {"body": body, "media_type": "application/json"})


def spilled(body: bytes, sequence: int = 2) -> tuple[str, str]:
    """A result frame carrying an artifact ticket for ``body``, and the ticket's id."""

    digest = hashlib.sha256(body).hexdigest()
    ticket = {"id": digest, "size_bytes": len(body), "sha256": digest}
    data = {"body": None, "media_type": "application/json", "artifact": ticket}
    return frame("result", sequence, data), digest


def terminated(status: str = "succeeded", sequence: int = 3, **error: object) -> str:
    return frame("terminated", sequence, {"status": status, "error": error or None})


class Socket:
    """One opened topic socket: it answers ``recv`` from ``frames`` and records what it sent.

    An exception in ``frames`` is raised from ``recv``, as a lost connection is.
    """

    def __init__(self, frames: list[str | BaseException]) -> None:
        self.frames = list(frames)
        self.sent: list[dict[str, Any]] = []
        self.timeouts: list[float | None] = []

    def send(self, message: str) -> None:
        self.sent.append(json.loads(message))

    def recv(self, timeout: float | None = None) -> str:
        self.timeouts.append(timeout)
        if not self.frames:
            raise TimeoutError("no frame")
        item = self.frames.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class Sockets:
    """``websockets.sync.client.connect``: each open takes the next scripted socket, or raises
    the next scripted exception; every call's URI and options are kept."""

    def __init__(self, *opens: Socket | BaseException) -> None:
        self.opens = list(opens)
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.opened: list[Socket] = []

    @contextmanager
    def _open(self, socket: Socket) -> Iterator[Socket]:
        self.opened.append(socket)
        yield socket

    def __call__(self, uri: str, **options: Any) -> Any:
        self.calls.append((uri, options))
        item = self.opens.pop(0)
        if isinstance(item, BaseException):
            raise item
        return self._open(item)


def install_sockets(monkeypatch: pytest.MonkeyPatch) -> list[Sockets]:
    """Install a ``Sockets`` script for the topic follow and make its waits instant; the test
    replaces ``holder[0]`` with its own script."""

    from screamingface._engine import topic_events

    holder: list[Sockets] = [Sockets()]
    monkeypatch.setattr(topic_events.sync_ws, "connect", lambda uri, **kw: holder[0](uri, **kw))
    monkeypatch.setattr(topic_events, "reconnect_delay", lambda *args, **kwargs: 0.0)
    monkeypatch.setattr(topic_events.time, "sleep", lambda seconds: None)
    return holder


def client(engine: Root, engine_url: str = ENGINE_URL) -> sf.Client:
    """A Client whose run port refuses any Runs registration (``Reached``)."""

    return sf.Client(
        engine_url=engine_url,
        http_transport=httpx.MockTransport(engine),
        run_transport=Port(engine.log),
    )


def ask(engine: Root, profile: sf.Router, question: str = QUESTION, **options: Any) -> object:
    """The call's answer, or the error it raised."""

    with client(engine, **options) as session:
        try:
            return session.route_answer(profile, question)
        except Exception as raised:  # noqa: BLE001 - the tests read what was raised
            return raised


def sent_q(engine: Root) -> str:
    """The ``q`` of the one root GET the call sent."""

    (request,) = engine.root_requests
    return request.url.params["q"]
