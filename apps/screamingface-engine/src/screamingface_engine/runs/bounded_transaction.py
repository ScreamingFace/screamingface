"""One transaction in bounded time on the Runs database, its pooled connection always given back.

FEATURE: first-class Runs (OME-1785) and Unit 6 prepared Router inputs (C14). Every transaction of
the Run store and of the prepared input store runs through here.

INVARIANT: a transaction, its pool wait included, ends within ``within_s``; giving its connection
back to the pool, a ROLLBACK included, takes at most ``cleanup_s`` more. No path keeps a connection
out of the pool or leaves a transaction open on one, a cancel included.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Final, cast

import asyncpg
from asyncpg.pool import PoolConnectionProxy
from tortoise.backends.asyncpg.client import AsyncpgDBClient, TransactionWrapper
from tortoise.backends.base.client import BaseDBAsyncClient
from tortoise.connection import get_connections
from tortoise.transactions import in_transaction

from screamingface_engine.runs.db import CONNECTION, UNAVAILABLE_ERRORS

logger = logging.getLogger(__name__)

CLEANUP_S: Final = 5.0
"""The bound on giving a connection back, its ROLLBACK included. Past it the connection is closed
instead, and the server ends the transaction with it."""


async def bounded_transaction[T](
    work: Callable[[BaseDBAsyncClient], Awaitable[T]],
    *,
    within_s: float,
    cleanup_s: float = CLEANUP_S,
    name: str,
) -> T:
    """Run ``work`` in one transaction of the current Tortoise context. ``name`` is what a log
    line calls it.

    INVARIANT: ``work`` does every query on the connection it is given: another one would check a
    second connection out of the pool.

    Raises:
        TimeoutError: it did not end within ``within_s``: it rolled back, or its commit went
            unacknowledged.
    """
    client = get_connections().get(CONNECTION)
    if isinstance(client, AsyncpgDBClient):
        return await _on_postgres(client, work, within_s, cleanup_s, name)
    # SQLite: one connection, which no pool can lose.
    async with asyncio.timeout(within_s), in_transaction(CONNECTION) as conn:
        return await work(conn)


async def _on_postgres[T](
    client: AsyncpgDBClient,
    work: Callable[[BaseDBAsyncClient], Awaitable[T]],
    within_s: float,
    cleanup_s: float,
    name: str,
) -> T:
    """WHY not Tortoise's `in_transaction`: it checks a connection out, then BEGINs, with no
    cleanup between the two, so a deadline inside BEGIN keeps that connection out of the pool for
    good; and its ROLLBACK and its pool release have no bound. This takes the same steps on the
    same Tortoise transaction wrapper, and gives the connection back itself.
    WHY no context variable: the wrapper is passed to ``work``, never made the task's current
    connection, so a later transaction in the same request cannot nest in this one. Tortoise's own
    does set it, before BEGIN, and clears it only after the pool's release: a connection lost in
    either stays the current one of a task that lives on, and each later query there fails.
    """
    deadline = asyncio.get_running_loop().time() + within_s
    async with asyncio.timeout_at(deadline):
        # Opens the pool on first use, as `in_transaction` does.
        await client.acquire_connection().ensure_connection()
        pool = client._pool
        assert pool is not None
        connection = await pool.acquire()
    transaction = TransactionWrapper(client)
    # WHY a cast: the pool's proxy forwards every connection method, and Tortoise's own pooled
    # transaction keeps the same proxy here.
    transaction._connection = cast(asyncpg.Connection, connection)
    committed = False
    try:
        async with asyncio.timeout_at(deadline):
            await transaction.begin()
            result = await work(transaction)
            await transaction.commit()
        committed = True
    finally:
        await _give_back(pool, connection, None if committed else transaction, cleanup_s, name)
    return result


async def _give_back(
    pool: asyncpg.Pool,
    connection: PoolConnectionProxy,
    open_transaction: TransactionWrapper | None,
    cleanup_s: float,
    name: str,
) -> None:
    """Give ``connection`` back to ``pool`` within ``cleanup_s``, rolling ``open_transaction`` back.

    INVARIANT: the pool gets its connection back on every path. Past the bound, asyncpg closes
    the connection instead of waiting, and the server then ends its transaction and its locks.
    INVARIANT: an unavailable store here never replaces the work's outcome: after a commit the
    answer is still the commit's. It is logged by its type only.
    """
    end_by = asyncio.get_running_loop().time() + cleanup_s
    try:
        if open_transaction is not None:
            async with asyncio.timeout_at(end_by):
                await open_transaction.rollback()
    except UNAVAILABLE_ERRORS as exc:
        logger.warning("a %s transaction did not roll back (%s)", name, type(exc).__name__)
    finally:
        try:
            # A budget of zero still returns at once: the connection is closed, not reused.
            budget = max(end_by - asyncio.get_running_loop().time(), 0.0)
            await pool.release(connection, timeout=budget)
        except UNAVAILABLE_ERRORS as exc:
            logger.warning(
                "a %s connection was closed, not given back (%s)", name, type(exc).__name__
            )


__all__ = ["CLEANUP_S", "bounded_transaction"]
