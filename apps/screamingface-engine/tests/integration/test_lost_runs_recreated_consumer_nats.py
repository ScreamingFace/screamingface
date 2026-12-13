"""A consumer recreated while the ownership probe runs, against a real broker (OME-2058, PR
#2302 review 2, case 1).

FEATURE: find and fail a run the queue will never start (GitHub #2107).

RULE: a waiting run is never failed. The run reads `consumer_forgot` (its deliveries ran out),
then the durable consumer is deleted and recreated while the sweep probes for an owner: the new
consumer delivers the same message again. The sweep reads the verdict again after the probe and
writes nothing; the new consumer then delivers the exact message. Skipped wherever no NATS is
reachable, like `test_lost_runs_nats.py`, whose stack this reuses.
"""

import asyncio
from typing import Any

import nats.errors
import pytest
from test_lost_runs_nats import NATS_URL, _nats_reachable, _stack

from screamingface_engine.runner_queue import _consumer_for

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not _nats_reachable(),
        reason=f"needs a reachable NATS at {NATS_URL} (set URL4_CLOUD_TEST_NATS_URL)",
    ),
]


async def test_a_consumer_recreated_during_the_probe_leaves_the_run_to_its_new_consumer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _stack() as s:
        topic = await s.schedule()
        seq = s.runner.accepted_sequences()[topic]
        old = await s.bind(ack_wait_s=0.5)
        for _ in range(2):  # the whole `max_deliver` budget, never acked
            await old.fetch(1, timeout=3)
            await asyncio.sleep(0.6)
        with pytest.raises(nats.errors.TimeoutError):
            await old.fetch(1, timeout=1)
        await old.unsubscribe()
        s.past_the_grace()

        probe = s.runner.owned_by_worker
        recreated: list[Any] = []

        async def _recreate_then_probe(probed: str) -> bool:
            # An operator (or a worker rollout) recreates the bucket's durable consumer while
            # the sweep's ownership probe is in flight.
            stream = s.subject.rsplit(".", 1)[0]
            await s.js.delete_consumer(stream, _consumer_for(s.subject))
            recreated.append(await s.bind())
            return await probe(probed)

        monkeypatch.setattr(s.runner, "owned_by_worker", _recreate_then_probe)

        await s.sweeper.sweep()

        assert recreated, "the probe ran: the first read said lost"
        assert s.sweeper.lost_total == {"message_gone": 0, "consumer_forgot": 0}
        assert await s.events.last_frame(topic) is None  # no queue_lost frame
        assert await s.runner.status(topic) == "scheduled"
        (msg,) = await recreated[0].fetch(1, timeout=5)
        assert msg.metadata.sequence.stream == seq
        await msg.ack_sync()
