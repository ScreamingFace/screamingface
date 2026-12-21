"""Where the App answers the workers' prepared input begins and reads (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs: the App serves each begin and read over Core NATS.
INVARIANT: nothing is served unless the store is open, the queue runner schedules the runs and a
grant key is set. A set key too short to sign with fails the start, and is never echoed.
INVARIANT: the serving owns the claim bucket it reads, and closes it after its responder stops,
whatever the close raises.
"""

from __future__ import annotations

import asyncio
import logging

import pytest
from pydantic import SecretStr
from tortoise.context import TortoiseContext

from screamingface_engine.config import Settings
from screamingface_engine.runs.prepared_input_serving import (
    PreparedInputConfigError,
    PreparedInputServing,
    prepared_input_serving,
)
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.topic_claims import Claim

KEY = "prepared-input-grant-key-for-tests!!"
SHORT = "too-short-to-sign-with"
ENV = "URL4_CLOUD_PREPARED_INPUT_GRANT_KEY"


class _Claims:
    def __init__(self, order: list[str], *, fails: bool = False) -> None:
        self._order = order
        self._fails = fails

    async def read(self, topic: str) -> Claim | None:
        del topic
        return None

    async def close(self) -> None:
        self._order.append("claims closed")
        if self._fails:
            raise ConnectionError("the bucket's link is gone")


class _Bucket:
    """Builds the claim bucket, and counts how often it was asked to."""

    def __init__(self) -> None:
        self.built = 0
        self.order: list[str] = []

    def __call__(self) -> _Claims:
        self.built += 1
        return _Claims(self.order)


class _Responder:
    def __init__(self, order: list[str]) -> None:
        self._order = order
        self.started = asyncio.Event()

    async def run(self) -> None:
        self.started.set()
        try:
            await asyncio.Event().wait()
        finally:
            self._order.append("responder stopped")


def _store() -> PreparedInputStore:
    return PreparedInputStore(context=TortoiseContext())


def _settings(key: str | None = KEY, *, queue: bool = True) -> Settings:
    return Settings(
        runner="queue" if queue else "none",
        prepared_input_grant_key=None if key is None else SecretStr(key),
    )


def test_an_open_store_with_a_key_on_the_queue_runner_is_served() -> None:
    bucket = _Bucket()

    serving = prepared_input_serving(_settings(), _store(), claims=bucket)

    assert isinstance(serving, PreparedInputServing)
    assert bucket.built == 0, "nothing is built until the serving runs"


def test_a_dormant_store_is_not_served() -> None:
    bucket = _Bucket()

    assert prepared_input_serving(_settings(), None, claims=bucket) is None
    assert bucket.built == 0, "no bucket connection is made for a store that is not open"


def test_another_runner_is_not_served() -> None:
    bucket = _Bucket()

    assert prepared_input_serving(_settings(queue=False), _store(), claims=bucket) is None
    assert bucket.built == 0


def test_an_unset_key_is_not_served_and_says_why(caplog: pytest.LogCaptureFixture) -> None:
    bucket = _Bucket()

    with caplog.at_level(logging.WARNING):
        assert prepared_input_serving(_settings(None), _store(), claims=bucket) is None

    assert bucket.built == 0
    assert any(ENV in record.getMessage() for record in caplog.records)


def test_an_empty_key_is_an_unset_one() -> None:
    assert prepared_input_serving(_settings(""), _store(), claims=_Bucket()) is None


@pytest.mark.parametrize("store", [None, _store()], ids=["dormant", "open"])
def test_a_short_key_fails_the_start_without_echoing_it(store: PreparedInputStore | None) -> None:
    with pytest.raises(PreparedInputConfigError) as raised:
        prepared_input_serving(_settings(SHORT), store, claims=_Bucket())

    assert ENV in str(raised.value)
    assert SHORT not in str(raised.value)


@pytest.mark.asyncio
async def test_the_responder_reads_the_bucket_the_run_built_and_closes_it_last() -> None:
    order: list[str] = []
    bucket = _Bucket()
    bucket.order = order
    responder = _Responder(order)
    seen: list[object] = []

    def respond(claims: object) -> _Responder:
        seen.append(claims)
        return responder

    serving = PreparedInputServing(respond, bucket)
    task = asyncio.create_task(serving.run())
    await responder.started.wait()
    assert bucket.built == 1
    assert len(seen) == 1
    assert isinstance(seen[0], _Claims)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert order == ["responder stopped", "claims closed"]


@pytest.mark.asyncio
async def test_a_failing_claims_close_is_logged_and_never_masks_the_stop(
    caplog: pytest.LogCaptureFixture,
) -> None:
    order: list[str] = []
    responder = _Responder(order)
    serving = PreparedInputServing(lambda claims: responder, lambda: _Claims(order, fails=True))
    task = asyncio.create_task(serving.run())
    await responder.started.wait()

    task.cancel()
    with caplog.at_level(logging.WARNING), pytest.raises(asyncio.CancelledError):
        await task

    assert order == ["responder stopped", "claims closed"]
    assert any("claim bucket" in record.getMessage() for record in caplog.records)
