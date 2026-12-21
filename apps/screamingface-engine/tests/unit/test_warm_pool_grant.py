"""A run's prepared input grant reaches its child in the RUN_SPEC line, and nowhere else.

FEATURE: Unit 6 prepared Router inputs (C14). The worker hands the App's grant for its claim to
the run's child over the child's private stdin pipe.
INVARIANT: the grant is never in the child's environment and never in a log line.
INVARIANT: the cold launcher has no private pipe: a run it starts gets no grant, so its prepared
reads fail closed.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import pytest
from test_warm_pool import RUN_ENV, _FakeChild, _settle, _Spawner

from screamingface_engine import child_protocol as cp
from screamingface_engine.worker.supervisor import DirectLauncher
from screamingface_engine.worker.warm_pool import LaunchFailed, WarmChildPool

pytestmark = pytest.mark.asyncio

GRANT = "v1.eyJjbGFpbSI6MX0.00ff00ff"


async def test_the_grant_rides_in_the_run_spec_and_not_the_env() -> None:
    warm = _FakeChild(1)
    pool = WarmChildPool(spawn_warm=_Spawner(warm, _FakeChild(2)), size=1)
    pool.start()
    await _settle()

    await pool.launch(RUN_ENV, io_budget=lambda: 2, grant=GRANT)
    spec = cp.decode_spec(warm.stdin.written)

    assert spec.grant == GRANT
    assert GRANT not in spec.env.values()
    await pool.drain()


async def test_a_launch_without_a_grant_writes_the_same_spec_as_before() -> None:
    child = _FakeChild(1)
    pool = WarmChildPool(spawn_warm=_Spawner(child), size=0)

    await pool.launch(RUN_ENV, io_budget=lambda: 2)

    assert child.stdin.written == cp.encode_spec(dict(RUN_ENV), io_concurrency=2)
    await pool.drain()


async def test_the_grant_is_never_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    pool = WarmChildPool(spawn_warm=_Spawner(_FakeChild(1, "die"), _FakeChild(2, "die")), size=0)

    with pytest.raises(LaunchFailed):
        await pool.launch(RUN_ENV, io_budget=lambda: 1, grant=GRANT)

    assert GRANT not in caplog.text


async def test_the_cold_launcher_never_puts_a_grant_in_the_environment() -> None:
    spawned: list[Mapping[str, str]] = []

    async def spawn(*_args: str, env: Mapping[str, str], **_kwargs: Any) -> _FakeChild:
        spawned.append(env)
        return _FakeChild(1)

    await DirectLauncher(spawn, 1 << 30).launch(RUN_ENV, io_budget=lambda: 1, grant=GRANT)

    [env] = spawned
    assert GRANT not in env.values()
    assert all(GRANT not in value for value in env.values())
