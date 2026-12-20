"""Preparing a Router input on the Engine: which requests, in which order (C14).

FEATURE: Unit 6 prepared Router inputs. ``Client.prepare_router_definition`` and
``Client.prepare_router_question``, and their async twins, call these.
STORY: as a researcher, I store a long Router definition or question once and send it by
reference afterwards, so each call carries a short reference instead of the text.
INVARIANT (order): a Router with a Vote synthesizer first reads the operator catalog fresh
(its definition pins it); then every local check; then fresh capability discovery; then one
logical PUT. A local refusal sends nothing, and a refusal after the catalog read sends nothing more.
No preparation mints, starts a call or registers anything.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from screamingface._engine.router_inputs import (
    AsyncInputsPort,
    InputsPort,
    put_input,
    put_input_async,
)
from screamingface._evaluation.capability_requirements import capabilities_for
from screamingface._evaluation.router_prepare import (
    definition_input,
    needs_operators,
    preparable,
    question_input,
)
from screamingface._surface.prepared import mint_definition, mint_question

if TYPE_CHECKING:
    from screamingface._evaluation.operators import _OperatorCatalog
    from screamingface._surface.prepared import PreparedRouterDefinition, PreparedRouterQuestion

# WHY the Router ID too: a stored input is only ever read by the Router routes (C12).
_NEEDS = capabilities_for(("router",), frozen_copy=False, prepared=True)


def prepare_definition(
    router: object,
    *,
    load_operators: Callable[[], _OperatorCatalog],
    require: Callable[[frozenset[str]], None],
    port: InputsPort,
) -> PreparedRouterDefinition:
    """Store ``router``'s canonical definition; ``load_operators`` reads the catalog fresh."""

    checked = preparable(router)
    operators = load_operators() if needs_operators(checked) else None
    raw, revision = definition_input(checked, operators)
    require(_NEEDS)
    receipt = put_input(port, "definition", raw)
    return mint_definition(receipt.sha256, receipt.size_bytes, receipt.expires_at, revision)


async def prepare_definition_async(
    router: object,
    *,
    load_operators: Callable[[], Awaitable[_OperatorCatalog]],
    require: Callable[[frozenset[str]], Awaitable[None]],
    port: AsyncInputsPort,
) -> PreparedRouterDefinition:
    """Asynchronous twin of ``prepare_definition``."""

    checked = preparable(router)
    operators = await load_operators() if needs_operators(checked) else None
    raw, revision = definition_input(checked, operators)
    await require(_NEEDS)
    receipt = await put_input_async(port, "definition", raw)
    return mint_definition(receipt.sha256, receipt.size_bytes, receipt.expires_at, revision)


def prepare_question(
    question: object, *, require: Callable[[frozenset[str]], None], port: InputsPort
) -> PreparedRouterQuestion:
    """Store ``question``'s UTF-8 bytes; the value keeps its code-point count, not its text."""

    raw, code_points = question_input(question)
    require(_NEEDS)
    receipt = put_input(port, "question", raw)
    return mint_question(receipt.sha256, receipt.size_bytes, receipt.expires_at, code_points)


async def prepare_question_async(
    question: object,
    *,
    require: Callable[[frozenset[str]], Awaitable[None]],
    port: AsyncInputsPort,
) -> PreparedRouterQuestion:
    """Asynchronous twin of ``prepare_question``."""

    raw, code_points = question_input(question)
    await require(_NEEDS)
    receipt = await put_input_async(port, "question", raw)
    return mint_question(receipt.sha256, receipt.size_bytes, receipt.expires_at, code_points)


__all__ = [
    "prepare_definition",
    "prepare_definition_async",
    "prepare_question",
    "prepare_question_async",
]
