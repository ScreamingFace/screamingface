"""Ending a request with no byte of an answer, where its server offers that (C14).

FEATURE: Unit 6 prepared Router inputs, explicit preparation.
WHY an ASGI scope extension: an App cannot close its connection through ASGI without answering.
The Engine's own server (`rest/closing_protocol.py`) offers the close on each request's scope, so
a route asks for it without importing the server; any other server offers nothing, and the route
answers as before.
"""

from __future__ import annotations

from typing import Final

from starlette.types import Scope

# The scope extension's name; its value is a mapping whose ``"close"`` is the request's close.
EXTENSION: Final = "screamingface.close_unanswered"


def close_unanswered(scope: Scope) -> bool:
    """Close this request's connection before any byte of its answer.

    INVARIANT: nothing more is written on the connection once this returns True; an earlier
    pipelined answer already written still arrives whole.

    Returns:
        True once the connection is closing; False when its server offers no close or its
        answer has already started, and the caller answers as usual.
    """
    offer = scope.get("extensions", {}).get(EXTENSION, {})
    close = offer.get("close")
    return bool(close()) if callable(close) else False


__all__ = ["EXTENSION", "close_unanswered"]
