"""The PostgreSQL world the prepared Router input store tests share (C14, Unit 6).

WHY PostgreSQL only: migration 0005 creates the authority there and nothing on SQLite, and an
App that is not on PostgreSQL never opens the store.
WHY a raw asyncpg connection beside the store: the tests read and set the authority's rows
directly, so a check never depends on the code under test.
"""

from __future__ import annotations

import asyncio
import hashlib
import itertools
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
import pytest_asyncio
import run_registry_support
from run_registry_support import PG_ENABLED
from tortoise.backends.base.executor import EXECUTOR_CACHE

from screamingface_engine.runs import db
from screamingface_engine.runs.prepared_input_quota import QuotaLimits
from screamingface_engine.runs.prepared_inputs import PreparedInputStore

SCHEMA = "c14_g4_candidate_v2"
ALICE = "alice@example.com"
BOB = "bob@example.com"
QUESTION_CAP = 16_384

POSTGRES = [
    pytest.mark.asyncio,
    pytest.mark.needs_postgres,
    pytest.mark.skipif(not PG_ENABLED, reason="URL4_CLOUD_TEST_PG=1 not set"),
]


def on_postgres[F: Callable[..., Any]](test: F) -> F:
    """`POSTGRES` for one test in a module whose other tests need no database."""
    for mark in POSTGRES:
        test = mark(test)
    return test


def digest(data: bytes) -> str:
    """The bare 64-hex SHA-256 the PUT path names."""
    return hashlib.sha256(data).hexdigest()


def ids_on(*shards: int) -> Callable[[], UUID]:
    """New generation ids whose quota shards (``id.int % 16``) follow ``shards``, then cycle."""
    wanted: Iterator[int] = itertools.cycle(shards)

    def new_id() -> UUID:
        shard = next(wanted)
        while True:
            candidate = uuid4()
            if candidate.int % 16 == shard:
                return candidate

    return new_id


def body(data: bytes) -> Callable[[], Awaitable[bytes]]:
    async def read() -> bytes:
        return data

    return read


def no_body() -> Callable[[], Awaitable[bytes]]:
    async def read() -> bytes:
        raise AssertionError("the store read a body it must not read")

    return read


class Gate:
    """A body reader that waits: ``reading`` is set once it is called, then ``go`` lets it end."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.reading = asyncio.Event()
        self.go = asyncio.Event()

    async def read(self) -> bytes:
        self.reading.set()
        await self.go.wait()
        return self.data


@dataclass
class World:
    url: str
    conn: asyncpg.Connection
    context: Any

    def store(
        self, limits: QuotaLimits | None = None, new_id: Callable[[], UUID] = uuid4
    ) -> PreparedInputStore:
        return PreparedInputStore(
            context=self.context, limits=limits or QuotaLimits(), new_id=new_id
        )

    async def generations(self) -> list[asyncpg.Record]:
        return await self.conn.fetch(
            f"SELECT * FROM {SCHEMA}.generations ORDER BY generation_no, staged_at"
        )

    async def usage(self, scope: str = "principal", subject: str = ALICE) -> dict[str, int]:
        """A scope's counters summed over its 16 shard rows."""
        row = await self.conn.fetchrow(
            "SELECT "
            + ", ".join(
                f"coalesce(sum({bucket}_{measure}), 0)::bigint AS {bucket}_{measure}"
                for bucket in ("staged", "committed", "held", "expired")
                for measure in ("objects", "bytes")
            )
            + f" FROM {SCHEMA}.quota_shards WHERE scope = $1 AND subject = $2",
            scope,
            subject,
        )
        assert row is not None
        return dict(row)

    async def db_now(self) -> Any:
        return await self.conn.fetchval("SELECT clock_timestamp()")


@pytest_asyncio.fixture
async def world(postgres_server: str) -> AsyncIterator[World]:
    await run_registry_support._fresh_postgres(postgres_server)
    EXECUTOR_CACHE.clear()
    await db.migrate(postgres_server)
    context = await db.open_context(postgres_server)
    conn = await asyncpg.connect(postgres_server)
    try:
        yield World(postgres_server, conn, context)
    finally:
        await conn.close()
        await context.close_connections()


__all__ = [
    "ALICE",
    "BOB",
    "POSTGRES",
    "QUESTION_CAP",
    "SCHEMA",
    "Gate",
    "World",
    "body",
    "digest",
    "ids_on",
    "no_body",
    "on_postgres",
    "world",
]
