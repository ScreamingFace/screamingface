"""The step that converted a live Router error (C11, C13).

FEATURE: the inline and report readers share the origin of a terminal error.
INVARIANT: only the exact error converted at JOIN is recognized as its failure.
WHY: a weak key keeps the error's type and wire form and expires with the error.
WHY: this registry needs no URL4 import; the endpoint constructs the error.
"""

from __future__ import annotations

import weakref

from screamingface_engine.world.router_steps import ROUTER_JOIN_ROUTE

_RAISED_AT: weakref.WeakKeyDictionary[BaseException, str] = weakref.WeakKeyDictionary()


def note_raised_at(error: BaseException, route: str) -> None:
    """Record a converted error whose weak reference hashes by identity."""
    _RAISED_AT[error] = route


def raised_by_router_join(error: BaseException) -> bool:
    """Recognize the same live error that the JOIN converted."""
    try:
        return _RAISED_AT.get(error) == ROUTER_JOIN_ROUTE
    except TypeError:
        return False


__all__ = ["note_raised_at", "raised_by_router_join"]
