"""When the prepared Router input sweep runs, and what a failed pass does (C14).

FEATURE: Unit 6 prepared Router inputs. The pass itself is pinned on PostgreSQL by
`test_prepared_input_sweep.py`; this drives only the loop around it.
INVARIANT: one failed pass never ends the loop, and its log names the error's type only: a
driver's text could carry an owner or a digest.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

import pytest
from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.runs.prepared_input_sweep import PASS_INTERVAL_S, PreparedInputSweeper

pytestmark = pytest.mark.asyncio


class _Down:
    """A store whose every sweep transaction fails, counting them."""

    def __init__(self) -> None:
        self.calls = 0

    async def transact[T](self, work: Callable[[BaseDBAsyncClient], Awaitable[T]]) -> T:
        self.calls += 1
        raise ConnectionError("database down for alice@example.com")


async def test_a_failed_pass_is_logged_by_type_and_the_cadence_kept(
    caplog: pytest.LogCaptureFixture,
) -> None:
    down = _Down()
    sweeper = PreparedInputSweeper(down)

    with caplog.at_level(logging.WARNING):
        task = asyncio.create_task(sweeper.run(interval_s=0.01))
        while down.calls < 3:
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert "prepared input sweep failed (ConnectionError)" in caplog.text
    assert "alice@example.com" not in caplog.text


def test_a_pass_sleeps_900_s_after_it_ends() -> None:
    assert PASS_INTERVAL_S == 900.0
