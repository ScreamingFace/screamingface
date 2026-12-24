"""A prepared Router call whose events end ``stopped`` is ``cancelled``, as its root 409 is (C13).

FEATURE: Unit 6 prepared Router inputs (C13, C14). On a call that reads a prepared input, the
Engine appends the topic's terminal frame only for its durable terminal decision, so a
``stopped`` frame there reports a committed stop: the outcome the pending GET reports as ``409``
with ``code: cancelled``. Read from the events instead (after a ``202``, a ``503
start_unconfirmed`` or a lost answer), it raises the same ``ExecutionError(code="cancelled")``.
STORY: as a researcher, a prepared call that someone stopped tells me it was cancelled, whichever
way its answer came back, and still tells me that it may have run and been billed.
INVARIANT: the cancelled error carries fixed SDK words: no HTTP status, no frame code or message,
never retryable; one execution GET, and recovery opens no extra socket.
INVARIANT: only a prepared call's ``stopped`` changes. Its ``failed`` and ``timed_out``, and every
terminal of an ordinary call, keep the unconfirmed ``execution_failed``.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from _capture_fixtures import (
    COPY,
    AfterRun,
    Stream,
    Streams,
    install_streams,
    recording_engine,
    route,
)
from _inline_router_fixtures import (
    ROOT,
    Socket,
    Sockets,
    install_sockets,
    problem,
    regex_router,
    started,
    terminated,
)
from _prepared_input_fixtures import FROZEN_ID, INPUT_REF_ID, Inputs
from _router_capability_fixtures import ROUTER_ID, document
from test_router_prepare_root_answers import minted
from test_router_prepare_standalone import call

import screamingface as sf
from screamingface.errors import ExecutionError

_SECRET = "sk-secret provider text"
_PREPARED = pytest.mark.parametrize(
    "prepared",
    [{"question": "Which integral?"}, {"bind": True}],
    ids=["prepared-question", "bound-definition"],
)
_RECORDED = pytest.mark.parametrize(
    "modes", [{"capture": True}, {"pinned_cache": COPY}], ids=["capture", "replay"]
)


def _accepted() -> httpx.Response:
    return httpx.Response(202, headers={"Location": "/?topic=t"})


def _unconfirmed() -> httpx.Response:
    return problem(503, code="start_unconfirmed", detail="the run start was not confirmed")


_PENDING = pytest.mark.parametrize(
    "answer", [_accepted, _unconfirmed], ids=["202", "503-start-unconfirmed"]
)


def _ended(status: str, sequence: int = 2) -> str:
    # WHY a code and a message on the frame: neither may reach the error, whatever the status.
    return terminated(status, sequence, code="cancelled", message=_SECRET, permanent=False)


def _bound() -> sf.Router:
    return regex_router().with_prepared_definition(minted(regex_router()))


class _ByReference(AfterRun):
    """The capture and replay Engine fake, advertising ``router-input-ref-v1`` too."""

    def __init__(self, *roots: Any, after: Stream) -> None:
        super().__init__(*roots, after=after)
        self._answers = [document(ROUTER_ID, FROZEN_ID, INPUT_REF_ID)]


@pytest.fixture
def sockets(monkeypatch: pytest.MonkeyPatch) -> list[Sockets]:
    return install_sockets(monkeypatch)


@pytest.fixture
def streams(monkeypatch: pytest.MonkeyPatch) -> list[Streams]:
    return install_streams(monkeypatch)


def _assert_cancelled(raised: object, log: list[str]) -> None:
    assert type(raised) is ExecutionError, raised
    assert (raised.code, raised.status, raised.details) == ("cancelled", None, None)
    assert (raised.permanent, raised.retryable) == (True, False)
    assert "may have run and been billed" in raised.message
    assert "asking again would run it again" in raised.message
    assert _SECRET not in str(raised)
    # INVARIANT: one execution GET, whatever the events said.
    assert log.count(ROOT) == 1


def _assert_unconfirmed(raised: object, log: list[str]) -> None:
    assert type(raised) is ExecutionError, raised
    assert (raised.code, raised.permanent, raised.retryable) == ("execution_failed", True, False)
    assert _SECRET not in str(raised)
    assert log.count(ROOT) == 1


@_PENDING
@_PREPARED
def test_a_prepared_call_stopped_on_its_events_is_cancelled(
    sockets: list[Sockets], prepared: dict[str, Any], answer: Any
) -> None:
    sockets[0] = Sockets(Socket([started(1), _ended("stopped")]))
    engine = Inputs((), answer())

    raised = call(engine, regex_router(), **prepared)

    _assert_cancelled(raised, engine.log)
    assert len(sockets[0].calls) == 1


@pytest.mark.parametrize("status", ["failed", "timed_out"])
def test_a_prepared_call_failed_on_its_events_stays_an_unconfirmed_failure(
    sockets: list[Sockets], status: str
) -> None:
    sockets[0] = Sockets(Socket([started(1), _ended(status)]))
    engine = Inputs((), _accepted())

    raised = call(engine, regex_router(), question="Which integral?")

    _assert_unconfirmed(raised, engine.log)


def test_an_ordinary_call_stopped_on_its_events_stays_an_unconfirmed_failure(
    sockets: list[Sockets],
) -> None:
    sockets[0] = Sockets(Socket([started(1), _ended("stopped")]))
    engine = Inputs((), _accepted(), capabilities=(document(ROUTER_ID),))

    raised = call(engine, regex_router())

    _assert_unconfirmed(raised, engine.log)


@_RECORDED
def test_a_prepared_recorded_call_whose_reader_holds_the_stop_is_cancelled(
    streams: list[Streams], modes: dict[str, Any]
) -> None:
    stream = Stream([started(1), _ended("stopped")])
    engine = _ByReference(_unconfirmed(), after=stream)
    streams[0] = Streams(stream, log=engine.log)

    raised, _ = route(engine, _bound(), **modes)

    _assert_cancelled(raised, engine.log)
    # WHY one open: recovery continues from the reader's progress, which holds the terminal.
    assert len(streams[0].calls) == 1


@_RECORDED
def test_a_prepared_recorded_call_stopped_after_its_reader_closed_is_cancelled(
    streams: list[Streams], modes: dict[str, Any]
) -> None:
    reader, recovery = Stream(), Stream([started(1), _ended("stopped")])
    engine = _ByReference(_unconfirmed(), after=reader)
    streams[0] = Streams(reader, recovery, log=engine.log)

    raised, _ = route(engine, _bound(), **modes)

    _assert_cancelled(raised, engine.log)
    assert len(streams[0].calls) == 2


def test_an_ordinary_recorded_call_stopped_on_its_events_stays_an_unconfirmed_failure(
    streams: list[Streams],
) -> None:
    stream = Stream([started(1), _ended("stopped")])
    engine = recording_engine(_accepted(), after=stream)
    streams[0] = Streams(stream, log=engine.log)

    raised, _ = route(engine, regex_router(), pinned_cache=COPY)

    _assert_unconfirmed(raised, engine.log)
