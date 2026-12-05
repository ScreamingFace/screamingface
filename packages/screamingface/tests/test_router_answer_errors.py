"""How the inline sf.Router GET reports a failure inside the SDK error hierarchy (C13).

FEATURE: the inline Router entry (C13, Unit 6). STORY: as a researcher, a Router that failed tells
me where and why and whether it may have billed; a call whose answer could not be read tells me
that asking again would run it again; a call that never reached the Engine is safe to retry.

INVARIANT (C13): a `failed` envelope is `RouterExecutionError` with the envelope's own phase, code
and billing; a completed call whose result cannot be read or decoded is `RouterResultError`, never
retryable and never sent again. This entry registers no Run: both errors carry `run_id=None`.
A terminal run failure without an envelope keeps the Engine's code, and is never retryable.
"""

from __future__ import annotations

import httpx
import pytest
from _inline_router_fixtures import MINT, ROOT, Root, ask, problem
from _router_capability_fixtures import CAPABILITIES, router
from _router_envelopes import decision, envelope, failed, failure, generate_failed

from screamingface.errors import (
    AuthenticationError,
    EngineUnavailableError,
    ExecutionError,
    PlanningError,
    RouterExecutionError,
    RouterResultError,
    ScreamingFaceError,
)


@pytest.mark.parametrize(
    ("record", "phase", "code", "billed"),
    [
        (generate_failed(), "generate", "aigateway_http_503", True),
        (failed("admit", "routing_profile_mismatch"), "admit", "routing_profile_mismatch", False),
    ],
    ids=["generate-billed", "admit-unbilled"],
)
def test_a_failed_envelope_is_the_router_execution_error_with_its_own_billing(
    record: dict[str, object], phase: str, code: str, billed: bool
) -> None:
    body = envelope(record, fail=failure(phase, code, billed))
    engine = Root((), httpx.Response(200, text=body))

    raised = ask(engine, router())

    assert type(raised) is RouterExecutionError
    assert (raised.phase, raised.code, raised.may_have_billed) == (phase, code, billed)
    assert raised.run_id is None
    assert "None" not in raised.message
    assert engine.log == [CAPABILITIES, MINT, ROOT]


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        envelope(decision(), "answer", status="abstained").encode(),
        b"",
    ],
    ids=["not-json", "status-disagrees", "empty"],
)
def test_a_result_that_fails_strict_decoding_is_a_result_error_and_never_runs_again(
    body: bytes,
) -> None:
    engine = Root((), httpx.Response(200, content=body))

    raised = ask(engine, router())

    assert type(raised) is RouterResultError
    assert raised.code == "engine_contract_error"
    assert (raised.run_id, raised.may_have_billed, raised.retryable) == (None, True, False)
    assert engine.log == [CAPABILITIES, MINT, ROOT]


def test_a_spilled_result_the_root_cannot_serve_is_a_result_error() -> None:
    lost = problem(404, title="Result artifact unavailable", detail="already fetched or swept")
    engine = Root((), lost)

    raised = ask(engine, router())

    assert type(raised) is RouterResultError
    assert (raised.code, raised.status, raised.run_id) == ("result_unavailable", 404, None)
    assert raised.retryable is False
    assert engine.log == [CAPABILITIES, MINT, ROOT]


@pytest.mark.parametrize(
    ("status", "code", "permanent"),
    [
        (502, "aigateway_unavailable", False),
        (504, "deadline_exceeded", True),
        (409, None, True),
    ],
    ids=["failed", "timed-out", "stopped"],
)
def test_a_terminal_run_failure_without_an_envelope_keeps_its_code_and_is_never_retryable(
    status: int, code: str | None, permanent: bool
) -> None:
    fields: dict[str, object] = {"detail": "the run failed", "trace_id": "a" * 32}
    if code is not None:
        fields["code"] = code
    engine = Root((), problem(status, permanent=permanent, **fields))

    raised = ask(engine, router())

    # WHY the class default when the problem names no code: an SDK error always has one.
    # WHY never retryable: the GET was sent and the run may have billed; the Engine's own
    # permanence stays in the details.
    assert type(raised) is ExecutionError
    expected = code or "execution_failed"
    assert (raised.code, raised.status, raised.permanent) == (expected, status, True)
    assert isinstance(raised.details, dict)
    assert raised.details["permanent"] is permanent
    assert raised.trace_id == "a" * 32
    assert engine.log == [CAPABILITIES, MINT, ROOT]


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (problem(414, code="uri_too_long", permanent=True), "uri_too_long"),
        (
            problem(400, detail="the url4 expression query parameter `q` is required"),
            "planning_failed",
        ),
    ],
    ids=["414", "400"],
)
def test_a_root_refusal_before_execution_is_a_planning_error(
    answer: httpx.Response, code: str
) -> None:
    engine = Root((), answer)

    raised = ask(engine, router())

    assert type(raised) is PlanningError
    assert (raised.code, raised.status, raised.permanent) == (code, answer.status_code, True)


@pytest.mark.parametrize("status", [401, 403])
def test_an_authentication_refusal_keeps_its_class(status: int) -> None:
    engine = Root((), problem(status, detail="capability refused"))

    raised = ask(engine, router())

    assert type(raised) is AuthenticationError
    assert raised.status == status
    assert engine.log == [CAPABILITIES, MINT, ROOT]


@pytest.mark.parametrize(
    "lost", [httpx.ConnectError("down"), httpx.ConnectTimeout("slow"), httpx.PoolTimeout("full")]
)
def test_a_get_that_never_left_the_client_is_safe_to_retry(lost: Exception) -> None:
    engine = Root((), lost)

    raised = ask(engine, router())

    # WHY retryable: a connect-phase failure proves the root never received the call.
    assert type(raised) is EngineUnavailableError
    assert raised.retryable is True
    assert engine.log == [CAPABILITIES, MINT, ROOT]


def test_a_capability_mint_failure_stops_before_the_root() -> None:
    engine = Root(token=httpx.ConnectError("down"))

    raised = ask(engine, router())

    assert type(raised) is EngineUnavailableError
    assert engine.log == [CAPABILITIES, MINT]


def test_an_answer_past_the_read_limit_is_a_result_error() -> None:
    engine = Root((), httpx.Response(200, content=b"x" * (8 * 1024 * 1024 + 1)))

    raised = ask(engine, router())

    # WHY a result error: the run finished and billed; only its answer is unusable.
    assert type(raised) is RouterResultError
    assert (raised.code, raised.run_id, raised.retryable) == ("result_too_large", None, False)
    assert engine.log == [CAPABILITIES, MINT, ROOT]


@pytest.mark.parametrize(
    ("answer", "kind"),
    [
        (httpx.Response(404, text="<html>not found</html>"), ExecutionError),
        (
            httpx.Response(400, text="{", headers={"content-type": "application/problem+json"}),
            PlanningError,
        ),
    ],
    ids=["plain-404", "unreadable-problem"],
)
def test_a_client_error_that_is_not_an_engine_problem_keeps_its_status(
    answer: httpx.Response, kind: type[Exception]
) -> None:
    engine = Root((), answer)

    raised = ask(engine, router())

    assert type(raised) is kind
    assert isinstance(raised, ScreamingFaceError)
    assert (raised.status, raised.permanent) == (answer.status_code, True)
    assert engine.log == [CAPABILITIES, MINT, ROOT]
