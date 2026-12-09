"""`route_answer(router, question, capture=True)`: the paid outcome plus the copy the Engine
sealed, read from the same capability's events (C13).

FEATURE: inline capture and pinned replay (C13, Unit 6). STORY: as a researcher, a capture call
gives me my Router outcome and, when the Engine confirms it, the copy to pin; when the metadata is
missing or malformed I still get that outcome, told so once, and no warning filter of mine can
take the outcome away.

INVARIANT: one execution GET carrying exactly the requested mode; the events stream is attached
before it; at most one reattach; no reader thread outlives the call.
INVARIANT: capture fields are all confirmed or all cleared, never normalized or partly kept.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import httpx
import pytest
from _capture_fixtures import (
    CLEARED,
    COPY,
    MALFORMED_WARNING,
    MISSING_WARNING,
    OPENED,
    OTHER_COPY,
    Stream,
    Streams,
    fields,
    install_streams,
    log,
    mode_headers,
    recording_engine,
    route,
    sealed,
    summary,
)
from _inline_router_fixtures import (
    ANSWER,
    CLASSIFIERS,
    MINT,
    ROOT,
    Root,
    answered,
    result,
    scoring_router,
    started,
    terminated,
    text_row,
)
from _router_capability_fixtures import CAPABILITIES, router
from _router_envelopes import decision, envelope, failure, generate_failed
from websockets.exceptions import ConnectionClosedError

import screamingface as sf
from screamingface.errors import EngineCapabilityError, RouterExecutionError

_BODY = envelope(decision(), ANSWER)
_FAILED = envelope(generate_failed(), fail=failure("generate", "aigateway_http_503", True))
_CUT = ConnectionClosedError(None, None)


@pytest.fixture
def streams(monkeypatch: pytest.MonkeyPatch) -> list[Streams]:
    return install_streams(monkeypatch)


def _run(capture: str, body: str = _BODY) -> list[str | BaseException]:
    """A run's frames: started, its run summary, its result and its terminal."""

    return [started(1), capture, result(body, 3), terminated(sequence=4)]


def _captured(
    streams: list[Streams], frames: Sequence[str | BaseException], *root: Any, **modes: Any
) -> tuple[object, list[str], Root, Stream]:
    stream = Stream(frames)
    engine = recording_engine(*(root or (answered(),)), after=stream)
    streams[0] = Streams(stream, log=engine.log)
    outcome, seen = route(engine, router(), capture=modes.pop("capture", True), **modes)
    return outcome, seen, engine, stream


# --- capabilities, catalogue and the one GET -----------------------------------------------


def test_capture_reads_the_catalogue_attaches_first_and_sends_one_marked_get(
    streams: list[Streams],
) -> None:
    stream = Stream(_run(sealed()))
    engine = recording_engine(answered(), rows=[text_row()], after=stream)
    streams[0] = Streams(stream, log=engine.log)

    answer, seen = route(engine, scoring_router(), capture=True)

    assert isinstance(answer, sf.RouterAnswer) and answer.answer == ANSWER
    assert engine.log == [CAPABILITIES, CLASSIFIERS, MINT, OPENED, ROOT]
    assert mode_headers(engine) == {"x-capture": "true"}
    assert stream.attached_from is None and seen == []


@pytest.mark.parametrize(
    "modes", [{"capture": True}, {"pinned_cache": COPY}], ids=["capture", "replay"]
)
def test_capture_and_replay_need_the_frozen_copy_capability(
    streams: list[Streams], modes: dict[str, Any]
) -> None:
    engine = Root((), answered())
    streams[0] = Streams(log=engine.log)

    raised, _ = route(engine, router(), **modes)

    assert type(raised) is EngineCapabilityError
    assert engine.log == [CAPABILITIES] and streams[0].calls == []


# --- the capture summary -------------------------------------------------------------------

ALL = ("ambiguous", "error", "failed", "local", "missing", "open", "refused", "seal")
VALID: dict[str, tuple[str, tuple[object, ...]]] = {
    "complete": (sealed(), (COPY, "complete", ())),
    "partial_local": (sealed(status="partial", local=1), (COPY, "partial", ("local",))),
    "partial_sorted": (
        sealed(status="partial", seal=1, local=2, missing=3),
        (COPY, "partial", ("local", "missing", "seal")),
    ),
    "partial_every_reason": (
        sealed(status="partial", **dict.fromkeys(reversed(ALL), 1)),
        (COPY, "partial", ALL),
    ),
    "partial_open_failed": (sealed(None, "partial", open=1), (None, "partial", ("open",))),
}


@pytest.mark.parametrize("shape", sorted(VALID))
def test_a_valid_summary_is_reported_exactly(streams: list[Streams], shape: str) -> None:
    frame, expected = VALID[shape]

    answer, seen, _, _ = _captured(streams, _run(frame))

    assert isinstance(answer, sf.RouterAnswer) and answer.run_id is None
    assert fields(answer) == expected and seen == []


MALFORMED: dict[str, str] = {
    "uppercase_uuid": sealed(COPY.upper(), "partial", local=1),
    "integer_copy": summary(frozen_copy_id=7, status="complete"),
    "null_copy": summary(frozen_copy_id=None, status="partial", **{"partial.open": 1}),
    "unknown_status": sealed(status="done", local=1),
    "no_status": summary(frozen_copy_id=COPY),
    "unknown_reason": sealed(status="partial", bogus=1),
    "empty_reason": summary(frozen_copy_id=COPY, status="partial", **{"partial.": 1}),
    "zero_count": sealed(status="partial", local=0),
    "negative_count": sealed(status="partial", local=-1),
    "string_count": sealed(status="partial", local="1"),
    "bool_count": sealed(status="partial", local=True),
    "fractional_count": sealed(status="partial", local=1.5),
    "complete_with_reason": sealed(status="complete", local=1),
    "complete_without_uuid": sealed(None, "complete"),
    "partial_without_reason": sealed(status="partial"),
    "replay_key_on_capture": summary(frozen_copy_id=COPY, status="complete", replay=COPY),
    "unknown_capture_key": summary(frozen_copy_id=COPY, status="complete", digest="x"),
}


@pytest.mark.parametrize("shape", sorted(MALFORMED))
def test_a_malformed_summary_clears_every_field_and_warns_once(
    streams: list[Streams], shape: str
) -> None:
    answer, seen, _, _ = _captured(streams, _run(MALFORMED[shape]))

    assert isinstance(answer, sf.RouterAnswer) and answer.answer == ANSWER
    assert fields(answer) == CLEARED and seen == [MALFORMED_WARNING]


def test_the_summary_is_the_first_log_with_capture_metadata(streams: list[Streams]) -> None:
    frames = [
        started(1),
        log(2, {"cache.hits": 3}),
        sealed(sequence=3),
        sealed(OTHER_COPY, sequence=4),
        result(_BODY, 5),
        terminated(sequence=6),
    ]

    answer, seen, _, _ = _captured(streams, frames)

    assert fields(answer) == (COPY, "complete", ()) and seen == []


FAULTS = {"missing": MISSING_WARNING, "malformed": MALFORMED_WARNING}


def _faulty(fault: str, body: str) -> list[str | BaseException]:
    if fault == "missing":
        return [started(1), result(body, 2), terminated(sequence=3)]
    return _run(MALFORMED["uppercase_uuid"], body)


@pytest.mark.parametrize("promote", [False, True], ids=["default_filter", "promoted"])
@pytest.mark.parametrize("outcome", ["answered", "failed"])
@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_the_advisory_never_masks_the_outcome(
    streams: list[Streams], fault: str, outcome: str, promote: bool
) -> None:
    body = _BODY if outcome == "answered" else _FAILED
    stream = Stream(_faulty(fault, body))
    engine = recording_engine(httpx.Response(200, text=body), after=stream)
    streams[0] = Streams(stream, log=engine.log)

    got, seen = route(engine, router(), promote=promote, capture=True)

    if outcome == "answered":
        assert isinstance(got, sf.RouterAnswer) and got.answer == ANSWER
    else:
        assert type(got) is RouterExecutionError
        assert (got.phase, got.code, got.may_have_billed) == (
            "generate",
            "aigateway_http_503",
            True,
        )
    assert fields(got) == CLEARED and got.run_id is None
    assert seen == ([] if promote else [FAULTS[fault]])


def test_a_captured_failure_carries_its_copy(streams: list[Streams]) -> None:
    frames = _run(sealed(status="partial", local=1, missing=1), _FAILED)

    raised, seen, _, _ = _captured(streams, frames, httpx.Response(200, text=_FAILED))

    assert type(raised) is RouterExecutionError
    assert (raised.phase, raised.code, raised.may_have_billed, raised.run_id) == (
        "generate",
        "aigateway_http_503",
        True,
        None,
    )
    assert fields(raised) == (COPY, "partial", ("local", "missing")) and seen == []


# --- the stream: one reattach, recovery -----------------------------------------------------


def test_a_stream_cut_before_the_summary_reattaches_once_after_its_last_frame(
    streams: list[Streams],
) -> None:
    first = Stream([started(1), _CUT])
    second = Stream([sealed(), result(_BODY, 3), terminated(sequence=4)])
    engine = recording_engine(answered(), after=first)
    streams[0] = Streams(first, second, log=engine.log)

    answer, seen = route(engine, router(), capture=True)

    assert fields(answer) == (COPY, "complete", ()) and seen == []
    assert [first.attached_from, second.attached_from] == [None, 2]
    assert engine.log == [CAPABILITIES, MINT, OPENED, ROOT, OPENED]


def test_a_second_cut_is_not_reattached_and_the_answer_survives(streams: list[Streams]) -> None:
    first = Stream([started(1), _CUT])
    second = Stream([_CUT])
    engine = recording_engine(answered(), after=first)
    streams[0] = Streams(first, second, log=engine.log)

    answer, seen = route(engine, router(), capture=True)

    assert isinstance(answer, sf.RouterAnswer) and answer.answer == ANSWER
    assert fields(answer) == CLEARED and seen == [MISSING_WARNING]
    assert len(streams[0].calls) == 2


def test_a_refused_first_open_is_the_one_attach_after_the_answer(streams: list[Streams]) -> None:
    stream = Stream(_run(sealed()))
    engine = recording_engine(answered())
    streams[0] = Streams(OSError("refused"), stream, log=engine.log)

    answer, seen = route(engine, router(), capture=True)

    assert fields(answer) == (COPY, "complete", ()) and seen == []
    assert stream.attached_from is None
    assert engine.log == [CAPABILITIES, MINT, OPENED, ROOT, OPENED]


def test_a_lost_answer_reads_the_answer_and_the_summary_from_the_same_token(
    streams: list[Streams],
) -> None:
    stream = Stream(_run(sealed(status="partial", local=1)))
    engine = recording_engine(httpx.ReadError("lost"), after=stream)
    streams[0] = Streams(stream, log=engine.log)

    answer, seen = route(engine, router(), capture=True)

    assert isinstance(answer, sf.RouterAnswer) and answer.answer == ANSWER
    assert fields(answer) == (COPY, "partial", ("local",)) and seen == []
    assert engine.log.count(ROOT) == 1 and engine.log.count(OPENED) == 1


def test_an_accepted_run_continues_from_the_reader_and_keeps_its_summary(
    streams: list[Streams],
) -> None:
    first = Stream([started(1), sealed()])
    second = Stream([result(_BODY, 3), terminated(sequence=4)])
    accepted = httpx.Response(202, headers={"Location": "/?topic=t"})
    engine = recording_engine(accepted, after=first)
    streams[0] = Streams(first, second, log=engine.log)

    answer, seen = route(engine, router(), capture=True)

    assert fields(answer) == (COPY, "complete", ()) and seen == []
    assert [first.attached_from, second.attached_from] == [None, 3]
    assert engine.log.count(ROOT) == 1


def test_a_stream_terminal_after_a_lost_answer_is_a_coarse_failure_with_no_warning(
    streams: list[Streams],
) -> None:
    failed = terminated("failed", 3, code="aigateway_http_503", message="sk-secret text")
    stream = Stream([started(1), sealed(), failed])
    engine = recording_engine(httpx.ReadError("lost"), after=stream)
    streams[0] = Streams(stream, log=engine.log)

    raised, seen = route(engine, router(), capture=True)

    assert type(raised) is sf.ExecutionError
    assert (raised.code, raised.permanent) == ("execution_failed", True)
    assert "aigateway_http_503" not in str(raised) and "sk-secret" not in str(raised)
    assert seen == []
