"""The prepared reader rule of a WebSocket resume (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. A resume on a node where Runs decides prepared GETs reads
with the rule (`ports.PreparedReplay`): at a terminal below the cursor, Runs is asked whether a
prepared GET holds the topic. Held: the read ends with `StreamNotFoundError`, which the connection
sends as `stream_reclaimed`. Not held: the terminal is skipped, as before.

INVARIANT: Runs is asked at that terminal only, never at the attach, so a resume that meets none
reads as before whatever the store's state. A fresh attach, a node without prepared stops and a
binding without the rule (the in-process log of local mode, where no prepared GET runs) never ask.
INVARIANT: no answer is read as neither held nor not held: the log keeps the error's type only,
and the error ends the read, which the connection sends as the transient `stream_failed`.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from functools import partial
from typing import Protocol

from screamingface_engine.ports import PreparedReplay
from url4.streaming.interfaces import EventConsumer
from url4.streaming.protocol import OutboundFrame

_logger = logging.getLogger(__name__)


class PreparedHolders(Protocol):
    """Runs' answer to whether a prepared GET holds a topic (`PreparedStops.holds`)."""

    async def holds(self, topic: str) -> bool: ...


def resume_frames(
    stream: EventConsumer, holders: PreparedHolders | None, topic: str, cursor: int | None
) -> AsyncIterator[OutboundFrame]:
    """The subscription an attach from ``cursor`` reads."""
    if cursor is None or holders is None or not isinstance(stream, PreparedReplay):
        return stream.subscribe(topic, cursor)
    return stream.subscribe_ending_below(topic, cursor, partial(_held, holders, topic))


async def _held(holders: PreparedHolders, topic: str) -> bool:
    try:
        return await holders.holds(topic)
    except Exception as exc:
        _logger.warning("ws resume: prepared GET unknown topic=%s (%s)", topic, type(exc).__name__)
        raise


__all__ = ["PreparedHolders", "resume_frames"]
