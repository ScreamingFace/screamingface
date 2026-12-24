"""The positions of a sf.Router: where a recipe can hold one, and the refusals (C18).

FEATURE: Router placement, the direct root Fusion member. A sf.Router runs at the root, or as a
direct member of the one sf.Fanout block that is the whole recipe and that sf.Synthesize closes.
Every other place refuses it while the recipe is written, with a message that names the position.
INVARIANT: an existing refusal of the same value comes first; these rows follow the contract's
table order.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from screamingface._surface.source_positions import _children, holds_source

if TYPE_CHECKING:
    from collections.abc import Sequence

    from screamingface._surface.chain import Pipeline, Step
    from screamingface._surface.fanout import Fanout
    from screamingface.recipe import Recipe

_ONLY = "in this version a sf.Router runs only at the root or as a member of the root sf.Fusion"


def router_refused(position: str) -> str:
    """The message of a refused position: ``position`` names the piece and its place."""

    return f"{position} cannot hold a sf.Router: {_ONLY}"


def is_router(value: object) -> bool:
    # WHY lazy: router.py builds on screamingface.recipe, as recipe.py does.
    from screamingface._surface.router import Router

    return isinstance(value, Router)


def holds_router(value: object) -> bool:
    """Whether ``value`` is, or holds at any depth, a sf.Router."""

    pending: list[object] = [value]
    while pending:
        item = pending.pop()
        if is_router(item):
            return True
        pending.extend(_children(item))
    return False


def accepts_router(value: object, position: str, *, allowed: bool) -> bool:
    """Whether ``value`` is a Router that ``position`` takes; False for a value with no Router.

    Raises:
        TypeError: ``value`` is or holds a Router that ``position`` does not take.
    """

    if allowed and is_router(value):
        return True
    if holds_router(value):
        raise TypeError(router_refused(position))
    return False


def check_router_members(members: Sequence[Recipe]) -> None:
    """What a sf.Fanout with a Router member cannot hold, one table row after the other."""

    # WHY lazy: gate.py and router.py build on this module's callers.
    from screamingface._surface.gate import is_skip_member
    from screamingface._surface.router import Router

    routers = [(i, item) for i, item in enumerate(members, 1) if isinstance(item, Router)]
    if not routers:
        return
    prepared = next((i for i, item in routers if item._prepared is not None), None)
    if prepared is not None:
        raise ValueError(
            f"sf.Fanout member {prepared} cannot be a sf.Router with a prepared definition: in "
            "this version a prepared sf.Router runs only at the root"
        )
    subset = next((i for i, item in routers if item.select == "all"), None)
    if subset is not None:
        raise ValueError(
            f'sf.Fanout member {subset} cannot be a sf.Router with select="all": in this version '
            "a sf.Router member selects one candidate"
        )
    source = next((i for i, item in enumerate(members, 1) if holds_source(item)), None)
    if source is not None:
        raise ValueError(
            f"sf.Fanout member {source} cannot hold a sf.DataSource or a sf.Model with context=: "
            "in this version a sf.Fanout with a sf.Router member reads no source"
        )
    skip = next((i for i, item in enumerate(members, 1) if is_skip_member(item)), None)
    if skip is not None:
        raise ValueError(
            f"sf.Fanout member {skip} cannot be a skip-Gate member beside a sf.Router member: in "
            "this version a sf.Fanout with a sf.Router member has no skip member"
        )


def check_router_block(
    fanout: Fanout, judge: Step | None, narrow: tuple[Step, ...], terminal: Step
) -> None:
    """A block with a Router member is closed by one sf.Synthesize and nothing else."""

    # WHY lazy: synthesize.py builds on chain.py, which calls this.
    from screamingface._surface.synthesize import Synthesize

    position = next((i for i, item in enumerate(fanout.members, 1) if is_router(item)), None)
    if position is None:
        return
    steps = (judge, *narrow, terminal)
    step = next(
        (item for item in steps if item is not None and not isinstance(item, Synthesize)), None
    )
    if step is not None:
        raise ValueError(
            f"a sf.Fanout block with a sf.Router member (member {position}) is closed only by "
            f"sf.Synthesize, not sf.{type(step).__name__}: in this version only sf.Synthesize "
            "reads a sf.Router member"
        )


def check_router_chain(chain: Pipeline) -> None:
    """A chain that holds a Router is one plain block, closed or still open, and nothing else."""

    # WHY lazy: chain.py calls this.
    from screamingface._surface.chain import _Block

    if not holds_router(chain):
        return
    one_block = (
        isinstance(chain._stages[0], _Block) and len(chain._stages) == 1 and not chain._open
        if chain._stages
        else bool(chain._open)
    )
    if chain._is_named or chain.optional or not one_block:
        raise TypeError(router_refused("Pipeline stage"))


__all__ = [
    "accepts_router",
    "check_router_block",
    "check_router_chain",
    "check_router_members",
    "holds_router",
    "is_router",
    "router_refused",
]
