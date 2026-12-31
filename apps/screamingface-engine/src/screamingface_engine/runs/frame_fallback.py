"""Ending a Candidate from its terminal frame alone (E5 P2 spec R7).

FEATURE: a detached Run (OME-1837). A Candidate whose run ended, but whose own outcome did not
arrive within the grace, takes its state and error code from the run's last frame: no cost and no
record. The run's own outcome still fills those in when it lands later.

STORY: as an operator, I see how often that happens, because each one is a result whose cost and
record were not delivered in time.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import cast

from screamingface_engine.candidate_outcomes import (
    OUTCOME_STATUSES,
    CandidateOutcome,
    OutcomeStatus,
    storable_error_code,
)
from url4.streaming.protocol import OutboundFrame, TerminatedEvent

logger = logging.getLogger(__name__)


class FrameFallbacks:
    """Settles Candidates from their terminal frames, and counts what that did."""

    def __init__(self, settle: Callable[[str, CandidateOutcome], Awaitable[bool]]) -> None:
        self._settle = settle
        self.attempts = 0
        """Settlements tried, whatever became of them."""
        self.won = 0
        """Settlements that ended their Candidate, so it ended without a cost or a record."""

    async def settle(self, topic: str, frame: TerminatedEvent, ended_at: datetime) -> None:
        """Settle ``topic``'s Candidate from ``frame``, which ended its run at ``ended_at``."""
        error = frame.data.error
        outcome = CandidateOutcome(
            cast(OutcomeStatus, frame.data.status),
            storable_error_code(None if error is None else error.code),
            finished_at=ended_at,
        )
        self.attempts += 1
        # INVARIANT: a fallback that came second ended nothing, so it is neither won nor warned of.
        if await self._settle(topic, outcome):
            self.won += 1
            logger.warning(
                "the Candidate of topic=%s ended from its terminal frame: its outcome did not "
                "arrive in time, so it has no cost and no record yet",
                topic,
            )


def read_frame(
    frame: OutboundFrame | None, now: datetime, grace: timedelta
) -> tuple[TerminatedEvent | None, datetime]:
    """The terminal frame that settles its Candidate now, with its time; else None, with when
    to read the topic's last frame again. WHY not on every pass (review round 3): a Candidate
    can run for hours past the grace, and its Run's driver passes every few seconds."""
    if (
        isinstance(frame, TerminatedEvent)
        and frame.time is not None
        and frame.data.status in OUTCOME_STATUSES
    ):
        settles = frame.time + grace <= now
        return (frame if settles else None), (frame.time if settles else frame.time + grace)
    return None, now + grace  # still running, or nothing to read: look a grace later


__all__ = ["FrameFallbacks", "read_frame"]
