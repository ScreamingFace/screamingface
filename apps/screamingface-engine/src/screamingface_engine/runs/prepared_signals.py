"""The commit signals of prepared GETs' terminal decisions, heard by this App (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. A GET's winning terminal commit notifies `SIGNAL_CHANNEL`
in its own transaction (`prepared_terminal_rows.compare_and_set`), on whichever App committed it.
Every App listens on one connection of its pool and wakes the responses pending on that admission.

INVARIANT: a signal only wakes. A woken response reads the committed kind itself, so a forged,
late or repeated signal decides nothing.
INVARIANT: a lost signal costs at most the waiter's next poll. While no connection listens, after
each reconnect and at every failure, every waiter is woken to read again.
INVARIANT: the listening connection is the pool's own, given back with its listen removed when the
task ends; nothing else is sent on it.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Iterator
from typing import Final
from uuid import UUID

from asyncpg import InterfaceError, Pool
from asyncpg.pool import PoolConnectionProxy
from tortoise.backends.asyncpg.client import AsyncpgDBClient
from tortoise.connection import get_connections
from tortoise.context import TortoiseContext

from screamingface_engine.runs.db import CONNECTION, using
from screamingface_engine.runs.prepared_terminal_rows import SIGNAL_CHANNEL

_logger = logging.getLogger(__name__)

RETRY_S: Final = 1.0
"""How long a failed listen waits before it connects again."""
RELEASE_S: Final = 5.0
"""How long removing the listen, and then giving the connection back, may each take."""
LISTEN_CONNECTIONS: Final = 1
"""The connections of the store's pool that the listen holds for the App's life."""

_Heard = Callable[[object, int, str, object], None]
_Ended = Callable[[object], None]


class TerminalSignals:
    """Wakes this App's waiters on an admission when its terminal commits on any App."""

    def __init__(self, context: TortoiseContext, *, retry_s: float = RETRY_S) -> None:
        self._context = context
        self._retry_s = retry_s
        self._waiters: dict[UUID, set[asyncio.Event]] = {}

    @contextlib.contextmanager
    def waiting(self, admission_id: UUID, wake: asyncio.Event) -> Iterator[None]:
        """Set ``wake`` on each signal for ``admission_id`` while the block runs."""
        self._waiters.setdefault(admission_id, set()).add(wake)
        try:
            yield
        finally:
            waiters = self._waiters.get(admission_id, set())
            waiters.discard(wake)
            if not waiters:
                self._waiters.pop(admission_id, None)

    async def run(self) -> None:
        """Listen until cancelled, connecting again after every failure."""
        while True:
            try:
                await self._listen()
            except Exception as exc:
                # INVARIANT: the type only; a driver's text is not this log's to keep.
                _logger.warning("prepared terminal signals not heard (%s)", type(exc).__name__)
                # INVARIANT: a cancel is never turned into a retry, whatever error it met.
                if _cancelling():
                    raise asyncio.CancelledError from exc
            # WHY every waiter: a signal sent while nothing listened is lost.
            self._wake_all()
            await asyncio.sleep(self._retry_s)

    def deliver(self, payload: str) -> None:
        """Wake the waiters on the admission ``payload`` names; any other payload is ignored."""
        try:
            admission_id = UUID(payload)
        except ValueError:
            return
        for wake in self._waiters.get(admission_id, ()):
            wake.set()

    def _wake_all(self) -> None:
        for waiters in self._waiters.values():
            for wake in waiters:
                wake.set()

    def _heard(self, _connection: object, _pid: int, _channel: str, payload: object) -> None:
        self.deliver(str(payload))

    async def _listen(self) -> None:
        with using(self._context):
            client = get_connections().get(CONNECTION)
        if not isinstance(client, AsyncpgDBClient):
            raise TypeError("prepared terminal signals need the PostgreSQL store")
        # Opens the pool on first use, as a transaction does.
        await client.acquire_connection().ensure_connection()
        pool = client._pool
        if pool is None:
            raise RuntimeError("the store's pool is closed")
        connection = await pool.acquire()
        closed = asyncio.Event()

        def ended(_connection: object) -> None:
            closed.set()

        try:
            connection.add_termination_listener(ended)
            await connection.add_listener(SIGNAL_CHANNEL, self._heard)
            # WHY after the listen: a signal sent before it was lost to this App.
            self._wake_all()
            await closed.wait()
        finally:
            await _give_back(pool, connection, (self._heard, ended))


async def _give_back(
    pool: Pool, connection: PoolConnectionProxy, callbacks: tuple[_Heard, _Ended]
) -> None:
    """Give the listening connection back to its pool, its listen removed first.

    INVARIANT: raises nothing but a cancel: an error here would replace a cancel of the listen.
    """
    try:
        await _unlisten(connection, *callbacks)
    except Exception as exc:
        _logger.warning("prepared signal listen not removed (%s)", type(exc).__name__)
    finally:
        try:
            await pool.release(connection, timeout=RELEASE_S)
        except Exception as exc:
            _logger.warning("prepared signal connection not given back (%s)", type(exc).__name__)


async def _unlisten(connection: PoolConnectionProxy, heard: _Heard, ended: _Ended) -> None:
    """Remove this App's callbacks from a connection still open.

    WHY by hand: the pool's reset drops the listen but not the termination callback, and the driver
    warns of a connection given back with a listener left on it.
    WHY a released connection is skipped: one the server ended was taken back by the pool already,
    and it answers no call.
    """
    try:
        connection.remove_termination_listener(ended)
    except InterfaceError:
        return
    async with asyncio.timeout(RELEASE_S):
        await connection.remove_listener(SIGNAL_CHANNEL, heard)


def _cancelling() -> bool:
    task = asyncio.current_task()
    return task is not None and task.cancelling() > 0


__all__ = ["LISTEN_CONNECTIONS", "RELEASE_S", "RETRY_S", "TerminalSignals"]
