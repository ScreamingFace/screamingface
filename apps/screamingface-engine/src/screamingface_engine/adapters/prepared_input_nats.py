"""The App's prepared Router input responder (Unit 6, C14): it answers a worker's begin on
`url4.runinput.begin` and a run's read on `url4.runinput.read`, over core NATS.

FEATURE: Unit 6 prepared Router inputs. Every App replica subscribes in one queue group, so each
request reaches one of them; the handlers decide the answer, this adapter only carries it.

INVARIANT: a request with a reply subject gets exactly one answer, a refusal when its handler
fails; a request without one reaches no handler.
INVARIANT: a read's room is the connection's negotiated payload limit less `HEADROOM_BYTES`, so a
read answer always fits one message; the handler refuses a larger one, never cuts it.
INVARIANT: the connection is closed, never drained: nats-py's drain raises while the link is
reconnecting, and every answer is published before its task ends.

LAYERING: a shared leaf like `adapters.runner_slots_nats`. It imports `prepared_begin`,
`prepared_input_wire`, `subjects` and the broker client only; the handlers come from the control
plane, which wires them.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import nats
from nats.errors import Error as NatsError

from screamingface_engine.prepared_begin import BeginAnswer, encode_answer
from screamingface_engine.prepared_input_wire import BUDGET_HEADER, STATUS_HEADER, budget_ms
from screamingface_engine.subjects import (
    PREPARED_INPUT_BEGIN_SUBJECT,
    PREPARED_INPUT_READ_SUBJECT,
)

logger = logging.getLogger(__name__)

QUEUE_GROUP = "url4-app-prepared-inputs"
"""The queue group every App replica serves the two subjects in."""
RETRY_DELAY_S = 5.0
"""How long the serving loop waits before it connects again after a failure."""
MAX_IN_FLIGHT = 32
"""The most answers one replica works on at once; the rest wait in the subscription."""
HEADROOM_BYTES = 1024
"""What a read answer leaves of the payload limit for its status header and framing."""
READ_SUPPRESSED = "prepared input read suppressed"
"""The event a read's bytes that were ready only past their cutoff log, answered ``expired``."""

BeginHandler = Callable[[bytes, str], Awaitable[BeginAnswer]]
"""A begin's answer, from its body and the reply subject its signature covers."""
ReadHandler = Callable[[bytes, int], Awaitable[tuple[str, bytes, float | None]]]
"""A read's status, bytes and the monotonic instant past which none of them may leave (None for
an answer that releases no input bytes), from its body and the room an answer has."""

_Answer = tuple[bytes, dict[str, str] | None]
_Answerer = Callable[[Any, Any], Awaitable[_Answer]]
_UNAVAILABLE_BEGIN: _Answer = (encode_answer(BeginAnswer(refusal="unavailable")), None)
_UNAVAILABLE_READ: _Answer = (b"", {STATUS_HEADER: "unavailable"})


class PreparedInputResponder:
    """Answers begins and reads for the App's process lifetime, on a connection of its own."""

    def __init__(
        self,
        nats_url: str,
        *,
        begin: BeginHandler,
        read: ReadHandler,
        connect: Callable[..., Awaitable[Any]] = nats.connect,
        retry_delay_s: float = RETRY_DELAY_S,
        max_in_flight: int = MAX_IN_FLIGHT,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._url = nats_url
        self._begin, self._read = begin, read
        self._clock = clock
        self._connect = connect
        self._retry_delay_s = retry_delay_s
        self._slots = asyncio.Semaphore(max_in_flight)
        self._answering: set[asyncio.Task[None]] = set()
        self._nc: Any = None

    async def run(self) -> None:
        """Serve both subjects, connecting again after any failure.

        WHY close on every iteration: a lost subscription ends its `async for` normally, so
        `_serve` returns without raising, and its connection must not outlive it.
        """
        while True:
            try:
                await self._serve()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "prepared input responder failed; retrying in %.0fs", self._retry_delay_s
                )
            finally:
                await self._stop_answering()
                await self._close_quietly()
            await asyncio.sleep(self._retry_delay_s)

    async def _serve(self) -> None:
        nc = await self._connect(self._url)
        self._nc = nc
        begins = await nc.subscribe(PREPARED_INPUT_BEGIN_SUBJECT, queue=QUEUE_GROUP)
        reads = await nc.subscribe(PREPARED_INPUT_READ_SUBJECT, queue=QUEUE_GROUP)
        async with asyncio.TaskGroup() as group:
            group.create_task(self._take(nc, begins, self._answer_begin, _UNAVAILABLE_BEGIN))
            group.create_task(self._take(nc, reads, self._answer_read, _UNAVAILABLE_READ))

    async def _take(self, nc: Any, sub: Any, answer: _Answerer, refused: _Answer) -> None:
        async for msg in sub.messages:
            if not msg.reply:
                continue
            # WHY wait for a slot here: a replica that is full stops taking requests, and the
            # rest wait in the subscription instead of piling up as tasks.
            await self._slots.acquire()
            task = asyncio.create_task(self._reply(nc, msg, answer, refused))
            self._answering.add(task)
            task.add_done_callback(self._answered)

    def _answered(self, task: asyncio.Task[None]) -> None:
        self._answering.discard(task)
        self._slots.release()

    async def _reply(self, nc: Any, msg: Any, answer: _Answerer, refused: _Answer) -> None:
        try:
            payload, headers = await answer(nc, msg)
        except Exception:
            # The request body is never logged: a read names a run's inputs.
            logger.exception("a prepared input request failed; answering unavailable")
            payload, headers = refused
        try:
            await nc.publish(msg.reply, payload, headers=headers)
        except NatsError as exc:
            logger.warning("a prepared input answer was not sent: %r", exc)

    async def _answer_begin(self, nc: Any, msg: Any) -> _Answer:
        return encode_answer(await self._begin(msg.data, msg.reply)), None

    async def _answer_read(self, nc: Any, msg: Any) -> _Answer:
        status, data, leave_by = await self._read(msg.data, nc.max_payload - HEADROOM_BYTES)
        if leave_by is None:
            return data, {STATUS_HEADER: status}
        # The cutoff, right before the publish: nothing awaits between this read of the clock and
        # `_reply` handing the answer to the connection.
        remaining_s = leave_by - self._clock()
        budget = budget_ms(remaining_s)
        if budget is None:
            # INVARIANT: no byte past the cutoff; the grant that committed stands, so this is an
            # answer only, never a decision, and the slot's history keeps that grant.
            logger.warning("%s remaining_ms=%.3f", READ_SUPPRESSED, remaining_s * 1000)
            return b"", {STATUS_HEADER: "expired"}
        return data, {STATUS_HEADER: status, BUDGET_HEADER: str(budget)}

    async def _stop_answering(self) -> None:
        # WHY cancel: an answer that has lost its connection reaches nobody, and its requester
        # already treats no answer in time as an outage.
        tasks = list(self._answering)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _close_quietly(self) -> None:
        # INVARIANT: a close that fails must not end `run`; the responder would be gone for good.
        try:
            await self.aclose()
        except Exception:
            self._nc = None
            logger.warning(
                "prepared input responder connection did not close cleanly", exc_info=True
            )

    async def aclose(self) -> None:
        """Close the core connection."""
        if self._nc is not None:
            nc, self._nc = self._nc, None
            await nc.close()


__all__ = [
    "HEADROOM_BYTES",
    "MAX_IN_FLIGHT",
    "QUEUE_GROUP",
    "READ_SUPPRESSED",
    "RETRY_DELAY_S",
    "BeginHandler",
    "PreparedInputResponder",
    "ReadHandler",
]
