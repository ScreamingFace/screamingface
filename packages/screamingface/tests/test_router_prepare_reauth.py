"""An Access login shares the PUT's three sends; it never starts a second count (C14).

FEATURE: Unit 6 prepared Router inputs. A Client behind Cloudflare Access answers a challenge by
logging in and sending the same replay-safe request once more. The preparation's PUT goes through
that auth over the retry transport, which counts the attempts of one call at a time, so without a
shared count a challenge would hand the PUT a second set of three attempts.
INVARIANT: one logical preparation sends at most three PUTs in all, and the last one sent decides
the outcome by the same rows as without Access (O1-O8). When the challenge was the third send,
nothing more is sent: the challenge is the last answer, and it maps as any other answer does.
STORY: as a researcher behind Access, a login in the middle of preparing costs the Engine no
extra writes, and preparing again afterwards already carries the new login.

A history is written one PUT answer per word: ``ok`` a receipt for the sent bytes, ``loss`` no
response, ``login`` an Access redirect challenge (``302``), ``login401`` an Access challenge
answered ``401`` with its audience header, and a bare number an Engine problem with that status.
The real Access auth runs offline: its login exchange and its browser are scripted fakes.
"""

from __future__ import annotations

import asyncio
from contextlib import closing
from dataclasses import dataclass

import httpx
import pytest
from _prepared_input_fixtures import PUT_QUESTION, RECEIPT, Inputs, lost, problem, quiet_retries
from test_authentication import _AUDIENCE, _ENGINE, _AccessFixture

from screamingface._engine import router_inputs
from screamingface.errors import AuthenticationError, EngineUnavailableError, PlanningError

QUESTION = b"Which integral solves this?"
MODES = ["sync", "async"]


@pytest.fixture(autouse=True)
def _delays(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    return quiet_retries(monkeypatch)


@dataclass(frozen=True)
class Put:
    """What one preparation behind Access did: its result, its PUTs and its logins."""

    result: object
    puts: list[str]
    logins: int


def _attempt(word: str, access: _AccessFixture) -> object:
    """One scripted PUT answer, built fresh for its test."""

    named = {
        "ok": lambda: RECEIPT,
        "loss": lost,
        "login": access.redirect,
        "login401": lambda: httpx.Response(401, headers={"cf-access-aud": _AUDIENCE}),
    }
    return named[word]() if word in named else problem(int(word))


def _put(history: str, mode: str) -> Put:
    access = _AccessFixture()
    engine = Inputs(puts=tuple(_attempt(word, access) for word in history.split()))
    auth = access.auth()
    with closing(auth):
        try:
            if mode == "async":
                port = router_inputs.AsyncInputsPort(_ENGINE, auth, httpx.MockTransport(engine))
                result: object = asyncio.run(
                    router_inputs.put_input_async(port, "question", QUESTION)
                )
            else:
                sync_port = router_inputs.InputsPort(_ENGINE, auth, httpx.MockTransport(engine))
                result = router_inputs.put_input(sync_port, "question", QUESTION)
        except Exception as raised:  # noqa: BLE001 - the tests read what was raised
            result = raised
    return Put(result, engine.log, len(access.browser_urls))


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(
    ("history", "sends"),
    [("login ok", 2), ("503 login ok", 3)],
    ids=["login-then-receipt", "busy-login-then-receipt"],
)
def test_a_login_within_the_budget_sends_the_put_again_and_returns_its_receipt(
    mode: str, history: str, sends: int
) -> None:
    put = _put(history, mode)

    assert isinstance(put.result, router_inputs.Receipt)
    assert put.result.size_bytes == len(QUESTION)
    assert put.puts == [PUT_QUESTION] * sends
    assert put.logins == 1


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(
    ("history", "delays"),
    [
        ("login 503 503 ok", [0.25]),
        ("503 login 503 503 ok", [0.25]),
    ],
    ids=["login-then-busy", "busy-login-then-busy"],
)
def test_the_sends_after_a_login_are_what_is_left_of_three_and_the_last_decides(
    mode: str, history: str, delays: list[float], _delays: list[float]
) -> None:
    # INVARIANT: the third PUT is the last one; its 503 decides (O7), and the receipt the Engine
    # would have sent a fourth time is never asked for.
    put = _put(history, mode)

    assert isinstance(put.result, PlanningError)
    assert (put.result.code, put.result.status, put.result.permanent) == (
        "planning_failed",
        503,
        False,
    )
    assert put.puts == [PUT_QUESTION] * 3
    assert _delays == delays


@pytest.mark.parametrize("mode", MODES)
def test_a_loss_after_a_login_is_decided_on_the_third_send(mode: str, _delays: list[float]) -> None:
    put = _put("login loss loss loss", mode)

    assert isinstance(put.result, EngineUnavailableError)
    assert put.result.code == "engine_unreachable"
    assert put.puts == [PUT_QUESTION] * 3
    assert _delays == [0.25]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(
    "history",
    ["503 503 login ok", "503 503 login 503 503 503"],
    ids=["then-receipt", "then-busy"],
)
def test_a_challenge_on_the_third_send_is_the_last_answer(mode: str, history: str) -> None:
    # WHY: the login still runs (the auth repairs the session before it re-sends), but no PUT is
    # left, so nothing more reaches the Engine. The redirect maps as any non-receipt answer does:
    # not stored, and the same PUT gets the same redirect.
    put = _put(history, mode)

    assert isinstance(put.result, PlanningError)
    assert (put.result.status, put.result.permanent) == (302, True)
    assert put.puts == [PUT_QUESTION] * 3
    assert put.logins == 1


@pytest.mark.parametrize("mode", MODES)
def test_an_access_refusal_on_the_third_send_is_an_authentication_error(mode: str) -> None:
    put = _put("503 503 login401 ok", mode)

    assert isinstance(put.result, AuthenticationError)
    assert (put.result.status, put.result.permanent) == (401, True)
    assert put.puts == [PUT_QUESTION] * 3
    assert put.logins == 1
