"""`OutcomeWriter`: the one writer of Candidate outcomes (OME-1785, E5 P1 spec R4).

FEATURE: first-class Runs. Every producer publishes to the `CandidateOutcomeStream`; only this
writer, in the App, calls `RunRegistry.settle`, so every database write stays in the App (spec D3).

INVARIANT (spec R4): a delivery is acked only after its `settle` committed. An outcome whose write
failed is parked and tried again, then, if it still fails, left unacked for the stream to deliver
again.
INVARIANT: one write at a time, so the writer takes at most one of the Runs pool's connections.
Reading goes on beside it, so a parked topic holds no other topic back.
INVARIANT: one live App process keeps a topic's order. Across a restart, or two processes that
overlap in a rollout, only the registry's compare-and-set decides: the first commit wins, and both
ack.

FEATURE: Unit 6 prepared Router inputs (C14). While the prepared input store is open, a prepared
root GET's terminal proposal is settled by the prepared consumer (`prepared_outcomes`), under the
same rule: acked only once it settled, tried again, else left unacked.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable
from typing import Any, Protocol

from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.outcome_delivery import OutcomeDelivery
from screamingface_engine.outcome_flow import ConsumedOutcomes
from screamingface_engine.runs.parked_outcomes import (
    IN_PLACE_TRIES,
    MAX_PARK_AGE_S,
    Parked,
    ParkedOutcomes,
)
from screamingface_engine.runs.writer_alarm import WriterAlarm

logger = logging.getLogger(__name__)

DEFAULT_RETRY_S = 5.0
"""How long the writer waits before writing an outcome again, or consuming again after a broken
stream."""
MAX_PARKED = 128
"""How many outcomes the writer holds, the one in hand included, before it stops pulling."""


class _Settles(Protocol):
    def settle(self, topic: str, outcome: CandidateOutcome) -> Awaitable[bool | None]: ...


class _SettlesPrepared(Protocol):
    def settle(self, topic: str, outcome: CandidateOutcome) -> Awaitable[bool]:
        """Settle a proposal it holds; False for any other outcome."""
        ...


class OutcomeWriter:
    def __init__(
        self,
        stream: ConsumedOutcomes,
        registry: _Settles,
        *,
        retry_s: float = DEFAULT_RETRY_S,
        prepared: _SettlesPrepared | None = None,
        max_parked: int = MAX_PARKED,
        max_park_age_s: float = MAX_PARK_AGE_S,
    ) -> None:
        self._stream = stream
        self._flow = stream.flow
        self._registry = registry
        self._retry_s = retry_s
        self._prepared = prepared
        self._max_parked = self._flow.limit = max_parked
        self._max_park_age_s = max_park_age_s
        self.alarm = WriterAlarm(stream.flow, probe=stream.probe)

    async def run(self) -> None:
        """Write outcomes until cancelled. A failed pull restarts the consumer after `retry_s`."""
        # WHY before the first consumer: a stream that cannot be bound at all must be reported too.
        watching = asyncio.create_task(self.alarm.run())
        try:
            while True:
                try:
                    await self._write_until_failure()
                except Exception:
                    # WHY restart rather than stop: the broker comes back, and a stopped writer
                    # would leave every later outcome unwritten until the App restarts.
                    logger.exception("the candidate outcome writer failed; consuming again shortly")
                await asyncio.sleep(self._retry_s)
        finally:
            await _end(watching)

    async def _write_until_failure(self) -> None:
        """Consume until the pull fails or this is cancelled.

        INVARIANT: the write in hand has ended before anything held goes back to the stream, so a
        new consumer never writes beside the old one. A failed pull lets it finish; a cancel ends
        it, in the bounded time its transaction takes to clean up.
        """
        parked = ParkedOutcomes(
            retry_s=self._retry_s, max_age_s=self._max_park_age_s, clock=self._flow.clock
        )
        feeding = asyncio.create_task(self._feed(parked))
        writing = asyncio.create_task(self._write_parked(parked))
        extending = asyncio.create_task(self._extend_held(parked))
        try:
            await asyncio.wait({feeding, writing}, return_when=asyncio.FIRST_COMPLETED)
            parked.close()
            await asyncio.wait({writing})
        finally:
            try:
                await _end(writing, extending)
            finally:
                for delivery in parked.deliveries():
                    delivery.release()
                await _end(feeding)
                self._flow.pause(False)
        writing.result()
        feeding.result()

    async def _feed(self, parked: ParkedOutcomes) -> None:
        """Hold what the stream delivers, up to `max_parked`."""
        # WHY aclosing: the failed consumer is closed before a new one starts, so a restart never
        # leaves a subscription behind.
        async with contextlib.aclosing(self._stream.consume()) as deliveries:
            async for delivery in deliveries:
                parked.add(delivery)
                if len(parked) >= self._max_parked:
                    self._flow.pause(True)
                    await parked.wait_for_room(self._max_parked)
                    self._flow.pause(False)

    async def _write_parked(self, parked: ParkedOutcomes) -> None:
        while not parked.closed:
            entry = parked.next()
            if entry is None:
                await parked.wait()
                continue
            self._flow.writing = entry.delivery.key
            try:
                await self._settle(parked, entry)
            finally:
                self._flow.writing = None

    async def _settle(self, parked: ParkedOutcomes, entry: Parked) -> None:
        """Try one outcome once: ack it, park it for a later try, or give it up."""
        topic = entry.delivery.topic
        try:
            # An unbound topic settles as a no-op (spec R3) and is acked like any other.
            await self._write(topic, entry.delivery.outcome, first=not entry.tries)
        except Exception as exc:
            self.alarm.failed()
            given_up = parked.failed(entry)
            # WHY not a traceback each time: a full writer fails up to `max_parked` of them in
            # every `retry_s` of a database outage.
            logger.warning(
                "could not write the outcome of %s (%s); %s",
                topic,
                type(exc).__name__,
                "the stream delivers it again" if given_up else "trying it again",
                exc_info=given_up or entry.tries == 1,
            )
            if given_up:
                entry.delivery.release()
            return
        self.alarm.committed()
        try:
            await entry.delivery.ack()
        except Exception:
            # WHY no other try: it is written. It comes again, changes nothing, and is acked then.
            logger.warning("could not ack the outcome of %s", topic, exc_info=True)
            entry.delivery.release()
        parked.remove(entry)

    async def _write(self, topic: str, outcome: CandidateOutcome, *, first: bool) -> None:
        """WHY a proposal the prepared consumer does not hold goes on to the registry: there it
        settles as any outcome, a no-op for a topic no Run holds.

        INVARIANT: no limit is set here. The registry bounds its own transaction, and a prepared
        settlement each of its steps; cutting that one short would undo valid work.
        """
        if self._prepared is not None:
            self.alarm.writing(prepared=first and outcome.admission_id is not None)
            if await self._prepared.settle(topic, outcome):
                return
        self.alarm.writing()
        await self._registry.settle(topic, outcome)

    async def _extend_held(self, parked: ParkedOutcomes) -> None:
        """Keep the stream from delivering again what is held. WHY here and not in the stream: only
        the writer knows how long it holds an outcome.

        INVARIANT: a round waits for no extension, so one that fails, or takes many rounds, costs
        the others none of theirs. An outcome has one at a time, also when it is delivered again
        meanwhile, and none outlives this.
        """
        asked: dict[str, asyncio.Task[Exception | None]] = {}
        try:
            while True:
                await asyncio.sleep(max(0.1, self._flow.ack_wait_s / 3.0))
                ended = {key: task for key, task in asked.items() if task.done()}
                errors = [task.result() for task in ended.values() if not task.cancelled()]
                failures = [error for error in errors if error is not None]
                if failures:
                    logger.warning(
                        "could not extend %d of the %d outcomes the writer holds: %r",
                        len(failures),
                        len(asked),
                        failures[0],
                    )
                asked = {key: task for key, task in asked.items() if key not in ended}
                for delivery in parked.deliveries():
                    # WHY the identity: a stream that names no outcome must not have them share one.
                    key = delivery.key or f"{id(delivery)}"
                    if key not in asked:
                        asked[key] = asyncio.create_task(_extension(delivery))
        finally:
            await _end(*asked.values())


async def _extension(delivery: OutcomeDelivery) -> Exception | None:
    """Extend ``delivery``; the error when that failed."""
    try:
        await delivery.extend()
    except Exception as exc:
        return exc
    return None


async def _end(*tasks: asyncio.Task[Any]) -> None:
    """Cancel ``tasks`` and wait until each has ended, even when this is cancelled meanwhile."""
    for task in tasks:
        task.cancel()
    cancelled: asyncio.CancelledError | None = None
    while any(not task.done() for task in tasks):
        try:
            await asyncio.wait(tasks)
        except asyncio.CancelledError as exc:
            cancelled = exc
    if cancelled is not None:
        raise cancelled


__all__ = ["DEFAULT_RETRY_S", "IN_PLACE_TRIES", "MAX_PARKED", "OutcomeWriter"]
