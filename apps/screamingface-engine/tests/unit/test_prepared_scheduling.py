"""Starting an admitted prepared root GET's run: the models first, then the start (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs, on the shared scheduling hop the start route uses.
INVARIANT (order): the models the expression names are admitted before the start, whose commit
holds the inputs: model admission commits nothing, so it never follows a commit it could strand.
INVARIANT: a frozen-copy replay asks the gateway to admit no model, as an ordinary run.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest

from screamingface_engine.catalog.port import Credential
from screamingface_engine.ports import IdentityAwareJobRunner, PreparedAdmit, Reserve
from screamingface_engine.scheduling import schedule_prepared_run
from url4.streaming.protocol import CachePolicy

pytestmark = pytest.mark.asyncio

URL4 = "/openrouter/a/b('hi')!'go'"
IDENTITY: Mapping[str, str] = {"X-User-Email": "alice@example.com"}
TRACEPARENT = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"
CACHE = CachePolicy(participate=True)
DEADLINE_AT = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


class _Models:
    def __init__(self, log: list[str]) -> None:
        self.log = log
        self.asked: list[tuple[Credential, tuple[str, ...], str | None]] = []

    async def admit_run_models(
        self, credential: Credential, model_ids: Sequence[str], *, traceparent: str | None = None
    ) -> None:
        self.log.append("models")
        self.asked.append((credential, tuple(model_ids), traceparent))


class _Runner(IdentityAwareJobRunner):
    def __init__(self, log: list[str]) -> None:
        self.log = log
        self.started: list[dict[str, Any]] = []

    async def schedule(self, topic: str, url4: str, deadline_s: int, **_: Any) -> str:
        raise AssertionError("a prepared run never starts as an ordinary one")

    async def schedule_prepared(
        self,
        topic: str,
        url4: str,
        deadline_s: int,
        *,
        admit: PreparedAdmit,
        **start: Any,
    ) -> str:
        self.log.append("start")
        self.started.append({"topic": topic, "url4": url4, "deadline_s": deadline_s, **start})
        await admit(_room)
        return topic

    async def stop(self, topic: str) -> None:
        raise AssertionError("not reached")

    async def status(self, topic: str) -> Any:
        raise AssertionError("not reached")

    async def exists(self, topic: str) -> bool:
        raise AssertionError("a prepared start reads no queue state")


async def _room() -> None:
    """A capacity check with room."""


async def _admit(reserve: Reserve) -> UUID:
    await reserve()
    return UUID(int=1)


async def _stopped(admission_id: UUID) -> bool:
    """No stop of the admission committed."""
    return False


async def test_the_models_are_admitted_before_the_start_and_every_value_reaches_it() -> None:
    log: list[str] = []
    models, runner = _Models(log), _Runner(log)

    await schedule_prepared_run(
        runner,
        models,
        "t1",
        URL4,
        600,
        admit=_admit,
        cache=CACHE,
        stopped=_stopped,
        traceparent=TRACEPARENT,
        identity=IDENTITY,
        answer_seed=7,
        client_version="1.2.3",
        capture=True,
        source_credentials={"syfthub.example": "token"},
        result_prefix="runs/r1/c1",
        exclusive=True,
        deadline_at=DEADLINE_AT,
    )

    assert log == ["models", "start"]
    assert models.asked == [(Credential.derive(IDENTITY), ("openrouter/a/b",), TRACEPARENT)]
    assert runner.started == [
        {
            "topic": "t1",
            "url4": URL4,
            "deadline_s": 600,
            "stopped": _stopped,
            "traceparent": TRACEPARENT,
            "identity": IDENTITY,
            "cache": CACHE,
            "answer_seed": 7,
            "client_version": "1.2.3",
            "capture": True,
            "replay_frozen_copy": None,
            "source_credentials": {"syfthub.example": "token"},
            "result_prefix": "runs/r1/c1",
            "exclusive": True,
            "deadline_at": DEADLINE_AT,
        }
    ]


async def test_a_replay_admits_no_model() -> None:
    log: list[str] = []
    models, runner = _Models(log), _Runner(log)
    copy = "0f2c3a4e-5b6d-4e7f-8a9b-0c1d2e3f4a5b"

    await schedule_prepared_run(
        runner, models, "t1", URL4, 600, admit=_admit, cache=CACHE, replay_frozen_copy=copy
    )

    assert log == ["start"]
    assert runner.started[0]["replay_frozen_copy"] == copy


async def test_no_admission_port_still_starts() -> None:
    log: list[str] = []
    runner = _Runner(log)

    await schedule_prepared_run(runner, None, "t1", URL4, 600, admit=_admit, cache=CACHE)

    assert log == ["start"]
