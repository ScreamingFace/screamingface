"""Prepared Router inputs keep their types through preparation, binding and `route_answer`.

FEATURE: prepared Router inputs. The public-surface snapshot records only implementation
signatures, so the pairing of a prepared question with the Router overload's `sf.RouterAnswer`
result, and the value types each preparation call returns, are pinned here: pyright checks
`_typed` and `_typed_async` (the gate runs pyright on `tests/`).
STORY: as a researcher, my editor tells me `route_answer(router, prepared)` gives an
`sf.RouterAnswer` and that each prepare call gives back its own value type, without a cast.
"""

from __future__ import annotations

import inspect
from typing import assert_type

import screamingface as sf


def _typed(client: sf.Client, router: sf.Router) -> None:
    """Never called; pyright reads it."""

    definition = client.prepare_router_definition(router)
    question = client.prepare_router_question("question")
    assert_type(definition, sf.PreparedRouterDefinition)
    assert_type(question, sf.PreparedRouterQuestion)
    assert_type(router.with_prepared_definition(definition), sf.Router)
    assert_type(client.route_answer(router, question), sf.RouterAnswer)
    assert_type(client.route_answer(profile=router, input=question), sf.RouterAnswer)


async def _typed_async(client: sf.AsyncClient, router: sf.Router) -> None:
    """Never called; pyright reads it."""

    assert_type(await client.prepare_router_definition(router), sf.PreparedRouterDefinition)
    assert_type(await client.prepare_router_question("question"), sf.PreparedRouterQuestion)


def test_async_preparation_methods_are_coroutines() -> None:
    assert inspect.iscoroutinefunction(sf.AsyncClient.prepare_router_definition)
    assert inspect.iscoroutinefunction(sf.AsyncClient.prepare_router_question)
    assert not inspect.iscoroutinefunction(sf.Client.prepare_router_definition)
    assert not inspect.iscoroutinefunction(sf.Client.prepare_router_question)
