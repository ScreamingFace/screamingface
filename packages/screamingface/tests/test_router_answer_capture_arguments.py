"""`route_answer(router, question, ...)`: the call's own arguments, checked before any request
(C13).

FEATURE: inline capture and pinned replay (C13, Unit 6). STORY: as a researcher, a mistyped mode
or an empty question costs me nothing: the call is refused before it touches the Engine, while
every nonempty question, whitespace included, is sent as written.

INVARIANT: every mode argument and an exactly empty question are refused before any request.
INVARIANT: only the sf.Router overload takes ``capture`` and ``pinned_cache``.
"""

from __future__ import annotations

from typing import Any, assert_type, get_overloads

import pytest
from _capture_fixtures import (
    CLEARED,
    COPY,
    OTHER_COPY,
    Stream,
    Streams,
    fields,
    install_streams,
    mode_headers,
    recording_engine,
    route,
    sealed,
)
from _inline_router_fixtures import (
    ANSWER,
    MINT,
    ROOT,
    answered,
    result,
    scoring_router,
    started,
    terminated,
    text_row,
)
from _router_capability_fixtures import CAPABILITIES, router
from _router_envelopes import decision, envelope

import screamingface as sf
from screamingface.errors import PlanningError

_BODY = envelope(decision(), ANSWER)


@pytest.fixture
def streams(monkeypatch: pytest.MonkeyPatch) -> list[Streams]:
    return install_streams(monkeypatch)


# --- arguments, refused before any request -------------------------------------------------

PROFILE = "expert_router_v1"
STR_PROFILE = "capture= and pinned_cache= apply only when profile is a sf.Router"
INVALID: dict[str, tuple[bool, dict[str, Any], type[Exception], str]] = {
    "profile_with_capture": (False, {"capture": True}, TypeError, STR_PROFILE),
    "profile_with_pinned_cache": (False, {"pinned_cache": COPY}, TypeError, STR_PROFILE),
    "profile_with_capture_false_like": (False, {"capture": 0}, TypeError, STR_PROFILE),
    "capture_not_bool": (True, {"capture": 1}, TypeError, "capture must be a bool"),
    "capture_none": (True, {"capture": None}, TypeError, "capture must be a bool"),
    "pinned_cache_not_str": (
        True,
        {"pinned_cache": 7},
        TypeError,
        "pinned_cache must be a string or None",
    ),
    "pinned_cache_bytes": (
        True,
        {"pinned_cache": COPY.encode()},
        TypeError,
        "pinned_cache must be a string or None",
    ),
    "pinned_cache_uppercase": (
        True,
        {"pinned_cache": OTHER_COPY.upper()},
        ValueError,
        "pinned_cache must be a canonical UUID string",
    ),
    "pinned_cache_braced": (
        True,
        {"pinned_cache": "{" + COPY + "}"},
        ValueError,
        "pinned_cache must be a canonical UUID string",
    ),
    "pinned_cache_trailing_newline": (
        True,
        {"pinned_cache": COPY + "\n"},
        ValueError,
        "pinned_cache must be a canonical UUID string",
    ),
    "pinned_cache_empty": (
        True,
        {"pinned_cache": ""},
        ValueError,
        "pinned_cache must be a canonical UUID string",
    ),
    "both_modes": (
        True,
        {"capture": True, "pinned_cache": COPY},
        ValueError,
        "capture=True and pinned_cache= are mutually exclusive",
    ),
}


@pytest.mark.parametrize("case", sorted(INVALID))
def test_an_invalid_mode_is_refused_before_any_request(streams: list[Streams], case: str) -> None:
    is_router, modes, error, message = INVALID[case]
    engine = recording_engine(answered())
    streams[0] = Streams(log=engine.log)

    raised, seen = route(engine, router() if is_router else PROFILE, **modes)

    assert type(raised) is error and str(raised) == message
    assert engine.log == [] and streams[0].calls == [] and seen == []


@pytest.mark.parametrize(
    "modes", [{}, {"capture": True}, {"pinned_cache": COPY}], ids=["ordinary", "capture", "replay"]
)
def test_an_exactly_empty_question_is_refused_locally_in_every_mode(
    streams: list[Streams], modes: dict[str, Any]
) -> None:
    engine = recording_engine(answered(), rows=[text_row()])
    streams[0] = Streams(log=engine.log)

    raised, _ = route(engine, scoring_router(), "", **modes)

    assert type(raised) is PlanningError
    assert (raised.code, raised.permanent, raised.details) == (
        "invalid_request",
        True,
        {"field": "input"},
    )
    # INVARIANT: no discovery, catalogue, mint, socket or execution request.
    assert engine.log == [] and streams[0].calls == []


@pytest.mark.parametrize("question", [" ", "\n", "\t \n"], ids=["space", "newline", "mixed"])
@pytest.mark.parametrize("modes", [{}, {"capture": True}], ids=["ordinary", "capture"])
def test_a_whitespace_question_is_not_empty_and_is_sent(
    streams: list[Streams], question: str, modes: dict[str, Any]
) -> None:
    stream = Stream([started(1), sealed(), result(_BODY, 3), terminated(sequence=4)])
    engine = recording_engine(answered(), after=stream if modes else None)
    streams[0] = Streams(stream, log=engine.log)

    answer, _ = route(engine, router(), question, **modes)

    assert isinstance(answer, sf.RouterAnswer)
    assert engine.log[-1] == ROOT


def test_explicit_defaults_are_the_ordinary_call(streams: list[Streams]) -> None:
    engine = recording_engine(answered())
    streams[0] = Streams(log=engine.log)

    answer, seen = route(engine, router(), capture=False, pinned_cache=None)

    assert isinstance(answer, sf.RouterAnswer) and fields(answer) == CLEARED
    assert engine.log == [CAPABILITIES, MINT, ROOT] and mode_headers(engine) == {}
    assert streams[0].calls == [] and seen == []


# --- typing ---------------------------------------------------------------------------------


def _typed(client: sf.Client, router: sf.Router) -> None:
    """Never called; the type checker reads it."""

    assert_type(client.route_answer(router, "q", capture=True), sf.RouterAnswer)
    assert_type(client.route_answer(router, "q", pinned_cache=COPY), sf.RouterAnswer)
    assert_type(
        client.route_answer(profile=router, input="q", capture=False, pinned_cache=None),
        sf.RouterAnswer,
    )


def test_only_the_router_overload_takes_the_modes() -> None:
    profile, routed = get_overloads(sf.Client.route_answer)

    assert list(profile.__annotations__) == ["profile", "input", "return"]
    assert list(routed.__annotations__) == ["profile", "input", "capture", "pinned_cache", "return"]
