"""The driver starts a Run's marked Candidate through its admission slot (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs, a registered Run: the real ``POST /runs``, the Run registry
and the prepared input store on one PostgreSQL database, then the Engine's driver.
STORY: as an SDK caller whose Run has a Candidate that reads a definition I prepared, that
Candidate starts with its admission, and my other Candidates start as before.
INVARIANT: a marked Candidate starts only through ``schedule_prepared``, with its admission, its
result prefix, an exclusive claim and the Run's worker deadline; an unmarked one as before.
INVARIANT (order): the slot is read before the capacity check. A slot no worker could read fails
its Candidate alone, with its code, and reserves and sends nothing.
INVARIANT: a registry error at the slot, or a full queue, sends nothing; the start goes again.
INVARIANT (no resend): once capacity is reserved, a publish whose fate is unknown is not sent
again; a publish refused for good fails the Candidate; a stop that lands wins.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from orm_cache_support import orm_cache_cleared
from prepared_input_support import SCHEMA, World, on_postgres, world
from run_driver_support import DriverRunner, drivers
from run_registry_support import (
    DATABASES,
    Clock,
    Registry,
    open_registry,
    postgres_server,
    start,
    start_spec,
)
from test_prepared_run_create import MARKED, _create, _engine, _ready

from screamingface_engine.artifacts.run_results import result_prefix
from screamingface_engine.ports import PreparedAdmit, StoppedBeforeSchedule
from screamingface_engine.runner_queue import PublishOutcomeUnknown, RunQueueUnavailable
from screamingface_engine.runs.records import owner_key
from screamingface_engine.runs.store import TortoiseRunStore
from screamingface_engine.world.router_prepared_input import INPUT_INVALID, INPUT_UNAVAILABLE
from url4.streaming.interfaces import JobRunnerAtCapacity

__all__ = ["orm_cache_cleared", "postgres_server", "world"]

SCHEDULED = ("scheduled", None)
PENDING = ("pending", None)
# What leaves Candidate 1's slot unreadable by any worker, and the code its Candidate fails with.
_NO_FENCE = f"DELETE FROM {SCHEMA}.claim_fences WHERE admission_id = $1"
_REVOKED = (
    f"UPDATE {SCHEMA}.generations SET revoked_at = clock_timestamp() WHERE id IN "
    f"(SELECT generation_id FROM {SCHEMA}.input_bindings WHERE admission_id = $1)"
)


class _Runner(DriverRunner):
    """`DriverRunner`, with a prepared start: its admission, its capacity check, then its publish,
    each refused as scripted."""

    def __init__(self) -> None:
        super().__init__()
        # Each prepared start's topic, as it is asked for; and those that reserved capacity.
        self.prepared: list[str] = []
        self.reserved: list[str] = []
        self.at_reserve: list[BaseException] = []
        self.at_publish: list[BaseException] = []

    async def schedule_prepared(
        self, topic: str, url4: str, deadline_s: int, *, admit: PreparedAdmit, **start: Any
    ) -> str:
        self.prepared.append(topic)

        async def reserve() -> None:
            if self.at_reserve:
                raise self.at_reserve.pop(0)
            self.reserved.append(topic)

        admission = await admit(reserve)
        if self.at_publish:
            raise self.at_publish.pop(0)
        self.starts.append({"topic": topic, "url4": url4, "admission": admission, **start})
        return topic


@pytest_asyncio.fixture(params=DATABASES[:1])
async def sqlite(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Registry]:
    async for opened in open_registry(request, tmp_path):
        yield opened


async def _registered(
    world: World, tmp_path: Path, **body: Any
) -> tuple[TortoiseRunStore, str, UUID]:
    """A Run whose Candidate 1 of 3 is marked and admitted: its store, its id and its admission."""
    engine = _engine(world, tmp_path)
    await _ready(world, engine)
    resp = await _create(engine, **body)
    assert resp.status_code == 201
    run = resp.json()["id"]
    admission = await world.conn.fetchval(
        f"SELECT admission_id FROM {SCHEMA}.admission_decisions WHERE run_id = $1", run
    )
    assert isinstance(admission, UUID)
    return engine.app.state.run_registry, run, admission


async def _states(world: World, run: str) -> list[tuple[str, str | None]]:
    rows = await world.conn.fetch(
        "SELECT state, error_code FROM run_candidates WHERE run_id = $1 ORDER BY index", run
    )
    return [(row["state"], row["error_code"]) for row in rows]


async def _topic(world: World, run: str, index: int) -> str:
    topic = await world.conn.fetchval(
        "SELECT topic FROM run_candidates WHERE run_id = $1 AND index = $2", run, index
    )
    assert isinstance(topic, str)
    return topic


def _ordinary(runner: _Runner) -> list[str]:
    return [sent["url4"] for sent in runner.starts if "admission" not in sent]


@on_postgres
async def test_a_marked_candidate_starts_with_its_admission_and_the_others_as_before(
    world: World, tmp_path: Path
) -> None:
    store, run, admission = await _registered(world, tmp_path, detach=True, deadline_s=3600)
    runner = _Runner()

    assert await drivers(store, runner, Clock()).drive_once(run)

    assert await _states(world, run) == [SCHEDULED] * 3
    topic = await _topic(world, run, 1)
    assert runner.prepared == runner.reserved == [topic]
    [sent] = [sent for sent in runner.starts if "admission" in sent]
    assert (sent["topic"], sent["url4"], sent["admission"]) == (topic, MARKED, admission)
    assert (sent["result_prefix"], sent["exclusive"]) == (result_prefix(run, 1), True)
    assert _ordinary(runner) == ["gpt(alpha)", "gpt(gamma)"]
    deadlines = {start["deadline_at"] for start in runner.starts}
    assert len(deadlines) == 1
    assert None not in deadlines


@on_postgres
async def test_a_marked_start_an_older_app_registered_with_no_slot_fails_unavailable(
    world: World, tmp_path: Path
) -> None:
    engine = _engine(world, tmp_path)
    resp = await _create(engine, [{"name": n, "url4": f"gpt({n})"} for n in ("alpha", "beta")])
    run = resp.json()["id"]
    # WHY a raw write: an App from before prepared inputs registered this start as an ordinary one.
    await world.conn.execute(
        "UPDATE run_candidates SET start = jsonb_set(start::jsonb, '{url4}', to_jsonb($2::text)) "
        "WHERE run_id = $1 AND index = 1",
        run,
        MARKED,
    )
    runner = _Runner()

    await drivers(engine.app.state.run_registry, runner, Clock()).drive_once(run)

    assert await _states(world, run) == [SCHEDULED, ("failed", INPUT_UNAVAILABLE)]
    assert runner.prepared == [await _topic(world, run, 1)]
    assert runner.reserved == []
    assert _ordinary(runner) == ["gpt(alpha)"]


@on_postgres
@pytest.mark.parametrize(
    ("change", "code"), [(_NO_FENCE, INPUT_INVALID), (_REVOKED, INPUT_UNAVAILABLE)]
)
async def test_a_slot_no_worker_could_read_fails_its_candidate_alone(
    world: World, tmp_path: Path, change: str, code: str
) -> None:
    store, run, admission = await _registered(world, tmp_path)
    await world.conn.execute(change, admission)
    runner = _Runner()

    await drivers(store, runner, Clock()).drive_once(run)

    assert await _states(world, run) == [SCHEDULED, ("failed", code), SCHEDULED]
    assert runner.reserved == []
    assert _ordinary(runner) == ["gpt(alpha)", "gpt(gamma)"]


@on_postgres
async def test_a_registry_error_at_the_slot_sends_nothing_and_the_start_goes_again(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, run, _ = await _registered(world, tmp_path)
    runner = _Runner()
    driver = drivers(store, runner, Clock())

    async def down(run_id: str, index: int) -> UUID:
        raise OSError("the registry is down")

    with monkeypatch.context() as patched:
        patched.setattr(store, "prepared_slot", down)
        await driver.drive_once(run)
    assert await _states(world, run) == [SCHEDULED, PENDING, PENDING]
    assert runner.reserved == []

    await driver.drive_once(run)

    topic = await _topic(world, run, 1)
    assert await _states(world, run) == [SCHEDULED] * 3
    assert runner.prepared == [topic, topic]
    assert runner.reserved == [topic]


@on_postgres
@pytest.mark.parametrize(
    "refusal",
    [JobRunnerAtCapacity(8, 8), RunQueueUnavailable("the queue could not be read")],
    ids=["full", "unreadable"],
)
async def test_a_refused_capacity_check_sends_nothing_and_the_start_goes_again(
    world: World, tmp_path: Path, refusal: Exception
) -> None:
    store, run, _ = await _registered(world, tmp_path)
    runner = _Runner()
    runner.at_reserve = [refusal]
    driver = drivers(store, runner, Clock())

    await driver.drive_once(run)
    assert await _states(world, run) == [SCHEDULED, PENDING, PENDING]
    assert runner.reserved == []

    await driver.drive_once(run)

    assert await _states(world, run) == [SCHEDULED] * 3
    assert runner.reserved == [await _topic(world, run, 1)]


def _unknown() -> RunQueueUnavailable:
    """What the queue raises when the run's publish went unanswered: it may be stored."""
    error = RunQueueUnavailable("the run could not be durably queued")
    error.__cause__ = PublishOutcomeUnknown()
    return error


@on_postgres
async def test_a_publish_of_unknown_fate_after_capacity_is_never_sent_again(
    world: World, tmp_path: Path
) -> None:
    store, run, _ = await _registered(world, tmp_path)
    runner = _Runner()
    runner.at_publish = [_unknown()]
    driver = drivers(store, runner, Clock())

    await driver.drive_once(run)
    await driver.drive_once(run)

    topic = await _topic(world, run, 1)
    assert await _states(world, run) == [SCHEDULED] * 3
    assert runner.prepared == runner.reserved == [topic]
    assert _ordinary(runner) == ["gpt(alpha)", "gpt(gamma)"]


@on_postgres
async def test_a_publish_the_broker_proves_unstored_is_sent_again(
    world: World, tmp_path: Path
) -> None:
    store, run, _ = await _registered(world, tmp_path)
    runner = _Runner()
    runner.at_publish = [RunQueueUnavailable("the broker had no servers")]
    driver = drivers(store, runner, Clock())

    await driver.drive_once(run)
    assert await _states(world, run) == [SCHEDULED, PENDING, PENDING]

    await driver.drive_once(run)

    topic = await _topic(world, run, 1)
    assert await _states(world, run) == [SCHEDULED] * 3
    assert runner.prepared == runner.reserved == [topic, topic]


@on_postgres
async def test_a_publish_refused_for_good_fails_the_candidate(world: World, tmp_path: Path) -> None:
    store, run, _ = await _registered(world, tmp_path)
    runner = _Runner()
    runner.at_publish = [RuntimeError("the broker will never take this message")]

    await drivers(store, runner, Clock()).drive_once(run)

    assert await _states(world, run) == [SCHEDULED, ("failed", "start_refused"), SCHEDULED]


@on_postgres
async def test_a_stop_that_lands_during_the_start_wins(world: World, tmp_path: Path) -> None:
    store, run, _ = await _registered(world, tmp_path)
    runner = _Runner()
    runner.at_publish = [StoppedBeforeSchedule("stopped")]

    await drivers(store, runner, Clock()).drive_once(run)

    # The stop settles Candidate 1 (R9); the driver neither fails it nor marks it started.
    assert await _states(world, run) == [SCHEDULED, PENDING, SCHEDULED]


@pytest.mark.asyncio
async def test_a_marked_candidate_off_postgres_fails_unavailable_and_sends_nothing(
    sqlite: Registry,
) -> None:
    owner = owner_key("alice@example.org")
    spec = replace(start_spec("alpha", "beta"), starts=(start("alpha"), start("beta", MARKED)))
    registered, _ = await sqlite.store.register(owner, spec)
    runner = _Runner()

    await drivers(sqlite.store, runner, sqlite.clock).drive_once(registered.id)

    record = await sqlite.store.get(owner, registered.id)
    assert record is not None
    states = [(c.state, c.error_code) for c in record.candidates]
    assert states == [SCHEDULED, ("failed", INPUT_UNAVAILABLE)]
    assert runner.reserved == []
    assert _ordinary(runner) == ["openai/gpt-5?q=Hi"]
