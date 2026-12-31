"""The FastAPI composition root for the screamingface-engine App.

Builds the App instance: wires the REST, model discovery, WS, and ops routers, installs
auth/problem handlers and the metrics middleware, and assembles the injectable adapters that
tests substitute for the production ones built here from `Settings`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, FastAPI, Request
from fastapi.staticfiles import StaticFiles

from screamingface_engine import job_env
from screamingface_engine.access_log import install_access_log_filter
from screamingface_engine.adapters.factory import (
    build_candidate_outcome_stream,
    build_job_runner,
    build_run_result_store,
)
from screamingface_engine.artifacts import (
    ArtifactReader,
    ArtifactStore,
    S3ArtifactStore,
)
from screamingface_engine.artifacts.blobs import BlobPolicy, BlobStore
from screamingface_engine.artifacts.chat_inputs import chat_input_store
from screamingface_engine.artifacts.wiring import (
    BlobStoreNotConfigured,
    blob_objects_from_values,
    s3_config_from_values,
)
from screamingface_engine.auth import Clock, default_clock, install_problem_handlers
from screamingface_engine.benchmarks import EMPTY_BENCHMARKS, BenchmarkRegistry
from screamingface_engine.benchmarks.builtins import BUILTIN_BENCHMARKS
from screamingface_engine.benchmarks.registry import declared_assets_root
from screamingface_engine.candidate_outcomes import CandidateOutcomeStream
from screamingface_engine.catalog import build_executable_catalog_service
from screamingface_engine.catalog.cache import CatalogService
from screamingface_engine.catalog.port import ClassifierSource, ModelParameterSource
from screamingface_engine.combine.builtins import BUILTIN_OPERATORS
from screamingface_engine.combine.registry import OperatorRegistry
from screamingface_engine.config import INSECURE_DEFAULT_JWT_SECRET, Settings

if TYPE_CHECKING:  # the adapter is imported lazily at runtime; only the annotation needs the name
    from screamingface_engine.adapters.jetstream import JetStreamConsumer

from screamingface_engine.community_cache import CommunityCache, build_community_cache
from screamingface_engine.connections import build_connections
from screamingface_engine.connections.port import Connections, Credits, HasCredits
from screamingface_engine.cors import install_cors
from screamingface_engine.logs import configure as configure_logging
from screamingface_engine.lost_runs import LostRunSource, LostRunSweeper
from screamingface_engine.metrics import (
    MetricsMiddleware,
    build_metrics,
    register_active_runs_metrics,
    register_catalog_metrics,
    register_events_metrics,
    register_lost_run_metrics,
    register_max_deliveries_metrics,
    register_prepared_metrics,
    register_queue_metrics,
    register_reaper_metrics,
    register_runner_demand_metrics,
    register_sync_metrics,
)
from screamingface_engine.ops import router as ops_router
from screamingface_engine.reaper import RunReaper
from screamingface_engine.rest import (
    SubscriberGate,
    artifact_router,
    benchmark_router,
    blob_router,
    capability_router,
    catalog_router,
    connection_router,
    credit_router,
    operator_router,
)
from screamingface_engine.rest import router as rest_router
from screamingface_engine.rest.benchmarks import install_benchmark_assets_root
from screamingface_engine.rest.cache_entries import router as cache_entries_router
from screamingface_engine.rest.chat_completions import install_chat_state
from screamingface_engine.rest.chat_completions import router as chat_router
from screamingface_engine.rest.limits import router as limits_router
from screamingface_engine.rest.mounts import install_mounts
from screamingface_engine.rest.router_inputs import router as router_inputs_router
from screamingface_engine.rest.runs import router as runs_router
from screamingface_engine.rest.runs_events import router as runs_events_router
from screamingface_engine.rest.runs_objects import router as runs_objects_router
from screamingface_engine.runner_demand import DemandSource, RunnerDemandSampler
from screamingface_engine.runner_slots import SlotReportTable
from screamingface_engine.runs.prepared_stops import PreparedReapControl, prepared_failure
from screamingface_engine.runs.wiring import install_runs
from screamingface_engine.runs.writer_metrics import register_outcome_writer_metrics
from screamingface_engine.schemas import customize_openapi
from screamingface_engine.tracing.loader import load_span_sink
from screamingface_engine.tracing.relay import SpanSink
from screamingface_engine.unclaimed import QueuedRuns, UnclaimedRunWarner
from screamingface_engine.world.config import WorldConfigError, WorldFile, read_world_file
from screamingface_engine.world.serving import derive_mount_table, engine_route_paths
from screamingface_engine.ws import ConnectionRegistry
from screamingface_engine.ws import router as ws_router
from url4.streaming.interfaces import EventConsumer, JobRunner

router = APIRouter()

_DIAGRAMS_DIR = Path(__file__).parent / "assets" / "diagrams"

# Mounted in this order by `create_app`. A tuple rather than seven calls: the wiring is data, and
# every new surface (benchmarks, connections, …) would otherwise grow the builder itself.
_ROUTERS = (
    router,
    rest_router,
    artifact_router,
    blob_router,
    benchmark_router,
    operator_router,
    capability_router,
    limits_router,
    catalog_router,
    connection_router,
    credit_router,
    cache_entries_router,
    chat_router,
    runs_router,
    runs_objects_router,
    runs_events_router,
    router_inputs_router,
    ws_router,
    ops_router,
)


@router.get("/healthz", include_in_schema=False)
def healthz(request: Request) -> dict[str, str]:
    # FEATURE (uniform executor PRD 04): when mounts are registered, report the digest of the
    # config the mount table came from (the App's own view only — the runner pool reports no
    # digest, so compare App pods with each other). An App with no mounts keeps the exact
    # `{"status": "ok"}` contract it had before.
    digest = getattr(request.app.state, "config_digest", None)
    if digest:
        return {"status": "ok", "config_digest": digest}
    return {"status": "ok"}


def create_app(
    settings: Settings | None = None,
    *,
    stream: EventConsumer | None = None,
    job_runner: JobRunner | None = None,
    clock: Clock | None = None,
    interest: SubscriberGate | None = None,
    catalog: CatalogService | None = None,
    model_parameters: ModelParameterSource | None = None,
    classifiers: ClassifierSource | None = None,
    connections: Connections | None = None,
    credits: Credits | None = None,
    community_cache: CommunityCache | None = None,
    benchmarks: BenchmarkRegistry = EMPTY_BENCHMARKS,
    span_sink: SpanSink | None = None,
    operators: OperatorRegistry = BUILTIN_OPERATORS,
    outcomes: CandidateOutcomeStream | None = None,
) -> FastAPI:
    """Build the App instance.

    All keyword-only params are DI seams: production wiring supplies real adapters via
    `create_app_from_env`, tests inject fakes/mocks directly.
    """
    # FEATURE (OME-942): every ASGI entry keeps app logging, not just `cli.main`.
    #
    # WHY here and not only in the CLI: `uvicorn.run()` installs handlers for the `uvicorn*`
    # loggers ONLY, so a `screamingface_engine` record falls through to `logging.lastResort`
    # and is discarded below WARNING — the regression `logs.py`'s docstring documents. Any
    # other ASGI host (`uvicorn screamingface_engine.app:create_app_from_env`, an embedding
    # process, a test harness) reproduced it in full. `create_app` is the one door they all go
    # through.
    #
    # INVARIANT: `configure` is idempotent about ITS OWN handler, so the CLI's call followed by
    # this one installs exactly one, and a process that builds two Apps does not double every
    # line. FIRST statement in the builder, because a failure while building `Settings` below
    # is precisely the failure whose log line the operator needs.
    _configure_logs()
    settings = settings or Settings()
    app = FastAPI(title="screamingface-engine", version="0.1.0", docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.stream = stream
    app.state.job_runner = job_runner
    _install_catalog_sources(app, catalog, model_parameters, classifiers)
    _install_gateway_adapters(app, connections, community_cache, credits)
    _install_discovery_registries(app, benchmarks, operators)
    app.state.metrics = build_metrics()
    _install_storage(app, settings)
    _register_metrics(app)
    # FEATURE: the shared events stream's own signals — store use and publish conflicts
    # (uniform executor, PRD 01 §4 Observability). A stream that can refresh its own usage
    # (the JetStream adapter; not the in-memory local one) also gets a periodic poller.
    _install_events_store_monitor(app, stream)
    _install_middleware(app, settings)
    app.state.registry = ConnectionRegistry()
    register_sync_metrics(app.state.metrics, lambda: app.state.registry)
    app.state.interest = interest if interest is not None else app.state.registry
    # FEATURE: tie a run's lifetime to its audience (OME-890).
    _install_orphan_reaper(app, app.state.registry, job_runner, settings)
    # FEATURE: warn the client about an unclaimed queued run (under OME-1086).
    _install_unclaimed_run_warner(
        app,
        app.state.registry,
        job_runner,
        settings,
        clock if clock is not None else default_clock,
    )
    # FEATURE: find and fail a run the queue will never start (OME-2058).
    _install_lost_run_sweeper(app, job_runner, settings)
    # FEATURE: runner pool autoscaling on claimable queue demand (spec D2).
    _install_runner_demand_sampler(
        app, job_runner, settings, clock if clock is not None else default_clock
    )
    # FEATURE: a run the queue gave up on must end in a named failure, not silence
    # (OME-1090).
    _install_max_deliveries_advisor(app, settings, outcomes)
    if clock is not None:
        app.state.clock = clock
    _install_surfaces(app, span_sink)
    return app


def _configure_logs() -> None:
    """The App process's logging: the App's own handler, then the access-log redaction.

    WHY a helper: `create_app` sits at the statement limit.
    """
    configure_logging()
    # FEATURE (OME-1795, E10): no request query reaches an access line, from any start path.
    install_access_log_filter()


control_plane_span_sink = load_span_sink
"""The App's span sink (OME-1218): the `tracing` leaf's loader — the same one the run uses
(OME-1462). Lazy OTel import, never raises; see `tracing.loader`."""


def _install_span_sink(app: FastAPI, sink: SpanSink | None) -> None:
    """Publish the sink to the routes and flush it at shutdown.

    WHY `to_thread`: `OtlpSpanSink.close` blocks for up to its flush bound, and the event loop
    is still serving other shutdown hooks.
    """
    app.state.span_sink = sink
    if sink is None:
        return

    async def _close() -> None:
        try:
            await asyncio.to_thread(sink.close)
        except Exception:
            _logger.warning("the span sink did not shut down cleanly", exc_info=True)

    app.router.on_shutdown.append(_close)


def _install_catalog_sources(
    app: FastAPI,
    catalog: CatalogService | None,
    model_parameters: ModelParameterSource | None,
    classifiers: ClassifierSource | None,
) -> None:
    """Hold the Gateway discovery sources the catalog routes read; ``None`` answers 503.

    WHY a helper: `create_app` sits at the statement limit, and each source is one more DI seam.
    """
    app.state.catalog = catalog
    app.state.model_parameters = model_parameters
    app.state.classifiers = classifiers


def _install_discovery_registries(
    app: FastAPI, benchmarks: BenchmarkRegistry, operators: OperatorRegistry
) -> None:
    """Hold the immutable registries the discovery routes read: Benchmarks and combine operators.

    WHY a helper: `create_app` sits at the statement limit, and each catalog is one more DI seam.
    """
    app.state.benchmarks = benchmarks
    app.state.operators = operators


def _install_gateway_adapters(
    app: FastAPI,
    connections: Connections | None,
    community_cache: CommunityCache | None,
    credits: Credits | None,
) -> None:
    """Park the AI Gateway-backed ports on the App; a route answers 503 for one that is None."""
    app.state.credits = (
        credits
        if credits is not None
        else (connections.credits if isinstance(connections, HasCredits) else None)
    )
    app.state.connections = connections
    app.state.community_cache = community_cache


def _install_middleware(app: FastAPI, settings: Settings) -> None:
    """Add the App's ASGI middleware; the last one added is the outermost."""
    app.add_middleware(MetricsMiddleware)
    # WHY CORS last (outermost): a preflight is answered before routing, and a handled error
    # (the problem+json 4xx/5xx) carries the grant too, so the browser can read its body.
    install_cors(app, settings.cors_allowed_origins)


def _install_surfaces(app: FastAPI, span_sink: SpanSink | None = None) -> None:
    """Register every engine HTTP surface; declared mounts are registered separately, by
    `install_mounts` at startup."""
    # FEATURE (OME-1218): the run-submission route's accept span. `None` (the default) keeps
    # the route exactly as it was: no span, the inbound traceparent forwarded verbatim.
    _install_span_sink(app, span_sink)
    # FEATURE: POST /v1/chat/completions (prd/chat-completion.md): the drain, the parse gate and
    # the model lookup cache of the chat route.
    install_chat_state(app)
    install_problem_handlers(app)
    for api_router in _ROUTERS:
        app.include_router(api_router)
    app.mount("/diagrams", StaticFiles(directory=_DIAGRAMS_DIR), name="diagrams")
    customize_openapi(app)


def _register_metrics(app: FastAPI) -> None:
    """Every custom collector this App exposes, in one place.

    WHY getters throughout, never the built value: each collector re-reads `app.state` at
    SCRAPE time, so a series reflects the App as it is rather than as it was at boot, and
    /metrics never depends on wiring order.
    """
    register_catalog_metrics(app.state.metrics, lambda: app.state.catalog)
    _register_runner_metrics(app)


def _register_runner_metrics(app: FastAPI) -> None:
    """The queue's own signals (depth, oldest-unclaimed age) and the max-deliveries advisories
    (OME-1092). Registered unconditionally via getters, like the reaper's: a stream-only App
    exposes no queue series rather than a stale zero, and /metrics never depends on wiring
    order."""
    register_queue_metrics(app.state.metrics, lambda: app.state.job_runner)
    register_max_deliveries_metrics(app.state.metrics, lambda: app.state.max_deliveries_advisor)
    register_lost_run_metrics(app.state.metrics, lambda: app.state.lost_run_sweeper)
    # Unit 6, C14: `getattr`, because the prepared parts are published after this registration.
    register_prepared_metrics(
        app.state.metrics,
        lambda: getattr(app.state, "prepared_stops", None),
        lambda: getattr(app.state, "prepared_outcomes", None),
    )
    register_outcome_writer_metrics(
        app.state.metrics,
        lambda: getattr(app.state, "outcome_writer_alarm", None),
        lambda: getattr(getattr(app.state, "run_drivers", None), "fallbacks", None),
    )
    # WHY the publisher getter reaches through `job_runner.publisher` rather than a field of
    # its own: the queue runner is the one thing on `app.state` that already holds the
    # `JetStreamPublisher` the App's own writers (the queued-cancel tombstone) use — the same
    # publisher `publish_conflicts` counts against (writer="app"). `getattr` twice over (the
    # runner may be None, or not a `QueueJobRunner`) so a stream-only or `runner="none"` App
    # renders the series absent rather than raising.
    register_events_metrics(
        app.state.metrics,
        lambda: app.state.stream,
        lambda: getattr(app.state.job_runner, "publisher", None),
    )
    # FEATURE (OME-942): runs in flight in THIS process — the admission gate's own input, and
    # until now a number only the code enforcing it could see. Through a getter like the rest,
    # so it is read at SCRAPE time rather than captured at boot.
    register_active_runs_metrics(app.state.metrics, lambda: app.state.job_runner)
    # FEATURE (runner-pool autoscaling, spec D3): the runner-demand snapshot as gauges for
    # operators. `getattr`, because the sampler's installer runs after this registration.
    register_runner_demand_metrics(
        app.state.metrics, lambda: getattr(app.state, "runner_demand", None)
    )


# RFC 7518 §3.2: an HMAC key must be at least as long as the hash output — 32 bytes for SHA-256.
# PyJWT warns below this; here it is refused, because the token is the whole authorization model.
_logger = logging.getLogger(__name__)


def _build_artifact_reader(settings: Settings) -> ArtifactReader:
    """The serve side of the spill store, and a refusal for the combination that loses results.

    FEATURE: over-cap results survive the Runner Job on a multi-pod deployment (OME-929).

    INVARIANT: `runner="k8s"` with filesystem storage is refused. A Runner Job pod and this App
    pod do not share a disk, so the Runner writes into an `emptyDir` that dies with the Job and
    every over-cap redemption 404s — after the run has been paid for in full. That pairing was
    the DEFAULT before OME-929, reachable by configuring nothing, and nothing in the setup said
    so. It fails at boot now.

    AIDEV-NOTE: if a shared RWX volume is ever mounted into both pods, THIS is the check to
    relax — deliberately, and with the mount as evidence. Do not relax it to quiet a startup
    error; that restores the bug.
    """
    if settings.artifact_store == "s3":
        return S3ArtifactStore(
            s3_config_from_values(
                {
                    job_env.ARTIFACT_S3_ENDPOINT_URL: settings.artifact_s3_endpoint_url,
                    job_env.ARTIFACT_S3_BUCKET: settings.artifact_s3_bucket,
                    job_env.ARTIFACT_S3_REGION: settings.artifact_s3_region,
                    job_env.ARTIFACT_S3_ACCESS_KEY: settings.artifact_s3_access_key,
                    job_env.ARTIFACT_S3_SECRET_KEY: settings.artifact_s3_secret_key,
                }
            )
        )
    if settings.runner == "queue":
        # WHY: `queue` (OME-1090) runs each run in a worker pod — either way the run executes in
        # a different pod than this App, whose disk is destroyed with it, so results spilled
        # to a local directory can never be served back.
        raise ValueError(
            f"runner='{settings.runner}' runs each run in its own pod, whose disk is "
            f"destroyed with it, so results spilled to a local directory can never be "
            f"served back. Set {job_env.ARTIFACT_STORE}=s3 and the "
            f"{job_env.ARTIFACT_S3_BUCKET} settings, or use runner='none' for a "
            f"single-process deployment."
        )
    return ArtifactStore(Path(settings.artifacts_dir))


def _install_storage(app: FastAPI, settings: Settings) -> None:
    """The result spill store, the run blob store on its own backend, and their TTL sweep."""
    # FEATURE: deliver large results in full (OME-892) — the serve side of the spill store.
    # FEATURE: and survive a multi-pod deployment, where that store cannot be a local disk
    # (OME-929).
    app.state.artifact_store = _build_artifact_reader(settings)
    # FEATURE: the run blob store (OME-1540) — on its own backend (#1603 review).
    app.state.blob_store = _build_blob_store(settings)
    # FEATURE: the chat-input store of POST /v1/chat/completions (erd §1.1), a second BlobStore
    # on the same objects; none without a blob store, and the chat route then answers 503 (U4).
    blob_store: BlobStore | None = app.state.blob_store
    app.state.chat_input_store = (
        None if blob_store is None else chat_input_store(blob_store.objects)
    )
    # WHY startup + periodic: fetching never deletes (OME-892 review — content addressing means
    # one object backs many tickets, and a Range request must leave the rest fetchable), so TTL
    # is the ONLY cleanup and every redeemed parcel also waits for it. The boot sweep clears the
    # backlog immediately; the periodic task covers a hosted App that stays up for weeks
    # between redeploys — startup-only would let parcels pool until the next
    # restart (owner decision on OME-892).
    #
    # AIDEV-NOTE: with `artifact_store=s3` the sweeper is a no-op by design — expiry is the
    # bucket's lifecycle rule. See `artifacts.s3.S3ArtifactStore.sweep`.
    _install_artifact_sweeper(app, app.state.artifact_store, settings)


def _driven_topic(app: FastAPI) -> Callable[[str], Awaitable[bool]]:
    """Whether a topic belongs to a Run the Engine drives (E5 P2 spec R14), read from the Run
    registry the App holds now: none while Runs are off."""

    async def driven(topic: str) -> bool:
        has_start = getattr(getattr(app.state, "run_registry", None), "has_start", None)
        return has_start is not None and bool(await has_start(topic))

    return driven


def _build_blob_store(settings: Settings) -> BlobStore | None:
    """The run blob store on ITS OWN backend (#1603 review, owner decision 2026-11-03).

    WHY through `blob_objects_from_values`: the Runner resolves its blob store with the same
    function from the same `job_env` names, so the two halves read one store.

    INVARIANT: `runner="queue"` with a filesystem blob store is refused, for the reason
    `_build_artifact_reader` refuses filesystem artifacts — the Runner reading a blob runs in
    another pod, whose disk does not hold this App's uploads.

    INVARIANT (#1603 review round 2, owner decision 2026-11-04): no blob store of its own →
    None, and the blob routes answer 503 (`rest.blobs._store`) — the engine's shape for an
    unconfigured optional dependency (the catalog, the community cache). Never the artifact store.
    """
    if settings.runner == "queue" and settings.blob_store == "filesystem":
        raise ValueError(
            f"runner='{settings.runner}' reads blobs from a worker pod that cannot see this "
            f"App's disk. Set {job_env.BLOB_STORE}=s3 and the {job_env.BLOB_S3_BUCKET} "
            f"settings, or use runner='none' for a single-process deployment."
        )
    try:
        objects = blob_objects_from_values(_blob_values(settings))
    except BlobStoreNotConfigured as exc:
        _logger.warning("run blob store disabled: %s", exc)
        return None
    policy = BlobPolicy(
        max_bytes=settings.blob_max_bytes,
        media_types=frozenset(t.strip().lower() for t in settings.blob_media_types),
        # FEATURE: #1603 review — every blob the App keeps opens with its type's signature.
        verify_signature=True,
    )
    return BlobStore(objects, policy)


def blob_store_values(settings: Settings) -> dict[str, str]:
    """The blob-store `Settings` as `job_env.BLOB_*` names and values (an empty value = unset).

    The local App mirrors these into its run env, so both halves name the same store.
    """
    return {
        job_env.BLOB_STORE: settings.blob_store or "",
        job_env.BLOBS_DIR: settings.blobs_dir,
        job_env.BLOB_S3_ENDPOINT_URL: settings.blob_s3_endpoint_url,
        job_env.BLOB_S3_BUCKET: settings.blob_s3_bucket,
        job_env.BLOB_S3_REGION: settings.blob_s3_region,
        job_env.BLOB_S3_ACCESS_KEY: settings.blob_s3_access_key,
        job_env.BLOB_S3_SECRET_KEY: settings.blob_s3_secret_key,
    }


def _blob_values(settings: Settings) -> dict[str, str]:
    """`Settings` rendered into the env-named shape the shared wiring reads."""
    return {
        **blob_store_values(settings),
        job_env.ARTIFACT_STORE: settings.artifact_store,
        job_env.ARTIFACTS_DIR: settings.artifacts_dir,
        job_env.ARTIFACT_S3_ENDPOINT_URL: settings.artifact_s3_endpoint_url,
        job_env.ARTIFACT_S3_BUCKET: settings.artifact_s3_bucket,
        job_env.ARTIFACT_S3_REGION: settings.artifact_s3_region,
        job_env.ARTIFACT_S3_ACCESS_KEY: settings.artifact_s3_access_key,
        job_env.ARTIFACT_S3_SECRET_KEY: settings.artifact_s3_secret_key,
    }


async def _sweep_blobs(app: FastAPI, ttl_seconds: float) -> None:
    """FEATURE (OME-1540, owner decision Q4a): blobs share the artifact TTL and its cadence."""
    blobs: BlobStore | None = getattr(app.state, "blob_store", None)
    if blobs is not None:
        await asyncio.to_thread(blobs.sweep, ttl_seconds=ttl_seconds)


def _install_artifact_sweeper(app: FastAPI, store: ArtifactReader, settings: Settings) -> None:
    """Wire the artifact TTL sweep: once at startup, then every sweep interval for life.

    FEATURE: deliver large results in full (OME-892). The loop is an asyncio task on the
    App's own event loop — cancelled at shutdown so no task outlives the App. The sweep
    itself runs in a worker thread (`asyncio.to_thread`): it is directory I/O, and the
    event loop that pumps every WebSocket must never block on a disk scan.
    """

    async def _sweep_once() -> None:
        await asyncio.to_thread(store.sweep, ttl_seconds=settings.artifact_ttl_s)
        await _sweep_blobs(app, settings.artifact_ttl_s)

    async def _sweep_forever() -> None:
        while True:
            await asyncio.sleep(settings.artifact_sweep_interval_s)
            # INVARIANT: one failed sweep must not kill the sweeper — an unhandled
            # exception here would end the task silently and disk cleanup would stop
            # until the next redeploy, exactly the leak the periodic sweep exists to
            # prevent. Log and keep the cadence.
            try:
                await _sweep_once()
            except Exception:
                _logger.exception("artifact sweep failed; retrying next interval")

    async def _start() -> None:
        await _sweep_once()
        app.state.artifact_sweep_task = asyncio.get_running_loop().create_task(_sweep_forever())

    async def _stop() -> None:
        task = getattr(app.state, "artifact_sweep_task", None)
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    app.router.on_startup.append(_start)
    app.router.on_shutdown.append(_stop)


def _install_orphan_reaper(
    app: FastAPI,
    registry: ConnectionRegistry,
    job_runner: JobRunner | None,
    settings: Settings,
) -> None:
    """Wire the orphan-run reaper: arm on audience-empty, sweep on a cadence, stop on expiry.

    FEATURE: tie a run's lifetime to its audience (OME-890). Modelled on
    `_install_artifact_sweeper` above — the policy object owns no task, the loop is an asyncio
    task on the App's own event loop, and shutdown cancels it so nothing outlives the App. No
    sweep at startup, unlike that one: nothing can be armed before a WebSocket has attached and
    then left, so a boot sweep would have nothing to look at.

    INVARIANT: the reaper is handed `registry` — the REAL one — and never `app.state.interest`.
    The gate seam answers "no subscriber" for every topic under `DenyAllGate`, which as a reap
    input would stop every run in this process one grace window after boot. Same call as
    `rest/routes.py::_deps` taking `registry` over `interest` for session state.
    """
    app.state.reaper = None
    app.state.reaper_task = None
    # WHY registered unconditionally, and via a getter: the collector reads whatever
    # `app.state.reaper` holds at scrape time, so a stream-only App exposes no reaper series
    # rather than a stale zero, and `/metrics` never depends on wiring order.
    register_reaper_metrics(app.state.metrics, lambda: app.state.reaper)
    if job_runner is None or settings.orphan_grace_s <= 0:
        # WHY the early return: a stream-only App has nothing to stop, and an operator may turn
        # the reaper off with `URL4_CLOUD_ORPHAN_GRACE_S=0`. Either way, no task is created — the
        # many tests that inject no runner must not grow a background task.
        return
    # WHY wrapped, and read per sweep: a prepared GET's topic is decided by Runs (C14), whose
    # stops exist only while Runs are started.
    control = PreparedReapControl(job_runner, lambda: getattr(app.state, "prepared_stops", None))
    reaper = RunReaper(
        control, registry, grace_s=settings.orphan_grace_s, driven=_driven_topic(app)
    )
    app.state.reaper = reaper
    registry.listen(reaper)

    def _armed() -> None:
        # AIDEV-NOTE: the single-replica assumption is LOGGED, not merely noted in the chart. The
        # audience count lives in this process's memory, so a second replica would answer "nobody
        # is listening" for runs another replica is streaming and stop healthy runs. Multi-replica
        # needs a shared SubscriberGate (NATS consumer interest) first.
        _logger.info(
            "orphan reaper armed grace_s=%.0f tick_s=%.0f (assumes a single replica)",
            settings.orphan_grace_s,
            reaper.tick_s,
        )

    # INVARIANT: one failed sweep must not kill the reaper. An unhandled exception would end the
    # task silently and every later orphan would run to the 16h ceiling with no signal at all —
    # worse than the bug this fixes, because it would LOOK fixed.
    _install_periodic(
        app,
        task_attr="reaper_task",
        tick_s=reaper.tick_s,
        sweep=reaper.sweep,
        failure_message="orphan sweep failed; retrying next interval",
        on_start=_armed,
    )


def _install_periodic(
    app: FastAPI,
    *,
    task_attr: str,
    tick_s: float,
    sweep: Callable[[], Awaitable[object]],
    failure_message: str,
    on_start: Callable[[], None],
    sweep_on_start: bool = False,
) -> None:
    """Run ``sweep`` every ``tick_s`` seconds as ONE asyncio task on the App's own event loop,
    stored on ``app.state.<task_attr>``, started at startup and cancelled at shutdown.

    The shared loop of the grace-bounded control-plane policies (the orphan reaper, the
    unclaimed-run warner): each policy owns no task, and this is the one place the loop is
    written.

    ``sweep_on_start`` runs one sweep as soon as the task starts, before the first sleep (the
    runner-demand sampler: its first reading must not wait a full tick). Default False: the reaper
    and the warner keep their behaviour.

    INVARIANT: a failed sweep is logged with ``failure_message`` and the cadence continues — a
    policy whose loop died silently would LOOK like "nothing happened". `CancelledError` is a
    BaseException and still propagates, so shutdown is unaffected.
    """

    async def _sweep_forever() -> None:
        # WHY a delay variable: `sweep_on_start` makes only the FIRST wait 0 s; every later wait
        # is `tick_s`. One loop body keeps the failure handling in one place.
        delay = 0.0 if sweep_on_start else tick_s
        while True:
            await asyncio.sleep(delay)
            delay = tick_s
            try:
                await sweep()
            except Exception:
                _logger.exception(failure_message)

    async def _start() -> None:
        setattr(app.state, task_attr, asyncio.get_running_loop().create_task(_sweep_forever()))
        on_start()

    async def _stop() -> None:
        task = getattr(app.state, task_attr)
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    app.router.on_startup.append(_start)
    app.router.on_shutdown.append(_stop)


def _install_unclaimed_run_warner(
    app: FastAPI,
    registry: ConnectionRegistry,
    job_runner: JobRunner | None,
    settings: Settings,
    clock: Clock,
) -> None:
    """Wire the unclaimed-run warner: one process-wide sweep that warns, once, each attached
    run still queued past `unclaimed_run_warn_s`.

    Same shape as `_install_orphan_reaper`: the policy object owns no task, and the loop is the
    shared `_install_periodic` — ONE task per App process, never one per run.

    WHY its own task and not a second call inside the reaper's loop: (1) the reaper's loop does
    not exist when `orphan_grace_s=0`, and an operator who turns reaping off must not also lose a
    client-visible notice without a sign; (2) the reaper's cadence derives from ITS grace, and
    two policies on one cadence is the "two knobs that disagree" shape `reaper.py` rejects;
    (3) the inputs differ — the reaper listens to audience edges, this polls the runner's
    accepted set.

    INVARIANT: handed the REAL `registry`, never `app.state.interest` — a gate that answers
    "someone is listening" for every topic would decide runs nobody can hear.
    """
    app.state.unclaimed_warner = None
    app.state.unclaimed_warner_task = None
    if not isinstance(job_runner, QueuedRuns) or settings.unclaimed_run_warn_s <= 0:
        # WHY structural: only a queue-backed runner has runs that WAIT (the in-process runner
        # starts at once), and it is the one that answers `accepted_ages()`. A stream-only App
        # and `URL4_CLOUD_UNCLAIMED_RUN_WARN_S=0` install nothing, and no task is created.
        return

    def _fresh_demand():  # noqa: ANN202 - the warner's `DemandReader`, resolved at call time
        # WHY late binding: the demand sampler is installed by `_install_runner_demand_sampler`,
        # possibly after this warner; reading `app.state` per sweep needs no install order.
        sampler = getattr(app.state, "runner_demand", None)
        return None if sampler is None else sampler.fresh()

    warner = UnclaimedRunWarner(
        job_runner,
        registry,
        grace_s=settings.unclaimed_run_warn_s,
        frame_clock=clock,
        demand=_fresh_demand,
    )
    app.state.unclaimed_warner = warner

    def _armed() -> None:
        # AIDEV-NOTE: the single-replica limit is LOGGED, like the reaper's. Only the replica that
        # scheduled a run remembers it (`accepted_ages` is in-process), and a notice reaches only
        # sockets attached to THAT replica — with more than one App replica, a client whose WS
        # lands elsewhere is simply never warned.
        _logger.info(
            "unclaimed-run warner armed grace_s=%.0f tick_s=%.0f (assumes a single replica)",
            settings.unclaimed_run_warn_s,
            warner.tick_s,
        )

    # INVARIANT: one failed sweep must not kill the warner — the notice is advisory, and a dead
    # loop would put every later client back on a silent 16h socket.
    _install_periodic(
        app,
        task_attr="unclaimed_warner_task",
        tick_s=warner.tick_s,
        sweep=warner.sweep,
        failure_message="unclaimed-run sweep failed; retrying next interval",
        on_start=_armed,
    )


def _install_lost_run_sweeper(
    app: FastAPI, job_runner: JobRunner | None, settings: Settings
) -> None:
    """Wire the lost-run sweep: one process-wide task that fails, once, each accepted run past
    `unclaimed_run_warn_s` that the queue will never start (OME-2058 spec D4).

    Same shape and conditions as `_install_unclaimed_run_warner`: a queue runner whose queue can
    answer the reads, and a grace above 0. WHY the same grace (owner decision Q2): one setting,
    and 300 s is above the 120 s the broker needs to give up (`max_deliver x ack_wait`).
    WHY no audience: a lost run is lost whether or not a client is attached.
    """
    app.state.lost_run_sweeper = None
    app.state.lost_run_sweeper_task = None
    if (
        not isinstance(job_runner, LostRunSource)
        or getattr(job_runner, "reads_lost_runs", False) is not True
        or settings.unclaimed_run_warn_s <= 0
    ):
        # WHY getattr: app.py reaches runners only through structural protocols; a
        # `QueueJobRunner` over a queue that cannot read messages (unit-test fakes) installs
        # nothing rather than logging a TypeError every tick.
        return
    sweeper = LostRunSweeper(job_runner, grace_s=settings.unclaimed_run_warn_s)
    app.state.lost_run_sweeper = sweeper
    # WHY: a prepared GET's failure is Runs' to decide first (C14); this sweep is its writer here.
    if (use := getattr(job_runner, "use_prepared_failure", None)) is not None:
        use(prepared_failure(lambda: getattr(app.state, "prepared_stops", None)))

    def _armed() -> None:
        # AIDEV-NOTE: the limits are LOGGED, like the warner's: only the replica that accepted
        # a run remembers its queue sequence, and a restart forgets every one (Q3).
        _logger.info(
            "lost-run sweep armed grace_s=%.0f tick_s=%.1f "
            "(assumes a single replica; runs accepted before a restart are not checked)",
            sweeper.grace_s,
            sweeper.tick_s,
        )

    # INVARIANT: one failed sweep must not kill the sweep; a dead loop reads as "nothing lost".
    _install_periodic(
        app,
        task_attr="lost_run_sweeper_task",
        tick_s=sweeper.tick_s,
        sweep=sweeper.sweep,
        failure_message="lost-run sweep failed; retrying next interval",
        on_start=_armed,
    )


def _install_runner_demand_sampler(
    app: FastAPI,
    job_runner: JobRunner | None,
    settings: Settings,
    clock: Clock,
) -> None:
    """Wire the runner-demand sampler: one periodic task per App process that reads every bucket
    consumer each `runner_demand_sample_s` and keeps the last good sample for `GET /runner-demand`
    and the gauges.

    Same shape as `_install_unclaimed_run_warner`: one task per App process, the loop is the
    shared `_install_periodic`. It does not touch admission state. It samples once at startup so
    the first reading does not wait a full tick. On the queue backend the sampler also reads the
    runners' slot reports, when they are live (OME-2133).
    """
    app.state.runner_demand = None
    app.state.runner_demand_task = None
    app.state.runner_slots_listener = None
    app.state.runner_slots_task = None
    if not isinstance(job_runner, DemandSource) or settings.runner_demand_sample_s <= 0:
        # WHY structural: only a queue-backed runner reads bucket consumers. A stream-only App,
        # the in-process runner and `URL4_CLOUD_RUNNER_DEMAND_SAMPLE_S=0` install nothing, and
        # `/runner-demand` answers 404.
        return
    if getattr(job_runner, "reads_buckets", True) is False:
        # WHY getattr: app.py reaches runners only through structural protocols and does not
        # import `QueueJobRunner`. A `QueueJobRunner` over a queue without `bucket_readings`
        # (unit-test fakes) is still a `DemandSource`; this check keeps it from logging a
        # TypeError every tick. Default True keeps any other `DemandSource` installed.
        return
    table = _install_runner_slot_reports(app, settings)
    sampler = RunnerDemandSampler(
        job_runner,
        stale_s=settings.runner_demand_stale_s,
        clock=clock,
        slots=None if table is None else table.counts,
    )
    app.state.runner_demand = sampler

    def _armed() -> None:
        # AIDEV-NOTE: the single-replica assumption is LOGGED, like the reaper's and the
        # warner's. Every App replica would serve its own reading; the chart pins one replica.
        _logger.info(
            "runner demand sampler armed sample_s=%.1f stale_s=%.1f (assumes a single replica)",
            settings.runner_demand_sample_s,
            settings.runner_demand_stale_s,
        )

    # INVARIANT: one failed sample must not kill the sampler. The loop logs it, and the last good
    # sample ages out to stale, so `/runner-demand` answers 503 and the HPA holds the count.
    _install_periodic(
        app,
        task_attr="runner_demand_task",
        tick_s=settings.runner_demand_sample_s,
        sweep=sampler.sample,
        failure_message=(
            "runner demand sample failed; /runner-demand goes stale (503) if this persists"
        ),
        on_start=_armed,
        sweep_on_start=True,
    )


def _install_runner_slot_reports(app: FastAPI, settings: Settings) -> SlotReportTable | None:
    """Wire the runner slot-report listener: a background task that records each runner's
    busy-slot report in a table for the runner-demand sampler (OME-2133).

    Same shape as `_install_max_deliveries_advisor`: the loop is an asyncio task on the App's own
    event loop, and shutdown cancels it and closes its connection. Returns the table the sampler
    reads, or None when the runner backend has no runners that report.
    """
    # WHY only the queue backend: only the queue runner's runners publish slot reports.
    if settings.runner != "queue":
        return None
    from screamingface_engine.adapters.runner_slots_nats import SlotReportListener

    table = SlotReportTable()
    listener = SlotReportListener(settings.nats_url, table)
    app.state.runner_slots_listener = listener

    async def _start() -> None:
        app.state.runner_slots_task = asyncio.get_running_loop().create_task(listener.run())

    async def _stop() -> None:
        task = app.state.runner_slots_task
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await listener.aclose()

    app.router.on_startup.append(_start)
    app.router.on_shutdown.append(_stop)
    return table


def _install_max_deliveries_advisor(
    app: FastAPI, settings: Settings, outcomes: CandidateOutcomeStream | None = None
) -> None:
    """Wire the max-deliveries advisory subscriber: a background task that publishes a
    named terminal failure for each run the queue gave up on (OME-1090).

    Modelled on `_install_orphan_reaper`: the advisor owns no task, the loop is an asyncio
    task on the App's own event loop, and shutdown cancels it and closes the advisor's
    connections so nothing outlives the App. Only the queue backend has a queue to give up
    on, so a stream-only App installs nothing.
    """
    app.state.max_deliveries_advisor = None
    app.state.max_deliveries_task = None
    if settings.runner != "queue":
        return
    from screamingface_engine.adapters.max_deliveries import MaxDeliveriesAdvisor

    advisor = MaxDeliveriesAdvisor(
        settings.nats_url,
        run_queue_stream=settings.run_queue_stream,
        outcomes=outcomes,
        prepared=prepared_failure(lambda: getattr(app.state, "prepared_stops", None)),
    )
    app.state.max_deliveries_advisor = advisor

    async def _start() -> None:
        app.state.max_deliveries_task = asyncio.get_running_loop().create_task(advisor.run())

    async def _stop() -> None:
        task = app.state.max_deliveries_task
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await advisor.aclose()

    app.router.on_startup.append(_start)
    app.router.on_shutdown.append(_stop)


_EVENTS_STORE_POLL_S = 15.0
"""How often the App re-reads the shared events stream's own usage (PRD 01 §4 Observability)."""


class _EventsStoreMonitor:
    """One tick of the events-store usage poll: refresh the gauge, and log a failed refresh.

    Split from `_install_events_store_monitor`'s task wiring so a test can call `tick()`
    directly, with no sleep involved — the `failing` state that makes "log once per failure
    streak, not every failed tick" true lives here.

    WHY no utilization-threshold logging here: the chart's own alert rule
    (`screamingface_engine_events_store_utilization_ratio >= 0.8` for 5m, deploy/helm/README.md)
    is the single owner of that threshold. Logging a second copy of it here duplicated the
    alert's own logic in a second place that could drift from it (a changed alert rule left
    this log's threshold stale); the gauge this tick refreshes is all the alert needs.
    """

    def __init__(self, stream: Any) -> None:
        self._stream = stream
        self._failing = False

    async def tick(self) -> None:
        try:
            await self._stream.refresh_store_usage()
        except Exception:
            # WHY once per streak, not once per tick: a broker outage lasting several
            # intervals must not fill the App's log with the same warning every
            # `_EVENTS_STORE_POLL_S` — and a failed read leaves `store_snapshot` at its
            # last value, so the gauge keeps reporting the last known reading.
            if not self._failing:
                _logger.warning(
                    "events store usage refresh failed; keeping the last reading", exc_info=True
                )
                self._failing = True
            return
        self._failing = False


def _install_events_store_monitor(
    app: FastAPI, stream: EventConsumer | None, *, interval_s: float = _EVENTS_STORE_POLL_S
) -> None:
    """Poll the shared events stream's own usage on a cadence, for `_EventsStoreCollector` to
    read at scrape time.

    Modelled on `_install_artifact_sweeper`: an asyncio task on the App's own event loop,
    cancelled at shutdown so nothing outlives the App. Installed ONLY when `stream` can refresh
    its own usage (`refresh_store_usage`) — the in-memory local stream has no store to read, and
    a stream-only or `runner='none'` App may be given no stream at all.

    WHY the first tick waits one interval rather than firing immediately (unlike
    `_install_artifact_sweeper`, which sweeps once at startup): this task is started from an
    `on_startup` handler registered BEFORE `create_app_from_env` appends
    `stream.declare_events_stream`, and `on_startup` handlers run in registration order but this
    one only SCHEDULES a task rather than awaiting it — so an immediate first tick can run
    during a later handler's own await and read a stream that has not been declared yet, logging
    a spurious cold-start warning. Sleeping first gives `declare_events_stream` the whole
    interval to finish before the first read.
    """
    if not hasattr(stream, "refresh_store_usage"):
        return
    monitor = _EventsStoreMonitor(stream)

    async def _poll_forever() -> None:
        while True:
            await asyncio.sleep(interval_s)
            await monitor.tick()

    async def _start() -> None:
        app.state.events_store_monitor_task = asyncio.get_running_loop().create_task(
            _poll_forever()
        )

    async def _stop() -> None:
        task = getattr(app.state, "events_store_monitor_task", None)
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    app.router.on_startup.append(_start)
    app.router.on_shutdown.append(_stop)


_MIN_JWT_SECRET_BYTES = 32


def _require_prod_secret(settings: Settings) -> None:
    """Raise RuntimeError if `settings.jwt_secret` is unset or too weak to sign a capability.

    Sentinel equality alone was not enough: it rejected the shipped dev default but accepted any
    other string, so a 4-character production secret passed. The capability token IS the topic
    authorization, so a brute-forceable signing key is a full authorization bypass — refused at
    boot rather than at the first forged token.
    """
    if settings.jwt_secret == INSECURE_DEFAULT_JWT_SECRET:
        raise RuntimeError("URL4_CLOUD_JWT_SECRET must be set in production")
    if len(settings.jwt_secret.encode("utf-8")) < _MIN_JWT_SECRET_BYTES:
        raise RuntimeError(
            f"URL4_CLOUD_JWT_SECRET must be at least {_MIN_JWT_SECRET_BYTES} bytes "
            f"(RFC 7518 §3.2 for HS256); it signs the topic-capability token"
        )


def build_stream_consumer(settings: Settings) -> JetStreamConsumer:
    """The App's event-stream consumer, carrying the CONFIGURED events stream limits.

    Extracted from `create_app_from_env` so the stream-wiring test can hold this root to
    the same Settings as the worker's and the App's runner.
    """
    from screamingface_engine.adapters.factory import events_stream_config
    from screamingface_engine.adapters.jetstream import JetStreamConsumer

    return JetStreamConsumer(settings.nats_url, events=events_stream_config(settings))


def _read_world_once() -> WorldFile | None:  # pragma: no cover - env wiring (INFRA rule)
    """The App's one read of its world file, or None when it cannot be read.

    INVARIANT (OME-1770 review): the catalog, the private set, the mounts, the `/healthz` digest
    and the digest stamped on every run all come from this ONE read. A failed read leaves each
    consumer to its own fallback: the catalog degrades and the mount derivation fails startup
    (C7), exactly as before.
    """
    try:
        return read_world_file(os.environ)
    except WorldConfigError:
        return None


def _close_with_app(app: FastAPI, *closers: Callable[[], Awaitable[None]] | None) -> None:
    """Run each adapter's `aclose` at shutdown, in order; a None is an adapter not built."""
    for close in closers:
        if close is not None:
            app.router.on_shutdown.append(close)


def create_app_from_env() -> FastAPI:  # pragma: no cover - env/NATS wiring (INFRA rule, spec §11)
    """Production entrypoint (used by `cli.py` via uvicorn's factory mode).

    Builds real adapters from `Settings` — a JetStream event consumer, the configured job-runner
    backend, and the catalog service — then wires them into `create_app` and registers their
    shutdown hooks on the App's router.
    """
    settings = Settings()
    _require_prod_secret(settings)
    stream = build_stream_consumer(settings)
    outcomes = build_candidate_outcome_stream(settings)
    world_file = _read_world_once()
    # Catalog first (OME-880): the job runner needs the admitted-model overlay so a
    # dynamically admitted model is routable by the very next scheduled run.
    catalog = build_executable_catalog_service(
        settings, os.environ, world=None if world_file is None else world_file.config
    )
    job_runner = build_job_runner(
        settings,
        extra_models=None if catalog is None else (lambda: catalog.admitted_model_ids),
        world_digest=None if world_file is None else world_file.digest,
        outcomes=outcomes,
    )
    if job_runner is None:
        logging.warning(
            "URL4_CLOUD_RUNNER is 'none' — this App bridges NATS but cannot schedule runs"
        )
    # INVARIANT: deployed availability comes from the signed-in caller's provider access as the
    # gateway publishes it (`GET /v1/provider-access`); this Engine owns none of it and refuses
    # every mutation (D15). The provider catalogue describes capability, not what this caller holds.
    connections = build_connections(settings, mutable=False)
    # FEATURE (OME-1311): the hosted door to the gateway's community-cache pages.
    community_cache = build_community_cache(settings)
    app = create_app(
        settings,
        stream=stream,
        job_runner=job_runner,
        catalog=catalog,
        model_parameters=catalog.model_parameter_source if catalog is not None else None,
        classifiers=catalog.classifier_source if catalog is not None else None,
        connections=connections,
        community_cache=community_cache,
        benchmarks=BUILTIN_BENCHMARKS,
        span_sink=control_plane_span_sink(os.environ),
        outcomes=outcomes,
    )
    # REGRESSION (OME-1821, PR #2327 review): the benchmark image serves this App beside its
    # bundles, so its dataset-id lookup checks the committed table against them; the
    # control-plane image declares no root and stays on the committed table.
    install_benchmark_assets_root(app, declared_assets_root(os.environ))
    # The App owns the configured limits: declare the shared events stream (and apply a
    # changed limit) before the first request, and fail startup on a config it cannot apply.
    app.router.on_startup.append(stream.declare_events_stream)
    app.router.on_shutdown.append(stream.close)
    # FEATURE (OME-1785): first-class Runs. On with `URL4_CLOUD_DATABASE_URL`, off without it;
    # the outcome stream is declared either way, since the App's terminal writers publish to it.
    # E5 P2: the App drives every Run that has starts, on the same runner and stream.
    install_runs(
        app,
        settings,
        outcomes,
        local=False,
        job_runner=job_runner,
        events=stream,
        run_results=build_run_result_store(settings),
    )
    # The queue runner owns a control connection of its own (OME-1090). `getattr` rather than
    # an isinstance: the factory returns the port, and the app must not import a concrete adapter.
    # WHY the outcome stream last: the runner's last tombstone still publishes to it.
    _close_with_app(
        app,
        getattr(job_runner, "aclose", None),
        None if catalog is None else catalog.aclose,
        None if connections is None else connections.aclose,
        None if community_cache is None else community_cache.aclose,
        outcomes.close,
    )
    # FEATURE (uniform executor PRD 04): every declared mount is a route of its own, projected
    # into /openapi.json, and every call runs as a DIRECT run on the worker pool.
    install_mounts(
        app,
        lambda: derive_mount_table(
            env=os.environ, engine_routes=engine_route_paths(app), world=world_file
        ),
    )
    return app
