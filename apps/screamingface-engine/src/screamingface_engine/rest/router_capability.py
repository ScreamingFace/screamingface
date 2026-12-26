"""The answer to a raw start whose Router this Engine does not advertise (C12).

FEATURE: Router placement. ``POST /runs`` and the root ``GET /?q=`` take URL4 from any caller, so
each refuses a start that needs a capability ``Settings.advertised_capabilities`` does not name.
INVARIANT: that list is the only switch, read at each request: an operator who withdraws an ID
stops new starts, and a Run already accepted is never read here again, so it drains.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Final

from screamingface_engine.config import ROUTER_CAPABILITY_ID, ROUTER_PLACEMENT_CAPABILITY_ID
from screamingface_engine.world.router_admission import RouterUse

CAPABILITY_MISSING: Final = "engine_capability_missing"
"""The refusal's code, the one the Client gives when it finds the same capability missing."""
CAPABILITY_MISSING_DETAIL: Final = (
    "this Engine does not advertise a capability that this request needs to run a sf.Router"
)
"""The refusal's one detail: it names no part of the request."""

_NEEDS: Final[Mapping[RouterUse, frozenset[str]]] = {
    RouterUse.NONE: frozenset(),
    RouterUse.ROOT: frozenset({ROUTER_CAPABILITY_ID}),
    RouterUse.PLACED: frozenset({ROUTER_CAPABILITY_ID, ROUTER_PLACEMENT_CAPABILITY_ID}),
}


def lacks_capability(advertised: Collection[str], use: RouterUse) -> bool:
    """Whether a start that uses Routers as ``use`` needs an ID that ``advertised`` lacks."""
    return not _NEEDS[use].issubset(advertised)


__all__ = ["CAPABILITY_MISSING", "CAPABILITY_MISSING_DETAIL", "lacks_capability"]
