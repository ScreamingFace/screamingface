"""Stage 4 of POST /v1/chat/completions: the model value becomes the recipe of the run.

CC-S1: a value that starts with "(" after white space is a URL4; it runs as built after the
recipe check (owner answer Q6). Any other value is a gateway model id: it becomes the one-model
recipe (plan D4), and the model-parameters lookup must know it. A positive lookup is kept for
60 s for the same caller and id; a "not known" answer is never kept.

FEATURE (B1): a standalone Router root (`$router_N_block`) runs as built only when it is the one
canonical C15 block of its Router and the Engine advertises `router-v1`, and with C19 marks
`router-placement-v1` too (C12). A Router that is not the whole root never runs in chat.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Mapping
from functools import partial
from typing import NamedTuple

from screamingface_engine.benchmarks.iterate_bodies import has_unread_part
from screamingface_engine.catalog.port import (
    CatalogError,
    Credential,
    ModelNotInstalled,
    ModelParameterSource,
)
from screamingface_engine.chat.recipe import (
    CheckedRecipe,
    RecipeRefusal,
    check_recipe,
    is_recipe_value,
    one_model_recipe,
)
from screamingface_engine.config import ROUTER_CAPABILITY_ID
from screamingface_engine.job_env import needs_router_spec_version
from screamingface_engine.rest.chat_errors import ChatError
from screamingface_engine.rest.router_capability import lacks_capability
from screamingface_engine.runs.scan_pool import PREPARED_SCAN, ScanBusy, ScanPool
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.gateway_endpoints import inspect_router_declarations, is_router_root
from screamingface_engine.world.models.registry import decode_route_id
from screamingface_engine.world.router_admission import RouterUse, read_start
from screamingface_engine.world.router_definition_set import Declaration
from screamingface_engine.world.router_whole_root import states_router, whole_root_use

__all__ = [
    "CATALOG_RETRY_AFTER_S",
    "MODEL_LOOKUP_TTL_S",
    "SCAN_RETRY_AFTER_S",
    "ModelLookupCache",
    "catalog_unavailable",
    "recipe_for",
]

MODEL_LOOKUP_TTL_S = 60.0
CATALOG_RETRY_AFTER_S = 5
SCAN_RETRY_AFTER_S = 1
_MAX_ENTRIES = 4096
_ROUTER_FORM_MESSAGE = "the recipe root is not the block of the Router that it names"
_ROUTER_OFF_MESSAGE = "this Engine does not run a Router recipe"
_ROUTER_DEFINITION_MESSAGE = "the Router of the recipe has no valid definition"
_ROUTER_ALONE_MESSAGE = (
    "a chat recipe runs a Router only as its whole root, with no other Router or call"
)
_ROUTER_UNREADABLE_MESSAGE = (
    "the recipe has a part that cannot be read, or a Router that is invalid"
)
_ROUTER_CAPABILITY_MESSAGE = (
    "this Engine does not advertise a capability that this recipe needs to run a Router"
)

type _Key = tuple[str, str]


def catalog_unavailable(*, retry: bool) -> ChatError:
    """The 503 of a catalogue outage: no catalogue (`retry` False), or a failed fetch."""
    if not retry:
        # WHY no Retry-After: only an operator can configure a gateway (owner answer Q5).
        return ChatError(503, "catalog_unavailable")
    return ChatError(
        503, "catalog_unavailable", retry_after=CATALOG_RETRY_AFTER_S, should_retry=True
    )


class ModelLookupCache:
    """Positive model lookups, per (caller key, model value as sent), for `ttl_s` seconds."""

    def __init__(
        self,
        ttl_s: float = MODEL_LOOKUP_TTL_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_s = ttl_s
        self._clock = clock
        self._expiry: dict[_Key, float] = {}

    def known(self, key: _Key) -> bool:
        """Whether a positive answer for `key` is still fresh."""
        expires = self._expiry.get(key)
        if expires is not None and expires <= self._clock():
            del self._expiry[key]
            expires = None
        return expires is not None

    def keep(self, key: _Key) -> None:
        """Keep a positive answer for `key`."""
        now = self._clock()
        if len(self._expiry) >= _MAX_ENTRIES:
            # INVARIANT: bounded memory; the drop of fresh entries costs only extra lookups.
            self._expiry = {k: t for k, t in self._expiry.items() if t > now}
            if len(self._expiry) >= _MAX_ENTRIES:
                self._expiry.clear()
        self._expiry[key] = now + self._ttl_s


async def recipe_for(
    model: str,
    *,
    identity: Mapping[str, str] | None,
    source: ModelParameterSource | None,
    cache: ModelLookupCache,
    traceparent: str | None,
    advertised_capabilities: Collection[str] = (),
    scan_pool: ScanPool = PREPARED_SCAN,
) -> str:
    """The recipe the run evaluates for `model`, or the ChatError of the refusal.

    `advertised_capabilities` are the Engine's own, as GET /v1/capabilities states them now; a
    caller that gives none is dormant, so a Router is refused (B1). `scan_pool` runs the scan of
    a recipe that can hold one.
    """
    if is_recipe_value(model):
        return await _checked_recipe(model, advertised_capabilities, scan_pool)
    recipe = _one_model(model)
    await _look_up(model, identity, source, cache, traceparent)
    return recipe


async def _checked_recipe(model: str, capabilities: Collection[str], pool: ScanPool) -> str:
    """CC-S13 to CC-S15, then the recipe's Routers; the URL4 runs as the client sent it."""
    try:
        checked = check_recipe(model, with_tools=False)
    except RecipeRefusal as exc:
        raise _refused(exc.code, exc.message) from None
    binding = checked.router_binding
    if binding is not None:
        _check_router_form(checked, binding, capabilities)
    if binding is not None or _can_hold_router(model, checked):
        await _check_routers(model, checked, capabilities, pool)
    return model


def _check_router_form(checked: CheckedRecipe, binding: str, capabilities: Collection[str]) -> None:
    """B1: a Router root's form, then `router-v1`, which each Router root needs: no scan yet."""
    if not is_router_root(checked.root, binding):
        raise _refused("recipe_invalid", _ROUTER_FORM_MESSAGE)
    if ROUTER_CAPABILITY_ID not in capabilities:
        raise _refused("recipe_not_supported", _ROUTER_OFF_MESSAGE)


def _can_hold_router(model: str, checked: CheckedRecipe) -> bool:
    """Whether only a scan can tell that ``model`` runs no Router and no C19 mark.

    WHY the worker's own text test: it also finds an address that the run builds from parts, and
    chat then never schedules without a scan a run that the worker's fence takes for a Router's.
    An ordinary recipe has none of these texts, so it takes no scan slot.
    """
    return needs_router_spec_version(model) or has_unread_part(checked.root)


async def _check_routers(
    model: str, checked: CheckedRecipe, capabilities: Collection[str], pool: ScanPool
) -> None:
    """The recipe's Router declarations (C9), then the capabilities that its Routers need (C12).

    Chat runs a declared Router only as the whole root, whatever the Engine advertises. A mark, or
    a recipe that only the run knows, needs both capabilities.
    WHY each request reads the capabilities: an endpoint handed out before a withdrawal must not
    outlive it (C12 rollback); the SDK's own capability read is only a snapshot.
    INVARIANT: each refusal comes before the input write, so no blob, run or provider call exists.
    """
    try:
        routers = await pool.run(partial(_read_routers, model, checked))
    except ScanBusy:
        raise ChatError(
            429, "overloaded", retry_after=SCAN_RETRY_AFTER_S, should_retry=True
        ) from None
    except RunnerRequestError:
        raise _refused("recipe_invalid", _ROUTER_UNREADABLE_MESSAGE) from None
    if any(declaration.revision is None for declaration in routers.declared.values()):
        raise _refused("recipe_invalid", _ROUTER_DEFINITION_MESSAGE)
    if routers.placed:
        raise _refused("recipe_not_supported", _ROUTER_ALONE_MESSAGE)
    if lacks_capability(capabilities, routers.use):
        raise _refused("recipe_not_supported", _ROUTER_CAPABILITY_MESSAGE)


class _Routers(NamedTuple):
    use: RouterUse
    declared: Mapping[str, Declaration]
    placed: bool
    """Whether a Router runs that is not the whole root."""


def _read_routers(model: str, checked: CheckedRecipe) -> _Routers:
    """How the recipe uses Routers, read as `POST /runs` reads a start but for the messages, which
    chat binds to `$input`, and what it declares."""
    reading = read_start(model, marked=False, question=False, chat=True)
    declared = inspect_router_declarations(model, chat=True).by_binding
    match [whole_root_use(model, checked.root, router) for router in declared.values()]:
        case []:
            return _Routers(reading.use, declared, placed=states_router(model))
        case [RouterUse() as use]:
            return _Routers(use, declared, placed=False)
        case _:
            return _Routers(reading.use, declared, placed=True)


def _refused(code: str, message: str) -> ChatError:
    return ChatError(400, code, message, param="model")


def _one_model(model: str) -> str:
    """D4: the one-model recipe; a `~` id from GET /v1/models is decoded first (C3)."""
    try:
        return one_model_recipe(decode_route_id(model))
    except ValueError:
        raise ChatError(404, "model_not_found", param="model") from None


async def _look_up(
    model: str,
    identity: Mapping[str, str] | None,
    source: ModelParameterSource | None,
    cache: ModelLookupCache,
    traceparent: str | None,
) -> None:
    """CC-S1, CC-S12: the catalogue must know the id as the client sent it."""
    if source is None:
        raise catalog_unavailable(retry=False)
    credential = Credential.derive(identity)
    key = (credential.key, model)
    if cache.known(key):
        return
    try:
        answer = await source.fetch_model_parameters(credential, model, traceparent=traceparent)
    except ModelNotInstalled:
        raise ChatError(404, "model_not_found", param="model") from None
    except CatalogError:
        raise catalog_unavailable(retry=True) from None
    if not 200 <= answer.status < 300:
        raise ChatError(404, "model_not_found", param="model")
    cache.keep(key)
