"""C11/C13: only a live error converted at JOIN carries that origin."""

from __future__ import annotations

import asyncio
import gc
import weakref
from dataclasses import dataclass
from typing import cast

import pytest

from screamingface_engine.world import gateway_endpoints, router_error_origin
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.router_steps import ROUTER_ADMIT_ROUTE, ROUTER_JOIN_ROUTE
from url4.core.errors import ResolutionError
from url4.peer.server import Request


class _RebuiltError(ResolutionError):
    """A distinct exception type with the same error values."""


@dataclass(init=False)
class _UnhashableError(ResolutionError):
    """Value equality without a hash, to exercise the unsupported-key fallback."""


async def _converted_error(route: str) -> ResolutionError:
    async def fail(_request: Request) -> str:
        raise RunnerRequestError("failed", code="quorum_not_met", permanent=True)

    with pytest.raises(ResolutionError) as raised:
        await gateway_endpoints._converted(route, fail)(cast(Request, None))
    return raised.value


@pytest.mark.parametrize(
    ("route", "is_join"),
    [(ROUTER_JOIN_ROUTE, True), (ROUTER_ADMIT_ROUTE, False)],
    ids=["join", "admit"],
)
def test_conversion_records_the_route_of_the_exact_error(route: str, is_join: bool) -> None:
    error = asyncio.run(_converted_error(route))
    assert router_error_origin.raised_by_router_join(error) is is_join


@pytest.mark.parametrize("error_type", [ResolutionError, _RebuiltError], ids=["twin", "subclass"])
def test_rebuilding_the_same_error_values_does_not_copy_the_route(
    error_type: type[ResolutionError],
) -> None:
    original = asyncio.run(_converted_error(ROUTER_JOIN_ROUTE))
    rebuilt = error_type(str(original), code=original.code, permanent=original.permanent)
    assert router_error_origin.raised_by_router_join(original)
    assert not router_error_origin.raised_by_router_join(rebuilt)


def test_the_registry_does_not_keep_an_error_alive(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = weakref.WeakKeyDictionary[BaseException, str]()
    monkeypatch.setattr(router_error_origin, "_RAISED_AT", registry)
    error = asyncio.run(_converted_error(ROUTER_JOIN_ROUTE))
    reference = weakref.ref(error)
    assert registry[error] == ROUTER_JOIN_ROUTE

    del error
    gc.collect()

    assert reference() is None
    assert not registry


@pytest.mark.parametrize(
    "error",
    [Exception("bare"), RuntimeError("runtime"), _UnhashableError("unhashable")],
    ids=["bare-exception", "bare-runtime-error", "unhashable-resolution-error"],
)
def test_unsupported_lookup_keys_are_not_router_errors(error: BaseException) -> None:
    assert not router_error_origin.raised_by_router_join(error)
