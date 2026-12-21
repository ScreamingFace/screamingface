"""The commit signals of prepared GETs' terminal decisions, over PostgreSQL (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. A GET's winning terminal commit notifies in its own
transaction; every App listens on one connection of its pool and wakes the responses pending on
that admission.
INVARIANT: a signal only wakes, and only that admission's waiters; a payload that names no
admission wakes nothing and the listen goes on.
INVARIANT: after the listen begins, and after a lost connection, every waiter is woken to read
again; a cancelled listen gives its connection back with no listen left on it, and a cancel is
never turned into a retry.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from typing import cast
from uuid import UUID, uuid4

import pytest
from asyncpg.exceptions import InterfaceWarning
from orm_cache_support import orm_cache_cleared
from prepared_input_support import World, on_postgres, world
from run_registry_support import postgres_server
from test_prepared_get_terminal import _target, _terminals
from tortoise.context import TortoiseContext

from screamingface_engine.runs.prepared_signals import TerminalSignals
from screamingface_engine.runs.prepared_terminal_rows import SIGNAL_CHANNEL

__all__ = ["orm_cache_cleared", "postgres_server", "world"]

NO_CONTEXT = cast(TortoiseContext, object())
SIGNALS_LOGGER = "screamingface_engine.runs.prepared_signals"

QUIET_S = 0.2
LISTENING = "SELECT pid FROM pg_stat_activity WHERE pid <> pg_backend_pid() AND query LIKE $1"
LISTEN_QUERY = f'LISTEN "{SIGNAL_CHANNEL}"%'


@contextlib.asynccontextmanager
async def _listening(signals: TerminalSignals) -> AsyncIterator[asyncio.Task[None]]:
    """``signals`` listening: entered once its first wake of every waiter was seen."""
    first = asyncio.Event()
    with signals.waiting(uuid4(), first):
        task = asyncio.create_task(signals.run())
        try:
            async with asyncio.timeout(10):
                await first.wait()
            yield task
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


async def _notify(world: World, payload: str) -> None:
    await world.conn.execute("SELECT pg_notify($1, $2)", SIGNAL_CHANNEL, payload)


async def _woken(wake: asyncio.Event) -> bool:
    try:
        async with asyncio.timeout(5):
            await wake.wait()
    except TimeoutError:
        return False
    return True


async def _quiet(wake: asyncio.Event) -> bool:
    await asyncio.sleep(QUIET_S)
    return not wake.is_set()


@on_postgres
async def test_a_terminal_commit_on_another_connection_wakes_its_admissions_waiters(
    world: World,
) -> None:
    slot = await _target(world)
    signals = TerminalSignals(world.context)
    mine, other = asyncio.Event(), asyncio.Event()
    with signals.waiting(slot.admission_id, mine), signals.waiting(uuid4(), other):
        async with _listening(signals):
            mine.clear()
            other.clear()

            committed = await _terminals(world).commit(slot.admission_id, "stopped")

            assert committed is not None and committed.won
            assert await _woken(mine)
            assert await _quiet(other)


@on_postgres
async def test_a_commit_that_finds_a_terminal_standing_signals_nothing(
    world: World,
) -> None:
    slot = await _target(world)
    terminals = _terminals(world)
    assert (await terminals.commit(slot.admission_id, "failed")) is not None
    signals = TerminalSignals(world.context)
    wake = asyncio.Event()
    with signals.waiting(slot.admission_id, wake):
        async with _listening(signals):
            wake.clear()

            again = await terminals.commit(slot.admission_id, "stopped")

            assert again is not None and not again.won and again.kind == "failed"
            assert await _quiet(wake)


@on_postgres
async def test_a_payload_that_names_no_admission_wakes_nothing_and_the_listen_goes_on(
    world: World,
) -> None:
    signals = TerminalSignals(world.context)
    admission = uuid4()
    wake = asyncio.Event()
    with signals.waiting(admission, wake):
        async with _listening(signals) as task:
            wake.clear()
            await _notify(world, "not-an-admission")
            await _notify(world, str(uuid4()))

            assert await _quiet(wake)
            assert not task.done()
            await _notify(world, str(admission))
            assert await _woken(wake)


@on_postgres
async def test_a_lost_connection_wakes_every_waiter_and_the_listen_comes_back(
    world: World, caplog: pytest.LogCaptureFixture, recwarn: pytest.WarningsRecorder
) -> None:
    caplog.set_level(logging.WARNING, logger=SIGNALS_LOGGER)
    signals = TerminalSignals(world.context, retry_s=0.05)
    admission = uuid4()
    wake = asyncio.Event()
    with signals.waiting(admission, wake):
        async with _listening(signals):
            (pid,) = [row["pid"] for row in await world.conn.fetch(LISTENING, LISTEN_QUERY)]
            wake.clear()

            assert await world.conn.fetchval("SELECT pg_terminate_backend($1)", pid)

            assert await _woken(wake)
            async with asyncio.timeout(10):
                while not await _new_listener(world, pid):
                    await asyncio.sleep(0.05)
            wake.clear()
            await _notify(world, str(admission))
            assert await _woken(wake)

    # WHY none: a connection the server ended is the pool's again, and giving it back is no error.
    assert [record for record in caplog.records if record.name == SIGNALS_LOGGER] == []
    assert _released_listening(recwarn) == []


async def _new_listener(world: World, gone: int) -> bool:
    pids = {row["pid"] for row in await world.conn.fetch(LISTENING, LISTEN_QUERY)}
    return bool(pids - {gone})


@on_postgres
async def test_a_cancelled_listen_gives_back_its_connection_with_no_listen_left(
    world: World, recwarn: pytest.WarningsRecorder
) -> None:
    signals = TerminalSignals(world.context)
    admission = uuid4()
    wake = asyncio.Event()
    with signals.waiting(admission, wake):
        async with _listening(signals):
            assert len(await world.conn.fetch(LISTENING, LISTEN_QUERY)) == 1
        wake.clear()

        assert await world.conn.fetch(LISTENING, LISTEN_QUERY) == []
        await _notify(world, str(admission))
        assert await _quiet(wake)
    assert _released_listening(recwarn) == []


def _released_listening(recwarn: pytest.WarningsRecorder) -> list[str]:
    """The driver's warnings of a connection given back to its pool with a listener left on it."""
    return [str(seen.message) for seen in recwarn if issubclass(seen.category, InterfaceWarning)]


@pytest.mark.parametrize("payload", ["", "  ", "00000000-0000-0000-0000-00000000000g"])
def test_deliver_ignores_any_payload_that_is_no_admission(payload: str) -> None:
    signals = TerminalSignals(NO_CONTEXT)
    wake = asyncio.Event()
    with signals.waiting(UUID(int=0), wake):
        signals.deliver(payload)

    assert not wake.is_set()


class _FailingCleanup(TerminalSignals):
    """A first listen whose cleanup fails on the way out of a cancel; any later one ends at once."""

    def __init__(self) -> None:
        super().__init__(NO_CONTEXT, retry_s=0.01)
        self.listens = 0

    async def _listen(self) -> None:
        self.listens += 1
        if self.listens > 1:
            return
        try:
            await asyncio.Event().wait()
        finally:
            raise RuntimeError("the connection answers no call")


@pytest.mark.asyncio
async def test_a_cancel_that_meets_a_failing_cleanup_still_ends_the_listen() -> None:
    signals = _FailingCleanup()
    task = asyncio.create_task(signals.run())
    await asyncio.sleep(0.05)

    task.cancel()
    await asyncio.wait({task}, timeout=2)

    assert task.cancelled()
    assert signals.listens == 1
