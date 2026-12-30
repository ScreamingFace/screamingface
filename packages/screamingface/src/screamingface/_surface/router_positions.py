"""The positions of a sf.Router: where a recipe can hold one, and the refusals (C18).

FEATURE: Router placement. A sf.Router runs at the root, as a direct member of the one sf.Fanout
block that is the whole recipe and that sf.Synthesize closes, as the writer of such a block with no
Router member, as a stage of the root sf.Pipeline, as a whole branch of the root sf.Gate, or as a
tier of the root sf.Cascade: the last one, or one with a sf.escalate_if(sf.unanswered()) line after
it.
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
    from screamingface.fusion import FusionNode
    from screamingface.recipe import Recipe

_UNSUPPORTED = "this placement is not supported in this version"


def router_refused(position: str) -> str:
    """The message of a refused position: ``position`` names the piece and its place."""

    return f"{position} cannot hold a sf.Router: {_UNSUPPORTED}"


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


def is_inline_router(value: object) -> bool:
    """Whether ``value`` is itself a sf.Router with an inline definition.

    A Router with a prepared definition runs only at the root, so it is no stage, branch or writer.
    """

    # WHY lazy: router.py builds on screamingface.recipe, as recipe.py does.
    from screamingface._surface.router import Router

    return isinstance(value, Router) and value._prepared is None


def takes_stage(value: object) -> bool:
    """Whether ``value`` is a stage that brings a Router into a chain: a sf.Router with an inline
    definition, or the Gate that the lowering made of one."""

    return is_inline_router(value) or _is_generated_gate(value)


def _is_generated_gate(value: object) -> bool:
    # WHY lazy: branch.py builds on screamingface.recipe, as recipe.py does.
    from screamingface.branch import BranchNode

    return isinstance(value, BranchNode) and value.decision is not None


def accepts_router(value: object, position: str, *, allowed: bool) -> bool:
    """Whether ``value`` holds a Router that ``position`` takes; False for a value with no Router.

    ``allowed`` is the position's own answer for this value: ``is_router`` for a sf.Fanout member,
    ``takes_stage`` for a sf.Pipeline stage, ``is_inline_router`` for a sf.Gate branch or the writer
    of a block, False for each other position.

    Raises:
        TypeError: ``value`` is or holds a Router that ``position`` does not take.
    """

    if allowed:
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


def _is_tier_block(fanout: Fanout, terminal: Step) -> bool:
    """Whether a sf.Cascade made this block of a Router and its ``sf.unanswered()`` line.

    WHY the mark of the Gate: an author can write an equal block, and that one is refused.
    """

    # WHY lazy: gate.py and steps.py build on this module's callers.
    from screamingface._surface.gate import Gate
    from screamingface._surface.refs import AnsweredCondition
    from screamingface._surface.steps import Vote

    return (
        isinstance(terminal, Gate)
        and terminal._line
        and isinstance(terminal.when, AnsweredCondition)
        and terminal.then == Vote()
        and len(fanout.members) == 1
        and fanout.quorum == 0
    )


def is_router_tier(fusion: FusionNode) -> bool:
    """Whether a lowered block is the one form of a Router tier: the Router is its only member,
    its ``quorum`` is 0 and it ends in a plain ``sf.Vote``.

    INVARIANT: this is the one block whose Router slot is optional. The compiler and the Gate node
    both ask here. The operator names of the vote can carry a version, as a rebuilt vote has.
    """

    # WHY lazy: fusion.py builds on screamingface.recipe, as recipe.py does.
    from screamingface.fusion import FusionNode
    from screamingface.reducer import VoteNode, _op_name

    members, vote = fusion.members, fusion.synthesizer
    if len(members) != 1 or not is_router(members[0]) or not isinstance(vote, VoteNode):
        return False
    plain = VoteNode(extract=vote.extract, normalize=vote.normalize)
    reads_text = (_op_name(vote.extract), _op_name(vote.normalize)) == ("last_line", "text")
    return reads_text and fusion == FusionNode(members, synthesizer=plain, quorum=0)


def check_router_block(
    fanout: Fanout, judge: Step | None, narrow: tuple[Step, ...], terminal: Step
) -> None:
    """A block with a Router member is closed by one sf.Synthesize and nothing else, but for the
    block that a sf.Cascade makes of a Router tier; its writer is no Router."""

    # WHY lazy: synthesize.py builds on chain.py, which calls this.
    from screamingface._surface.synthesize import Synthesize

    position = next((i for i, item in enumerate(fanout.members, 1) if is_router(item)), None)
    if position is None:
        return
    steps = (judge, *narrow, terminal)
    if steps == (None, terminal) and _is_tier_block(fanout, terminal):
        return
    step = next(
        (item for item in steps if item is not None and not isinstance(item, Synthesize)), None
    )
    if step is not None:
        raise ValueError(
            f"a sf.Fanout block with a sf.Router member (member {position}) is closed only by "
            f"sf.Synthesize, not sf.{type(step).__name__}: in this version only sf.Synthesize "
            "reads a sf.Router member"
        )
    if isinstance(terminal, Synthesize) and is_router(terminal.model):
        raise TypeError(router_refused("sf.Synthesize model"))


def check_router_chain(chain: Pipeline) -> None:
    """A chain that holds a Router is one plain block with a Router member, closed or still open,
    or it holds each Router as a stage of its own."""

    if not holds_router(chain):
        return
    if chain.optional or not (_is_member_block(chain) or _has_router_stages(chain)):
        raise TypeError(router_refused("Pipeline stage"))


def _is_member_block(chain: Pipeline) -> bool:
    # WHY lazy: chain.py calls check_router_chain.
    from screamingface._surface.chain import _Block

    if chain._is_named:
        return False
    if not chain._stages:
        return bool(chain._open)
    return isinstance(chain._stages[0], _Block) and len(chain._stages) == 1 and not chain._open


def _has_router_stages(chain: Pipeline) -> bool:
    """Whether each Router of the chain is a stage of its own.

    INVARIANT: the lowered form is accepted too, one generated Gate as the last stage, because the
    lowering builds its value with the same constructor.
    """

    # WHY lazy: as above.
    from screamingface._surface.chain import _Block

    # WHY the node: a closed block's own steps are not values that holds_router reads.
    stages = [stage.node if isinstance(stage, _Block) else stage for stage in chain._stages]
    holders = [stage for stage in stages if holds_router(stage)]
    if chain._open:
        in_open_block = any(holds_router(step) for step in chain._open)
        return not in_open_block and all(is_router(stage) for stage in holders)
    if len(holders) == 1 and holders[0] is stages[-1] and _is_generated_gate(holders[0]):
        return True
    return all(is_router(stage) for stage in holders)


__all__ = [
    "accepts_router",
    "check_router_block",
    "check_router_chain",
    "check_router_members",
    "holds_router",
    "is_inline_router",
    "is_router",
    "is_router_tier",
    "router_refused",
    "takes_stage",
]
