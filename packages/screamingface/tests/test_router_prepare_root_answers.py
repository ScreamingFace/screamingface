"""A standalone Router call that uses a prepared input reads the Engine's C14 root answers (C13).

FEATURE: Unit 6 prepared Router inputs (C13, C14). On a call that uses a prepared input, a ``503``
with ``code: start_unconfirmed`` is an unconfirmed send: the call is recovered from the same
capability's events, never sent again, and an outcome it cannot establish is
``router_outcome_unknown``. A ``409`` with ``code: run_canceled`` there is a confirmed refusal
before admission: the error says that the call did not run.
STORY: as a researcher, a prepared call whose start the Engine could not confirm still gives me
its answer, and one the Engine stopped before it ran tells me it did not run.
INVARIANT: one execution GET per call. Every other structured 503 or 409, and either code on a
call with no prepared input, keeps the may-have-run-and-been-billed refusal and opens no events.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from _capture_fixtures import (
    COPY,
    AfterRun,
    Stream,
    Streams,
    fields,
    install_streams,
    mode_headers,
    replayed,
    route,
)
from _inline_router_fixtures import (
    ANSWER,
    MINT,
    ROOT,
    TOKEN,
    Socket,
    Sockets,
    heartbeat,
    install_sockets,
    problem,
    regex_router,
    result,
    started,
    terminated,
)
from _prepared_input_fixtures import FROZEN_ID, INPUT_REF_ID, Inputs
from _router_capability_fixtures import CAPABILITIES, ROUTER_ID, document, router
from _router_envelopes import decision, envelope
from test_router_prepare_standalone import call

import screamingface as sf
from screamingface._engine import topic_events
from screamingface._evaluation.router_compile import admit_envelope
from screamingface._evaluation.router_definitions import definition_digest
from screamingface._surface.prepared import mint_definition
from screamingface.errors import ExecutionError

_BODY = envelope(decision(), ANSWER)
_TRACE = "c" * 32
_PREPARED = pytest.mark.parametrize(
    "prepared",
    [{"question": "Which integral?"}, {"bind": True}],
    ids=["prepared-question", "bound-definition"],
)


@pytest.fixture
def sockets(monkeypatch: pytest.MonkeyPatch) -> list[Sockets]:
    return install_sockets(monkeypatch)


@pytest.fixture
def streams(monkeypatch: pytest.MonkeyPatch) -> list[Streams]:
    return install_streams(monkeypatch)


def _unconfirmed() -> httpx.Response:
    return problem(503, code="start_unconfirmed", detail="the run start was not confirmed")


def _canceled() -> httpx.Response:
    return problem(
        409, code="run_canceled", detail="the topic was stopped before the run", trace_id=_TRACE
    )


def _completed() -> list[str | BaseException]:
    return [started(1), result(_BODY, 2), terminated(sequence=3)]


def _assert_may_have_billed(raised: object, engine: Inputs | AfterRun) -> None:
    assert type(raised) is ExecutionError, raised
    assert (raised.permanent, raised.retryable) == (True, False)
    assert "may have run and been billed" in raised.message
    assert engine.log.count(ROOT) == 1


def minted(value: sf.Router) -> sf.PreparedRouterDefinition:
    """A value for ``value``'s own definition, as a verified receipt proves it."""

    envelope_ = admit_envelope(value, None)
    digest = definition_digest(envelope_["definition"])
    return mint_definition(digest, 1, datetime(2026, 12, 20, tzinfo=UTC), envelope_["revision"])


class _ByReference(AfterRun):
    """The capture and replay Engine fake, advertising ``router-input-ref-v1`` too."""

    def __init__(self, *roots: Any, after: Stream) -> None:
        super().__init__(*roots, after=after)
        self._answers = [document(ROUTER_ID, FROZEN_ID, INPUT_REF_ID)]


@_PREPARED
def test_an_unconfirmed_prepared_start_is_recovered_from_the_same_capability(
    sockets: list[Sockets], prepared: dict[str, Any]
) -> None:
    sockets[0] = Sockets(Socket(_completed()))
    engine = Inputs((), _unconfirmed())

    answer = call(engine, regex_router(), **prepared)

    assert isinstance(answer, sf.RouterAnswer), answer
    assert (answer.answer, answer.run_id) == (ANSWER, None)
    assert engine.log[-3:] == [CAPABILITIES, MINT, ROOT]
    assert engine.log.count(ROOT) == 1
    ((uri, _),) = sockets[0].calls
    assert uri == f"ws://engine.test/ws?ticket={TOKEN}"


def test_an_unconfirmed_prepared_start_with_no_run_on_its_events_is_an_unknown_outcome(
    sockets: list[Sockets], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(topic_events, "UNSEEN_RUN_S", 0.0)
    sockets[0] = Sockets(Socket([heartbeat(), heartbeat()]))
    engine = Inputs((), _unconfirmed())

    raised = call(engine, regex_router(), question="Which integral?")

    assert type(raised) is ExecutionError, raised
    assert raised.code == "router_outcome_unknown"
    _assert_may_have_billed(raised, engine)
    assert len(sockets[0].calls) == 1


@_PREPARED
def test_a_prepared_call_canceled_before_admission_says_it_did_not_run(
    sockets: list[Sockets], prepared: dict[str, Any]
) -> None:
    answer = _canceled()
    engine = Inputs((), answer)

    raised = call(engine, regex_router(), **prepared)

    assert type(raised) is ExecutionError, raised
    assert (raised.code, raised.status, raised.trace_id) == ("run_canceled", 409, _TRACE)
    assert (raised.permanent, raised.retryable) == (True, False)
    assert "did not run" in raised.message
    assert "may have run" not in raised.message
    assert "no live provider call" not in raised.message
    assert raised.details == answer.json()
    assert engine.log.count(ROOT) == 1
    assert sockets[0].calls == []


@pytest.mark.parametrize(
    "answer",
    [
        lambda: problem(503, code="internal_error", detail="x"),
        lambda: problem(503, detail="the run queue is unavailable"),
        lambda: problem(409, code="cancelled", detail="x"),
        lambda: problem(409, detail="a run already exists for this topic"),
    ],
    ids=["503-internal-error", "503-no-code", "409-other-code", "409-no-code"],
)
def test_other_structured_answers_to_a_prepared_call_keep_the_may_have_billed_refusal(
    sockets: list[Sockets], answer: Any
) -> None:
    engine = Inputs((), answer())

    raised = call(engine, regex_router(), question="Which integral?")

    _assert_may_have_billed(raised, engine)
    assert sockets[0].calls == []


@pytest.mark.parametrize("answer", [_unconfirmed, _canceled], ids=["503", "409"])
def test_the_c14_codes_on_a_call_with_no_prepared_input_keep_the_may_have_billed_refusal(
    sockets: list[Sockets], answer: Any
) -> None:
    engine = Inputs((), answer(), capabilities=(document(ROUTER_ID),))

    raised = call(engine, regex_router())

    _assert_may_have_billed(raised, engine)
    assert "did not run" not in raised.message
    assert sockets[0].calls == []


def test_an_unconfirmed_prepared_replay_is_verified_from_the_same_capability(
    streams: list[Streams],
) -> None:
    stream = Stream([started(1), replayed(), result(_BODY, 3), terminated(sequence=4)])
    engine = _ByReference(_unconfirmed(), after=stream)
    streams[0] = Streams(stream, log=engine.log)

    answer, _ = route(
        engine, router().with_prepared_definition(minted(router())), pinned_cache=COPY
    )

    assert isinstance(answer, sf.RouterAnswer), answer
    assert answer.answer == ANSWER and fields(answer) == (COPY, None, ())
    assert mode_headers(engine) == {"x-replay-frozen-copy": COPY}
    assert engine.log.count(ROOT) == 1


def test_a_prepared_replay_canceled_before_admission_says_it_did_not_run(
    streams: list[Streams],
) -> None:
    stream = Stream()
    engine = _ByReference(_canceled(), after=stream)
    streams[0] = Streams(stream, log=engine.log)

    raised, _ = route(
        engine, router().with_prepared_definition(minted(router())), pinned_cache=COPY
    )

    assert type(raised) is ExecutionError, raised
    assert (raised.code, raised.status, raised.permanent) == ("run_canceled", 409, True)
    assert "did not run" in raised.message
    assert engine.log.count(ROOT) == 1
