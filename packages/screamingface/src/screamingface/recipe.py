"""Client-independent values shared by composable Candidate Recipes."""

from __future__ import annotations

import unicodedata
from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import TYPE_CHECKING, Literal, cast

from screamingface.reducer import Reducer

if TYPE_CHECKING:
    from screamingface._surface.chain import Pipeline as Chain
    from screamingface._surface.chain import Step
    from screamingface.inference import RecipeChat


class _Chainable:
    """``a >> b`` is the chain ``Pipeline([a, b])`` for every recipe and every step (D7-3); a
    route string on the left works through ``__rrshift__``."""

    __slots__ = ()

    def __rshift__(self, other: str | Recipe | Step) -> Chain:
        # WHY lazy: screamingface._surface builds on this module
        from screamingface._surface.chain import Pipeline as Chain

        return Chain([cast("Recipe | Step", self), other])

    def __rrshift__(self, other: str | Recipe | Step) -> Chain:
        from screamingface._surface.chain import Pipeline as Chain

        return Chain([other, cast("Recipe | Step", self)])


class Recipe(_Chainable, ABC):
    """Non-constructible umbrella type for answer-producing Recipe values."""

    name: str
    optional: bool

    @property
    @abstractmethod
    def _recipe_marker(self) -> None:
        """Keep Recipe non-constructible without adding public behavior."""

    @property
    def chat(self) -> RecipeChat:
        """The chat calls of this recipe: ``recipe.chat.completions.create(...)`` (D14).

        Each access gives a new small object that keeps only this recipe. The access compiles
        nothing, sends no request and raises nothing. Each call uses the default client at that
        time. For async, use ``aclient.chat.completions.create(model=recipe, ...)``.
        """

        # WHY lazy: screamingface.inference loads the client and the compiler, which build on
        # this module. WHY no cache: recipes are frozen dataclasses with slots.
        from screamingface.inference import RecipeChat

        return RecipeChat(self)


def _optional(value: object) -> bool:
    if not isinstance(value, bool):
        raise TypeError("optional must be a bool")
    return value


def _name(value: object, label: str) -> str:
    text = _text(value, label).strip()
    if any(unicodedata.category(char).startswith("C") for char in text):
        raise ValueError(f"{label} must not contain control characters")
    return text


def _inferred_name(members: Sequence[Recipe]) -> str:
    """The name a Fusion or CorrectiveLoop gets from its members: their names joined by ``+``."""

    return "+".join(member.name for member in members)


def _inferred_self_name(member: Recipe) -> str:
    """The name a SelfCorrective gets from its member: the member's own name."""

    return member.name


def _kept_name(name: str, inferred: str) -> str | None:
    """``name=`` for a rebuilt value: None (infer again) when ``name`` was the inferred one."""

    return None if name == inferred else name


def _model_route(value: object) -> str:
    return _name(value, "model route")


OPTIONAL_MEMBERS_ONLY = "optional=True is only supported on sf.Fanout members"
_BU11 = "sf.WithBudget wraps the whole candidate: use it once, at the root"


def _recipe(
    value: object,
    label: str,
    *,
    allow_optional: bool = False,
    allow_source: bool = False,
    allow_router: bool = False,
) -> Recipe:
    """Normalize the one intentional shorthand at every Recipe-valued position."""

    if isinstance(value, str):
        from screamingface.model import Model

        return Model(value)
    if isinstance(value, Reducer):
        raise TypeError(f"{label} cannot be a reducer: a reducer closes a sf.Fanout block")
    # WHY lazy: screamingface._surface builds on this module: a step or an open chain is not a
    # recipe (CH-8, CH-11).
    from screamingface._surface.chain import refuse_step

    refuse_step(value)
    # WHY lazy: as above, screamingface._surface builds on this module.
    from screamingface._surface.budget import WithBudget

    if isinstance(value, WithBudget):
        raise ValueError(_BU11)  # BU-11
    # WHY one switch (C18): only a sf.Fanout member and a sf.Pipeline stage can pass True, and only
    # for a value that brings a Router itself, never for a recipe that holds one deeper.
    from screamingface._surface.router_positions import accepts_router

    if not accepts_router(value, label, allowed=allow_router) and not _is_supported_recipe(value):
        raise TypeError(f"{label} must be a model route, a sf.Model or a sf.Pipeline")
    assert isinstance(value, Recipe)
    # WHY one switch (PD36): only a sf.Fanout member and a sf.Pipeline stage pass True, so each
    # other place that takes a recipe refuses a source with no code of its own (spec D16.3).
    from screamingface._surface.source_positions import holds_source, source_refused

    if not allow_source and holds_source(value):
        raise ValueError(source_refused(label))
    if value.optional and not allow_optional:
        raise ValueError(OPTIONAL_MEMBERS_ONLY)
    return value


type _RecipeKind = Literal[
    "model", "fusion", "pipeline", "corrective_loop", "self_corrective", "gate", "source", "router"
]


def _recipe_kind(value: Recipe) -> _RecipeKind:
    """The single authority mapping a Recipe value to its kind.

    WHY: kinds are the Recipe's type, never its Python class name — a renamed
    subclass is still its base kind, and every consumer (compiler, cards, future
    Recipe kinds) reads this one function instead of forking its own mapping.
    """

    from screamingface._surface.chain import Pipeline
    from screamingface._surface.router import Router
    from screamingface.branch import BranchNode
    from screamingface.corrective import CorrectiveLoop, SelfCorrective
    from screamingface.fusion import FusionNode
    from screamingface.model import Model
    from screamingface.source import DataSource

    kinds: tuple[tuple[type, _RecipeKind], ...] = (
        (Model, "model"),
        # PD33: a source is a node kind and a member kind, never a Candidate kind.
        (DataSource, "source"),
        (FusionNode, "fusion"),
        (Pipeline, "pipeline"),
        (CorrectiveLoop, "corrective_loop"),
        (SelfCorrective, "self_corrective"),
        (BranchNode, "gate"),
        (Router, "router"),
    )
    from screamingface._surface.chain import Step

    if isinstance(value, Step) and value._is_recipe():
        return "gate"
    for recipe_type, kind in kinds:
        if isinstance(value, recipe_type):
            return kind
    raise TypeError("candidate must be a sf.Model or a sf.Pipeline")


def _is_supported_recipe(value: object) -> bool:
    from screamingface._surface.chain import Pipeline, Step
    from screamingface.branch import BranchNode
    from screamingface.fusion import FusionNode
    from screamingface.model import Model
    from screamingface.source import DataSource

    # A closed chain is a recipe; lower() turns its blocks into internal nodes before the compile
    # reads it (E4b surface lowering §2.4). E4c: an input sf.Gate and its internal node are too.
    if isinstance(value, Step):
        return value._is_recipe()
    return isinstance(value, Model | DataSource | FusionNode | Pipeline | BranchNode)


def _text(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string")
    if not value.strip():
        raise ValueError(f"{label} must not be empty")
    return value


__all__ = ["Recipe"]
