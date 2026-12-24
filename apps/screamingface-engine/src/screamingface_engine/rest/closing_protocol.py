"""The Engine's HTTP/1.1 protocol: uvicorn's httptools one, plus a close with no answer (C14).

FEATURE: Unit 6 prepared Router inputs, explicit preparation: a PUT whose body stalls ends with
zero bytes on the Engine's own server (`cli._run_server`), not with an answer.
WHY each request's own close, bound when its head is parsed: with pipelining the protocol's
``cycle`` is already the next request's while this one runs, so a close that marked it would
leave this request unmarked, and uvicorn would answer it a 500 on a closed connection.
WHY ``transport.close`` and never ``abort``: ``close`` writes what is buffered before its FIN, so
an earlier pipelined answer still arrives whole; ``abort`` would drop it.
INVARIANT: only the pinned httptools protocol is ever replaced (`engine_protocol`).
"""

from __future__ import annotations

import asyncio
from functools import partial

from uvicorn.protocols.http.httptools_impl import HttpToolsProtocol, RequestResponseCycle

from screamingface_engine.rest.close_unanswered import EXTENSION


class UnansweredCloseProtocol(HttpToolsProtocol):
    """`HttpToolsProtocol`, offering each request the close of `rest.close_unanswered`."""

    def on_headers_complete(self) -> None:
        earlier = self.cycle
        super().on_headers_complete()
        # WHY the identity test: an upgrade request makes no cycle, and keeps the earlier one.
        if self.cycle is not earlier:
            offer: dict[object, object] = {"close": partial(_close, self.cycle)}
            self.cycle.scope.setdefault("extensions", {})[EXTENSION] = offer


def _close(cycle: RequestResponseCycle) -> bool:
    """Close ``cycle``'s connection with nothing more written; False once its answer started."""
    if cycle.response_started:
        return False
    # WHY each flag: no interim 100 is written after this, `send` writes nothing (so no 500 and
    # no error log when the App then returns), and a pending `receive` wakes to a disconnect.
    cycle.waiting_for_100_continue = False
    cycle.disconnected = True
    cycle.message_event.set()
    cycle.transport.close()
    return True


def engine_protocol(loaded: type[asyncio.Protocol]) -> type[asyncio.Protocol]:
    """The protocol the Engine serves with, in place of the one uvicorn loaded.

    Raises:
        RuntimeError: ``loaded`` is not the pinned httptools protocol, so the start fails closed.
    """
    if loaded is not HttpToolsProtocol:
        raise RuntimeError(f"the Engine serves HTTP with httptools only, not {loaded.__name__}")
    return UnansweredCloseProtocol


__all__ = ["UnansweredCloseProtocol", "engine_protocol"]
