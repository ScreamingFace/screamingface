"""A prepared root GET's ending, proposed to the App instead of appended (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. A worker never writes the terminal of a prepared root
GET. Each ending its supervisor decides (its child's own outcome, the exit's classification, a
refusal before any child) is proposed on the outcome channel naming the GET's admission; the App
commits the first proposal or stop and appends the committed kind (`runs.prepared_outcomes`).

INVARIANT: a proposal is published with the channel's confirmation. A refusal the channel may
outgrow (unreachable, full, no answer in time) is published again, with backoff, until
`PROPOSAL_WINDOW_S` after the run ended; the caller acks the job only after that. A copy stored
without a confirmation is a duplicate the App settles once.
INVARIANT: while a proposal waits, its job is kept in progress, so no copy is delivered for a run
whose ending is on its way.
INVARIANT: an end report names the claim and epoch of the grant a child was launched with, and
rides only the proposals that follow that launch.

LAYERING: the worker's.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Final, Protocol
from uuid import UUID

from screamingface_engine import job_env
from screamingface_engine.candidate_outcomes import (
    CandidateOutcome,
    EndReport,
    OutcomeNotAccepted,
    within_cap,
)
from screamingface_engine.ports import TerminalStatus
from screamingface_engine.prepared_grant_token import read_grant

logger = logging.getLogger(__name__)

PROPOSAL_WINDOW_S: Final = 3600.0
"""How long after a run ended its proposal is published again while the channel refuses it.

WHY an hour: it outlasts a broker restart or a full stream being drained, and stays far inside the
time the App waits before it settles an unset GET as lost. Provisional until tuned.
"""
FIRST_DELAY_S: Final = 1.0
MAX_DELAY_S: Final = 30.0
"""The longest wait between two publishes; under the queue's 60 s ack wait, so the job's
in-progress mark is renewed before it could lapse."""


class _Publishes(Protocol):
    async def publish(self, topic: str, outcome: CandidateOutcome) -> None: ...


@dataclass(frozen=True, slots=True)
class PreparedGet:
    """A prepared root GET this worker holds.

    ``admission_id`` is None only for a marked message whose id does not parse: it is still a
    prepared GET, so nothing is appended for it, and nothing can be proposed either.
    """

    admission_id: UUID | None
    in_progress: Callable[[], Awaitable[None]] = field(repr=False, compare=False)
    end_report: EndReport | None = None


def prepared_get(
    env: Mapping[str, str], in_progress: Callable[[], Awaitable[None]]
) -> PreparedGet | None:
    """The prepared root GET a run's message names; None for any other start."""
    if not job_env.prepared_get_from_env(env):
        return None
    try:
        admission_id: UUID | None = UUID(env[job_env.PREPARED_ADMISSION])
    except ValueError:
        admission_id = None
    return PreparedGet(admission_id, in_progress)


def end_report_of(grant: str | None) -> EndReport | None:
    """The end report of a child launched with ``grant``: its claim and epoch."""
    claim = None if grant is None else read_grant(grant)
    return None if claim is None else EndReport(claim.claim_id, claim.epoch)


def exit_proposal(
    child: CandidateOutcome | None,
    classified: tuple[TerminalStatus, str, str] | None,
    *,
    clean_exit: str,
) -> CandidateOutcome:
    """The one proposal for a child's exit: its own outcome, else the exit's classification.

    WHY a failure for a clean exit with neither: the supervisor cannot tell a child that stepped
    aside from one whose report was lost, and either way it decided nothing the App can commit.
    """
    if child is not None:
        return child
    if classified is None:
        return CandidateOutcome("failed", clean_exit)
    status, code, _ = classified
    return CandidateOutcome(status, code)


class PreparedProposals:
    """Publishes prepared GET proposals and waits for the channel to confirm each."""

    def __init__(
        self,
        channel: _Publishes | None,
        *,
        window_s: float = PROPOSAL_WINDOW_S,
        first_delay_s: float = FIRST_DELAY_S,
        max_delay_s: float = MAX_DELAY_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._channel = channel
        self._window_s = window_s
        self._first_delay_s = first_delay_s
        self._max_delay_s = max_delay_s
        self._clock = clock

    async def propose(self, topic: str, get: PreparedGet, outcome: CandidateOutcome) -> None:
        """Propose ``outcome`` for ``get`` and return once the channel took it, refused it for
        good, or the window passed. Raises only a cancel."""
        channel, admission_id = self._channel, get.admission_id
        if channel is None or admission_id is None:
            logger.error(
                "the ending of prepared GET %s cannot be proposed; nothing is written for it", topic
            )
            return
        proposal = within_cap(
            topic, replace(outcome, admission_id=admission_id, end_report=get.end_report)
        )
        deadline = self._clock() + self._window_s
        delay = self._first_delay_s
        while not await _offered(channel, topic, proposal):
            if self._clock() + delay > deadline:
                logger.error(
                    "the proposal of %s was not taken within %.0f s; its job is acked with its "
                    "state unknown",
                    topic,
                    self._window_s,
                )
                return
            await _keep(get, topic)
            await asyncio.sleep(delay)
            delay = min(delay * 2, self._max_delay_s)


async def _offered(channel: _Publishes, topic: str, proposal: CandidateOutcome) -> bool:
    """Whether nothing more can be done: the channel confirmed it, or refused it for good."""
    try:
        await channel.publish(topic, proposal)
    except OutcomeNotAccepted as exc:
        logger.warning("the proposal of %s was not taken (%r); publishing it again", topic, exc)
        return False
    except Exception:
        logger.exception("the proposal of %s was refused", topic)
    return True


async def _keep(get: PreparedGet, topic: str) -> None:
    """Keep the job in progress; a mark that fails is not a reason to stop proposing."""
    try:
        await get.in_progress()
    except Exception as exc:
        logger.warning("the job of %s was not marked in progress (%r)", topic, exc)


__all__ = [
    "PROPOSAL_WINDOW_S",
    "PreparedGet",
    "PreparedProposals",
    "end_report_of",
    "exit_proposal",
    "prepared_get",
]
