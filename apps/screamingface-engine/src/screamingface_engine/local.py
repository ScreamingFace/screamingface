"""Local mode's composition root — the App and the run mode fused into one process.

    screamingface-engine serve --local

Runs the whole protocol with no Kubernetes and no NATS: an `InProcessJobRunner` spawns each run
as an `asyncio.Task` in the serving process, and an `InMemoryEventStream` carries its frames to
the same REST sync-hold and WS pump a deployed App reads from JetStream. Everything above the two
swapped adapters — auth, the 428 subscriber gate, sequencing, replay-from, the model catalog — is
the production code path, unmodified.

The one exception is the in-process eval path (contracts.md C8): `/{eval_path}?q=` on the shared
node, served in-process with no timeout ladder, no admission cap and no fair-share gate — only
the in-process runs are gated. See `_LocalNodeMount`. Mount calls are NOT the exception: they
run as direct runs through the deployed App's own mount routes (uniform executor PRD 04).

# INVARIANT: this module is the ONLY place the control plane and the run mode meet, which is why
# `.claude/scripts/check_layering.py` lists it in BOTH `CONTROL_PLANE` and `_EXEMPT` — exactly as
# it does `cli.py`, and for the same reason. Being exempt is not the same as being unexamined:
# naming it in `CONTROL_PLANE` is what puts it in the gate's field of view at all, so a future
# reader sees a declared exception rather than a module that quietly evaded the rule.
#
# INVARIANT: nothing imports this module except `cli.py`. `screamingface_engine.app`
# must stay importable without dragging in the engine, which is what keeps a
# deployed App's cold start unchanged — `tests/unit/test_local_app.py` pins the
# direction of that edge.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from contextlib import ExitStack
from functools import partial
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from starlette.datastructures import Headers

from screamingface_engine import job_env
from screamingface_engine.adapters.factory import build_run_result_store, run_results_values
from screamingface_engine.adapters.inprocess import InProcessJobRunner
from screamingface_engine.adapters.memory import InMemoryCandidateOutcomeStream, InMemoryEventStream
from screamingface_engine.app import blob_store_values, create_app
from screamingface_engine.benchmarks import (
    BENCHMARK_ASSETS_ENV,
    EMPTY_BENCHMARKS,
    BenchmarkRegistry,
)
from screamingface_engine.benchmarks.builtins import BUILTIN_BENCHMARKS
from screamingface_engine.benchmarks.registry import declared_assets_root
from screamingface_engine.catalog import (
    CatalogError,
    Credential,
    ExecutableCatalog,
    build_executable_catalog_service,
)
from screamingface_engine.config import INSECURE_DEFAULT_JWT_SECRET, Settings
from screamingface_engine.connections import build_connections
from screamingface_engine.metrics import register_fair_share_metrics
from screamingface_engine.network_policy import is_numeric_loopback_url
from screamingface_engine.request_scope import (
    CAPTURE_UNSUPPORTED,
    CAPTURE_UNSUPPORTED_MESSAGE,
    PROFILE_HEADER,
    X_PROFILE_UNSUPPORTED,
    X_PROFILE_UNSUPPORTED_MESSAGE,
    AnswerSeedError,
    bind_sync_request,
    forwarded_headers,
    requests_selector,
    states_frozen_copy_mode,
)
from screamingface_engine.rest.benchmarks import install_benchmark_assets_root
from screamingface_engine.rest.mounts import register_mounts
from screamingface_engine.runner.fair_share import FairShareGate
from screamingface_engine.runs.wiring import install_runs
from screamingface_engine.source_credentials import SourceCredentialError
from screamingface_engine.world.config import config_file_digest, load_config
from screamingface_engine.world.factory import SharedWorld
from screamingface_engine.world.models.registry import LOCAL_MODEL_PROVIDERS
from screamingface_engine.world.publication import private_mount_paths
from screamingface_engine.world.serving import (
    MountTable,
    NodeMountRoute,
    compose_serving_world,
    direct_mount_descriptors,
    engine_route_paths,
    install_node_route,
    node_eval_path,
)
from screamingface_engine.world.wire import (
    MALFORMED_HEADER,
    AsgiReceive,
    AsgiScope,
    AsgiSend,
    send_url4_error,
)

_logger = logging.getLogger(__name__)

LOCAL_HOST = "127.0.0.1"
"""INVARIANT: loopback only. Local mode deliberately skips `_require_prod_secret`, so it may be
running on the publicly-known dev JWT secret — anyone who can reach the port could mint a
capability token for any topic. The bind address is what keeps that from being remotely
reachable, and it is not configurable for that reason."""


class _EngineRuntimeLogHandler(logging.StreamHandler):
    """Marker subclass so repeated `create_local_app` calls stay idempotent."""


def _configure_engine_logging() -> None:
    """Route the engine's own INFO logs to stderr so they reach the runtime log.

    WHY here, in the LOCAL composition root: uvicorn's config routes only its own
    loggers, and Python's last-resort handler drops INFO — so the connector's
    model-call lifecycle lines (OME-1126) would vanish. The handler is created after
    `capture_runtime_log` has replaced stderr, so the lines land in `runtime.log`
    tagged with the serving service. The deployed App path is untouched — its log
    routing is the deployment's concern.
    """
    package_logger = logging.getLogger("screamingface_engine")
    if any(isinstance(handler, _EngineRuntimeLogHandler) for handler in package_logger.handlers):
        return
    handler = _EngineRuntimeLogHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s %(message)s"))
    package_logger.addHandler(handler)
    package_logger.setLevel(logging.INFO)


def _warn_if_insecure(settings: Settings) -> None:
    """Say plainly that auth is open when the dev default secret is in play.

    `create_app_from_env` REFUSES to boot on this secret; local mode accepts it so a developer
    need not mint one, and pairs that with the loopback bind above. The warning exists so the
    trade is visible in the log rather than inferred from the absence of an error.
    """
    if settings.jwt_secret == INSECURE_DEFAULT_JWT_SECRET:
        _logger.warning(
            "local mode is using the INSECURE default JWT secret — anyone who can reach %s can "
            "mint a capability token for any topic. Set URL4_CLOUD_JWT_SECRET to change it; "
            "never expose this process beyond loopback.",
            LOCAL_HOST,
        )


def _with_runner_config(env: Mapping[str, str]) -> Mapping[str, str]:
    """Point an unconfigured local run at the repo's own ``url4.toml``.

    The declared world is baked into the IMAGE at ``/etc/url4/url4.toml`` (the Dockerfile copies
    it there) and is not installed by the wheel — so in a dev checkout that path does not exist
    and every local run would terminate as ``failed`` with a missing-config error before it could
    reach a model. Falling back to the checkout's own ``url4.toml``, which sits two levels above
    this package, is what makes `--local` usable straight out of a clone.

    Deliberately narrow: an explicit ``URL4_RUNNER_CONFIG`` always wins, and so does a real
    ``/etc/url4/url4.toml`` — this only fills a gap that exists nowhere but a source checkout.
    """
    from screamingface_engine.world.config import DEFAULT_CONFIG_PATH

    if job_env.RUNNER_CONFIG in env or Path(DEFAULT_CONFIG_PATH).is_file():
        return env
    candidate = Path(__file__).resolve().parents[2] / "url4.toml"
    if not candidate.is_file():
        return env
    _logger.info("local mode: using the checkout's runner config at %s", candidate)
    return {**env, job_env.RUNNER_CONFIG: str(candidate)}


def _local_benchmarks(env: Mapping[str, str]) -> BenchmarkRegistry:
    """The Benchmarks a local run installs: the builtins only where assets were declared.

    WHY not the builtins unconditionally (which is what this used to be): `benchmarks.install()`
    runs while the WORLD is built — before, and independent of, what the expression addresses —
    so a Benchmark whose assets are absent fails EVERY run, including one that references no
    Benchmark at all. MedXpertQA's cases live at ``/opt/benchmarks/medxpert/cases.json``, a path the
    Dockerfile creates and a source checkout does not, so the default was guaranteed to fail
    exactly where local mode is meant to be usable (OME-795).

    INVARIANT: naming an asset root is the operator asserting the assets exist. Local mode takes
    that at face value and installs, so a wrong path fails loudly rather than silently serving a
    Benchmark-less Engine. Absence of the variable is the only "install nothing" signal.
    """
    return BUILTIN_BENCHMARKS if BENCHMARK_ASSETS_ENV in env else EMPTY_BENCHMARKS


def _with_local_gateway(settings: Settings) -> Settings:
    """Substitute the loopback default into the ONE address the whole App resolves.

    INVARIANT: `aigateway_base_url` still wins when stated — the local value is a fallback, not
    an override, so a developer who names a gateway never has half the App quietly talk to a
    different one.
    """
    if settings.aigateway_base_url is not None:
        return settings
    return settings.model_copy(update={"aigateway_base_url": settings.local_aigateway_base_url})


def _with_local_blob_store(settings: Settings) -> Settings:
    """Plan D3: a filesystem blob store when none is configured, read by the App and the runs."""
    if settings.blob_store is not None:
        return settings
    blobs_dir = settings.blobs_dir or job_env.DEFAULT_BLOBS_DIR
    return settings.model_copy(update={"blob_store": "filesystem", "blobs_dir": blobs_dir})


def _with_blob_store_env(run_env: Mapping[str, str], settings: Settings) -> dict[str, str]:
    """A copy of `run_env` that names the blob store of `settings`.

    INVARIANT: both halves name the same store, because the runs read the chat input that the App
    wrote. A non-empty value is set and an empty one is removed (the wiring reads both the same).
    """
    mirrored = {**run_env}
    for name, value in blob_store_values(settings).items():
        if value:
            mirrored[name] = value
        else:
            mirrored.pop(name, None)
    return mirrored


def _local_model_prefixes(settings: Settings) -> tuple[str, ...]:
    """Dynamic local providers are trusted only through a numeric loopback gateway."""
    raw = settings.aigateway_base_url
    if raw is None:
        return ()
    if not is_numeric_loopback_url(raw):
        # WHY no address in the log: configuration may carry private topology. The
        # actionable policy is fixed and sufficient without echoing operator input.
        _logger.warning("local model overlay disabled: gateway is not numeric loopback")
        return ()
    return tuple(sorted(LOCAL_MODEL_PROVIDERS))


async def _refresh_local_catalog(
    catalog: ExecutableCatalog,
    identity: Mapping[str, str],
) -> None:
    try:
        await catalog.refresh_local_models(Credential.derive(identity))
    except CatalogError:
        # WHY keep scheduling: execution failures belong on the run's stream, not as
        # a control-plane exception before the caller can subscribe. A prior healthy
        # snapshot remains usable; an empty one fails through normal route resolution.
        _logger.warning("local model snapshot refresh failed; using previous snapshot")


def _local_activity_configuration(
    supplied: Settings | None, env: Mapping[str, str] | None
) -> tuple[Settings, str]:
    """Resolve explicit Settings > injected env > process env > off."""
    source = env if env is not None else os.environ
    level = (
        supplied.activity_level
        if supplied is not None and supplied.activity_level_is_explicit
        else source.get(job_env.ACTIVITY_LEVEL, "full")
    )
    # WHY: align the effective Settings with observer policy without mutating the caller.
    # INVARIANT: observation_factories validates this selection before app construction.
    settings = (
        supplied.model_copy(update={"activity_level": level})
        if supplied is not None
        else Settings(activity_level=level)
    )
    return settings, level


_NODE_MOUNT_NAME = "node"


class _LocalNodeMount:
    """Serve the shared node's ASGI surface in-process, behind the App's identity boundary (C8).

    FEATURE (C8): ``serve --local`` serves the node's eval path in-process, with no network
    hop. It sits behind a `NodeMountRoute` installed last by `install_node_route`: only the
    node's eval path reaches it, and every other path keeps the engine's own answer (the mounts
    are the App's own routes, uniform executor PRD 04).

    # INVARIANT: identity is BUILT, never copied. This wrapper runs the strip-and-reset
    # helper (``request_scope.forwarded_headers``): only the allowlisted request
    # headers plus the identity survive, so a client's Cookie, Authorization or URL4-Capability
    # never reaches the node. Local mode has no edge to verify against, so the header it reads IS
    # the caller's claim — the bind is loopback-only precisely because there is no trust boundary
    # here, which is also why this shape must never be deployed (C8).

    # INVARIANT: the caller's state is bound by the sync producer
    # (``request_scope.bind_sync_request``), so an eval-path call reads its identity,
    # seed and cache policy from the ContextVar, and its log lines carry ``origin="sync"``
    # (+ trace id). F2's per-request binding is what lets this one node serve both the eval path
    # and every in-process run without mixing them.

    NOT a deployment option (C8). An eval-path call has no timeout ladder, no admission cap and
    no fair-share gate — only the in-process RUNS are gated. It is a development shape only.
    """

    __slots__ = ("_holder",)

    def __init__(self, holder: dict[str, Any]) -> None:
        # The holder is filled by the App's startup hook. A dict rather than a built node because
        # ``create_local_app`` is synchronous and building the world is not, and because the
        # executor factory (created before startup) must read the same world at run time.
        self._holder = holder

    async def __call__(self, scope: AsgiScope, receive: AsgiReceive, send: AsgiSend) -> None:
        # INVARIANT: the `NodeMountRoute` is the ONE place that decides "is this a mount". It
        # passes only `http` scopes on a path the built node serves, and its path set is empty
        # until startup has built a node — so a node always exists by the time this runs.
        node_asgi = self._holder["asgi"]
        raw_headers = Headers(scope=scope)
        # INVARIANT (OME-1381): the eval path refuses a stated `X-Profile` before binding the
        # request, as the mount routes and `GET /` do — local mode must not accept a selector
        # production refuses. A blank one is absence and is not carried downstream.
        if requests_selector(raw_headers.getlist(PROFILE_HEADER)):
            await send_url4_error(send, 400, X_PROFILE_UNSUPPORTED, X_PROFILE_UNSUPPORTED_MESSAGE)
            return
        # INVARIANT (OME-1307): only the run route honours the frozen-copy headers, so the eval
        # path refuses either one before binding the request — never a silent, uncaptured run.
        if states_frozen_copy_mode(raw_headers):
            await send_url4_error(send, 400, CAPTURE_UNSUPPORTED, CAPTURE_UNSUPPORTED_MESSAGE)
            return
        with ExitStack() as stack:
            try:
                # `bind_sync_request` binds the request scope, the trace (FX-64) and the
                # run-context log identity (FX-6) together.
                bound = stack.enter_context(bind_sync_request(raw_headers))
            except (AnswerSeedError, SourceCredentialError) as exc:
                # A declared sitting must not silently run without its seed (OME-1038). This
                # maps it to 400 before dispatch with the shared code ``MALFORMED_HEADER``
                # (item 3, B6 review) rather than letting a malformed seed escape as a 500.
                # A malformed ``URL4-Auth-Token`` (SyftHub route, PD11) gets the same 400
                # ``malformed_header``; the parser's text holds no part of the value.
                # Narrowed to the binding itself (R4): only entering the scope may raise this, so
                # a later `AnswerSeedError` reaching the node's own dispatch is never mistaken
                # for it.
                await send_url4_error(send, 400, MALFORMED_HEADER, str(exc))
                return
            cleaned = forwarded_headers(
                (
                    (name.decode("latin-1"), value.decode("latin-1"))
                    for name, value in scope.get("headers") or ()
                ),
                verified_identity=bound.identity_headers,
            )
            child_scope = {
                **scope,
                "headers": [
                    (name.encode("latin-1"), value.encode("latin-1")) for name, value in cleaned
                ],
            }
            await node_asgi(child_scope, receive, send)


def _install_local_node(
    app: FastAPI,
    *,
    holder: dict[str, Any],
    run_env: Mapping[str, str],
    benchmarks: BenchmarkRegistry,
) -> None:
    """Install the shared node's route LAST and register its build/teardown hooks (prd/03 C8).

    Extracted from :func:`create_local_app` so the composition root stays a readable sequence of
    wiring steps; the mount, the world build and the ordered teardown belong together.

    # INVARIANT: the shutdown hook is registered HERE, so the caller must call this AFTER the
    # runner's and the gate's own shutdown hooks. That ordering is the correctness property: the
    # world is the io the runs were using, so it is closed once they have drained and released
    # their gate permits.

    # WHY no aigateway overrides and no url4 admission/timeout wrapper. Local is a DEVELOPMENT
    # shape (C8), and ONE node serves both the eval path and the in-process runs. The run path is
    # the regression oracle, so the shared node keeps the DECLARED aigateway config (its timeout
    # and ``allow_outbound``).
    """
    # REGRESSION (OME-1821, PR #2327 review): the node installs from the declared asset root,
    # so the dataset-id lookup refuses a committed table the bundles there disagree with.
    install_benchmark_assets_root(app, declared_assets_root(run_env))
    node_mount = _LocalNodeMount(holder)
    app.state.node_mount = node_mount
    # WHY a provider over `holder`: the path set exists only once startup has built the world.
    install_node_route(
        app,
        NodeMountRoute(
            node_mount, paths=lambda: holder.get("paths", frozenset()), name=_NODE_MOUNT_NAME
        ),
    )

    async def _build_shared_node() -> None:
        """Compose the ONE world both surfaces use, guarded against the App's real route table."""
        # AIDEV-NOTE (item 1, B6 review): parsed here, ONCE, rather than left for
        # `compose_serving_world`/`build_world` to parse internally, so `holder["shared_world"]`
        # and the world it builds are the SAME read. A run on the shared node then logs from
        # `holder["shared_world"].section` (see `runner.main._seeded_world`'s section expression)
        # instead of re-reading `url4.toml` — a file broken or changed after startup must not
        # fail or misreport a run that never needed to read it again.
        resolved_config = load_config(run_env, include_extra_models=True)
        world, aclose = await compose_serving_world(
            env=run_env,
            config=resolved_config,
            # F4/D3: run the collision guard against the routes the mount actually joins, so a
            # declared mount shadowed by an engine literal fails startup instead of vanishing.
            engine_routes=engine_route_paths(app),
            benchmarks=benchmarks,
        )
        # item 2 (B6 review round 2): ONE object for both halves of the shared world — see
        # `SharedWorld`'s own docstring for why two independent optional providers are not this.
        holder["shared_world"] = SharedWorld(io=world, section=resolved_config.aigateway)
        holder["aclose"] = aclose
        # WHY duck-typed, not `isinstance(world, Url4Node)`: this module may not import the url4
        # engine (test_only_engine_extensions_import_url4).
        asgi = getattr(world, "asgi", None)
        holder["asgi"] = asgi() if callable(asgi) else None
        # No node means no mounts and no eval path: every path is then the engine's.
        if holder["asgi"] is not None:
            # The direct-mount route set — model + data mounts, WITHOUT benchmark/candidate/
            # corrective/judge endpoints — is CAPTURED by `world.factory.build_world` itself,
            # right after the declared read-side mounts register and before any Benchmark or the
            # shared candidate/corrective adapters ever exist on this node (see `build_world`'s
            # own comment). `direct_mount_descriptors` reads that capture back (the same filter
            # the deployed App uses), so this mount's path set matches the DEPLOYED shape's
            # exactly: model + data mounts only.
            #
            # WHY excluding a benchmark endpoint matters: a connector applies the run's
            # X-Answer-Seed to every model call it makes. Inside a candidate invocation that is
            # correct (the candidate call and its downstream model calls share the seed); a JUDGE
            # call a benchmark endpoint issues OUTSIDE a candidate invocation must NOT be seeded.
            # A direct loopback hit on a judge/candidate/corrective ENDPOINT has no candidate
            # invocation around it, so excluding these from the direct-mount set is what keeps
            # that call unseeded here, as it is on the deployed shape (which never mounts them).
            #
            # AIDEV-NOTE (item 6, B6 review): this does NOT close the residual for a judge MODEL
            # route reached through the eval path. `/{eval_path}?q=` still reaches
            # `/benchmarks/candidate` and every judge/corrective endpoint inside an expression —
            # the dev shape, loopback only — and the connector seeds every call whose scope has
            # `origin == "sync"` regardless of a candidate-invocation flag, so a judge model call
            # issued THROUGH the eval path is still seeded. Closing that would mean the eval path
            # stops evaluating arbitrary expressions, which is the whole point of `serve --local`.
            private = private_mount_paths(resolved_config)
            # FEATURE (uniform executor PRD 04, MC-D13): the MOUNTS go through the SAME route
            # code as the deployed App — a direct run on this process's in-process runner,
            # against this shared node — and appear in `/openapi.json`. The node's ASGI surface
            # keeps only the eval path (a full expression, served as before: PRD 04 §6).
            register_mounts(
                app,
                MountTable(
                    mounts=direct_mount_descriptors(world, private_paths=private),
                    config_digest=config_file_digest(run_env),
                ),
                require_identity=False,
            )
            holder["paths"] = frozenset({node_eval_path(world)})
        else:
            holder["paths"] = frozenset()
        app.state.node_world = world

    async def _close_shared_node() -> None:
        aclose = holder.get("aclose")
        if aclose is not None:
            await aclose()

    app.router.on_startup.append(_build_shared_node)
    app.router.on_shutdown.append(_close_shared_node)


def _install_fair_share(
    app: FastAPI, job_runner: InProcessJobRunner, io_gate: FairShareGate
) -> None:
    """Expose the one gate every local run shares, and close it after the runner."""
    register_fair_share_metrics(app.state.metrics, lambda: io_gate)
    # On app.state for operators and tests: the one gate every local run shares. Read-only
    # by convention — nothing outside `runner.fair_share` mutates it.
    app.state.fair_share_gate = io_gate
    app.router.on_shutdown.append(job_runner.aclose)
    # WHY after `job_runner.aclose`: shutdown cancels every in-flight run first, and each
    # cancelled fetch releases its permit in a `finally` — closing the gate before those
    # releases land would drop them on a dead object instead of the books.
    app.router.on_shutdown.append(io_gate.aclose)


def create_local_app(
    settings: Settings | None = None,
    *,
    env: Mapping[str, str] | None = None,
    benchmarks: BenchmarkRegistry | None = None,
) -> FastAPI:
    """Build the local-mode App: in-process runner, in-memory stream, real everything else.

    `env` is the ambient environment each run's executor is built from (the deploy-time half a
    Job would receive via `envFrom`); it defaults to the process environment and is a parameter
    so tests need not mutate `os.environ`.
    """
    settings, activity_level = _local_activity_configuration(settings, env)
    _warn_if_insecure(settings)
    _configure_engine_logging()

    # ONE object, handed to both sides — it is an `EventStream`, so it satisfies the App's
    # `EventConsumer` and the runner's `EventPublisher` at once. That shared instance IS the bus.
    stream = InMemoryEventStream(max_frames_per_topic=settings.local_stream_max_frames)
    # FEATURE (OME-1785): every local run's outcome, for the Run registry's one writer. Held in
    # memory like the frames, so a restart loses the unwritten ones and reconcile settles them.
    outcomes = InMemoryCandidateOutcomeStream()

    # WHY the import is function-local: it is THE line that crosses the layering boundary, and
    # keeping it here means the crossing happens when a local App is actually built rather than on
    # any import of this module. What it defers is the RUN mode — `runner.main`, `runner.executor`
    # and the observation plugins. It does NOT defer `world.connector` or httpx: the module-level
    # `world.serving` import (the shared node) already loads both, and `url4/__init__` loads the
    # engine itself via any `url4.streaming` import (see the SCOPE NOTE in `check_layering.py`).
    from screamingface_engine.observation_plugins import observation_factories
    from screamingface_engine.runner.main import build_executor

    settings = _with_local_blob_store(settings)
    # FEATURE: E14 Q23 — every run this App starts is a local run (the marker is read per run).
    run_env = _with_blob_store_env(
        {
            **_with_runner_config(env if env is not None else os.environ),
            job_env.ACTIVITY_LEVEL: activity_level,
            job_env.LOCAL_RUNTIME: "1",
            # E5 P2 spec D9a: a run the driver starts writes its result where this App reads it.
            **{name: value for name, value in run_results_values(settings).items() if value},
        },
        settings,
    )
    observers = observation_factories(run_env)
    if benchmarks is None:
        benchmarks = _local_benchmarks(run_env)
    # INVARIANT: the local default is substituted ONCE, here, before anything reads the address —
    # so discovery and connections resolve the same gateway by construction rather than by two
    # call sites agreeing. This substitution used to sit BELOW the catalog and feed only
    # `build_connections`, which left `/v1/models` answering 503 "not configured" on the one
    # deployment shape whose address is known in advance, while `/v1/connections` on that very
    # address answered 200 (OME-795).
    settings = _with_local_gateway(settings)
    # Catalog before the runner (OME-880): the runner takes the admitted-model overlay so a
    # dynamically admitted model is routable by the very next local run.
    local_model_prefixes = _local_model_prefixes(settings)
    catalog = build_executable_catalog_service(
        settings,
        run_env,
        local_model_prefixes=local_model_prefixes,
    )

    # FEATURE (OME-908): ONE gate, shared by every local run — the composition point that
    # makes local fair-share dynamic where a deployed Job gets a static budget instead.
    # Built beside the runner (its runs' executors bind into it through `build_executor`'s
    # `io_gate`) and closed AFTER the runner on shutdown, so cancelled runs release their
    # permits into a gate that still accepts the releases.
    io_gate = FairShareGate(settings.local_io_capacity)
    # FEATURE (unit 3, C8): ONE world serves both the mounted node's ASGI surface and every
    # in-process run. The world is built in the App's startup hook (building is async; this
    # function is not) and parked here, so the executor factory below can read it at run time.
    # Empty until startup completes; a run scheduled without the App's lifespan falls back to the
    # per-run world builder.
    holder: dict[str, Any] = {}
    job_runner = InProcessJobRunner(
        stream,
        partial(
            build_executor,
            benchmarks=benchmarks,
            io_gate=io_gate,
            observers=observers,
            # Read AT RUN TIME so the shared node exists by the time a run is scheduled.
            shared_world_provider=lambda: holder.get("shared_world"),
        ),
        base_env=run_env,
        max_concurrent_runs=settings.local_max_concurrent_runs,
        max_history=settings.local_max_run_history,
        extra_models=None if catalog is None else (lambda: catalog.admitted_model_ids),
        refresh_extra_models=(
            partial(_refresh_local_catalog, catalog)
            if catalog is not None and local_model_prefixes
            else None
        ),
        outcomes=outcomes,
    )
    # INVARIANT: local mode keeps the caller-managed rows that back its BYOK controls; the
    # read-only availability listing is the deployed (Hosted) Engine policy and must not replace
    # this mutable state (D15).
    connections = build_connections(settings, mutable=True)
    app = create_app(
        settings,
        stream=stream,
        job_runner=job_runner,
        catalog=catalog,
        model_parameters=catalog.model_parameter_source if catalog is not None else None,
        classifiers=catalog.classifier_source if catalog is not None else None,
        connections=connections,
        benchmarks=benchmarks,
    )
    # WHY the runner's hooks first: shutdown hooks run in order, so in-flight runs are cancelled,
    # and their `stopped` outcomes published, while the Runs writer still consumes them.
    _install_fair_share(app, job_runner, io_gate)
    # FEATURE (OME-1785): first-class Runs, on a SQLite file migrated at start (spec R9).
    # E5 P2 spec R14: the same driver runs over the in-process runner.
    install_runs(
        app,
        settings,
        outcomes,
        local=True,
        job_runner=job_runner,
        events=stream,
        run_results=build_run_result_store(settings),
    )
    # FEATURE (C8): the local node route (the eval path), installed after ALL routes and after
    # the runner/gate shutdown hooks whose ordering it depends on. `install_node_route` asserts
    # the route order rather than trusting it — a development shape, never a deployment option.
    _install_local_node(app, holder=holder, run_env=run_env, benchmarks=benchmarks)
    for adapter in (catalog, connections):
        if adapter is not None:
            app.router.on_shutdown.append(adapter.aclose)
    return app


__all__ = ["LOCAL_HOST", "create_local_app"]
