"""Which routes of the Engine's node can run a recipe, read from their text alone (C12).

FEATURE: Router placement. A start is refused when it needs a Router capability that the Engine does
not advertise. A route here can run a Router that url4's scan of the start does not show, so the
text test before that scan and the reading of its report judge a route by the same rules.
"""

from __future__ import annotations

import re
from typing import Final
from urllib.parse import unquote_plus

from screamingface_engine.job_env import ROUTER_ROUTE_PREFIX, spells_router
from screamingface_engine.source_credentials import SYFTHUB_ROUTE
from screamingface_engine.world.classification import CLASSIFY_ROUTE
from screamingface_engine.world.config import DEFAULT_EVAL_PATH
from screamingface_engine.world.prepared_marker import EXPRESSION_INTENT_ROUTES
from screamingface_engine.world.routing import ROUTE_ANSWER_ROUTE

BENCHMARK_ROUTES: Final = "/benchmarks/"
"""What every route a Benchmark protocol calls starts with."""

_NODE_SHELVES: Final = f"{DEFAULT_EVAL_PATH}/"
_RECIPE_ROUTES: Final = (ROUTER_ROUTE_PREFIX, DEFAULT_EVAL_PATH, *EXPRESSION_INTENT_ROUTES)
_ENGINE_ROUTES: Final = (CLASSIFY_ROUTE, ROUTE_ANSWER_ROUTE, SYFTHUB_ROUTE)
_ENGINE_PREFIXES: Final = (BENCHMARK_ROUTES, "/ensemble/")
# WHY not after a letter: there it is a part of a longer address, `/ensemble/router/v1/...`.
_NODE_CALL: Final = re.compile(rf"(?<!\w){re.escape(DEFAULT_EVAL_PATH)}", re.ASCII)
_NODE_READ: Final = re.compile(
    r"[^?]*\?(?:processor=(?P<processor>[\w.-]+(?:/[\w.-]+)*)&)?q=(?P<recipe>[^(&]+)", re.ASCII
)


def is_node_address(path: str) -> bool:
    """Whether a call of ``path`` is one the node evaluates whole as an expression of its own."""
    route = path.partition("?")[0]
    return route == DEFAULT_EVAL_PATH or route.startswith(_NODE_SHELVES)


def stated_recipe(address: str) -> str | None:
    """The whole expression that a read of the node's own ``address`` evaluates; None when the
    address does not state it whole, or states more than a processor beside it.

    WHY these forms only: with no bare parenthesis in it url4 decodes the query in one way, and any
    other param would join the expression.
    """
    stated = _NODE_READ.fullmatch(address) if is_node_address(address) else None
    if stated is None or could_be_recipe_route(f"/{stated['processor'] or 'none'}"):
        return None
    return unquote_plus(stated["recipe"])


def is_recipe_address(path: str) -> bool:
    """Whether ``path`` is a route that is given a recipe, with or without a query."""
    return path.partition("?")[0] in EXPRESSION_INTENT_ROUTES


def is_model_route(path: str) -> bool:
    """Whether ``path`` can only be a Model's: it is none of the routes the Engine mounts beside
    them. The node's own address is not judged here: `is_node_address` is asked of every call."""
    return path not in _ENGINE_ROUTES and not path.startswith(_ENGINE_PREFIXES)


def could_be_recipe_route(address: str) -> bool:
    """Whether ``address``, stated up to its first reference, can become one that runs a Router
    step or a recipe: `/data/$item` cannot."""
    stated = address.partition("$")[0]
    return any(stated.startswith(route) or route.startswith(stated) for route in _RECIPE_ROUTES)


def needs_reading(url4: str) -> bool:
    """Whether ``url4`` can run a Router or a C19 mark: a text test, which errs toward True.

    WHY more than `spells_router`: a call by address can carry a recipe built from parts, or
    encoded any number of times, that spells no Router. The address itself is always spelled: url4
    refuses an encoded one, and one built from parts has a ``$``, which `classify_root` never calls
    ordinary.
    INVARIANT: the worker's fence, `needs_router_spec_version`, finds whatever this finds, and an
    address built from parts too: no `classify_root` stands before it.
    """
    return (
        spells_router(url4)
        or _NODE_CALL.search(url4) is not None
        or any(route in url4 for route in EXPRESSION_INTENT_ROUTES)
    )


__all__ = [
    "BENCHMARK_ROUTES",
    "could_be_recipe_route",
    "is_model_route",
    "is_node_address",
    "is_recipe_address",
    "needs_reading",
    "stated_recipe",
]
