"""After the inline sf.Router GET was sent, no failure says it is safe to ask again (C13).

FEATURE: the inline Router entry (C13, Unit 6). STORY: as a researcher, a call that failed after
its GET left the client tells me it may have run and billed, so I never pay for it twice by
retrying a call the SDK called retryable; a sign-in that lapsed while the call ran is not mistaken
for one refused before it ran.

INVARIANT: once the execution GET was sent, every failure is not retryable, whatever permanence
the Engine reported; an Engine problem stays the error's details, its own permanence included.
INVARIANT: a sign-in failure after the send keeps its cause, but not its class: reading a spilled
result is `RouterResultError`, and reading the events is the unknown outcome. Before the send it
keeps its class.
INVARIANT: one execution GET per call, whatever failed.
"""

from __future__ import annotations

from collections.abc import Mapping

import httpx
import pytest
from _inline_router_fixtures import (
    MINT,
    QUESTION,
    ROOT,
    Root,
    Socket,
    Sockets,
    ask,
    client,
    install_sockets,
    problem,
    result,
    spilled,
    started,
    terminated,
)
from _router_capability_fixtures import CAPABILITIES, router
from _router_envelopes import decision, envelope
from websockets.exceptions import ConnectionClosedError
from websockets.frames import Close

from screamingface.errors import AuthenticationError, ExecutionError, RouterResultError

_BODY = envelope(decision(), "def reverse(xs): return xs[::-1]")
_DROPPED = ConnectionClosedError(None, Close(1011, "keepalive ping timeout"), None)
_PAST_READ_LIMIT = b"x" * (8 * 1024 * 1024 + 1)
_PENDING = [httpx.ReadError("lost"), httpx.Response(202), httpx.Response(502, text="bad gateway")]
_PENDING_IDS = ["lost", "accepted", "edge-502"]


@pytest.fixture
def sockets(monkeypatch: pytest.MonkeyPatch) -> list[Sockets]:
    return install_sockets(monkeypatch)


def _expired() -> AuthenticationError:
    return AuthenticationError(
        "The sign-in expired", code="login_expired", status=401, permanent=True
    )


def _completed(first: int = 1) -> list[str | BaseException]:
    return [started(first), result(_BODY, first + 1), terminated(sequence=first + 2)]


def _assert_not_retryable(raised: object, engine: Root) -> None:
    assert isinstance(raised, ExecutionError)
    assert (raised.permanent, raised.retryable) == (True, False)
    assert "billed" in raised.message
    assert "again" in raised.message
    assert engine.log.count(ROOT) == 1
    assert len(engine.root_requests) == 1


@pytest.mark.parametrize(
    ("status", "fields", "code"),
    [
        (502, {"code": "aigateway_unavailable", "permanent": False}, "aigateway_unavailable"),
        (502, {}, "execution_failed"),
        (504, {"code": "deadline_exceeded"}, "deadline_exceeded"),
        (409, {"code": "cancelled", "permanent": False}, "cancelled"),
        (500, {"code": "internal_error"}, "internal_error"),
    ],
    ids=["coded-5xx-false", "uncoded-5xx-omitted", "timed-out-omitted", "stopped-false", "500"],
)
def test_an_engine_problem_after_the_send_is_never_retryable(
    status: int, fields: dict[str, object], code: str
) -> None:
    sent = {"detail": "the run failed", "trace_id": "a" * 32, **fields}
    engine = Root((), problem(status, **sent))

    raised = ask(engine, router())

    assert type(raised) is ExecutionError
    assert (raised.code, raised.status, raised.trace_id) == (code, status, "a" * 32)
    # WHY the whole document: the Engine's own diagnosis, its permanence included, stays readable.
    assert raised.details == {"type": "about:blank", "title": "Problem", "status": status, **sent}
    _assert_not_retryable(raised, engine)
    assert engine.log == [CAPABILITIES, MINT, ROOT]


def test_an_engine_503_after_the_send_is_not_retryable_either() -> None:
    engine = Root((), problem(503, detail="the run queue is unavailable - retry shortly"))

    raised = ask(engine, router())

    # WHY: the Engine's 503 may mean a run start it could not confirm, and asking again mints a
    # new capability, so a run that did start would not be deduplicated.
    assert type(raised) is ExecutionError
    assert (raised.code, raised.status) == ("execution_failed", 503)
    _assert_not_retryable(raised, engine)


@pytest.mark.parametrize(
    "detail",
    ["the runner is at capacity — retry shortly", "the run queue is unavailable — retry shortly"],
    ids=["at-capacity", "queue-unavailable"],
)
def test_an_engine_503_shows_no_retry_advice_and_keeps_the_engine_answer(detail: str) -> None:
    sent = {"title": "Service Unavailable", "detail": detail, "trace_id": "b" * 32}
    document = {"type": "about:blank", "status": 503, **sent}
    answer = httpx.Response(
        503,
        json=document,
        headers={"content-type": "application/problem+json", "Retry-After": "1"},
    )
    engine = Root((), answer)

    raised = ask(engine, router())

    # WHY: the Engine's advice holds for its own topic; asking again mints a new one, so the
    # shown text is the SDK's, and the Engine's answer stays readable in the details.
    assert type(raised) is ExecutionError
    assert (raised.code, raised.status, raised.trace_id) == ("execution_failed", 503, "b" * 32)
    assert raised.details == document
    shown = raised.user_message
    assert detail not in shown
    assert "retry" not in shown.casefold()
    assert "billed" in shown
    assert "would run it again" in shown
    _assert_not_retryable(raised, engine)
    assert engine.log == [CAPABILITIES, MINT, ROOT]


@pytest.mark.parametrize(
    ("frame", "code"),
    [
        (
            terminated("failed", 2, code="aigateway_http_503", message="x", permanent=False),
            "aigateway_http_503",
        ),
        (terminated("failed", 2, code="deadline_exceeded", message="x"), "deadline_exceeded"),
        (terminated("timed_out", 2), "timed_out"),
        (terminated("stopped", 2), "stopped"),
    ],
    ids=["coded-false", "coded-omitted", "timed-out", "stopped"],
)
@pytest.mark.parametrize("answer", _PENDING, ids=_PENDING_IDS)
def test_a_terminal_frame_on_the_events_is_never_retryable(
    sockets: list[Sockets], answer: httpx.Response | Exception, frame: str, code: str
) -> None:
    sockets[0] = Sockets(Socket([started(1), frame]))
    engine = Root((), answer)

    raised = ask(engine, router())

    assert type(raised) is ExecutionError
    # WHY: the terminal's own code is withheld; the call is still never retried.
    assert raised.code == "execution_failed" and code not in str(raised)
    _assert_not_retryable(raised, engine)
    assert engine.log == [CAPABILITIES, MINT, ROOT]


def test_a_sign_in_failure_reading_a_spilled_result_is_a_result_error(
    sockets: list[Sockets],
) -> None:
    spill, digest = spilled(_BODY.encode())
    sockets[0] = Sockets(Socket([started(1), spill, terminated()]))
    expired = _expired()
    engine = Root((), httpx.Response(202), artifacts={digest: expired})

    raised = ask(engine, router())

    assert type(raised) is RouterResultError
    assert (raised.code, raised.status, raised.run_id) == ("result_unavailable", 401, None)
    assert (raised.may_have_billed, raised.retryable) == (True, False)
    assert raised.__cause__ is expired
    assert engine.log == [CAPABILITIES, MINT, ROOT, f"GET /artifacts/{digest}"]


@pytest.mark.parametrize("status", [401, 403, 404])
def test_a_spilled_result_answered_with_an_error_keeps_its_status_unread(
    sockets: list[Sockets], status: int
) -> None:
    spill, digest = spilled(_BODY.encode())
    sockets[0] = Sockets(Socket([started(1), spill, terminated()]))
    served = httpx.Response(status, content=_PAST_READ_LIMIT)
    engine = Root((), httpx.Response(202), artifacts={digest: served})

    raised = ask(engine, router())

    # WHY unread: the error answer is not the result, so its size is not the result's either.
    assert type(raised) is RouterResultError
    assert (raised.code, raised.status, raised.run_id) == ("result_unavailable", status, None)
    assert raised.retryable is False
    assert engine.log.count(ROOT) == 1


def _ask_with_socket_headers(
    engine: Root,
    monkeypatch: pytest.MonkeyPatch,
    headers: list[Mapping[str, str] | Exception],
) -> object:
    """The call's outcome when each events open reads the next of ``headers``."""

    def socket_headers() -> Mapping[str, str]:
        item = headers.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    with client(engine) as session:
        monkeypatch.setattr(session._engine_auth, "websocket_headers", socket_headers)
        try:
            return session.route_answer(router(), QUESTION)
        except Exception as raised:  # noqa: BLE001 - the tests read what was raised
            return raised


def _assert_unknown_after(raised: object, cause: Exception, engine: Root) -> None:
    assert type(raised) is ExecutionError
    assert raised.code == "router_outcome_unknown"
    assert raised.__cause__ is cause
    _assert_not_retryable(raised, engine)
    assert engine.log == [CAPABILITIES, MINT, ROOT]


@pytest.mark.parametrize("answer", _PENDING, ids=_PENDING_IDS)
def test_a_sign_in_failure_opening_the_events_is_an_unknown_outcome(
    sockets: list[Sockets], monkeypatch: pytest.MonkeyPatch, answer: httpx.Response | Exception
) -> None:
    sockets[0] = Sockets(Socket(_completed()))
    engine = Root((), answer)
    expired = _expired()

    raised = _ask_with_socket_headers(engine, monkeypatch, [expired])

    _assert_unknown_after(raised, expired, engine)
    assert sockets[0].calls == []


def test_a_sign_in_failure_reattaching_to_the_events_is_an_unknown_outcome(
    sockets: list[Sockets], monkeypatch: pytest.MonkeyPatch
) -> None:
    sockets[0] = Sockets(Socket([started(1), _DROPPED]), Socket(_completed(2)))
    engine = Root((), httpx.ReadError("lost"))
    expired = _expired()

    raised = _ask_with_socket_headers(engine, monkeypatch, [{}, expired])

    _assert_unknown_after(raised, expired, engine)
    assert len(sockets[0].calls) == 1


def test_a_sign_in_refusal_before_the_send_keeps_its_class() -> None:
    engine = Root(token=httpx.Response(401, json={"detail": "sign in"}))

    raised = ask(engine, router())

    assert type(raised) is AuthenticationError
    assert engine.log == [CAPABILITIES, MINT]


def test_a_sign_in_challenge_on_the_execution_get_keeps_its_class() -> None:
    challenged = _expired()
    engine = Root((), challenged)

    raised = ask(engine, router())

    # WHY its class: the sign-in layer stopped the GET before the Engine read it; nothing ran.
    assert raised is challenged
    assert engine.log == [CAPABILITIES, MINT, ROOT]
