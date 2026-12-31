"""One pull of the outcome stream's durable consumer, each call in bounded time (OME-1785).

FEATURE: first-class Runs, E5 P1 spec R4. LAYERING: a shared leaf, beside `adapters.jetstream`.
"""

from __future__ import annotations

import asyncio
import contextlib
import random

from nats.aio.msg import Msg
from nats.js import JetStreamContext
from nats.js.api import ConsumerInfo

from screamingface_engine.adapters.nats_pub_ack import within
from screamingface_engine.outcome_flow import OutcomeBacklog, OutcomeFlow

CALL_TIMEOUT_S = 5.0
"""How long connecting, declaring the stream, binding a pull or a probe may take, each."""
FETCH_WINDOW_S = 5.0
_MIN_WINDOW_S = 0.2
_LATE_S = 2.0
_UNSUBSCRIBE_TIMEOUT_S = 2.0
_FETCH_BATCH = 64
_PAUSE_S = 0.5


def backlog_of(info: ConsumerInfo) -> OutcomeBacklog:
    # WHY the consumer's sequences: a delivery made again raises them, the stream's it does not.
    return OutcomeBacklog(
        pending=info.num_pending or 0,
        ack_pending=info.num_ack_pending or 0,
        redelivered=info.num_redelivered or 0,
        delivered=info.delivered.consumer_seq if info.delivered else 0,
        ack_floor=info.ack_floor.consumer_seq if info.ack_floor else 0,
    )


def fetch_window_s(ack_wait_s: float) -> float:
    """How long one fetch waits for messages. WHY well under `ack_wait`: an outcome that comes early
    in the window has used up little of it when the writer gets it."""
    return min(FETCH_WINDOW_S, max(_MIN_WINDOW_S, ack_wait_s / 3.0))


def message_key(msg: Msg) -> str:
    """Names a message, the same in each delivery of it. WHY its time too: a stream deleted and made
    again counts from 1 again, and the writer may still hold a message of the old one."""
    metadata = msg.metadata
    return f"{metadata.sequence.stream}@{metadata.timestamp.isoformat()}"


async def fetch(
    sub: JetStreamContext.PullSubscription, flow: OutcomeFlow, window_s: float
) -> list[Msg]:
    """The next messages, no more than the writer has room for, or none when ``window_s`` passed
    without any."""
    batch = flow.room(_FETCH_BATCH)
    if not batch:
        await asyncio.sleep(_PAUSE_S)
        return []
    started = flow.clock()
    try:
        # WHY bounded twice: nats-py's own window does not cover its wait to send the request.
        msgs = await within(window_s + _LATE_S, sub.fetch(batch, timeout=window_s))
    except TimeoutError:
        # An empty stream is a result, not an error: nats-py raises on an empty window.
        msgs = []
    flow.fetched(map(message_key, msgs))
    if not msgs and flow.clock() - started < min(_PAUSE_S, window_s / 2):
        # The broker refused the pull at once (409, 503): never ask again in a tight loop.
        await asyncio.sleep(_PAUSE_S * random.uniform(0.5, 1.5))
    return msgs


async def unsubscribe(sub: JetStreamContext.PullSubscription) -> None:
    """End a pull. Suppressed, so a broker already gone never replaces the error or the cancel that
    ended the consumer."""
    with contextlib.suppress(Exception):
        await within(_UNSUBSCRIBE_TIMEOUT_S, sub.unsubscribe())


__all__ = [
    "CALL_TIMEOUT_S",
    "backlog_of",
    "fetch",
    "fetch_window_s",
    "message_key",
    "unsubscribe",
]
