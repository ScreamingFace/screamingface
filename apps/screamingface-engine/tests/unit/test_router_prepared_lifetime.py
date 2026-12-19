"""A prepared run's authority closes however the run ends, and its close never decides that end.

FEATURE: Router Recipe extension, Unit 6 prepared inputs (C2). The run's
authority is closed after its world, like the world's own teardown: a close failure is logged by
type and never replaces the run's failure, its stop, or a result it already completed.
STORY: as an Engine operator, a reader that fails while closing leaves the run's own outcome and
summary exactly as they were, and one warning naming only the error's type.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from contextlib import AsyncExitStack
from typing import Any

import pytest
from router_block_support import QUESTION, SCOPE, world
from router_support import ROUTER, fixed_definition, router_gateway
from routing_support import Gateway
from test_router_input_authority import _Authority
from test_router_prepared_executor import (
    _DEFINITION_REF,
    _body,
    _HeldAuthority,
    _prepared,
    _Run,
    _stored,
)
from test_router_prepared_run import _PLAN, _inline_only, _Opener

from screamingface_engine.operation_calls import capture_operation_calls
from screamingface_engine.request_scope import request_scope
from screamingface_engine.runner.executor import Url4Executor
from screamingface_engine.world.router_prepared_input import (
    INPUT_UNAVAILABLE,
    PreparedInputOutage,
)
from screamingface_engine.world.router_prepared_run import open_prepared_inputs
from url4.core.errors import ResolutionError
from url4.streaming.interfaces import ExecStep

_LOGGER = "screamingface_engine.world.router_prepared_run"
_SECRET = "close-boom-detail"


class _FailingClose(_Opener):
    """An authority context that closes, then raises ``error`` from its exit."""

    def __init__(self, authority: _Authority, error: BaseException) -> None:
        super().__init__(authority)
        self.error = error

    async def __aexit__(self, *exc: object) -> None:
        await super().__aexit__(*exc)
        raise self.error


async def _run(
    gateway: Gateway, expression: str, opener: _Opener, **executor: Any
) -> tuple[_Run, Url4Executor]:
    frames: list[ExecStep] = []
    error: BaseException | None = None
    async with world(gateway) as node:
        runner = Url4Executor(io=node, prepared_inputs=opener, **executor)
        with request_scope(SCOPE), capture_operation_calls():
            try:
                async for frame in runner.execute(expression):
                    frames.append(frame)
            except Exception as exc:  # noqa: BLE001 - the test reads whichever error ended the run
                error = exc
    return _Run(frames, error, runner.last_summary()), runner


def _warned(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == _LOGGER]


@pytest.mark.asyncio
async def test_a_close_failure_never_replaces_the_definition_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    authority = _stored()
    del authority.rows[authority.put(fixed_definition()).removeprefix("sha256:")]
    opener = _FailingClose(authority, PreparedInputOutage())

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        run, _ = await _run(router_gateway(), _prepared(_body(_DEFINITION_REF)), opener)

    # INVARIANT: the translated, permanent input failure ends the run, not the close.
    assert isinstance(run.error, ResolutionError)
    assert (run.error.code, run.error.permanent) == (INPUT_UNAVAILABLE, True)
    assert run.summary is not None and run.summary.error_code == INPUT_UNAVAILABLE
    assert (opener.entered, opener.exited) == (1, 1)
    assert _warned(caplog) == ["prepared input authority close failed error=PreparedInputOutage"]


@pytest.mark.asyncio
@pytest.mark.parametrize("intent", [None, _DEFINITION_REF], ids=["inline-d", "prepared-d"])
async def test_a_close_failure_after_the_result_is_logged_and_the_run_still_succeeds(
    caplog: pytest.LogCaptureFixture, intent: str | None
) -> None:
    opener = _FailingClose(_stored(), RuntimeError(_SECRET))
    body = _body() if intent is None else _body(intent)

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        run, _ = await _run(router_gateway(), _prepared(body), opener)

    assert run.document()["status"] == "answered"
    assert run.summary is not None and run.summary.outcome == "succeeded"
    assert (opener.entered, opener.exited) == (1, 1)
    # WHY the type alone: a reader's error text may name its transport or its sources.
    assert _warned(caplog) == ["prepared input authority close failed error=RuntimeError"]
    assert _SECRET not in caplog.text


@pytest.mark.asyncio
async def test_a_close_failure_never_replaces_the_run_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    opener = _FailingClose(_stored(), PreparedInputOutage())

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        run, _ = await _run(router_gateway(), _prepared(_body()), opener, result_cap=8, hard_cap=8)

    assert isinstance(run.error, ResolutionError)
    assert (run.error.code, run.error.permanent) == ("result_too_large", True)
    assert run.summary is not None and run.summary.error_code == "result_too_large"
    assert len(_warned(caplog)) == 1 and opener.exited == 1


@pytest.mark.asyncio
async def test_a_close_failure_never_replaces_the_stop(caplog: pytest.LogCaptureFixture) -> None:
    authority = _HeldAuthority(held="question")
    authority.put(fixed_definition())
    authority.rows[hashlib.sha256(QUESTION.encode()).hexdigest()] = QUESTION.encode()
    opener = _FailingClose(authority, RuntimeError(_SECRET))
    gateway = router_gateway()

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        async with world(gateway) as node:
            runner = Url4Executor(io=node, prepared_inputs=opener)

            async def consume() -> None:
                with request_scope(SCOPE), capture_operation_calls():
                    async for _ in runner.execute(_prepared(_body())):
                        pass

            task = asyncio.ensure_future(consume())
            await asyncio.wait_for(authority.reached.wait(), timeout=5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    summary = runner.last_summary()
    assert summary is not None and summary.outcome == "stopped"
    assert (opener.entered, opener.exited) == (1, 1)
    assert gateway.calls() == [] and authority.reads == []
    assert _warned(caplog) == ["prepared input authority close failed error=RuntimeError"]


def test_the_failing_close_double_raises_after_closing() -> None:
    # WHY: the cases above rely on the double closing before it raises.
    opener = _FailingClose(_stored(), RuntimeError(ROUTER))
    with pytest.raises(RuntimeError, match=ROUTER):
        asyncio.run(opener.__aexit__(None, None, None))
    assert opener.exited == 1


class _Closing:
    """An authority context whose exit re-raises the run's error, suppresses it, or stops."""

    def __init__(self, how: str) -> None:
        self.how, self.exited = how, 0

    def __call__(self) -> _Closing:
        return self

    async def __aenter__(self) -> _Authority:
        return _stored()

    async def __aexit__(self, kind: object, error: BaseException | None, trace: object) -> bool:
        self.exited += 1
        if self.how == "stop":
            raise asyncio.CancelledError
        if self.how == "reraise" and error is not None:
            raise error
        return self.how == "suppress"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("how", "error", "expected"),
    [
        pytest.param("reraise", ValueError(ROUTER), ValueError, id="reraises-the-runs-error"),
        pytest.param("suppress", ValueError(ROUTER), ValueError, id="asks-to-suppress-it"),
        pytest.param("stop", None, asyncio.CancelledError, id="stops-while-closing"),
    ],
)
async def test_the_close_never_suppresses_the_run_and_a_stop_while_closing_propagates(
    caplog: pytest.LogCaptureFixture,
    how: str,
    error: BaseException | None,
    expected: type[BaseException],
) -> None:
    opener = _Closing(how)

    async def run() -> None:
        async with AsyncExitStack() as stack:
            await open_prepared_inputs(stack, opener, _inline_only(), _PLAN)
            if error is not None:
                raise error

    with caplog.at_level(logging.WARNING, logger=_LOGGER), pytest.raises(expected) as caught:
        await run()

    # INVARIANT: the run's own error is never swallowed and never logged as a close
    # failure; a cancellation raised while closing is not an error the close may absorb.
    assert error is None or caught.value is error
    assert opener.exited == 1
    assert _warned(caplog) == []
