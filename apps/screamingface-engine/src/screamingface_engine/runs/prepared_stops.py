"""A stop of a prepared root GET: Runs' one cancellation decision, then what it owes (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. `DELETE /`, the WebSocket `StopEvent` and the orphan
reaper each ask `PreparedStops` and translate its answer; none repeats the ordering rule. The
queue's own failure writers ask it too (`fail`), so a prepared GET's failure is decided first.

INVARIANT (order): the durable decision first. Only a committed ``stopped`` is followed by its
frame, appended as the run's own terminal, then the bound stop: the control ask to whichever
worker holds the topic, sent whatever the subject's tail shows. No tombstone, no stream purge and
no stop record reach the queue, before the decision or after it.
INVARIANT: a stop obligation is completed here only after this stop's own bound stop was sent,
and only on proof that no input was ever released; anything else is left to the stop sweep.
INVARIANT (C14 gate 3): what holds the topic is decided before any marker work, and live ordinary
work is stopped as such; only a new unused-topic marker is charged to the `MarkerBudget`, and a
refused one writes nothing and reaches no queue.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Final, Protocol
from uuid import UUID

from screamingface_engine.ports import (
    AppendOutcome,
    IdentityAwareJobRunner,
    PreparedFailure,
    TerminalStatus,
)
from screamingface_engine.runs.prepared_marker_budget import DEFAULT_POOL, MarkerBudget
from screamingface_engine.runs.prepared_terminal_rows import Committed, Kind
from screamingface_engine.runs.prepared_terminals import PreparedTerminals, StopDecision
from url4.streaming.protocol import ErrorInfo

_logger = logging.getLogger(__name__)

CANCELLED: Final = "cancelled"
INTERNAL_ERROR: Final = "internal_error"
ENDED: Final = frozenset({AppendOutcome.WRITTEN, AppendOutcome.TERMINAL_PRESENT})
"""The append outcomes that end a writer's step; after any other a later writer appends."""

KINDS: Final[dict[TerminalStatus, Kind]] = {
    "succeeded": "succeeded",
    "failed": "failed",
    # WHY a failure: the decision has three kinds; the deadline lives on in the winner's frame.
    "timed_out": "failed",
    "stopped": "stopped",
}
"""The decided kind of each terminal status."""

_FRAMES: Final[dict[Kind, tuple[TerminalStatus, ErrorInfo | None]]] = {
    "succeeded": ("succeeded", None),
    # WHY no code of the winner's: the decision keeps the kind alone, so a writer other than the
    # winner can only say that the run failed, and that it may have run and been billed.
    "failed": (
        "failed",
        ErrorInfo(code=INTERNAL_ERROR, message="the run failed; it may have run and been billed"),
    ),
    "stopped": ("stopped", ErrorInfo(code=CANCELLED, message="the run was stopped")),
}


def committed_frame(kind: Kind) -> tuple[TerminalStatus, ErrorInfo | None]:
    """The terminal frame of a committed ``kind`` written by any writer but the winner itself."""
    return _FRAMES[kind]


class StopAnswer(Enum):
    """What a stop did, for its entry to translate."""

    ORDINARY = "ordinary"
    """No prepared GET holds the topic: the entry stops it as an ordinary run."""
    STOPPED = "stopped"
    """Decided; the bound stop was sent where one applies (none after a success or a failure)."""
    NOT_SENT = "not_sent"
    """``stopped`` stands, and this stop's bound stop could not be sent: not confirmed."""


@dataclass(frozen=True, slots=True)
class Stopper:
    """Who sends a stop: the verified caller's key, and the signed ``exp`` of the capability it
    stops with (None when the capability carries none)."""

    caller: str
    expires_at: datetime | None


class UnboundedMarker(Exception):
    """A needed new marker has no signed expiry to be kept by: nothing was written, and the stop
    is not confirmed."""


class PreparedStops:
    """Stops of prepared root GETs, decided in the prepared input store."""

    def __init__(
        self,
        terminals: PreparedTerminals,
        runner: IdentityAwareJobRunner,
        budget: MarkerBudget | None = None,
    ) -> None:
        """``budget``: this App's marker work; by default the share of Tortoise's default pool."""
        self._terminals = terminals
        self._runner = runner
        self._budget = budget or MarkerBudget(DEFAULT_POOL)
        self.terminal_mismatches = 0
        """Appends that found a terminal of another kind already ending the stream."""

    @property
    def terminals(self) -> PreparedTerminals:
        return self._terminals

    def observe_terminal(self, appended: TerminalStatus, found: TerminalStatus) -> None:
        """Count an append of ``appended`` that found ``found`` already ending the stream, when
        their kinds differ (`IdentityAwareJobRunner.observe_prepared_terminals`).

        WHY a count and nothing more: the frame there stands, as it always has, and the decision
        store's winner and every answer stay as they are; the stream disagreeing with the
        decision is an operator's to see. INVARIANT: no topic, so no label, is kept.
        """
        if KINDS[found] != KINDS[appended]:
            self.terminal_mismatches += 1

    async def stop(self, topic: str, stopper: Stopper) -> StopAnswer:
        """A client's stop of ``topic`` (`DELETE /`, `StopEvent`).

        What holds the topic is decided first. A topic nothing holds that runs no live ordinary
        work gets a stop marker, so a prepared GET started on it later is refused; its
        transaction alone is charged to the budget.

        Raises:
            MarkerRefused: the budget refused the marker; nothing was written.
            UnboundedMarker: the marker would have no signed expiry; nothing was written.
            QueueReadError: the queue could not say whether the topic runs live work.
            Whatever the store raises: no decision was confirmed (an outage).
        """
        decided = await self._terminals.stop(topic)
        if decided is None:
            # INVARIANT: live ordinary work is stopped as ordinary work, never charged.
            if await self._runner.exists(topic):
                # WHY decide again: a prepared GET commits its admission before its run is
                # queued, so live work seen here may be a GET admitted after the first decision
                # found nothing; only a second decision that still finds nothing is ordinary.
                decided = await self._terminals.stop(topic)
                if decided is None:
                    return StopAnswer.ORDINARY
            else:
                decided = await self._mark(topic, stopper)
        if decided.committed is None:
            return StopAnswer.ORDINARY
        return await self._deliver(topic, decided.committed)

    async def _mark(self, topic: str, stopper: Stopper) -> StopDecision:
        if stopper.expires_at is None:
            # WHY not a stop-time expiry: no token's lifetime would bound it.
            raise UnboundedMarker
        with self._budget.slot(stopper.caller):
            return await self._terminals.mark(
                topic,
                stopper.expires_at,
                self._budget.cap,
                caller=stopper.caller,
                caller_cap=self._budget.caller_cap,
            )

    async def live(self, topic: str) -> bool | None:
        """The orphan reaper's question: whether the topic's prepared GET has no terminal yet,
        whatever any local schedule record says; None when no prepared GET holds the topic.

        Raises:
            Whatever the store raises: no answer.
        """
        found = await self._terminals.decision(topic)
        if found is None or found.admission_id is None:
            return None
        return found.kind is None

    async def holds(self, topic: str) -> bool:
        """Whether a prepared GET holds ``topic``, by its admission: what a resume's reader rule
        is chosen by (`ws.replay`). A stop marker alone holds nothing.

        Raises:
            Whatever the store raises: no answer.
        """
        found = await self._terminals.decision(topic)
        return found is not None and found.admission_id is not None

    async def reap(self, topic: str) -> StopAnswer:
        """The orphan reaper's stop: as `stop`, but it records no marker.

        Raises:
            Whatever the store raises: no decision was confirmed.
        """
        found = await self._terminals.decision(topic)
        committed = None
        if found is not None and found.admission_id is not None:
            committed = await self._terminals.commit(found.admission_id, "stopped")
        if committed is None:
            return StopAnswer.ORDINARY
        return await self._deliver(topic, committed)

    async def fail(self, topic: str, code: str, message: str) -> bool | None:
        """A queue failure writer's decision (`ports.PreparedFailure`): ``failed`` through the
        compare-and-set, then the kind that stands appended; whether this failure won, None when
        no prepared GET holds the topic.

        WHY no outcome for the Run path: a prepared GET belongs to no Run; its decision is this.

        Raises:
            Whatever the store raises: nothing was decided, and nothing is appended.
        """
        found = await self._terminals.decision(topic)
        if found is None or found.admission_id is None:
            return None
        committed = await self._terminals.commit(found.admission_id, "failed")
        if committed is None:
            return False
        if committed.won:
            await self.append(topic, "failed", ErrorInfo(code=code, message=message))
        else:
            await self.append(topic, *committed_frame(committed.kind))
        return committed.won

    async def bound_stop(self, topic: str) -> bool:
        """Send the bound stop of ``topic``; whether it was sent."""
        try:
            await self._runner.stop_prepared(topic)
        except Exception as exc:
            # INVARIANT: the type only; a broker's text is not this log's to keep.
            _logger.warning("prepared bound stop not sent topic=%s (%s)", topic, type(exc).__name__)
            return False
        return True

    async def append(self, topic: str, status: TerminalStatus, error: ErrorInfo | None) -> bool:
        """Append a committed terminal frame; whether this writer's step ended (written, or a
        terminal already there). Never raises: an unended step is left to a later writer."""
        try:
            outcome = await self._runner.append_prepared_terminal(topic, status, error)
        except Exception as exc:
            _logger.warning(
                "prepared terminal not appended topic=%s (%s)", topic, type(exc).__name__
            )
            return False
        if outcome not in ENDED:
            _logger.warning("prepared terminal append %s topic=%s", outcome.value, topic)
        return outcome in ENDED

    async def _deliver(self, topic: str, committed: Committed) -> StopAnswer:
        """What a decided stop owes. WHY again after a repeated stop: its frame or its bound stop
        may not have landed the first time, and neither makes a second terminal transition."""
        if committed.kind != "stopped":
            return StopAnswer.STOPPED
        await self.append(topic, *committed_frame("stopped"))
        if not await self.bound_stop(topic):
            return StopAnswer.NOT_SENT
        await self._complete(committed.admission_id)
        return StopAnswer.STOPPED

    async def _complete(self, admission_id: UUID) -> None:
        try:
            await self._terminals.complete_unreleased(admission_id)
        except Exception as exc:
            # WHY not an answer: the stop is decided and sent; the stop sweep completes it later.
            _logger.warning(
                "prepared stop completion deferred admission=%s (%s)",
                admission_id,
                type(exc).__name__,
            )


class _RunControl(Protocol):
    async def exists(self, topic: str) -> bool: ...

    async def stop(self, topic: str) -> None: ...


class PreparedReapControl:
    """The orphan reaper's job runner: a prepared GET's topic is asked of Runs, any other of the
    runner. ``stops`` answers the App's `PreparedStops`, None while prepared stops are off.

    INVARIANT: a store that cannot answer raises, so the reaper re-arms and stops nothing.
    WHY a prepared GET counts as live until its terminal commits, whatever the runner says: a
    start whose publish was lost or never confirmed left no schedule record on any App.
    """

    def __init__(self, runner: _RunControl, stops: Callable[[], PreparedStops | None]) -> None:
        self._runner = runner
        self._stops = stops

    async def exists(self, topic: str) -> bool:
        stops = self._stops()
        live = None if stops is None else await stops.live(topic)
        return await self._runner.exists(topic) if live is None else live

    async def stop(self, topic: str) -> None:
        stops = self._stops()
        if stops is None or await stops.reap(topic) is StopAnswer.ORDINARY:
            await self._runner.stop(topic)


def prepared_failure(stops: Callable[[], PreparedStops | None]) -> PreparedFailure:
    """The queue failure writers' `PreparedFailure`, asking the `PreparedStops` that ``stops``
    answers at each failure; None (any run's path) while prepared stops are off."""

    async def decide(topic: str, code: str, message: str) -> bool | None:
        current = stops()
        return None if current is None else await current.fail(topic, code, message)

    return decide


__all__ = [
    "CANCELLED",
    "ENDED",
    "INTERNAL_ERROR",
    "KINDS",
    "PreparedReapControl",
    "PreparedStops",
    "StopAnswer",
    "Stopper",
    "UnboundedMarker",
    "committed_frame",
    "prepared_failure",
]
