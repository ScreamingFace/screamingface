"""The frames of a prepared root GET's child: fenced on its own, unpipelined, never its terminal.

FEATURE: Unit 6 prepared Router inputs (C14). A prepared root GET's terminal is the App's: the
child's ending travels its control pipe, its supervisor proposes it, and the App appends the kind
it commits. Every other frame the child appends itself, under a fence of its own.

INVARIANT: no terminal frame of the child reaches the subject. The lifecycle's terminal is taken
as published and kept here, so the run's verdict is still read from it.
INVARIANT: each frame is appended right after the child's own previous frame (an empty subject for
the first), and `publish` returns only once the broker answered it. A frame sent before the one
ahead of it was stored could land after a terminal that took that one's place.
INVARIANT: a refused append ends the child's publishing: it raises once, so the run stops, and
every later frame is dropped. The subject then holds a frame the child did not write, which only
a terminal can be.
INVARIANT: a write whose answer was lost raises and moves nothing, as `EventPublisher.publish`
asks: the lifecycle gives its number to the next frame, which is fenced on the same frame, so it is
refused if the lost one was stored and takes its place if not.

LAYERING: the runner's; the broker sits behind `_Appends`.
"""

from __future__ import annotations

import logging
from typing import Protocol

from url4.streaming.interfaces import EventPublisher
from url4.streaming.protocol import OutboundFrame, TerminatedEvent

logger = logging.getLogger(__name__)


class FrameRefused(RuntimeError):
    """The broker stored another frame where this child's next one belonged."""


class _Appends(Protocol):
    async def ensure_stream(self, topic: str) -> None: ...

    async def append_after(self, topic: str, event: OutboundFrame, *, after: int) -> int | None: ...


class FencedFrames(EventPublisher):
    """The publisher a prepared root GET's run writes through."""

    def __init__(self, broker: _Appends) -> None:
        self._broker = broker
        # The stream sequence of the child's last stored frame; 0 until it stored one.
        self._after = 0
        self._refused = False

    async def ensure_stream(self, topic: str) -> None:
        await self._broker.ensure_stream(topic)

    async def publish(self, topic: str, event: OutboundFrame) -> None:
        if isinstance(event, TerminatedEvent) or self._refused:
            return
        stored = await self._broker.append_after(topic, event, after=self._after)
        if stored is None:
            self._refused = True
            logger.warning("%s holds a frame this run did not write; it publishes no more", topic)
            raise FrameRefused(topic)
        self._after = stored

    def dropped(self, topic: str) -> bool:
        """Whether this run's publishing was ended by a refusal: its outcome is not its own."""
        return self._refused


__all__ = ["FencedFrames", "FrameRefused"]
