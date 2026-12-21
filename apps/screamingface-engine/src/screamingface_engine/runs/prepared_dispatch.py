"""A Run's marked Candidate: the driver's last look at its admission slot, then its start (Unit 6).

FEATURE: Unit 6 prepared Router inputs (C14), a registered Run. The driver sends a Candidate
through `schedule_prepared_candidate`, never as an ordinary start, unless `prepared_start` proves
its start ordinary, so the run it queues carries the admission its Run committed at registration.

INVARIANT (proof): an absent slot, or a store with no prepared inputs, never proves a start
ordinary. Only the lexical read, or the run's own scan made again here off the event loop and
reading all of the start with no site found, does; a start sent to a slot it lacks is refused.

INVARIANT (order): the slot is read before the capacity check, so a full queue never masks a
refusal. A slot no worker could read is refused for good: the driver fails the Candidate with the
refusal's code, and nothing is reserved or sent.
INVARIANT: a registry error while reading the slot, a full or unreadable queue at the capacity
check, or a publish the broker proves it stored nothing of, sends nothing, and the driver sends
the same start again (E5 P2 spec D6).
INVARIANT (no resend): a publish whose fate is unknown (`PublishOutcomeUnknown`) is not sent
again. The start answers as sent: the worker's claim, or the Run's stop, settles the Candidate.
WHY: a copy that reached a worker after the first one read the slot's inputs would be refused by
the claim fence, and its worker would fail a Candidate whose first copy may still succeed. A
publish refused for good sent nothing, and fails the Candidate.

LAYERING: control plane (`runs`).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from functools import partial
from uuid import UUID

from screamingface_engine.catalog.admission import RunModelAdmission
from screamingface_engine.ports import IdentityAwareJobRunner, Reserve
from screamingface_engine.runner_queue import PublishOutcomeUnknown, RunQueueUnavailable
from screamingface_engine.runs.scan_pool import PREPARED_SCAN
from screamingface_engine.scheduling import schedule_prepared_run
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.gateway_endpoints import prepared_root_sources
from screamingface_engine.world.prepared_marker import Marking, classify_root
from url4.streaming.protocol import CachePolicy

logger = logging.getLogger(__name__)

type SlotOf = Callable[[str, int], Awaitable[UUID]]
"""The admission of a Run's Candidate slot, or the refusal the driver fails it with
(`DriverRegistry.prepared_slot`)."""


async def prepared_start(url4: str) -> bool:
    """Whether a Candidate start goes through its admission slot: True unless it is proven
    ordinary, by the lexical read or by its run's own scan.

    Raises:
        ScanBusy: every scan slot is taken: nothing was read or sent, and the start goes again.
    """
    marking = classify_root(url4)
    if marking is not Marking.AMBIGUOUS:
        return marking is Marking.PREPARED
    try:
        # WHY the module's pool, read at each call: the one the App's own scans share.
        sources = await PREPARED_SCAN.run(partial(prepared_root_sources, url4, question=False))
    except RunnerRequestError:
        # INVARIANT: never ordinary: a start the scan cannot read whole may hold a site.
        return True
    return sources is not None


class _Dispatch:
    """One start's admission: the slot first, then the capacity check."""

    def __init__(self, slot_of: SlotOf, run_id: str, index: int) -> None:
        self._slot_of = slot_of
        self._run_id = run_id
        self._index = index
        self.reserved = False

    async def admit(self, reserve: Reserve) -> UUID:
        admission_id = await self._slot_of(self._run_id, self._index)
        await reserve()
        self.reserved = True
        return admission_id


async def schedule_prepared_candidate(
    slot_of: SlotOf,
    run_id: str,
    index: int,
    job_runner: IdentityAwareJobRunner,
    model_admission: RunModelAdmission | None,
    topic: str,
    url4: str,
    deadline_s: int,
    *,
    cache: CachePolicy,
    traceparent: str | None = None,
    identity: Mapping[str, str] | None = None,
    answer_seed: int | None = None,
    client_version: str | None = None,
    source_credentials: Mapping[str, str] | None = None,
    capture: bool = False,
    replay_frozen_copy: str | None = None,
    result_prefix: str | None = None,
    exclusive: bool = False,
    deadline_at: datetime | None = None,
) -> None:
    """Start the Run's marked Candidate ``index`` as `scheduling.schedule_run` starts another.

    Raises:
        What ``slot_of`` raises: a refusal for good, or a registry error.
        What `scheduling.schedule_prepared_run` raises, but a `RunQueueUnavailable` caused by
            `PublishOutcomeUnknown` after the capacity check: that publish may have queued the
            run, and is never sent again.
    """
    dispatch = _Dispatch(slot_of, run_id, index)
    try:
        await schedule_prepared_run(
            job_runner,
            model_admission,
            topic,
            url4,
            deadline_s,
            admit=dispatch.admit,
            cache=cache,
            traceparent=traceparent,
            identity=identity,
            answer_seed=answer_seed,
            client_version=client_version,
            capture=capture,
            replay_frozen_copy=replay_frozen_copy,
            source_credentials=source_credentials,
            result_prefix=result_prefix,
            exclusive=exclusive,
            deadline_at=deadline_at,
        )
    except RunQueueUnavailable as exc:
        if not (dispatch.reserved and isinstance(exc.__cause__, PublishOutcomeUnknown)):
            raise
        logger.warning("the start of %s may be queued; it is not sent again", topic, exc_info=True)


__all__ = ["SlotOf", "prepared_start", "schedule_prepared_candidate"]
