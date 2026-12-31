"""A JetStream publish that ends in bounded time and leaves nothing behind in a shared client.

FEATURE: a detached Run (OME-1837), E5 P2 spec R6. An outcome is published again until the stream
takes it, so a broker outage means many publishes that fail, on a connection the process keeps.

WHY not `JetStreamContext.publish`: it goes through nats-py's `Client.request`, which registers the
awaited reply before it sends and forgets it only when the wait itself ends. A send refused outright
(a full reconnect buffer, a payload over the limit) never starts the wait, so each one leaked an
entry for the client's life.

LAYERING: a shared leaf, beside `adapters.jetstream`. It knows NATS, not outcomes.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Coroutine
from typing import Any
from uuid import uuid4

from nats.aio.client import Client
from nats.aio.msg import Msg
from nats.errors import TimeoutError as NatsTimeoutError
from nats.js.api import Header, PubAck
from nats.js.errors import APIError, NoStreamResponseError

# How long `within` waits for a cancelled call to end before it cancels it again.
_CANCEL_AGAIN_S = 0.05
_NO_RESPONDERS = "503"


async def within[T](budget_s: float, work: Coroutine[Any, Any, T]) -> T:
    """Run ``work`` for at most ``budget_s``; past it, raise nats-py's `TimeoutError`.

    INVARIANT: ``work`` has ended when this returns or raises, the caller's own cancel included.
    WHY not `asyncio.timeout`: it cancels once, and nats-py swallows a cancel that arrives while it
    forces a flush, so the call would go on to its next wait. This cancels until the call ends.
    """
    task = asyncio.create_task(work)
    try:
        await asyncio.wait({task}, timeout=budget_s)
    finally:
        await _end(task)
    if task.cancelled():
        raise NatsTimeoutError
    return task.result()


async def _end(task: asyncio.Task[Any]) -> None:
    """Cancel ``task`` until it ends.

    WHY a cancel of the caller waits too: bounded calls nest, and the outer one cancels the inner
    one again and again. Leaving on the second cancel would leave ``task`` running.
    """
    cancelled: asyncio.CancelledError | None = None
    while not task.done():
        task.cancel()
        try:
            await asyncio.wait({task}, timeout=_CANCEL_AGAIN_S)
        except asyncio.CancelledError as exc:
            cancelled = exc
    if not task.cancelled():
        # WHY read here: a caller that is cancelled never looks, and asyncio would log the failure
        # as one nobody handled.
        task.exception()
    if cancelled is not None:
        raise cancelled


class PubAckInbox:
    """Publishes to JetStream and awaits each acknowledgement on an inbox of its own."""

    def __init__(self) -> None:
        # The acknowledgements awaited now, by the last token of their reply subject.
        self.pending: dict[str, asyncio.Future[Msg]] = {}
        self._client: Client | None = None
        self._prefix = ""

    async def publish(self, client: Client, subject: str, payload: bytes) -> None:
        """Publish ``payload`` and return once the stream stored it.

        Raises `NoStreamResponseError` when no stream listens to ``subject``, and the broker's
        `APIError` when the stream refused it. The caller bounds the wait (`within`).
        """
        await self._listen(client)
        token = uuid4().hex
        reply: asyncio.Future[Msg] = asyncio.get_running_loop().create_future()
        self.pending[token] = reply
        try:
            await client.publish(subject, payload, reply=f"{self._prefix}.{token}")
            _raise_if_cancelled()
            message = await reply
        finally:
            # INVARIANT: however the publish ends, its reply is awaited no more.
            del self.pending[token]
            reply.cancel()
        _check(message)

    async def _listen(self, client: Client) -> None:
        if self._client is client:
            return
        # WHY set first: `subscribe` queues its command before it first waits, so a publish that
        # runs meanwhile already follows it on the wire, and must not subscribe a second time.
        self._client, self._prefix = client, client.new_inbox()
        await client.subscribe(f"{self._prefix}.*", cb=self._on_reply)
        _raise_if_cancelled()

    async def _on_reply(self, message: Msg) -> None:
        reply = self.pending.get(message.subject.rsplit(".", 1)[-1])
        # A reply nobody awaits is a late one: its publish was already reported as not accepted.
        if reply is not None and not reply.done():
            reply.set_result(message)


def _raise_if_cancelled() -> None:
    """Honor a cancel that nats-py swallowed while it forced a flush."""
    task = asyncio.current_task()
    if task is not None and task.cancelling():
        raise asyncio.CancelledError


def _check(message: Msg) -> None:
    if (message.headers or {}).get(Header.STATUS) == _NO_RESPONDERS:
        raise NoStreamResponseError
    answer = json.loads(message.data)
    if "error" in answer:
        # `from_error` raises the class that fits the code.
        raise APIError.from_error(answer["error"])
    # INVARIANT: only an answer that names the stored message is an acceptance; without its stream
    # and sequence this raises `TypeError`, as nats-py's own publish does.
    PubAck.from_response(answer)


__all__ = ["PubAckInbox", "within"]
