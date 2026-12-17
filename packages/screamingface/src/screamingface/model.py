"""Atomic model-backed Candidate values."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar

from screamingface._candidate_policy import GenerationParams
from screamingface._candidate_policy import params as _generation_params
from screamingface._candidate_policy import prompt as _generation_prompt
from screamingface.recipe import OPTIONAL_MEMBERS_ONLY, Recipe, _model_route, _name, _optional
from screamingface.source import DataSource, source_text


@dataclass(frozen=True, slots=True, init=False)
class Model(Recipe):
    """Select one model route with optional Candidate-owned answer policy.

    ``context=[sf.DataSource(...), ...]`` gives the model the documents of one or more sources
    together with its input; the model keeps its own prompt.
    """

    model: str
    name: str
    optional: bool
    prompt: str | None
    _params: GenerationParams
    _sample_id: str | None
    context: tuple[DataSource, ...] | None

    def __init__(
        self,
        model: str,
        *,
        name: str | None = None,
        prompt: str | None = None,
        params: Mapping[str, str | int | float | bool] | None = None,
        optional: bool = False,
        context: Sequence[DataSource] | None = None,
    ) -> None:
        object.__setattr__(self, "optional", _optional(optional))
        route = _model_route(model)
        inferred_name = route.rsplit("/", 1)[-1]
        explicit_name = None if name is None else _name(name, "model name")
        object.__setattr__(self, "model", route)
        object.__setattr__(self, "name", inferred_name if explicit_name is None else explicit_name)
        object.__setattr__(self, "prompt", _generation_prompt(prompt, "model prompt"))
        object.__setattr__(self, "_params", _generation_params(params, "model params"))
        object.__setattr__(self, "_sample_id", explicit_name)
        object.__setattr__(self, "context", _context(context))

    @property
    def params(self) -> GenerationParams:
        return self._params

    def _with(self, **changes: Any) -> Model:
        """This model with ``changes`` (arguments of ``Model``); each other option is kept.

        WHY one place (PD37): a rebuild that lists the options by hand drops a new option, as
        ``context=`` showed. A rebuild through this method keeps it.
        """
        kept: dict[str, Any] = {
            "name": self._sample_id,
            "prompt": self.prompt,
            "params": self.params,
            "optional": self.optional,
            "context": self.context,
        }
        return Model(self.model, **{**kept, **changes})

    @property
    def _recipe_marker(self) -> None:
        return None

    __hash__: ClassVar[Any] = None

    def __repr__(self) -> str:
        return model_text(self, "")

    def _repr_html_(self) -> str:
        from screamingface._ui.cards import model_card_html

        return model_card_html(self)


def model_text(model: Model, prefix: str) -> str:
    """The code of a model, each name after ``prefix`` (``""`` for the repr, ``"sf."`` for code).

    WHY one function: the repr and the rebuilt code must show the same arguments, and a context
    source must name ``DataSource`` with the same prefix as its model.
    """

    arguments = [repr(model.model)]
    if model._sample_id is not None:
        arguments.append(f"name={model.name!r}")
    if model.prompt is not None:
        arguments.append(f"prompt={model.prompt!r}")
    if model.params:
        arguments.append(f"params={dict(model.params)!r}")
    if model.optional:
        arguments.append("optional=True")
    if model.context is not None:
        sources = ", ".join(source_text(source, prefix) for source in model.context)
        arguments.append(f"context=[{sources}]")
    return f"{prefix}Model({', '.join(arguments)})"


def _context(value: object) -> tuple[DataSource, ...] | None:
    """The checked ``context=``: None, or one or more ``sf.DataSource`` values as a tuple (PD37)."""

    if value is None:
        return None
    if isinstance(value, str | bytes | DataSource) or not isinstance(value, Sequence):
        raise TypeError("model context must be a list of sf.DataSource values")
    items = tuple(value)  # pyright: ignore[reportUnknownArgumentType]
    if not items:
        raise ValueError("model context must list at least one sf.DataSource")
    for item in items:
        if not isinstance(item, DataSource):
            raise TypeError("model context must list only sf.DataSource values")
        if item.optional:
            # WHY the shared rule: optional=True is only for a sf.Fanout member.
            raise ValueError(OPTIONAL_MEMBERS_ONLY)
    return items


__all__ = ["Model"]
