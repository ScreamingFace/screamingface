from __future__ import annotations

import asyncio
import json
import os
import platform
import subprocess
import time
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import asyncpg
import pytest
import pytest_asyncio
from x4_claim_fence import PostgresClaimFence
from x4_journal import FsyncJsonlJournal
from x4_models import (
    AcceptanceReceipt,
    AcceptanceRequest,
    AcceptedInput,
    DatabaseBackup,
    DatabaseRestore,
    PrepareRequest,
)
from x4_protocol import CapabilityBase, PreparedKind
from x4_repository import X4Repository, close_pool_bounded
from x4_schema import create_schema

from screamingface_engine.runs.db import migrate

EXACT_IMAGE = (
    "postgres:16-alpine@sha256:f2f98726820d0342055351c6e9d36e705f5bfffb3dd53ff556325114b08afb6d"
)
INDEX_DIGEST = "sha256:f2f98726820d0342055351c6e9d36e705f5bfffb3dd53ff556325114b08afb6d"
PLATFORM_DIGESTS = {
    "amd64": "sha256:9d9e487c1bd6413c52ccb3c02f46c8e37fa1e1d1a32a84519eb4e68d0ad1da30",
    "arm64": "sha256:ddc1c45d23db7f0702f5a2727e28f24cbb75746f625c8c5083a190e50cf01740",
}
X4_ENABLED = os.environ.get("URL4_CLOUD_TEST_PG") == "1" and os.environ.get("URL4_CLOUD_X4") == "1"


@dataclass(frozen=True, slots=True)
class ImageEvidence:
    requested: str
    index_digest: str
    platform: str
    platform_digest: str


@dataclass(frozen=True, slots=True)
class PostgresServer:
    dsn: str
    image: ImageEvidence
    container_id: str
    username: str
    dbname: str


@dataclass(slots=True)
class X4Database:
    dsn: str
    pool: asyncpg.Pool
    image: ImageEvidence
    server_version: str
    server_version_num: int
    container_id: str
    username: str
    dbname: str

    async def backup_full_database(self) -> DatabaseBackup:
        started = time.perf_counter()
        result = await asyncio.to_thread(
            subprocess.run,
            [
                "docker",
                "exec",
                self.container_id,
                "pg_dump",
                "-Fc",
                "-U",
                self.username,
                "-d",
                self.dbname,
            ],
            capture_output=True,
            check=True,
            timeout=120,
        )
        if not result.stdout:
            raise RuntimeError("full database backup was empty")
        return DatabaseBackup(
            "full-database-pg-dump", result.stdout, (time.perf_counter() - started) * 1000
        )

    async def restore_full_database(self, backup: DatabaseBackup) -> DatabaseRestore:
        await close_pool_bounded(self.pool)
        started = time.perf_counter()
        for command in (
            ["dropdb", "--force", "-U", self.username, self.dbname],
            ["createdb", "-U", self.username, "-O", self.username, self.dbname],
        ):
            await asyncio.to_thread(
                subprocess.run,
                ["docker", "exec", self.container_id, *command],
                capture_output=True,
                check=True,
                timeout=120,
            )
        await asyncio.to_thread(
            subprocess.run,
            [
                "docker",
                "exec",
                "-i",
                self.container_id,
                "pg_restore",
                "--exit-on-error",
                "--no-owner",
                "--no-privileges",
                "-U",
                self.username,
                "-d",
                self.dbname,
            ],
            input=backup.data,
            capture_output=True,
            check=True,
            timeout=120,
        )
        pool = await asyncpg.create_pool(self.dsn, min_size=1, max_size=20)
        assert pool is not None
        self.pool = pool
        return DatabaseRestore("full-database-pg-restore", (time.perf_counter() - started) * 1000)


@dataclass(slots=True)
class X4Case:
    pool: asyncpg.Pool
    repo: X4Repository
    fence: PostgresClaimFence
    journal: FsyncJsonlJournal
    capability: CapabilityBase
    acceptance: AcceptanceReceipt


def _platform_name(architecture: str) -> str:
    value = architecture.lower()
    if value in {"aarch64", "arm64"}:
        return "arm64"
    if value in {"x86_64", "amd64"}:
        return "amd64"
    raise AssertionError(f"unsupported Docker architecture {architecture}")


@pytest.fixture(scope="session")
def x4_postgres() -> Iterator[PostgresServer]:
    if not X4_ENABLED:
        pytest.skip("X4 qualification requires both opt-in flags")
    # INVARIANT: collection cannot import testcontainers or contact Docker.
    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer(EXACT_IMAGE, driver=None) as server:
        wrapped = server.get_wrapped_container()
        image = wrapped.image
        assert image is not None
        image.reload()
        attrs: dict[str, Any] = image.attrs
        repo_digests = attrs.get("RepoDigests", [])
        assert any(str(item).endswith(f"@{INDEX_DIGEST}") for item in repo_digests)
        architecture = _platform_name(str(attrs.get("Architecture", platform.machine())))
        manifest = subprocess.run(
            ["docker", "buildx", "imagetools", "inspect", EXACT_IMAGE, "--raw"],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
        index = json.loads(manifest.stdout)
        resolved = next(
            item["digest"]
            for item in index["manifests"]
            if item["platform"].get("os") == "linux"
            and item["platform"].get("architecture") == architecture
        )
        assert resolved == PLATFORM_DIGESTS[architecture]
        assert wrapped.id is not None
        evidence = ImageEvidence(EXACT_IMAGE, INDEX_DIGEST, architecture, resolved)
        yield PostgresServer(
            server.get_connection_url(driver=None),
            evidence,
            wrapped.id,
            server.username,
            server.dbname,
        )


async def _reset_public(dsn: str) -> None:
    conn = await asyncpg.connect(dsn)
    try:
        async with conn.transaction():
            await conn.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
            assert await conn.fetchval("SHOW transaction_isolation") == "serializable"
            await conn.execute(
                "DROP SCHEMA IF EXISTS c14_x4 CASCADE; "
                "DROP SCHEMA public CASCADE; CREATE SCHEMA public"
            )
    finally:
        await conn.close()


async def _schema_and_seed(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        connection = cast(asyncpg.Connection, conn)
        async with connection.transaction():
            await connection.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
            assert await connection.fetchval("SHOW transaction_isolation") == "serializable"
            await create_schema(connection)
            now = await connection.fetchval("SELECT clock_timestamp()")
            await connection.execute(
                "INSERT INTO public.runs(id,owner,client_key,benchmark,case_count,client_version,"
                "canceled,created_at,last_activity_at,detached) "
                "VALUES('run_x4_seed','seed-owner','x4-seed','seed',1,'x4',false,$1,$1,false)",
                now,
            )
            await connection.execute(
                "INSERT INTO public.run_candidates(run_id,index,name,state,stop_owed) "
                "VALUES('run_x4_seed',0,'seed-candidate','pending',false)"
            )


@pytest_asyncio.fixture
async def x4_db(x4_postgres: PostgresServer) -> AsyncIterator[X4Database]:
    dsn, image = x4_postgres.dsn, x4_postgres.image
    await _reset_public(dsn)
    await migrate(dsn)
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=20)
    assert pool is not None
    await _schema_and_seed(pool)
    server_version_num = int(await pool.fetchval("SHOW server_version_num"))
    server_version = await pool.fetchval("SELECT version()")
    assert server_version_num == 160016
    assert "PostgreSQL 16.16" in server_version
    database = X4Database(
        dsn,
        pool,
        image,
        server_version,
        server_version_num,
        x4_postgres.container_id,
        x4_postgres.username,
        x4_postgres.dbname,
    )
    try:
        yield database
    finally:
        await close_pool_bounded(database.pool)


@pytest_asyncio.fixture
async def x4_repo(x4_db: X4Database) -> X4Repository:
    repo = X4Repository(x4_db.pool)
    await repo.discover_constraints()
    await repo.configure_quotas(["principal-a", "principal-b"])
    return repo


@pytest.fixture
def x4_journal(tmp_path: Path) -> FsyncJsonlJournal:
    return FsyncJsonlJournal(tmp_path / "outside-pgdata" / "x4-journal.jsonl")


@pytest_asyncio.fixture
async def x4_case(x4_repo: X4Repository, x4_journal: FsyncJsonlJournal) -> X4Case:
    first = await x4_repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"definition-a")
    )
    second = await x4_repo.prepare(
        PrepareRequest("principal-a", PreparedKind.DEFINITION, b"definition-b")
    )
    request = AcceptanceRequest(
        "run_x4_claim",
        "claim-owner",
        "claim-client-key",
        "claim-contract",
        "candidate",
        (
            AcceptedInput.from_receipt("router-a", first),
            AcceptedInput.from_receipt("router-b", second),
        ),
    )
    acceptance = await x4_repo.accept(request)
    state = await x4_repo.pool.fetchrow("SELECT key_id FROM c14_x4.authority_state")
    keys = {state["key_id"]: b"x4-qualification-key-material"}
    fence = PostgresClaimFence(x4_repo, x4_journal, keys)
    capability = await fence.capability(acceptance.run_id, 0)
    return X4Case(x4_repo.pool, x4_repo, fence, x4_journal, capability, acceptance)
