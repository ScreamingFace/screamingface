"""The runner slot-report listener (OME-2133 spec D3): the App subscribes to `url4.runslots.*` and
records each runner's report in a `SlotReportTable`.

FEATURE: runner-pool autoscaling. The runner-demand sampler reads the table's counts as the running
runs on the live runners, so the autoscaler counts the runs that execute, not only the ones the
broker has not yet acked.

INVARIANT: the table gives counts only while this subscription is live (`started` / `stopped`), so
a lost subscription makes the sampler use the broker's count and never a stale sum.

LAYERING: a shared leaf like `adapters.max_deliveries`. It imports `runner_slots`, `subjects` and
the broker client only.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import nats
from nats.aio.client import Client

from screamingface_engine.runner_slots import SlotReportTable, decode_report
from screamingface_engine.subjects import SLOT_REPORT_SUBJECT_PREFIX

logger = logging.getLogger(__name__)
# How long the subscription loop waits before retrying after a connection failure.
RETRY_DELAY_S = 5.0


class SlotReportListener:
    """Feeds a `SlotReportTable` from the runners' slot reports.

    The subscription is a background task on the App's event loop. A lost subscription is logged
    and retried, and the table stops until the next subscription is live. The connection is this
    object's own, closed by `aclose` at shutdown.
    """

    def __init__(
        self,
        nats_url: str,
        table: SlotReportTable,
        *,
        connect: Callable[..., Awaitable[Any]] = nats.connect,
        retry_delay_s: float = RETRY_DELAY_S,
    ) -> None:
        self._url = nats_url
        self._table = table
        self._connect = connect
        self._retry_delay_s = retry_delay_s
        self._nc: Client | None = None

    async def run(self) -> None:
        """Serve the subscription for the process's lifetime, retrying failures.

        WHY stop and close on every iteration: a dropped subscription ends its `async for`
        normally, so `_serve` returns without raising. The table must stop on that path too.
        """
        while True:
            try:
                await self._serve()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "runner slot report subscription failed; retrying in %.0fs",
                    self._retry_delay_s,
                )
            finally:
                self._table.stopped()
                await self._close_quietly()
            await asyncio.sleep(self._retry_delay_s)

    async def _serve(self) -> None:
        """Connect, subscribe, and record every decodable report."""
        nc = await self._connect(
            self._url,
            disconnected_cb=self._on_disconnected,
            reconnected_cb=self._on_reconnected,
        )
        self._nc = nc
        sub = await nc.subscribe(f"{SLOT_REPORT_SUBJECT_PREFIX}.*")
        # WHY after the subscribe: a report sent before the subscription is live is never seen.
        self._table.started()
        async for msg in sub.messages:
            report = decode_report(msg.subject, msg.data)
            if report is None:
                logger.debug("runner slot report skipped on subject %s", msg.subject)
                continue
            self._table.record(report)

    # WHY both callbacks: nats-py keeps the subscription over a reconnect, but the reports sent
    # while the connection was down are lost. Every runner must report again, so the warm-up
    # restarts.

    async def _on_disconnected(self) -> None:
        self._table.stopped()

    async def _on_reconnected(self) -> None:
        self._table.started()

    async def _close_quietly(self) -> None:
        # INVARIANT: a close that fails must not end `run`. The task would be gone for good, and
        # the sampler would use the broker's count until the App restarts, with no log line.
        try:
            await self.aclose()
        except Exception:
            self._nc = None
            logger.warning("runner slot report connection did not close cleanly", exc_info=True)

    async def aclose(self) -> None:
        """Close the core connection."""
        if self._nc is not None:
            await self._nc.close()
            self._nc = None


__all__ = ["RETRY_DELAY_S", "SlotReportListener"]
