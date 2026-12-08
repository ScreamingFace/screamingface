"""`SlotReportListener` against a real broker (OME-2133 spec D3): a runner's report published on
core NATS reaches the App's table, a draining report counts apart, and a gone report drops the
runner. Same broker and skip rule as `test_runner_demand_nats.py`.
"""

import asyncio
import contextlib
import os
import socket
from urllib.parse import urlsplit

import nats
import pytest
from nats.aio.client import Client
from prometheus_client import CollectorRegistry, Counter

from screamingface_engine.adapters.runner_slots_nats import SlotReportListener
from screamingface_engine.runner_slots import SlotCounts, SlotReport, SlotReportTable, encode_report
from screamingface_engine.subjects import slot_report_subject_for
from screamingface_engine.worker.slot_report import SlotReportPublisher

NATS_URL = os.environ.get("URL4_CLOUD_TEST_NATS_URL", "nats://localhost:4222")


def _nats_reachable(url: str = NATS_URL) -> bool:
    parsed = urlsplit(url)
    try:
        with socket.create_connection((parsed.hostname or "localhost", parsed.port or 4222), 0.5):
            return True
    except OSError:
        return False


NATS_AVAILABLE = _nats_reachable()

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not NATS_AVAILABLE,
        reason=f"needs a reachable NATS at {NATS_URL} (set URL4_CLOUD_TEST_NATS_URL)",
    ),
]

EXPECTED = SlotCounts(live_busy=3, draining_busy=1, live_runners=1, draining_runners=1)


async def _publish_reports(nc: Client) -> None:
    # r3 reports live and then its exit, so it must not be in the table.
    for report in (
        SlotReport("r1", busy=3, slots=4),
        SlotReport("r2", busy=1, slots=4, draining=True),
        SlotReport("r3", busy=2, slots=4),
        SlotReport("r3", busy=0, slots=4, gone=True),
    ):
        await nc.publish(slot_report_subject_for(report.runner_id), encode_report(report))
    await nc.flush()


async def test_reports_reach_the_table_and_a_gone_runner_is_dropped() -> None:
    table = SlotReportTable(warmup_s=0)
    listener = SlotReportListener(NATS_URL, table)
    task = asyncio.create_task(listener.run())
    nc = await nats.connect(NATS_URL)
    try:
        # WHY republish: core NATS drops a message sent before the listener's subscription is live.
        deadline = asyncio.get_running_loop().time() + 5.0
        while table.counts() != EXPECTED:
            if asyncio.get_running_loop().time() > deadline:
                raise AssertionError(f"table never showed {EXPECTED}: {table.counts()}")
            await _publish_reports(nc)
            await asyncio.sleep(0.1)

        assert table.counts() == EXPECTED
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await nc.close()


async def _until(table: SlotReportTable, expected: SlotCounts) -> None:
    deadline = asyncio.get_running_loop().time() + 5.0
    while table.counts() != expected:
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"table never showed {expected}: {table.counts()}")
        await asyncio.sleep(0.05)


async def test_a_runner_publisher_reaches_the_table_through_the_broker() -> None:
    # STORY: a runner claims 3 runs, gets the drain signal, then exits. The App's table shows
    # each step, with the real publisher on the runner's side and the real listener on the App's.
    table = SlotReportTable(warmup_s=0)
    listener = SlotReportListener(NATS_URL, table)
    listening = asyncio.create_task(listener.run())
    nc = await nats.connect(NATS_URL)
    writes = Counter("slot_report_writes", "test", ["outcome"], registry=CollectorRegistry())
    # WHY a short refresh: a report sent before the listener's subscription is live is lost, and
    # the refresh is what repairs that in production too.
    publisher = SlotReportPublisher(
        nc.publish, runner_id="e2e", slots=4, writes=writes, interval_s=0.1, min_interval_s=0.01
    )
    publishing = asyncio.create_task(publisher.run())
    try:
        publisher.notify(3)
        await _until(
            table, SlotCounts(live_busy=3, draining_busy=0, live_runners=1, draining_runners=0)
        )

        publisher.set_draining()
        await _until(
            table, SlotCounts(live_busy=0, draining_busy=3, live_runners=0, draining_runners=1)
        )

        publishing.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await publishing
        await publisher.aclose()
        await nc.flush()
        await _until(table, SlotCounts(0, 0, 0, 0))
    finally:
        publishing.cancel()
        listening.cancel()
        for task in (publishing, listening):
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await nc.close()
