"""The App's consumer of a prepared root GET's terminal proposals (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. A worker never appends a prepared GET's terminal: it
proposes one on the outcome channel, naming the GET's admission. The App's outcome writer hands
each proposal here, which commits it through Runs' compare-and-set, puts the committed kind on the
stream as the run's own terminal, then applies the proposal's end report.

INVARIANT: nothing is appended without a kind the decision store answered. A proposal whose own
compare-and-set won appends its own status, code and permanence; every other one (a loser, a copy
of the winner, a commit whose answer was lost and read again) appends the committed kind with the
fixed code, not permanent, since the store keeps the kind alone.
INVARIANT: a proposal is settled only once a terminal is on the stream (this one, or one there
already) and its end report applied. Anything else raises, so the writer does not ack it and it
comes again; a later writer of the same frame changes no terminal.
INVARIANT: an end report is applied only to a stop still owed, and only after a bound stop of its
own was sent; it completes the stop only when it names the one granted claim (`PreparedTerminals`).
"""

from __future__ import annotations

import asyncio
import logging

from screamingface_engine.candidate_outcomes import CandidateOutcome, EndReport
from screamingface_engine.ports import TerminalStatus
from screamingface_engine.runs.prepared_stops import KINDS, PreparedStops, committed_frame
from screamingface_engine.runs.prepared_terminal_rows import Committed
from url4.streaming.protocol import ErrorInfo

_logger = logging.getLogger(__name__)

STOP_CALL_S = 10.0
"""How long one call to the run's queue may take: the append of a terminal, or a bound stop. The
decision store bounds each of its own transactions. WHY no bound on the whole proposal: its steps
may each be slow and still be moving, and one cut after its commit loses its own error text."""


class ProposalNotSettled(RuntimeError):
    """A proposal whose terminal or end report could not be settled yet; it is not acked."""


class PreparedOutcomes:
    """Settles the terminal proposals of prepared root GETs."""

    def __init__(self, stops: PreparedStops) -> None:
        self._stops = stops
        self._terminals = stops.terminals
        self.unbound_proposals = 0
        """Proposals naming an admission that no kind was committed for: unbound."""

    async def settle(self, topic: str, outcome: CandidateOutcome) -> bool:
        """Settle ``outcome`` if it is a proposal the topic's GET holds; False when it is not, so
        the ordinary outcome path takes it.

        Raises:
            ProposalNotSettled: its terminal is not on the stream yet, or its bound stop was not
                sent.
            TimeoutError: the append or the bound stop did not end within `STOP_CALL_S`.
            Whatever the decision store raises: nothing was confirmed (an outage, or a commit
                whose answer was lost and that was not applied).
        """
        admission_id = outcome.admission_id
        if admission_id is None:
            return False
        found = await self._terminals.decision(topic)
        committed = None
        if found is not None and found.admission_id == admission_id:
            committed = await self._terminals.commit(admission_id, KINDS[outcome.status])
        if committed is None:
            # WHY no frame: the topic's GET is not this admission (gone, a marker, or another).
            # INVARIANT: counted only here, after both answers; a store that raised counts nothing.
            self.unbound_proposals += 1
            _logger.warning("prepared proposal unbound topic=%s", topic)
            return False
        async with asyncio.timeout(STOP_CALL_S):
            appended = await self._stops.append(topic, *_frame(committed, outcome))
        if not appended:
            raise ProposalNotSettled(f"the terminal of {topic} is not on its stream yet")
        if outcome.end_report is not None and committed.kind == "stopped":
            await self._apply(topic, committed, outcome.end_report)
        return True

    async def _apply(self, topic: str, committed: Committed, report: EndReport) -> None:
        """Apply an end report to the GET's stop, when one is still owed."""
        if not await self._terminals.stop_pending(committed.admission_id):
            return
        # INVARIANT: the bound stop first, so a completion always follows a stop that was made.
        async with asyncio.timeout(STOP_CALL_S):
            sent = await self._stops.bound_stop(topic)
        if not sent:
            raise ProposalNotSettled(f"the bound stop of {topic} was not sent")
        await self._terminals.complete_ended(committed.admission_id, report.claim_id, report.epoch)


def _frame(
    committed: Committed, outcome: CandidateOutcome
) -> tuple[TerminalStatus, ErrorInfo | None]:
    """The terminal frame this proposal appends: its own when its compare-and-set won."""
    status, fixed = committed_frame(committed.kind)
    if not committed.won or fixed is None:
        return status, fixed
    # WHY the fixed text: an outcome carries a code, not a message. WHY its permanence: a sync
    # prepared GET's 502 keeps only that of the run's own failure (C14); unknown reads as False.
    return outcome.status, ErrorInfo(
        code=outcome.error_code or fixed.code,
        message=fixed.message,
        permanent=bool(outcome.permanent),
    )


__all__ = ["PreparedOutcomes", "ProposalNotSettled"]
