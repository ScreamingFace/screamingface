"""FEATURE: pytest plugin wiring `c14_x5` M2/MA-1 tests to one session `x4_postgres` fixture."""

from __future__ import annotations

import asyncio
import importlib
import os
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
import pytest_asyncio
from x5_child import NaiveFence
from x5_fence_protocol import WorldFactory, assert_durable_terminals
from x5_oracles import ManualClock
from x5_pg_bootstrap import bootstrap_generalized_schema
from x5_pg_fence import NaivePgFence, PostgresGeneralizedFence
from x5_worker import DEFAULT_CLAIMS_MAX_AGE_S, NOW, Outcomes, RunStream, World, world

from screamingface_engine.adapters.memory import InMemoryTopicClaims

_X4_DIR = str(Path(__file__).resolve().parent.parent / "c14_x4")
if _X4_DIR not in sys.path:
    sys.path.insert(0, _X4_DIR)
x4_postgres = importlib.import_module("x4_world").x4_postgres
PG_PREREQS = "guarded MA-1 launch: MA1_OBSERVER_ACTIVE=1, URL4_CLOUD_TEST_PG=1, URL4_CLOUD_X4=1"


@dataclass(slots=True)
class _PgState:
    dsn: str
    container_id: str
    inc: UUID
    ready: bool = False
    err: BaseException | None = None

    async def ensure(self) -> None:
        if self.err is not None:
            raise RuntimeError("session PG bootstrap failed") from self.err
        if not self.ready:
            try:
                await bootstrap_generalized_schema(
                    self.dsn, incarnation=self.inc, key_id="k1", container_id=self.container_id
                )
            except BaseException as exc:
                self.err = exc
                raise
            self.ready = True


@pytest.fixture(scope="session")
def _x5_pg_state(x4_postgres: Any) -> _PgState:
    return _PgState(x4_postgres.dsn, x4_postgres.container_id, uuid4())


@asynccontextmanager
async def _pg_pool(request: pytest.FixtureRequest) -> AsyncIterator[tuple[Any, UUID]]:
    guarded = os.environ.get("MA1_OBSERVER_ACTIVE") == "1"  # INVARIANT: no PG setup unless guarded
    if not (guarded and importlib.import_module("x4_world").X4_ENABLED):
        (pytest.fail if guarded else pytest.skip)(PG_PREREQS)  # WHY: guarded intent never skips
    state: _PgState = request.getfixturevalue("_x5_pg_state")
    await state.ensure()
    pool = await asyncpg.create_pool(state.dsn, min_size=1, max_size=8)
    assert pool is not None
    try:
        yield pool, state.inc
    finally:
        try:
            await asyncio.wait_for(pool.close(), timeout=5.0)
        except TimeoutError:
            pool.terminate()


def _fence(pool: Any, inc: UUID, naive: bool = False, hook: Any = None) -> PostgresGeneralizedFence:
    cls = NaivePgFence if naive else PostgresGeneralizedFence
    return cls(pool, {"k1": b"x5-m2-key"}, ManualClock(NOW), incarnation=inc, journal_hook=hook)


async def _mem_world(
    *, naive: bool = False, journal_hook: Any = None, claims_max_age_s: float | None = None
) -> World:
    age = DEFAULT_CLAIMS_MAX_AGE_S if claims_max_age_s is None else claims_max_age_s
    kw: dict[str, Any] = {"journal_hook": journal_hook, "claims_max_age_s": age}
    return world(fence_type=NaiveFence, **kw) if naive else world(**kw)


@pytest_asyncio.fixture(params=["memory", "pg"])
async def m2_world(request: pytest.FixtureRequest) -> AsyncIterator[WorldFactory]:
    if request.param == "memory":
        yield _mem_world
        return
    async with _pg_pool(request) as (pool, inc):
        made: list[Outcomes] = []

        async def _pg_world(
            *, naive: bool = False, journal_hook: Any = None, claims_max_age_s: float | None = None
        ) -> World:
            f = _fence(pool, inc, naive, journal_hook)
            adm, cap = await f.admit_run(slot_index=0)
            age = DEFAULT_CLAIMS_MAX_AGE_S if claims_max_age_s is None else claims_max_age_s
            made.append(out := Outcomes(f, admission_id=adm, slot_index=0))
            return World(f, cap, RunStream(), out, InMemoryTopicClaims(max_age_s=age), adm, 0)

        yield _pg_world
        # WHY teardown: local outcomes and ACKs hide a lost terminal; the pool closes after this.
        await assert_durable_terminals(made)


@pytest_asyncio.fixture
async def pg_fence_factory(request: pytest.FixtureRequest) -> AsyncIterator[Callable[..., Any]]:
    async with _pg_pool(request) as (pool, inc):
        yield lambda *, journal_hook=None: asyncio.sleep(
            0, result=_fence(pool, inc, False, journal_hook)
        )
