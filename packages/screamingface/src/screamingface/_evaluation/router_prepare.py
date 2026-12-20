"""The local half of preparing a Router input: what is checked and measured before any request.

FEATURE: Unit 6 prepared Router inputs (C14, C16). ``definition_input`` gives the
canonical definition ``D`` a Router stores, ``question_input`` the UTF-8 bytes a question stores,
and ``bound_router`` is ``Router.with_prepared_definition``. This module sends nothing; the Engine
calls are in ``_engine/router_prepare.py``.
INVARIANT: ``D`` is at most 64 KiB of canonical bytes and the envelope ``R`` that carries it
at most 64 KiB of carrier bytes, each measured on its own; a question is nonempty, unnormalized,
strict UTF-8 text of at most 16,384 bytes. A refusal names the input (``details["field"]``).
"""

from __future__ import annotations

import copy
from collections.abc import Iterator, Sequence
from typing import TYPE_CHECKING

from screamingface._evaluation.candidate import _children, compile_candidate
from screamingface._evaluation.router_compile import SELECT_ALL, admit_envelope, supports_router
from screamingface._evaluation.router_definitions import (
    MAX_DEFINITION_BYTES,
    canonical,
    definition_digest,
)
from screamingface._surface.prepared import PreparedRouterDefinition
from screamingface._surface.router import Router
from screamingface._surface.steps import Vote
from screamingface.errors import PlanningError
from screamingface.recipe import Recipe

if TYPE_CHECKING:
    from screamingface._evaluation.operators import _OperatorCatalog
    from screamingface.reducer import Reducer

MAX_QUESTION_BYTES = 16_384


def preparable(router: object) -> Router:
    """``router`` when this SDK can prepare its definition; refused before any request."""

    if not isinstance(router, Router):
        raise TypeError("prepare_router_definition takes a sf.Router")
    if not supports_router(router):
        raise PlanningError(SELECT_ALL, code="recipe_not_supported", permanent=True)
    return router


def needs_operators(router: Router) -> bool:
    """A Vote synthesizer's ``D`` pins the Engine's operator catalog, read fresh first."""

    return isinstance(router.synthesizer, Vote)


def definition_input(router: Router, operators: _OperatorCatalog | None) -> tuple[bytes, str]:
    """``(canonical D, its C3 revision)`` for ``router``, once it compiles and ``D`` fits."""

    try:
        # WHY the whole compile: a definition is stored only for a Router this SDK can send
        # (a prompt control character is refused there, not in D), and the compile measures R
        # as a call carries it, binding and escapes included. Unbound: preparing is never a use.
        compile_candidate(_unbound(router), operators=operators)
    except ValueError as exc:
        raise _invalid(str(exc), "definition") from None
    envelope = admit_envelope(router, operators)
    raw = canonical(envelope["definition"])
    if len(raw) > MAX_DEFINITION_BYTES:
        raise _invalid(
            "sf.Router definition is larger than 64 KiB as canonical JSON: shorten its text fields",
            "definition",
        )
    return raw, envelope["revision"]


def question_input(question: object) -> tuple[bytes, int]:
    """``(UTF-8 bytes, code points)`` of ``question``; the text itself is sent as written."""

    if not isinstance(question, str):
        raise TypeError("prepare_router_question takes the question as a str")
    if question == "":
        raise _invalid("The question is empty; a sf.Router call needs text to route", "input")
    try:
        raw = question.encode("utf-8")
    except UnicodeEncodeError:
        raise _invalid(
            "The question holds a lone surrogate, which UTF-8 cannot encode", "input"
        ) from None
    if len(raw) > MAX_QUESTION_BYTES:
        raise _invalid(
            f"The question is larger than {MAX_QUESTION_BYTES} bytes of UTF-8 text", "input"
        )
    return raw, len(question)


def bound_router(router: Router, ref: object) -> Router:
    """A copy of ``router`` whose ADMIT carries ``ref``'s reference; nothing is sent.

    INVARIANT: a non-Vote Router binds only the value prepared for its own definition. A Vote
    Router's definition pins the Engine's catalog, so its compile checks it (``admit_carrier``).
    """

    if not isinstance(ref, PreparedRouterDefinition):
        raise TypeError(
            "with_prepared_definition takes a sf.PreparedRouterDefinition from "
            "Client.prepare_router_definition"
        )
    if not needs_operators(router):
        envelope = admit_envelope(router, None)
        digest = definition_digest(envelope["definition"])
        if (ref.revision, ref.sha256) != (envelope["revision"], digest):
            raise _invalid(
                "This prepared definition holds another sf.Router definition", "definition"
            )
    return _with_prepared(router, ref)


def recipes_bind_definitions(recipes: Sequence[Recipe]) -> bool:
    """Whether any Recipe holds a Router bound to a prepared definition, which the Engine then
    reads by reference (C12: ``router-input-ref-v1``)."""

    return any(True for recipe in recipes for _ in _bound(recipe))


def recipes_pin_catalog(recipes: Sequence[Recipe]) -> bool:
    """Whether any Recipe holds a Router bound to a prepared Vote definition: that ``D`` pins the
    Engine's operator catalog, so its submission reads the catalog again before the compile."""

    return any(needs_operators(router) for recipe in recipes for router in _bound(recipe))


def _bound(value: Recipe | Reducer) -> Iterator[Router]:
    """Each Router in ``value`` bound to a prepared definition."""

    if isinstance(value, Router):
        if value._prepared is not None:
            yield value
    elif isinstance(value, Recipe):
        for child in _children(value):
            yield from _bound(child)


def _unbound(router: Router) -> Router:
    return router if router._prepared is None else _with_prepared(router, None)


def _with_prepared(router: Router, ref: PreparedRouterDefinition | None) -> Router:
    # WHY a copy: a Router is frozen and shared; binding never changes the authored value.
    bound = copy.copy(router)
    object.__setattr__(bound, "_prepared", ref)
    return bound


def _invalid(message: str, field: str) -> PlanningError:
    return PlanningError(message, code="invalid_request", permanent=True, details={"field": field})


__all__ = [
    "MAX_QUESTION_BYTES",
    "bound_router",
    "definition_input",
    "needs_operators",
    "preparable",
    "question_input",
    "recipes_bind_definitions",
    "recipes_pin_catalog",
]
