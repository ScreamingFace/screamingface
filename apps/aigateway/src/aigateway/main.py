from __future__ import annotations

import base64
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from typing import cast

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import logs
from .call_context import install_call_context_injection
from .config import Settings
from .core.api_key_validation_service import ApiKeyValidationService
from .core.auth.bootstrap_admin import ensure_admin_account
from .core.auth.jwt_secret import get_or_create_jwt_secret
from .core.auth.local_only import AuthDisabledLocalOnlyMiddleware
from .core.auth.log_filter import (
    RedactProvisioningTokenFilter,
    install_provisioning_token_redaction,
)
from .core.blob_limits import UPLOAD_GATE_WAIT_SECONDS, smallest_blob_memory_total
from .core.blob_memory import BlobMemoryBudget
from .core.container_limits import (
    BlobMemorySizing,
    read_memory_limit_bytes,
    size_blob_memory,
)
from .core.container_usage import RealMemoryGuard
from .core.credential_blob.store import ORMStore
from .core.credits.service import CreditService
from .core.discovery_runtime import DiscoveryRuntime
from .core.dispatch_budget import DispatchByteBudget
from .core.frozen_copy.sweep_trigger import build_sweep_trigger
from .core.loader import load_plugins
from .core.media_store import MediaStore
from .core.model_catalog import build_model_catalog
from .core.parameter_discovery import DiscoveryLimits, HttpxDiscoveryClient
from .core.parameter_discovery_cache import (
    CacheLimits,
    ObservationCache,
    SystemMonotonicClock,
)
from .core.pending_auth import PendingAuthTable
from .core.provider_access import ConnectionBackedProviderAccess
from .core.registry import ProviderRegistry
from .core.request_cache.store import ConfiguredCacheAvailability, TortoiseRequestCacheStore
from .core.request_cache.tavily_store import TavilyRetrievalCacheStore
from .core.request_cache.upload_job import CacheUploadRunner
from .core.secrets.factory import build_secret_store, set_active_secret_store
from .core.shutdown import close_through_cancellation
from .core.snapshot_publish import build_snapshot_scheduler
from .core.upload_gate import UploadByteGate
from .core.usage_accounting.hooks import build_accounting_handler, build_attempt_handler
from .db import close_db, init_db
from .middleware import BodyCapMiddleware, CallIdMiddleware, UpstreamAttemptsMiddleware
from .plugins.openrouter_provider.credits import OpenRouterCredits
from .plugins.taxonomy.plugin import TaxonomyPlugin
from .provider_composition import close_remote_endpoints, compose_providers
from .routes import (
    accounts,
    admin,
    admin_cache,
    admin_connections,
    api_key_validation,
    auth,
    auth_session,
    blobs,
    cache_entries,
    chat,
    classifications,
    classifiers,
    credits,
    frozen_copies,
    health,
    legacy_profiles_retired,
    model_admission,
    model_parameters,
    models,
    oauth_connections,
    provider_access_availability,
    providers,
    tavily_retrieval_cache,
)
from .routes.chat_accounting import accounting_error_response
from .span_exclusion import SpanExclusion
from .tracing import install as install_tracing
from .unhandled_errors import unhandled_exception_handler

logger = logging.getLogger(__name__)


def _unsigned_jwt(payload: dict) -> str:
    def encode(value: dict | bytes) -> str:
        raw = value if isinstance(value, bytes) else json.dumps(value).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    return f"{encode({'alg': 'none', 'typ': 'JWT'})}.{encode(payload)}.{encode(b'sig')}"


def _attach_log_filter() -> None:
    install_provisioning_token_redaction()
    # WHY after redaction, and why it does not matter (OME-938): the call-context injector WRAPS
    # whatever factory it finds, and redaction does the same, so both survive in either order —
    # `tests/unit/test_call_context.py` pins both. Ordered this way only because redaction is
    # the security-critical one and reads better installed first.
    install_call_context_injection()
    # FEATURE (OME-1132): aigateway as an OTel service. No-op unless an OTLP endpoint is
    # configured, which is the default everywhere, and it never raises — an AI gateway that
    # refuses to boot because a collector address was wrong is a worse outage than no spans.
    install_tracing(os.environ)
    for name in ("", "uvicorn.access", "uvicorn.error", "aigateway"):
        target = logging.getLogger(name)
        if not any(isinstance(f, RedactProvisioningTokenFilter) for f in target.filters):
            target.addFilter(RedactProvisioningTokenFilter())
        for handler in target.handlers:
            if not any(isinstance(f, RedactProvisioningTokenFilter) for f in handler.filters):
                handler.addFilter(RedactProvisioningTokenFilter())


def _configure_fake_anthropic_oauth(app: FastAPI) -> None:
    if os.getenv("AIGATEWAY_FAKE_ANTHROPIC_OAUTH") != "1":
        return
    import httpx

    fail_mode = os.getenv("AIGATEWAY_FAKE_ANTHROPIC_OAUTH_FAIL") == "1"

    def _fake_handler(req: httpx.Request) -> httpx.Response:
        if req.url.host in (
            "platform.claude.com",
            "console.anthropic.com",
        ) and req.url.path.endswith("/oauth/token"):
            if fail_mode:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(
                200,
                json={
                    "access_token": "fake-tok",
                    "refresh_token": "fake-rt",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                },
            )
        return httpx.Response(404, json={"error": "unmapped"})

    def _factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(_fake_handler),
            timeout=httpx.Timeout(30.0),
        )

    app.state.anthropic_http_factory = _factory


def _configure_fake_codex_oauth(app: FastAPI) -> None:
    if os.getenv("AIGATEWAY_FAKE_CODEX_OAUTH") != "1":
        return
    import httpx

    fail_mode = os.getenv("AIGATEWAY_FAKE_CODEX_OAUTH_FAIL") == "1"

    def _fake_handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "auth.openai.com" and req.url.path == "/oauth/token":
            if fail_mode:
                return httpx.Response(400, json={"error": "invalid_grant"})
            token_payload = {
                "sub": "codex-sub-1",
                "email": "codex-user@example.com",
                "exp": int(time.time()) + 3600,
                "https://api.openai.com/auth": {"chatgpt_account_id": "acct-codex-1"},
            }
            token = _unsigned_jwt(token_payload)
            return httpx.Response(
                200,
                json={
                    "access_token": token,
                    "refresh_token": "fake-codex-rt",
                    "id_token": token,
                    "expires_in": 3600,
                    "token_type": "Bearer",
                },
            )
        return httpx.Response(404, json={"error": "unmapped"})

    def _factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(_fake_handler),
            timeout=httpx.Timeout(30.0),
        )

    app.state.codex_http_factory = _factory


@asynccontextmanager
async def _lifespan(app):
    database_url = app.state.settings.database_url.get_secret_value()
    await init_db(database_url)
    # WHY: shutdown removes only a trigger that this lifespan built, so a later lifespan of the
    # same app builds one from its own settings; a trigger that a test put there stays.
    sweep_trigger_built = False
    # WHY: shutdown stops a trigger only when this lifespan started it; a paused sweep starts none.
    sweep_trigger_started = False
    try:
        # Install the encryption-at-rest provider BEFORE any credential read/write.
        # The JWT-secret bootstrap below goes through the now-encrypting ORMStore, so the
        # active secret store must exist first.
        secret_store = await build_secret_store(
            app.state.settings.secret_provider,
            app.state.settings.secret_key,
        )
        set_active_secret_store(secret_store)
        app.state.secret_store = secret_store

        credential_store = app.state.credential_store
        app.state.jwt_secret = await get_or_create_jwt_secret(
            credential_store,
            app.state.settings.jwt_secret,
        )
        # `auth_mode != "disabled"` is exactly the old `auth_enabled` truth value — the mode is
        # derived from it when only the legacy flag is set (see Settings._reconcile_auth_mode), so
        # this keeps its behavior for `jwt` and extends the same treatment to `cloudflare_headers`.
        authenticating = app.state.settings.auth_mode != "disabled"
        if authenticating or app.state.settings.admin_password is not None:
            await ensure_admin_account(app.state.settings.admin_password)

        # OME-303 U3: ONE app-lifetime observed LiteLLM handler. App-lifetime, not
        # per-request, so connection pooling and the default aiohttp transport are
        # preserved — a handler per call would trade production transport behaviour for
        # accounting, which plan §12 makes a stop condition.
        app.state.usage_accounting_handler = app.state.taxonomy_plugin.start(
            build_accounting_handler
        )
        # FEATURE (contract C7): a second app-lifetime handler, built whatever the taxonomy
        # setting, for a LiteLLM dispatch that is not accounted. Its sends must still reach the
        # attempt header, and LiteLLM counts only through a client it was given.
        app.state.upstream_attempts_handler = build_attempt_handler()

        # Weekly cache-snapshot to Garage (OME-1021): armed only when enabled, owned by
        # this lifespan — started here, cancelled and awaited in the finally below.
        if app.state.settings.cache_snapshot_enabled:
            # The builder (exporter + store + publish protocol) lives in
            # core/snapshot_publish.py; the lifespan keeps only WHEN — armed here, stopped
            # in the finally below.
            app.state.cache_snapshot_scheduler = build_snapshot_scheduler(app.state.settings)
            app.state.cache_snapshot_scheduler.start()
            logger.info(
                "cache snapshot scheduler armed (weekly Friday 05:00 UTC, bucket=%s)",
                app.state.settings.cache_snapshot_s3_bucket,
            )

        # FEATURE (OME-1947, paused 2026-12-21): the frozen copy sweep is armed only when
        # AIGW_FROZEN_COPY_SWEEP_ENABLED is true; the default is off (pause of owner decision Q22,
        # spec docs/spec/2026-12-21-frozen-copy-sweep-pause.md).
        if app.state.settings.frozen_copy_sweep_enabled:
            # WHY getattr: a test can put its own trigger on app.state before the lifespan starts.
            sweep_trigger = getattr(app.state, "frozen_copy_sweep_trigger", None)
            if sweep_trigger is None:
                sweep_trigger = build_sweep_trigger(app.state.settings)
                app.state.frozen_copy_sweep_trigger = sweep_trigger
                sweep_trigger_built = True
            sweep_trigger_started = True
            sweep_trigger.start()
            logger.info(
                "frozen copy sweep armed (interval_s=%s, open_idle_s=%s, max_entries=%s)",
                app.state.settings.frozen_copy_sweep_interval_seconds,
                app.state.settings.frozen_copy_open_idle_seconds,
                app.state.settings.frozen_copy_sweep_max_entries,
            )
        else:
            logger.warning(
                "frozen copy sweep disabled (AIGW_FROZEN_COPY_SWEEP_ENABLED=false); "
                "open copies are not swept"
            )

        yield
    finally:
        # WHY nested `finally` blocks: a cancelled shutdown raises past `except Exception`, and
        # it must skip none of the steps after the one it hit; each still runs once, in order.
        try:
            # WHY first and in its own try: the sweep task must not outlive the app, and a failed
            # stop must skip none of the steps after it.
            sweep_trigger = getattr(app.state, "frozen_copy_sweep_trigger", None)
            try:
                if sweep_trigger is not None and sweep_trigger_started:
                    await sweep_trigger.stop()
                if sweep_trigger_built:
                    app.state.frozen_copy_sweep_trigger = None
            finally:
                # The scheduler's owned task must never outlive the app: cancel and await it.
                scheduler = getattr(app.state, "cache_snapshot_scheduler", None)
                try:
                    if scheduler is not None:
                        await scheduler.stop()
                finally:
                    await app.state.credits.aclose()
        finally:
            # §9.12: closed explicitly here rather than left to __del__, which is not
            # guaranteed to run and cannot await. An unclosed handler leaks its connection
            # pool across TestClient lifecycles and across a reload in dev.
            try:
                await close_through_cancellation(
                    app.state.taxonomy_plugin.close,
                    logger,
                    "usage accounting handler did not close cleanly",
                )
            finally:
                app.state.usage_accounting_handler = None
                attempts_handler = app.state.upstream_attempts_handler
                app.state.upstream_attempts_handler = None
                try:
                    if attempts_handler is not None:
                        await close_through_cancellation(
                            attempts_handler.close,
                            logger,
                            "the upstream attempt handler did not close cleanly",
                        )
                finally:
                    # FEATURE (hosted BYOM): each configured endpoint's client closes with the app.
                    try:
                        await close_remote_endpoints(app.state.providers)
                    except Exception:
                        logger.warning("a remote endpoint client did not close cleanly")
                    finally:
                        try:
                            await auth.close_loopback_callbacks(app)
                        finally:
                            # Clear the process-wide active store so it does not leak across
                            # app instances (e.g. multiple TestClient lifecycles in one process).
                            set_active_secret_store(None)
                            await close_db()


async def _redact_validation_errors(_request: Request, exc: Exception) -> JSONResponse:
    """Return 422s without the echoed request body.

    FastAPI's default validation handler includes ``input`` (the raw submitted
    body) in each error. For api-key endpoints that body carries the raw key, so
    echoing it back leaks the secret into error responses and logs (SF-291
    review F1). Strip ``input`` from every error while preserving type/loc/msg."""
    errors = exc.errors() if isinstance(exc, RequestValidationError) else []
    cleaned = [{k: v for k, v in err.items() if k != "input"} for err in errors]
    return JSONResponse(status_code=422, content=jsonable_encoder({"detail": cleaned}))


async def _accounted_http_exception(request: Request, exc: Exception) -> Response:
    """Render ``_aigw`` beside ``detail`` for an accounted safe terminal error.

    FEATURE (OME-303 §7 U7): a non-streaming chat request gets its evidence back even when
    it fails — that is precisely when "did this cost me anything?" matters most.

    INVARIANT: a strict no-op without an accounting session on ``request.state``. This
    delegates to Starlette's own handler for non-chat and streaming paths. It is registered
    app-wide rather than wrapped around the chat route because safe terminal errors are
    raised from many places, several of them long before dispatch.
    """
    if isinstance(exc, StarletteHTTPException):
        accounted = accounting_error_response(request, cast(HTTPException, exc))
        if accounted is not None:
            return accounted
    return await http_exception_handler(request, cast(StarletteHTTPException, exc))


def _build_discovery_runtime(settings: Settings) -> DiscoveryRuntime | None:
    """Construct the ONE bounded discovery runtime the detailed contract reads from.

    # WHY built here rather than per request: the cache is the whole point. A
    # runtime rebuilt per request would carry an empty cache, turning the TTL into
    # a no-op and re-dialling a public catalog on every contract read.
    # WHY ``None`` when disabled rather than an unbounded stub: the absence of a
    # runtime is the honest "no dynamic evidence", and it leaves no object that
    # could later be handed limits nobody configured.
    # WHY: ``HttpxDiscoveryClient`` opens (and closes) its connection per
    # fetch, so there is nothing to shut down in the lifespan.
    """
    if not settings.discovery_enabled:
        return None
    return DiscoveryRuntime(
        client=HttpxDiscoveryClient(),
        cache=ObservationCache(
            clock=SystemMonotonicClock(),
            limits=CacheLimits(
                ttl_s=settings.discovery_cache_ttl_seconds,
                stale_ttl_s=settings.discovery_cache_stale_ttl_seconds,
                max_entries=settings.discovery_cache_max_entries,
                failure_ttl_s=settings.discovery_cache_failure_ttl_seconds,
            ),
        ),
        limits=DiscoveryLimits(
            timeout_s=settings.discovery_timeout_seconds,
            max_bytes=settings.discovery_max_bytes,
        ),
    )


def _describe_admin_security(app: FastAPI) -> None:
    """Wrap `app.openapi` so the admin operations declare the identity header they require.

    Wrapping rather than pre-building: FastAPI generates the document lazily on first request and
    caches it on `app.openapi_schema`, so building it here would freeze a schema that later router
    additions could not reach. The cache check keeps this a one-time cost, matching FastAPI's own
    behaviour.
    """
    build = app.openapi

    def openapi_with_admin_security() -> dict:
        if app.openapi_schema is None:
            app.openapi_schema = admin.describe_admin_security(build())
        return app.openapi_schema

    app.openapi = openapi_with_admin_security  # type: ignore[method-assign]


def _with_sized_blob_memory(settings: Settings, *, read_container_limit: bool) -> Settings:
    """Size the Case-file memory total and dispatch budget from the pod's limit; log them once.

    FEATURE (OME-2004, PR 3): a value the environment set wins; otherwise both are derived from
    the container's own memory limit (`core/container_limits.py`), so a 2 Gi pod gets a 2 Gi
    total without anyone editing its values file. Returns a copy of ``settings`` carrying the
    values the budgets are built with, so every later reader sees the same numbers.
    e.g. a 2 Gi pod logs: Case-file memory: container limit 2,147,483,648 bytes; memory total
    1,711,551,462 (derived from the memory limit); dispatch budget 222,279,410 (derived from the
    memory total).

    Stage 1 — read the limit, only when ``read_container_limit`` (the gateway's own entry, the
    module's ``app``); an embedder keeps the 262,000,000 / 40,000,000 defaults.
    Stage 2 — size both values (`size_blob_memory`) and log the startup line.
    Stage 3 — run the two checks `config.Settings` skips for unset values on the sized ones
    (`_refuse_sized_values_below_the_cap`).
    Stage 4 — copy the sized values into the settings, keeping them "not set by the environment",
    so an app rebuilt from ``app.state.settings`` sizes them again.

    Raises:
        MemoryLimitTooSmallError: the pod cannot hold one call at the resolved-size cap.
        ValueError: a sized value cannot run one call at the resolved-size cap (Stage 3).
    """
    # Stage 1 — the limit, read only by the gateway's own entry.
    # WHY `model_fields_set`: it holds exactly the fields the environment (or a caller) set, so a
    # default is told apart from an explicit value equal to it.
    explicit: set[str] = settings.model_fields_set
    limit_bytes: int | None = read_memory_limit_bytes() if read_container_limit else None

    # Stage 2 — size and log.
    sizing: BlobMemorySizing = size_blob_memory(
        limit_bytes=limit_bytes,
        explicit_memory_max_bytes=(
            settings.blob_memory_max_bytes if "blob_memory_max_bytes" in explicit else None
        ),
        explicit_dispatch_max_bytes=(
            settings.blob_dispatch_inflight_max_bytes
            if "blob_dispatch_inflight_max_bytes" in explicit
            else None
        ),
        resolved_request_max_bytes=settings.blob_resolved_request_max_bytes,
    )
    limit_text: str
    if not read_container_limit:
        limit_text = "container limit not read (an embedder built the app)"
    elif sizing.limit_bytes is not None:
        limit_text = f"container limit {sizing.limit_bytes:,} bytes"
    else:
        limit_text = "no memory limit read (cgroup v2 memory.max)"
    logger.info(
        "Case-file memory: %s; memory total %s (%s); dispatch budget %s (%s)",
        limit_text,
        f"{sizing.memory_max_bytes:,}",
        sizing.memory_source.value,
        f"{sizing.dispatch_max_bytes:,}",
        sizing.dispatch_source.value,
    )

    # Stage 3 — the floors, on the values the budgets will be built with.
    _refuse_sized_values_below_the_cap(sizing, settings.blob_resolved_request_max_bytes)

    # Stage 4 — the sized settings, with the derived values still marked unset.
    sized: Settings = settings.model_copy(
        update={
            "blob_memory_max_bytes": sizing.memory_max_bytes,
            "blob_dispatch_inflight_max_bytes": sizing.dispatch_max_bytes,
        }
    )
    # WHY: `model_copy(update=...)` adds both fields to `model_fields_set`, so an app rebuilt from
    # `app.state.settings` would treat derived values as the environment's and keep a stale limit.
    sized.__pydantic_fields_set__ = set(explicit)
    return sized


def _refuse_sized_values_below_the_cap(sizing: BlobMemorySizing, cap: int) -> None:
    """Refuse a sized total or dispatch budget that cannot run one call at the resolved-size cap.

    WHY here and not in `config.Settings` (OME-2004, PR 3, review of #2223): `Settings` checks only
    a value the environment set; an unset one is only known once sized. Checking the defaults
    there refused a raised ``AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES`` on values the operator never
    set, even in a pod whose derived values fit it.
    e.g. cap 50,000,000 and no limit read: total 262,000,000 (default) is below 435,002,048, refused
    naming that total; the same cap in a 2 Gi pod derives 1,711,551,462 / 222,279,410 and starts.

    Raises:
        ValueError: the total, or else the dispatch budget, is below its floor; names that value.
    """
    smallest: int = smallest_blob_memory_total(cap)
    if sizing.memory_max_bytes < smallest:
        raise ValueError(
            f"the Case-file memory total (AIGW_BLOB_MEMORY_MAX_BYTES) "
            f"{sizing.memory_max_bytes:,} ({sizing.memory_source.value}) is below {smallest:,}, "
            f"the memory of one call at AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES ({cap:,}) with its "
            "file stored; such a call could never be admitted to dispatch"
        )
    if sizing.dispatch_max_bytes < cap:
        raise ValueError(
            f"the dispatch budget (AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES) "
            f"{sizing.dispatch_max_bytes:,} ({sizing.dispatch_source.value}) is below "
            f"AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES ({cap:,}); a request the chat route accepts "
            "with its Case files by reference could never be admitted to dispatch"
        )


def _attach_case_file_memory(
    app: FastAPI, settings: Settings, *, read_container_limit: bool
) -> None:
    """Put the Case-file memory pools on ``app.state``: the total, the guard, the store and gates.

    WHY a helper: `create_app` passed ruff's statement limit once PR 3's sizing and PR 4's guard
    both landed (OME-2004); these five objects form one unit, all drawing on one memory total.
    """
    # FEATURE (OME-1970, PR 6, review of #2164): the one memory total the store, the uploads and
    # the resolved calls below all draw from, each within its own cap too.
    app.state.blob_memory = BlobMemoryBudget(max_bytes=settings.blob_memory_max_bytes)
    # FEATURE (OME-2004, PR 4): the guard on the pod's real memory (its cgroup v2 files), which
    # the uploads and the resolved calls below also check; off where no limit is readable.
    # WHY only at the gateway's own entry (review of #2223): an embedder shares its container, so
    # the container's memory is not the gateway's to guard, as PR 3 does not size from it there.
    app.state.real_memory_guard = RealMemoryGuard(read_container=read_container_limit)
    # FEATURE (OME-1970): uploaded Case files, in memory only and per process — a restart or a
    # second pod starts empty, and the Engine uploads again (PR 8).
    app.state.media_store = MediaStore(
        max_bytes=settings.blob_store_max_bytes,
        scope_ttl_seconds=settings.blob_scope_ttl_seconds,
        memory=app.state.blob_memory,
    )
    # FEATURE (OME-1970): the byte gate every upload reserves its peak memory in before its body
    # is read, so uploads in flight stay within their own budget (review of #2067).
    app.state.blob_upload_gate = UploadByteGate(
        max_bytes=settings.blob_upload_inflight_max_bytes,
        wait_seconds=UPLOAD_GATE_WAIT_SECONDS,
        memory=app.state.blob_memory,
        guard=app.state.real_memory_guard,
    )
    # FEATURE (OME-1970, PR 6): the byte budget every chat call with Case files by reference holds
    # its resolved size in, from before its upstream slot to the end of its dispatch.
    app.state.blob_dispatch_budget = DispatchByteBudget(
        max_bytes=settings.blob_dispatch_inflight_max_bytes,
        memory=app.state.blob_memory,
        guard=app.state.real_memory_guard,
    )


def create_app(settings: Settings | None = None, *, read_container_limit: bool = False) -> FastAPI:
    """Build the gateway app from ``settings`` (read from the environment when None).

    ``read_container_limit`` sizes the Case-file memory from the container's memory limit
    (OME-2004, PR 3). Only the gateway's own entry, the module's ``app``, sets it. WHY off by
    default: an embedder (the Client SDK's local runtime) runs this app in one process beside the
    Engine and the scoreboard, so the container's limit is not the gateway's own.
    """
    if settings is None:
        settings = Settings()
    # WHY ordered before _attach_log_filter: the redaction filter is added to
    # the "aigateway" logger's handlers, so our handler must exist first.
    logs.configure()
    _attach_log_filter()
    # WHY here: after logging is configured, so the sizing line is printed, and before the settings
    # are stored or any budget is built, so all of them see the sized values.
    settings = _with_sized_blob_memory(settings, read_container_limit=read_container_limit)
    app = FastAPI(title="aigateway", version="0.1.0", lifespan=_lifespan)
    app.add_exception_handler(RequestValidationError, _redact_validation_errors)
    app.add_exception_handler(StarletteHTTPException, _accounted_http_exception)
    # OME-939: the last resort for anything no route handled — one class-name-only record with
    # the call id, and a structured 500. See `unhandled_errors` for why it re-binds the ids.
    app.add_exception_handler(Exception, unhandled_exception_handler)
    app.state.settings = settings
    app.state.taxonomy_plugin = TaxonomyPlugin()
    app.state.usage_accounting_handler = None
    app.state.upstream_attempts_handler = None
    # Only the `disabled` mode makes every caller anonymous, so only it needs the loopback guard.
    # `cloudflare_headers` authenticates from the injected header and is meant to be reached over
    # network — binding it to loopback would break the deployment it exists for.
    if settings.auth_mode == "disabled":
        app.add_middleware(AuthDisabledLocalOnlyMiddleware)
    elif settings.auth_mode == "cloudflare_headers" and not settings.allowed_networks:
        # WHY refuse to build rather than default to something permissive: in this mode the network
        # IS the authentication boundary, and "which networks?" has no answer the gateway can
        # safely guess. An operator cannot obtain the trust without stating who they trust. The
        # deployment fails here, at import, rather than serving every reachable caller.
        raise ValueError(
            "AIGW_AUTH_MODE=cloudflare_headers trusts the X-User-Email header from any caller that "
            "can reach this port, so the callers allowed to present it must be declared: set "
            "AIGW_ALLOWED_NETWORKS to the CIDR networks of the url4-cloud App and its Runner Pods "
            "(e.g. your cluster's Pod CIDR)"
        )

    # FEATURE (OME-1542): the body cap. Registered just before CallIdMiddleware, so it sits INSIDE
    # it (a refusal still carries the call id) and outside everything else, auth included — an
    # oversized body is refused before any layer reads it.
    # WHY the snapshot path keeps its own bound: it is an admin multipart upload with its own,
    # larger cap; the extra MiB is the multipart envelope around the archive.
    # WHY the Case file upload is exempt (OME-1970, decision 4): it takes files up to
    # 15,000,000 bytes, over this cap, and refuses a larger one itself while streaming, with its
    # own typed code (`routes/blobs.py`).
    app.add_middleware(
        BodyCapMiddleware,
        max_bytes=settings.max_request_bytes,
        path_limits={"/v1/admin/cache/snapshots": settings.cache_upload_max_bytes + 1024 * 1024},
        exempt_prefixes=(blobs.BLOB_ROUTE_PREFIX,),
    )

    # FEATURE (contract C7): the attempt header. Registered between the body cap and the call id,
    # so it sits immediately inside CallIdMiddleware and outside every other user middleware; a
    # body-cap or auth refusal therefore still carries the header (`0`).
    app.add_middleware(UpstreamAttemptsMiddleware)

    # FEATURE (OME-938): correlation is app-wide plumbing, not a feature of usage accounting.
    # INVARIANT: added LAST so it is the OUTERMOST layer. `add_middleware` does
    # `user_middleware.insert(0, ...)` and the stack is built by wrapping that list in reverse,
    # so the last registration ends up outermost — the opposite of the intuitive reading. Being
    # outermost is the point: the auth guard above rejects requests and logs while doing it, and
    # those lines are exactly the ones an operator needs attributed.
    # WHY the exclusion is passed in: it is read through `Settings` like every `AIGW_*` value
    # (OME-1453), not by the middleware from `os.environ`.
    app.add_middleware(
        CallIdMiddleware,
        exclusion=SpanExclusion.from_setting(settings.trace_excluded_routes),
    )

    registry = ProviderRegistry()
    load_plugins(registry)
    # FEATURE (hosted BYOM): configured remote endpoints join here, before any auth router mounts.
    endpoint_access = compose_providers(registry, config_path=settings.remote_endpoints_config)
    app.state.providers = registry
    app.state.endpoint_access = endpoint_access
    app.state.api_key_validation_service = ApiKeyValidationService()

    # Test-only OAuth endpoint hooks are gated by env vars so they only activate
    # in e2e harnesses. Credential storage itself is always DB-backed.
    credential_store = ORMStore()
    app.state.credential_store = credential_store
    app.state.credits = CreditService(credential_store, {"openrouter": OpenRouterCredits()})
    # OME-1200: the provider-access port (read/resolve), on which the A2 consumers depend.
    # OME-1209 (Stage E, E4a): the Connection-backed authority resolves every pair from its marker
    # and its Connections; no Profile document is read.
    app.state.provider_access = ConnectionBackedProviderAccess(app)
    app.state.request_cache_store = TortoiseRequestCacheStore(
        availability=ConfiguredCacheAvailability(settings.request_cache_enabled)
    )
    _attach_case_file_memory(app, settings, read_container_limit=read_container_limit)
    # OME-1044: the Tavily retrieval lane takes no availability gate — it is unconditional
    # (owner decision), so unlike the response cache above there is nothing to configure.
    app.state.tavily_retrieval_cache_store = TavilyRetrievalCacheStore()

    _configure_fake_anthropic_oauth(app)
    _configure_fake_codex_oauth(app)

    app.state.pending_auth = PendingAuthTable(ttl_seconds=600)
    app.state.discovery_runtime = _build_discovery_runtime(settings)
    # OME-972: the app-lifetime, process-local live model-listing catalog. Same kill switch
    # as the runtime above — AIGW_DISCOVERY_ENABLED=false audits to zero
    # discovery egress of ANY kind. The catalog owns no transport; the models
    # route passes the runtime's client/limits per call.
    app.state.model_catalog = build_model_catalog(enabled=settings.discovery_enabled)
    # OME-1634: a provider that dials discovery outside the runtime (Codex's credentialed
    # per-account list on its refusal path) receives the same kill switch here.
    # WHY getattr: the registry holds duck-typed providers (and minimal test doubles) — a
    # provider without the hook has no out-of-runtime discovery to silence.
    for plugin in registry.all():
        configure = getattr(plugin, "configure_discovery", None)
        if configure is not None:
            configure(enabled=settings.discovery_enabled)
    # OME-952: the admin cache-snapshot upload runner. app-state-only by the same reasoning
    # as `admitted_models` above: job REPORTS are deployment-lifetime, the loaded data and
    # the audit log are the durable truth.
    app.state.cache_upload_runner = CacheUploadRunner(
        max_upload_bytes=settings.cache_upload_max_bytes
    )
    # OME-879: dynamic-admission state. Deliberately app-state-only (deployment
    # lifetime): a restart forgets every admission and nothing is persisted.
    app.state.admitted_models = {}
    app.state.admission_catalog_cache = {}

    # WHY first: a retired Profile path answers 410 before any live router can match it (E3).
    app.include_router(legacy_profiles_retired.router)

    for plugin in registry.all():
        auth_router = plugin.auth_router()
        if auth_router is not None:
            app.include_router(auth_router, prefix=f"/v1/auth/{plugin.custom_llm_provider}")

    app.include_router(auth_session.router)
    app.include_router(accounts.router)
    app.include_router(admin.router)
    app.include_router(admin_connections.router)
    _describe_admin_security(app)
    app.include_router(admin_cache.router)
    app.include_router(cache_entries.router)
    app.include_router(api_key_validation.router)
    app.include_router(auth.router)
    app.include_router(oauth_connections.router)
    app.include_router(health.router)
    app.include_router(models.router)
    app.include_router(model_admission.router)
    app.include_router(providers.router)
    app.include_router(credits.router)
    # OME-1244 (A4): the caller-scoped availability successor, over the provider-access port.
    app.include_router(provider_access_availability.router)
    app.include_router(model_parameters.router)
    app.include_router(tavily_retrieval_cache.router)
    app.include_router(chat.router)
    app.include_router(blobs.router)
    # FEATURE: hosted BYOM Unit 3 — classifier inference and its catalog.
    app.include_router(classifications.router)
    app.include_router(classifiers.router)
    app.include_router(frozen_copies.router)

    logger.info("aigateway ready (port=%d, providers=%d)", settings.port, len(registry.all()))
    return app


def __getattr__(name: str) -> FastAPI:
    """Build the gateway's own app the first time ``aigateway.main.app`` is read.

    FEATURE (OME-2004, PR 3, review of #2223): ``app`` is the gateway's own entry. The image runs
    ``aigateway`` (`cli.main`), which serves ``"aigateway.main:app"``, as do ``uvicorn
    aigateway.main:app`` and the test harnesses; so ``app`` alone sizes its Case-file memory from
    the container's limit.
    WHY on first read, not at import: the Client SDK's local runtime imports this module for
    `create_app`. An app built at import would read that shared container's limit, and in a
    container under 535,872,960 bytes the import itself would raise.
    Python calls a module's ``__getattr__`` only for a name the module does not define (PEP 562);
    the built app is then stored as a plain global, so later reads never come back here.
    """
    if name != "app":
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    built: FastAPI = create_app(read_container_limit=True)
    globals()["app"] = built
    return built
