"""Which calls of a run can hold text of a private source (SyftHub route, spec D14).

FEATURE: no shared cache for a call that follows the SyftHub route.
WHY (owner decision A10): the request cache of aigateway has no caller in its key, and each
signed-in account can list its stored answers. An answer made from the documents of a private
source must not go there. url4 keeps, for each call, the routes that its input can derive from
(`url4.dag.upstream`), so the Engine turns the cache off for those calls only. A call before the
source, or beside it, keeps the run's own cache policy.

FEATURE: the chat rule (spec D14, point N7). In a chat turn whose recipe names the route, EACH
call follows the source.
WHY: the label of url4 is for one run. A chat caller sends the history again on each turn, and
an earlier answer in that history can repeat the documents. That text comes in as the caller's
text, so it has no label. The recipe is the one sign that the history can hold such text.

INVARIANT: this is the one module that reads the label, and the one place that names the routes
it stands for. A caller asks `follows_private_source()` at the point where it would use a cache.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from screamingface_engine.benchmarks.expression_routes import (
    literal_route_path,
    relative_references,
)
from screamingface_engine.source_credentials import SYFTHUB_ROUTE
from url4 import current_upstream_routes
from url4.core.errors import Url4Error
from url4.core.parser import build

__all__ = ["follows_private_source", "private_source_turn"]

_each_call: ContextVar[bool] = ContextVar("screamingface_engine_private_source_turn", default=False)


def follows_private_source() -> bool:
    """True when the running call can hold text that came from the SyftHub route.

    That is: the call is the route itself, a value that the call received derives from the
    route, the route was called under a step that encloses the call, or the call is in a chat
    turn whose recipe names the route. False outside a run.
    """
    return _each_call.get() or SYFTHUB_ROUTE in current_upstream_routes()


@contextmanager
def private_source_turn(recipe: str) -> Iterator[None]:
    """Run a chat turn: each call inside follows the source when `recipe` names its route."""
    if not _names_the_route(recipe):
        yield
        return
    token = _each_call.set(True)
    try:
        yield
    finally:
        _each_call.reset(token)


def _names_the_route(recipe: str) -> bool:
    """True when `recipe` names the route at any depth, or can name it at run time."""
    try:
        return any(
            _can_be_the_route(reference)
            for reference in relative_references(build(recipe), as_executed=True)
        )
    except (Url4Error, RecursionError):
        # WHY True: a recipe that this walk cannot read gets the wide answer. A call with the
        # cache off costs more; a call with the cache on can put private text in the cache.
        # The chat endpoint refuses a recipe that does not parse (`chat/recipe.py`), so this is
        # a guard for a caller that does not come from there.
        return True


def _can_be_the_route(reference: str) -> bool:
    # WHY the `$` case: url4 fills in the path of a data reference at run time, so `/$x` calls
    # the route when `x` holds its name. The text does not say which route that is.
    path = literal_route_path(reference)
    return path == SYFTHUB_ROUTE if path is not None else "$" in reference
