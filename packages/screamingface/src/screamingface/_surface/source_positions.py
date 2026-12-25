"""The positions of a sf.DataSource: where a recipe can hold one (v1), and the refusals.

FEATURE: SyftHub route, plan units U9, U12 and U13, PD36, PD37 and PD53
(spec docs/spec/2026-12-03-syfthub-search-route.md, D16.3 and D17.3). A source, and a
``sf.Model`` with ``context=``, can be a ``sf.Fanout`` member or a ``sf.Pipeline`` stage. Each
other place that takes a recipe (a writer, a judge, a selector, a Gate, a Cascade, a Router, a
corrective piece) refuses it, before any request, with a message that names the piece and the
position. A source that is a later stage of a chain must read the stage before it (PD53).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from screamingface.recipe import Recipe
from screamingface.source import DataSource

REPEATED_SOURCE = (
    "a sf.Fanout cannot have the same sf.DataSource two times: equal sources give one call"
)
# PD53, owner decision A28: the text names the two forms that keep the output of the stage.
SOURCE_AFTER_STAGE = (
    "a sf.DataSource after a sf.Pipeline stage does not read that stage: its query is text or "
    "sf.REQUEST, so the output of the stage is lost. Put the source in the context= of the next "
    "model (sf.Model(..., context=[source])), or give the source query=sf.Model(...), a model "
    "that writes the query from that stage"
)


def source_refused(position: str) -> str:
    """The message of a refused position: ``position`` names the piece and its place."""

    return (
        f"{position} cannot hold a sf.DataSource or a sf.Model with context=: in this version a "
        "source can only be a sf.Fanout member, a sf.Pipeline stage, or the context= of a model "
        "in one of those places"
    )


def refuse_unread_stage(stage: object, *, after_stage: bool) -> None:
    """PD53, owner decision A28: a source that is a later stage of a chain must read the stage
    before it.

    ``after_stage`` is True when the chain has a stage before ``stage``. A source as the first
    stage reads the request, so it stays valid (``source >> model``). A named sf.Pipeline whose
    first stage is a source is the same case, because a named chain is one stage.

    Raises:
        ValueError: ``stage`` is a source after a stage, and its query does not read that stage.
    """

    source = _leading_source(stage)
    if after_stage and source is not None and not _reads_stage(source):
        raise ValueError(SOURCE_AFTER_STAGE)


def _leading_source(stage: object) -> DataSource | None:
    """The source that a stage starts with: the stage itself, or the first stage of a named
    sf.Pipeline, at any depth. None for each other stage (also a chain that starts with a
    sf.Fanout: a source member of a block is valid, because the writer reads the stage)."""

    # WHY lazy: chain.py imports this module.
    from screamingface._surface.chain import Pipeline

    while isinstance(stage, Pipeline):
        stage = stage.steps[0]
    return stage if isinstance(stage, DataSource) else None


def _reads_stage(source: DataSource) -> bool:
    """Whether the query of the source reads the stage before it: only a query model does
    (owner decision A28). It gets the output of that stage as its input (PD55)."""

    # WHY lazy: model.py builds on screamingface.recipe, as recipe.py does.
    from screamingface.model import Model

    return isinstance(source.query, Model)


def holds_source(value: object) -> bool:
    """Whether ``value`` is, or holds at any depth, a source or a model with ``context=``."""

    # WHY lazy: model.py builds on screamingface.recipe, as recipe.py does.
    from screamingface.model import Model

    pending: list[object] = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, DataSource) or (isinstance(item, Model) and item.context is not None):
            return True
        pending.extend(_children(item))
    return False


def _children(value: object) -> tuple[object, ...]:
    """The values that a recipe value holds, including the steps of a chain (a sf.Fanout step
    gives its members, a sf.Synthesize step its writer, through Step._recipes()); none for a
    leaf (a model, a str, a reducer, a Router)."""

    # WHY lazy: each of these modules builds on screamingface.recipe, as recipe.py does.
    from screamingface._surface.budget import WithBudget
    from screamingface._surface.chain import Pipeline, Step
    from screamingface.branch import BranchNode
    from screamingface.corrective import CorrectiveLoop, SelfCorrective
    from screamingface.fusion import FusionNode

    # WHY Step first: an input sf.Gate is a Step and a Recipe, and its branches are its recipes.
    rules: tuple[tuple[type, Callable[[Any], Iterable[object]]], ...] = (
        (Step, lambda step: step._recipes()),
        (Pipeline, lambda chain: chain.steps),
        (FusionNode, lambda node: (*node.members, node.synthesizer)),
        (CorrectiveLoop, lambda loop: (*loop.members, loop.judge)),
        (SelfCorrective, lambda loop: (loop.member,)),
        (WithBudget, lambda budget: (budget.recipe,)),
        (BranchNode, lambda node: (node.panel, node.decision, node.then, node.otherwise)),
    )
    for kind, children in rules:
        if isinstance(value, kind):
            # WHY: the stages of a closed chain are Steps, so a Recipe-only filter missed a source
            # inside a block.
            return tuple(child for child in children(value) if isinstance(child, Recipe | Step))
    return ()


def is_source_member(value: object) -> bool:
    """Whether the answer of a member is the documents of a source call: a source, or a closed
    chain whose last stage is one."""

    from screamingface._surface.chain import Pipeline, Step

    if isinstance(value, DataSource):
        return True
    if not isinstance(value, Pipeline) or value._open:
        return False
    last = value.steps[-1]
    return isinstance(last, Recipe) and not isinstance(last, Step) and is_source_member(last)


__all__ = [
    "REPEATED_SOURCE",
    "SOURCE_AFTER_STAGE",
    "holds_source",
    "is_source_member",
    "refuse_unread_stage",
    "source_refused",
]
