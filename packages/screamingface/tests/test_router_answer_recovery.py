"""The inline sf.Router GET recovers a lost answer from the same capability's events (C13).

FEATURE: the inline Router entry (C13, Unit 6). STORY: as a researcher on a flaky connection, a
call whose answer was lost on the way back, or that outlived the root's synchronous wait, still
returns its answer, and is never run (or billed) a second time to get it.

INVARIANT: one execution GET per call. A lost response, an edge failure that may have reached the
Engine, or a `202` follows the same token's `/ws?ticket=` stream (attach, then the result and the
terminal frame); a dropped stream reattaches after the last frame it saw. When the stream cannot
give the outcome, the call fails as not retryable: it may have run, and asking again would run it
again. A raw terminal message never reaches the error: only its code, and the run failure is
never retryable.
"""

from __future__ import annotations

import httpx
import pytest
from _inline_router_fixtures import (
    ANSWER,
    MINT,
    ROOT,
    TOKEN,
    Root,
    Socket,
    Sockets,
    answered,
    ask,
    frame,
    heartbeat,
    install_sockets,
    problem,
    result,
    spilled,
    started,
    terminated,
)
from _router_capability_fixtures import CAPABILITIES, router
from _router_envelopes import decision, envelope
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosedError, InvalidStatus
from websockets.frames import Close
from websockets.http11 import Response

import screamingface as sf
from screamingface._engine import topic_events
from screamingface.errors import ExecutionError, RouterResultError

_BODY = envelope(decision(), ANSWER)
_DROPPED = ConnectionClosedError(None, Close(1011, "keepalive ping timeout"), None)


@pytest.fixture
def sockets(monkeypatch: pytest.MonkeyPatch) -> list[Sockets]:
    return install_sockets(monkeypatch)


def _completed(first: int = 1) -> list[str | BaseException]:
    return [started(first), result(_BODY, first + 1), terminated(sequence=first + 2)]


def _refused(status: int = 403) -> InvalidStatus:
    return InvalidStatus(Response(status, "Forbidden", Headers()))


@pytest.mark.parametrize(
    "lost",
    [
        httpx.ReadError("reset after send"),
        httpx.ReadTimeout("no answer"),
        httpx.RemoteProtocolError("cut"),
        httpx.Response(202, headers={"Location": "/?topic=t"}),
        httpx.Response(502, text="<html>bad gateway</html>"),
        httpx.Response(504, text="upstream timed out"),
    ],
    ids=["read-error", "read-timeout", "protocol", "accepted", "edge-502", "edge-504"],
)
def test_an_uncertain_answer_is_recovered_from_the_same_capability_without_a_second_get(
    sockets: list[Sockets], lost: httpx.Response | Exception
) -> None:
    socket = Socket(_completed())
    sockets[0] = Sockets(socket)
    engine = Root((), lost)

    answer = ask(engine, router())

    assert isinstance(answer, sf.RouterAnswer)
    assert (answer.answer, answer.run_id) == (ANSWER, None)
    assert engine.log == [CAPABILITIES, MINT, ROOT]
    ((uri, options),) = sockets[0].calls
    assert uri == f"ws://engine.test/ws?ticket={TOKEN}"
    assert options["subprotocols"] == ["cloudevents.json"]
    (attach,) = socket.sent
    assert (attach["type"], attach["data"]) == ("ai.url4.attach", {"from_sequence": None})


def test_a_dropped_stream_reattaches_after_the_last_frame_it_saw(sockets: list[Sockets]) -> None:
    first = Socket([started(1), heartbeat(), _DROPPED])
    second = Socket([result(_BODY, 2), terminated(sequence=3)])
    sockets[0] = Sockets(first, OSError("refused"), second)
    engine = Root((), httpx.ReadError("lost"))

    answer = ask(engine, router())

    assert isinstance(answer, sf.RouterAnswer)
    assert [s.sent[0]["data"]["from_sequence"] for s in (first, second)] == [None, 2]
    assert len(sockets[0].calls) == 3
    assert engine.log == [CAPABILITIES, MINT, ROOT]


def test_an_error_frame_on_the_stream_reattaches(sockets: list[Sockets]) -> None:
    broken = frame("error", None, {"code": "stream_failed", "message": "x", "ref_id": None})
    sockets[0] = Sockets(Socket([started(1), broken]), Socket([result(_BODY), terminated()]))

    answer = ask(Root((), httpx.ReadError("lost")), router())

    assert isinstance(answer, sf.RouterAnswer)


def test_a_terminal_failure_on_the_stream_withholds_its_code_and_its_message(
    sockets: list[Sockets],
) -> None:
    failed = terminated(
        "failed", 2, code="aigateway_http_503", message="sk-secret text", permanent=True
    )
    sockets[0] = Sockets(Socket([started(1), failed]))
    engine = Root((), httpx.ReadError("lost"))

    raised = ask(engine, router())

    assert type(raised) is ExecutionError
    # WHY: a terminal read from the stream is never a confirmed diagnosis.
    assert (raised.code, raised.permanent) == ("execution_failed", True)
    assert "aigateway_http_503" not in str(raised) and "sk-secret" not in str(raised)
    assert engine.log == [CAPABILITIES, MINT, ROOT]


@pytest.mark.parametrize("status", ["timed_out", "stopped"])
def test_a_terminal_frame_without_an_error_does_not_name_its_status(
    sockets: list[Sockets], status: str
) -> None:
    sockets[0] = Sockets(Socket([started(1), terminated(status, 2)]))

    raised = ask(Root((), httpx.ReadError("lost")), router())

    assert type(raised) is ExecutionError
    assert (raised.code, raised.permanent) == ("execution_failed", True)
    assert status not in str(raised)


def _assert_outcome_unknown(raised: object, engine: Root) -> None:
    assert type(raised) is ExecutionError
    assert (raised.code, raised.permanent, raised.retryable) == (
        "router_outcome_unknown",
        True,
        False,
    )
    assert "again" in raised.message
    # INVARIANT: never a second execution GET, whatever the stream did.
    assert engine.log == [CAPABILITIES, MINT, ROOT]


def test_a_stream_that_cannot_be_reached_within_the_budget_is_not_retryable(
    sockets: list[Sockets], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(topic_events, "RECOVERY_BUDGET_S", 0.0)
    sockets[0] = Sockets(OSError("refused"), OSError("refused"))
    engine = Root((), httpx.ReadError("lost"))

    _assert_outcome_unknown(ask(engine, router()), engine)


def test_a_refused_ticket_stops_the_recovery_at_once(sockets: list[Sockets]) -> None:
    sockets[0] = Sockets(_refused(), Socket(_completed()))
    engine = Root((), httpx.ReadError("lost"))

    raised = ask(engine, router())

    _assert_outcome_unknown(raised, engine)
    assert len(sockets[0].calls) == 1


def test_a_stream_with_no_run_after_an_uncertain_answer_ends_the_wait(
    sockets: list[Sockets], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(topic_events, "UNSEEN_RUN_S", 0.0)
    sockets[0] = Sockets(Socket([heartbeat(), heartbeat()]))
    engine = Root((), httpx.Response(502, text="bad gateway"))

    _assert_outcome_unknown(ask(engine, router()), engine)


def test_an_accepted_run_is_followed_past_its_quiet_start(
    sockets: list[Sockets], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(topic_events, "UNSEEN_RUN_S", 0.0)
    sockets[0] = Sockets(Socket([heartbeat(), *_completed()]))

    # WHY no bound here: a `202` says the run exists; a queued run may start late.
    answer = ask(Root((), httpx.Response(202)), router())

    assert isinstance(answer, sf.RouterAnswer)


def test_a_spilled_result_is_redeemed_once_with_the_same_capability(
    sockets: list[Sockets],
) -> None:
    spill, digest = spilled(_BODY.encode())
    sockets[0] = Sockets(Socket([started(1), spill, terminated()]))
    engine = Root((), httpx.Response(202), artifacts={digest: httpx.Response(200, text=_BODY)})

    answer = ask(engine, router())

    assert isinstance(answer, sf.RouterAnswer)
    assert engine.log == [CAPABILITIES, MINT, ROOT, f"GET /artifacts/{digest}"]
    (fetch,) = [r for r in engine.requests if r.url.path.startswith("/artifacts/")]
    assert fetch.headers["URL4-Capability"] == TOKEN


@pytest.mark.parametrize(
    ("served", "code"),
    [
        (httpx.Response(200, text=_BODY + " "), "result_integrity_mismatch"),
        (httpx.Response(404), "result_unavailable"),
        (httpx.ReadError("cut"), "result_unavailable"),
    ],
    ids=["size", "missing", "transport"],
)
def test_a_spilled_result_that_cannot_be_redeemed_is_a_result_error(
    sockets: list[Sockets], served: httpx.Response | Exception, code: str
) -> None:
    spill, digest = spilled(_BODY.encode())
    sockets[0] = Sockets(Socket([started(1), spill, terminated()]))
    engine = Root((), httpx.Response(202), artifacts={digest: served})

    raised = ask(engine, router())

    assert type(raised) is RouterResultError
    assert (raised.code, raised.run_id, raised.retryable) == (code, None, False)
    assert engine.log.count(ROOT) == 1


def test_a_succeeded_stream_without_a_result_is_a_result_error(sockets: list[Sockets]) -> None:
    sockets[0] = Sockets(Socket([started(1), terminated(sequence=2)]))

    raised = ask(Root((), httpx.Response(202)), router())

    assert type(raised) is RouterResultError
    assert raised.run_id is None


def test_a_problem_answer_from_the_engine_is_not_followed(sockets: list[Sockets]) -> None:
    sockets[0] = Sockets()

    raised = ask(Root((), problem(502, code="internal_error", permanent=False)), router())

    # WHY: an Engine problem is the run's own outcome; only an answer that may never have come
    # from the Engine is uncertain.
    assert type(raised) is ExecutionError
    assert sockets[0].calls == []


def test_a_synchronous_answer_never_opens_the_stream(sockets: list[Sockets]) -> None:
    sockets[0] = Sockets()

    answer = ask(Root((), answered()), router())

    assert isinstance(answer, sf.RouterAnswer)
    assert sockets[0].calls == []


def test_a_reclaimed_stream_stops_the_recovery_at_once(sockets: list[Sockets]) -> None:
    gone = frame("error", None, {"code": "stream_reclaimed", "message": "x", "ref_id": None})
    sockets[0] = Sockets(Socket([gone]), Socket(_completed()))
    engine = Root((), httpx.ReadError("lost"))

    raised = ask(engine, router())

    # WHY: the bridge's final notice; the run finished and its frames are gone for good.
    _assert_outcome_unknown(raised, engine)
    assert len(sockets[0].calls) == 1


def test_a_terminal_code_that_is_not_an_identifier_is_not_reported(
    sockets: list[Sockets],
) -> None:
    failed = terminated("failed", 2, code="Bearer sk-secret 503", message="x", permanent=False)
    sockets[0] = Sockets(Socket([started(1), failed]))

    raised = ask(Root((), httpx.ReadError("lost")), router())

    assert type(raised) is ExecutionError
    assert (raised.code, raised.permanent) == ("execution_failed", True)
    assert "sk-secret" not in str(raised)


def test_a_frame_that_is_not_a_cloudevent_reattaches(sockets: list[Sockets]) -> None:
    sockets[0] = Sockets(Socket([started(1), "not json"]), Socket([result(_BODY), terminated()]))

    answer = ask(Root((), httpx.ReadError("lost")), router())

    assert isinstance(answer, sf.RouterAnswer)
    assert len(sockets[0].calls) == 2


def test_a_result_ticket_without_an_artifact_id_is_not_fetched(sockets: list[Sockets]) -> None:
    ticket = {"id": "../token", "size_bytes": 1, "sha256": "0" * 64}
    spill = frame("result", 2, {"body": None, "media_type": "application/json", "artifact": ticket})
    sockets[0] = Sockets(Socket([started(1), spill, terminated()]))
    engine = Root((), httpx.Response(202))

    raised = ask(engine, router())

    assert type(raised) is RouterResultError
    assert raised.code == "result_unavailable"
    assert engine.log == [CAPABILITIES, MINT, ROOT]
