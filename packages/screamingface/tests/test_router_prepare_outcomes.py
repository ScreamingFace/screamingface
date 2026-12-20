"""The last PUT attempt decides a preparation's outcome (C14; rows O1-O8 below).

FEATURE: Unit 6 prepared Router inputs. The PUT is content-addressed, so it is replay-safe: the
existing retry transport sends it up to three times, again after a pre-response loss or a
retryable status whose ``Retry-After`` is at most 30 s (backoff when there is none), and returns
a longer ``Retry-After`` at once. Earlier attempts change only the count; the last one decides:

O1 verified 200 -> the value; O2 malformed 200 -> ``engine_contract_error``; O3 cut 200 ->
``engine_unreachable``, no resend after the headers; O4 401/403 -> ``AuthenticationError``; O5
400 -> ``invalid_request`` with no capability re-read or fallback; O6 413/415/422 -> the wire
code, permanent; O7 429/503 -> ``planning_failed``, retryable, with the last ``Retry-After``;
O8 a transport loss -> ``engine_unreachable``. No row mints, answers or registers anything.
STORY: as a researcher, a transient edge failure during preparation is retried for me, and a
lasting one tells me whether preparing again can help.

A history is written one attempt per word: ``ok`` a receipt for the sent bytes, ``bad`` a
malformed one, ``cut`` a 200 whose body dies, ``loss`` no response, ``503@5`` a status with
``Retry-After: 5``, ``413/request_too_large`` a status with its problem code.
"""

from __future__ import annotations

import asyncio

import pytest
from _inline_router_fixtures import MINT, ROOT
from _prepared_input_fixtures import (
    PUT_QUESTION,
    RECEIPT,
    Inputs,
    async_client,
    client,
    cut,
    lost,
    problem,
    quiet_retries,
    raw_receipt,
)
from _router_capability_fixtures import CAPABILITIES

import screamingface as sf

QUESTION = "Which integral solves this?"


@pytest.fixture(autouse=True)
def _delays(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    return quiet_retries(monkeypatch)


def _attempt(word: str) -> object:
    """One scripted attempt, built fresh: an answer object is never reused across tests."""

    named = {"ok": lambda: RECEIPT, "bad": lambda: raw_receipt("{}"), "cut": cut, "loss": lost}
    if word in named:
        return named[word]()
    status, _, after = word.partition("@")
    status, _, code = status.partition("/")
    headers = {"Retry-After": after} if after else {}
    return problem(int(status), code or None, **headers)


def _prepare(history: str, *, mode: str = "sync") -> tuple[object, Inputs]:
    engine = Inputs(puts=tuple(_attempt(word) for word in history.split()))

    async def run_async() -> object:
        async with async_client(engine) as session:
            return await session.prepare_router_question(QUESTION)

    try:
        if mode == "async":
            return asyncio.run(run_async()), engine
        with client(engine) as session:
            return session.prepare_router_question(QUESTION), engine
    except Exception as raised:  # noqa: BLE001 - the tests read what was raised
        return raised, engine


def _puts(engine: Inputs, history: str) -> None:
    """One PUT per attempt of ``history`` after one capability read, all the same bytes; nothing
    else at all."""

    count = len(history.split())
    assert engine.log == [CAPABILITIES] + [PUT_QUESTION] * count
    assert {request.content for request in engine.sent} == {QUESTION.encode()}
    assert not {MINT, ROOT, "register"} & set(engine.log)


MODES = pytest.mark.parametrize("mode", ["sync", "async"])


@MODES
@pytest.mark.parametrize(
    ("history", "paced"),
    [("ok", []), ("loss ok", [0.25]), ("503@5 ok", [5.0]), ("429@5 loss ok", [5.0, 0.5])],
)
def test_o1_a_verified_receipt_on_any_attempt_is_the_value(
    mode: str, history: str, paced: list[float], _delays: list[float]
) -> None:
    value, engine = _prepare(history, mode=mode)

    assert isinstance(value, sf.PreparedRouterQuestion)
    _puts(engine, history)
    assert _delays == paced


@MODES
def test_o2_a_malformed_receipt_after_a_retry_is_a_contract_error(mode: str) -> None:
    raised, engine = _prepare("503@5 bad", mode=mode)

    assert isinstance(raised, sf.PlanningError)
    assert (raised.code, raised.permanent) == ("engine_contract_error", True)
    _puts(engine, "503@5 bad")


@MODES
@pytest.mark.parametrize("history", ["cut", "503@5 cut", "loss loss cut"])
def test_o3_a_cut_receipt_is_unreachable_and_never_sent_again(mode: str, history: str) -> None:
    raised, engine = _prepare(history, mode=mode)

    assert isinstance(raised, sf.EngineUnavailableError)
    assert (raised.code, raised.permanent) == ("engine_unreachable", False)
    assert "may have been stored" in raised.message
    _puts(engine, history)


@MODES
@pytest.mark.parametrize(("history", "status"), [("401", 401), ("503@5 403", 403)])
def test_o4_a_refused_caller_is_an_authentication_error(
    mode: str, history: str, status: int
) -> None:
    raised, engine = _prepare(history, mode=mode)

    assert isinstance(raised, sf.AuthenticationError)
    assert (raised.status, raised.permanent) == (status, True)
    _puts(engine, history)


@MODES
def test_o5_a_node_with_prepared_input_off_refuses_once_without_fallback(mode: str) -> None:
    raised, engine = _prepare("400/invalid_request", mode=mode)

    assert isinstance(raised, sf.PlanningError)
    assert (raised.code, raised.status, raised.permanent) == ("invalid_request", 400, True)
    # INVARIANT (O5): no capability re-read, no inline fallback, no retry.
    _puts(engine, "400/invalid_request")


@MODES
@pytest.mark.parametrize(
    ("history", "status", "code"),
    [
        ("413/request_too_large", 413, "request_too_large"),
        ("415/invalid_request", 415, "invalid_request"),
        ("422/invalid_request", 422, "invalid_request"),
        ("loss 413/request_too_large", 413, "request_too_large"),
    ],
)
def test_o6_a_refused_body_keeps_the_wire_code_and_is_permanent(
    mode: str, history: str, status: int, code: str
) -> None:
    raised, engine = _prepare(history, mode=mode)

    assert isinstance(raised, sf.PlanningError)
    assert (raised.code, raised.status, raised.permanent) == (code, status, True)
    _puts(engine, history)


@MODES
@pytest.mark.parametrize(
    ("history", "status", "after", "paced"),
    [
        ("429@31", 429, 31.0, []),
        ("503@5 503@5 503@5", 503, 5.0, [5.0, 5.0]),
        ("loss loss 503@5", 503, 5.0, [0.25, 0.5]),
        ("503@30 503@30 503@30", 503, 30.0, [30.0, 30.0]),
    ],
    ids=["over-30-s-surfaces", "three-503", "losses-then-503", "exactly-30-s-waits"],
)
def test_o7_a_capacity_answer_on_the_last_attempt_is_retryable_with_its_wait(
    mode: str, history: str, status: int, after: float, paced: list[float], _delays: list[float]
) -> None:
    raised, engine = _prepare(history, mode=mode)

    assert isinstance(raised, sf.PlanningError)
    assert (raised.code, raised.status, raised.permanent) == ("planning_failed", status, False)
    assert raised.details == {"retry_after": after}
    _puts(engine, history)
    assert _delays == paced


def test_o7_without_retry_after_the_pacing_is_backoff_and_no_wait_is_named(
    _delays: list[float],
) -> None:
    raised, engine = _prepare("503 503 503")

    assert isinstance(raised, sf.PlanningError)
    assert (raised.status, raised.permanent, raised.details) == (503, False, None)
    _puts(engine, "503 503 503")
    assert _delays == [0.25, 0.5]


@MODES
@pytest.mark.parametrize("history", ["loss loss loss", "503@5 loss loss"])
def test_o8_a_loss_on_the_last_attempt_is_unreachable_whatever_came_first(
    mode: str, history: str
) -> None:
    raised, engine = _prepare(history, mode=mode)

    assert isinstance(raised, sf.EngineUnavailableError)
    assert (raised.code, raised.permanent) == ("engine_unreachable", False)
    assert "may have been stored" in raised.message
    _puts(engine, history)


@pytest.mark.parametrize(
    ("history", "status", "permanent"),
    [("404", 404, True), ("409/conflict", 409, True), ("500", 500, False)],
)
def test_any_other_answer_refuses_without_a_value_or_a_resend(
    history: str, status: int, permanent: bool
) -> None:
    raised, engine = _prepare(history)

    assert isinstance(raised, sf.PlanningError)
    assert (raised.status, raised.permanent) == (status, permanent)
    _puts(engine, history)


@MODES
@pytest.mark.parametrize(
    ("history", "status", "details"),
    [
        ("429/rate_limited@5 429/rate_limited@5 429/rate_limited@40", 429, {"retry_after": 40.0}),
        ("503/at_capacity 503/at_capacity 503/at_capacity", 503, None),
        ("500/internal_error", 500, None),
    ],
    ids=["429-coded", "503-coded", "500-coded"],
)
def test_o7_a_coded_capacity_or_server_answer_is_planning_failed_not_its_wire_code(
    mode: str, history: str, status: int, details: dict[str, float] | None
) -> None:
    # WHY: a retryable refusal names the SDK's own code; the wire code is the Engine's diagnosis
    # of one attempt, and preparing again may succeed whatever it said.
    raised, engine = _prepare(history, mode=mode)

    assert isinstance(raised, sf.PlanningError)
    assert (raised.code, raised.status, raised.permanent) == ("planning_failed", status, False)
    assert raised.details == details
    _puts(engine, history)
