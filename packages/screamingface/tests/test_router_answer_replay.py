"""`route_answer(router, question, pinned_cache=copy)`: strict replay of a sealed copy, proved
by the Engine's attestation on the same capability's events (C13).

FEATURE: inline capture and pinned replay (C13, Unit 6). STORY: as a researcher, a pinned call
replays my capture with no provider call; a replay the Engine cannot vouch for fails closed and
never borrows the "no live provider call" wording from a carrier that did not confirm it.

INVARIANT: one execution GET carrying exactly the replay header; no capture warning; no reader
thread outlives the call.
INVARIANT: the non-billing wording only on a structured Engine refusal; an attested C13 miss keeps
the Router failure's own billing evidence and permanence; anything unattested is
``replay_unsupported`` with no copy echoed.
INVARIANT (legacy terminal): a terminal read from the stream is never a confirmed diagnosis: it is
``execution_failed``, with neither its code nor its message.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import httpx
import pytest
from _capture_fixtures import (
    COPY,
    MISS_MESSAGE,
    NON_BILLING,
    OPENED,
    OTHER_COPY,
    UNAVAILABLE_MESSAGE,
    Stream,
    Streams,
    fields,
    install_streams,
    mode_headers,
    recording_engine,
    replayed,
    route,
    sealed,
    summary,
)
from _inline_router_fixtures import (
    ANSWER,
    MINT,
    ROOT,
    answered,
    problem,
    result,
    scoring_router,
    started,
    terminated,
    text_row,
)
from _router_capability_fixtures import CAPABILITIES, router
from _router_envelopes import decision, envelope, failed, failure

import screamingface as sf
from screamingface.errors import ExecutionError, RouterExecutionError

_BODY = envelope(decision(), ANSWER)
_MISS = envelope(
    failed("classify", "frozen_copy_miss"), fail=failure("classify", "frozen_copy_miss", False)
)
_RECORDED = envelope(
    failed("admit", "routing_profile_mismatch"),
    fail=failure("admit", "routing_profile_mismatch", False),
)


@pytest.fixture
def streams(monkeypatch: pytest.MonkeyPatch) -> list[Streams]:
    return install_streams(monkeypatch)


def _replay(
    streams: list[Streams],
    frames: Sequence[str | BaseException],
    root: httpx.Response | Exception,
    profile: sf.Router | None = None,
) -> tuple[object, list[str], Any]:
    stream = Stream(frames)
    engine = recording_engine(root, rows=[text_row()], after=stream)
    streams[0] = Streams(stream, log=engine.log)
    outcome, seen = route(engine, profile or router(), pinned_cache=COPY)
    assert mode_headers(engine) == {"x-replay-frozen-copy": COPY}
    assert seen == [], f"a replay emitted capture warnings: {seen}"
    return outcome, seen, engine


def _run(attestation: str, body: str = _BODY) -> list[str | BaseException]:
    return [started(1), attestation, result(body, 3), terminated(sequence=4)]


def test_a_verified_replay_echoes_the_requested_copy_and_skips_the_catalogue(
    streams: list[Streams],
) -> None:
    answer, _, engine = _replay(streams, _run(replayed()), answered(), scoring_router())

    assert isinstance(answer, sf.RouterAnswer) and answer.answer == ANSWER
    assert answer.run_id is None and fields(answer) == (COPY, None, ())
    # WHY no catalogue read: a replay reads the classifier's sealed answer, not the classifier.
    assert engine.log == [CAPABILITIES, MINT, OPENED, ROOT]


@pytest.mark.parametrize(
    ("body", "phase", "code"),
    [(_MISS, "classify", "frozen_copy_miss"), (_RECORDED, "admit", "routing_profile_mismatch")],
    ids=["attested_miss", "recorded_failure"],
)
def test_an_attested_router_failure_echoes_the_copy_and_keeps_its_own_evidence(
    streams: list[Streams], body: str, phase: str, code: str
) -> None:
    raised, _, _ = _replay(streams, _run(replayed(), body), httpx.Response(200, text=body))

    assert type(raised) is RouterExecutionError
    assert (raised.phase, raised.code, raised.run_id, raised.may_have_billed) == (
        phase,
        code,
        None,
        False,
    )
    assert fields(raised) == (COPY, None, ())
    assert raised.permanent is None and raised.retryable is None, "C13 failure relabeled"


@pytest.mark.parametrize(
    ("code", "message"),
    [("frozen_copy_miss", MISS_MESSAGE), ("frozen_copy_unavailable", UNAVAILABLE_MESSAGE)],
    ids=["miss", "unavailable"],
)
def test_a_structured_refusal_is_permanent_with_the_confirmed_message(
    streams: list[Streams], code: str, message: str
) -> None:
    refusal = problem(502, code=code, detail="engine text", trace_id="t-1")

    raised, _, engine = _replay(streams, [started(1), replayed()], refusal)

    assert type(raised) is ExecutionError
    assert (raised.code, raised.permanent, raised.status, raised.message) == (
        code,
        True,
        502,
        message,
    )
    assert isinstance(raised.details, dict) and raised.details["code"] == code
    assert raised.trace_id == "t-1" and not hasattr(raised, "pinned_cache")
    assert engine.log.count(ROOT) == 1


@pytest.mark.parametrize("code", ["frozen_copy_miss", "frozen_copy_unavailable"])
def test_a_replay_refusal_code_outside_replay_keeps_the_generic_wording(
    streams: list[Streams], code: str
) -> None:
    stream = Stream([started(1), sealed()])
    engine = recording_engine(problem(502, code=code, detail="engine text"), after=stream)
    streams[0] = Streams(stream, log=engine.log)

    raised, _ = route(engine, router(), capture=True)

    assert type(raised) is ExecutionError and raised.code == code
    assert NON_BILLING not in raised.message and "may have run" in raised.message


UNATTESTED: dict[str, list[str | BaseException]] = {
    "attestation_missing": [started(1), result(_BODY, 2), terminated(sequence=3)],
    "other_copy": _run(replayed(OTHER_COPY)),
    "noncanonical_copy": _run(replayed(COPY.upper())),
    "null_copy": _run(summary(replay=None)),
    "extra_capture_key": _run(summary(replay=COPY, status="complete")),
    "capture_summary": _run(sealed()),
}


@pytest.mark.parametrize("case", sorted(UNATTESTED))
@pytest.mark.parametrize("body", [_BODY, _MISS], ids=["answered", "c13_miss"])
def test_an_unattested_replay_fails_closed_without_an_echo(
    streams: list[Streams], case: str, body: str
) -> None:
    raised, _, _ = _replay(streams, UNATTESTED[case], httpx.Response(200, text=body))

    assert type(raised) is ExecutionError
    assert (raised.code, raised.permanent, raised.retryable) == ("replay_unsupported", True, False)
    assert NON_BILLING not in raised.message and not hasattr(raised, "pinned_cache")


def test_a_lost_answer_is_verified_from_the_same_token(streams: list[Streams]) -> None:
    answer, _, engine = _replay(streams, _run(replayed()), httpx.ReadError("lost"))

    assert isinstance(answer, sf.RouterAnswer) and fields(answer) == (COPY, None, ())
    assert engine.log.count(ROOT) == 1


def test_an_unconfirmed_carrier_never_claims_no_live_call(streams: list[Streams]) -> None:
    """The 502 answer is lost; the stream carries only a ``failed`` terminal with no code."""

    frames = [started(1), replayed(), terminated("failed", 3)]

    raised, _, engine = _replay(streams, frames, httpx.ReadError("lost"))

    assert type(raised) is ExecutionError
    assert (raised.code, raised.permanent) == ("execution_failed", True)
    assert NON_BILLING not in raised.message and not hasattr(raised, "pinned_cache")
    assert engine.log.count(ROOT) == 1


@pytest.mark.parametrize("raw", ["frozen_copy_miss", "frozen_copy_unavailable"])
def test_a_stream_terminal_naming_a_replay_refusal_is_not_confirmed(
    streams: list[Streams], raw: str
) -> None:
    frames = [started(1), replayed(), terminated("failed", 3, code=raw, message="m")]

    raised, _, _ = _replay(streams, frames, httpx.ReadError("lost"))

    assert type(raised) is ExecutionError
    assert (raised.code, raised.permanent) == ("execution_failed", True)
    assert raw not in str(raised) and NON_BILLING not in str(raised)


@pytest.mark.parametrize(
    ("status", "error"),
    [
        ("failed", {"code": "aigateway_http_503", "message": "sk-secret text"}),
        ("timed_out", {}),
        ("stopped", {}),
        ("Not-An-Identifier", {"code": "Bad Code"}),
    ],
    ids=["failed_with_code", "timed_out", "stopped", "odd"],
)
def test_an_ordinary_stream_terminal_is_a_coarse_failure_without_its_code(
    streams: list[Streams], status: str, error: dict[str, object]
) -> None:
    stream = Stream([started(1), terminated(status, 2, **error)])
    engine = recording_engine(httpx.ReadError("lost"))
    streams[0] = Streams(stream, log=engine.log)

    raised, seen = route(engine, router())

    assert type(raised) is ExecutionError
    assert (raised.code, raised.permanent, raised.retryable) == ("execution_failed", True, False)
    for withheld in ("aigateway_http_503", "sk-secret", "timed_out", "stopped", "Bad Code"):
        assert withheld not in str(raised)
    assert "may have run and been billed" in raised.message and seen == []
    # WHY after the GET: an ordinary call reads its events only to recover a lost answer.
    assert engine.log == [CAPABILITIES, MINT, ROOT, OPENED]
