"""The one stop path: stop a topic's run and purge its stream (spec §5 `DELETE /`).

Shared by `DELETE /` (`rest.routes`) and `DELETE /runs/{id}` (`rest.runs`, E5 P1 spec D12), so a
Run's cancel stops each Candidate exactly as its own client would.
"""

from __future__ import annotations

import logging
from typing import Final

from screamingface_engine.adapters.jetstream import QueueReadError
from screamingface_engine.auth import ProblemException
from screamingface_engine.runs.prepared_marker_budget import MarkerRefused
from screamingface_engine.runs.prepared_stops import PreparedStops, StopAnswer, Stopper
from screamingface_engine.stopping import stop_topic as core_stop_topic
from url4.streaming.interfaces import EventConsumer, JobRunner

_logger = logging.getLogger(__name__)

# WHY 5 and not the capacity path's constant 1: an unreachable broker is a reconnect or a
# failover in flight, which takes seconds — a client told to retry in 1 s spends its retries
# inside the outage. There is no drain estimate to derive a better value from.
# INVARIANT: every "broker down" 503 (unreadable queue tail, unavailable queue at schedule time)
# uses THIS value; the capacity 503 keeps its drain estimate.
QUEUE_UNAVAILABLE_RETRY_AFTER_S = 5


async def stop_topic(
    job_runner: JobRunner, stream: EventConsumer, topic: str, *, bound: bool = False
) -> None:
    """`stopping.stop_topic`, answering an unreadable queue tail with a retryable 503.

    `bound`: the topic is a Run's Candidate, which the runner must stop even before it has
    any record of the topic (`IdentityAwareJobRunner.stop_bound`).
    """
    try:
        await core_stop_topic(job_runner, stream, topic, bound=bound)
    except QueueReadError:
        # V-2: an unreadable tail used to make `stop()` a SILENT no-op, and this handler
        # fell through to deleting the stream of a possibly-live run while answering 204.
        # The raise keeps the state unchanged and the answer honest: 503, retryable, and
        # the stream deletion does not run.
        raise _unconfirmed("the run queue could not be read; retry") from None


async def stop_root(
    job_runner: JobRunner,
    stream: EventConsumer,
    stops: PreparedStops | None,
    topic: str,
    stopper: Stopper,
) -> None:
    """`DELETE /`: a prepared root GET's stop through Runs' decision (Unit 6, C14), else
    `stop_topic`. ``stopper``: the verified caller and its capability's signed ``exp``.

    INVARIANT: while prepared stops are on (``stops``), every root stop asks Runs first, because
    the topic alone does not show whether a prepared GET holds it; a store that cannot answer
    stops nothing and answers 503. With none, the stop is the legacy one with no new lookup.
    INVARIANT: a marker the budget refused is the same 503, with the budget's own estimate.
    """
    if stops is not None:
        try:
            answer = await stops.stop(topic, stopper)
        except MarkerRefused as refused:
            raise _unconfirmed(_UNCONFIRMED, refused.retry_after_s) from None
        except Exception as exc:
            # INVARIANT: the type only; a driver's text is not this log's to keep.
            _logger.warning("root stop not decided topic=%s (%s)", topic, type(exc).__name__)
            raise _unconfirmed(_UNCONFIRMED) from None
        if answer is StopAnswer.NOT_SENT:
            raise _unconfirmed(_UNCONFIRMED)
        if answer is StopAnswer.STOPPED:
            return
    await stop_topic(job_runner, stream, topic)


# WHY one detail for every unconfirmed stop: it names neither a quota nor the storage behind it.
_UNCONFIRMED: Final = "the stop could not be confirmed; retry"


def _unconfirmed(
    detail: str, retry_after_s: int = QUEUE_UNAVAILABLE_RETRY_AFTER_S
) -> ProblemException:
    return ProblemException(
        status=503,
        title="Service Unavailable",
        detail=detail,
        headers={"Retry-After": str(retry_after_s)},
    )


__all__ = ["QUEUE_UNAVAILABLE_RETRY_AFTER_S", "stop_root", "stop_topic"]
