"""Prometheus/OpenMetrics wiring for the screamingface-engine App: a per-request
counter middleware and a custom collector that surfaces the model-catalog cache
counters at scrape time."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Histogram
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily
from starlette.types import ASGIApp, Message, Receive, Scope, Send


@dataclass(frozen=True)
class Metrics:
    """The App's private Prometheus registry and metric handles, held on `app.state.metrics`.

    Uses a per-instance `CollectorRegistry` rather than the global default one so multiple
    `create_app()` calls (e.g. across tests) don't collide on duplicate metric registration.
    """

    registry: CollectorRegistry
    requests: Counter
    # Optional so a caller that builds `Metrics` by hand (a test of another series) needs none.
    mount_calls: Counter | None = None
    mount_unsigned_spill: Counter | None = None
    # POST /v1/chat/completions (prd/chat-completion.md §3.4): requests by outcome, and their
    # duration.
    chat_requests: Counter | None = None
    chat_request_duration: Histogram | None = None


# The `path` label value used when a request matched no route. Every unrouted request — a 404, a
# probe for `/wp-login.php`, an asset under a mounted sub-app — collapses onto this one string.
UNMATCHED_PATH = "<unmatched>"

# FEATURE (OME-1770): `/metrics` is shared and unauthenticated, so a route declared
# `public_schema = false` is counted under this one label and never under its path. Its routes
# carry `PRIVATE_ROUTE_NAME`, which is how the middleware recognizes them.
PRIVATE_PATH = "<private>"
PRIVATE_ROUTE_NAME = "private-route"
# FEATURE (OME-1770 review): a private route that answers a caller without a proven grant as an
# undeclared path sets this scope key, so the request is counted as the unmatched path it posed as.
DENIED_ROUTE = "screamingface_engine.denied_route"


def build_metrics() -> Metrics:
    registry = CollectorRegistry()
    requests = Counter(
        "screamingface_engine_requests",
        "HTTP requests handled by the screamingface-engine control plane.",
        ["method", "path", "status"],
        registry=registry,
    )
    # Mount calls as direct runs (uniform executor PRD 04).
    mount_calls = Counter(
        "screamingface_engine_mount_calls",
        "Mount calls (GET /<mount>), by mount path and answered status.",
        ["path", "status"],
        registry=registry,
    )
    mount_unsigned_spill = Counter(
        "screamingface_engine_mount_unsigned_spill",
        "Mount results over 1 MiB streamed inline because no artifact signing key is set.",
        registry=registry,
    )
    chat_requests = Counter(
        "screamingface_engine_chat_requests",
        "Chat completion requests (POST /v1/chat/completions), by outcome: ok or the error code.",
        ["outcome"],
        registry=registry,
    )
    chat_request_duration = Histogram(
        "screamingface_engine_chat_request_duration_seconds",
        "Duration of chat completion requests (POST /v1/chat/completions).",
        buckets=(0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0, 600.0),
        registry=registry,
    )
    return Metrics(
        registry=registry,
        requests=requests,
        mount_calls=mount_calls,
        mount_unsigned_spill=mount_unsigned_spill,
        chat_requests=chat_requests,
        chat_request_duration=chat_request_duration,
    )


class MetricsMiddleware:
    """ASGI middleware that increments `Metrics.requests`, labeled by method/route/status, for
    every HTTP response the App sends."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = str(scope.get("method", "GET"))

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                metrics = _metrics_of(scope)
                if metrics is not None:
                    status = str(message.get("status", 0))
                    # WHY the label is read here and not before `self.app(...)`: routing happens
                    # inside the app, so `scope["route"]` only exists once a response starts.
                    metrics.requests.labels(
                        method=method, path=_route_label(scope), status=status
                    ).inc()
            await send(message)

        await self.app(scope, receive, send_wrapper)


def _route_label(scope: Scope) -> str:
    """The matched route's template (`/v1/models`, `/runs/{run_id}`), never the raw request path.

    INVARIANT: the returned value comes from a finite set — one entry per registered route, plus
    `UNMATCHED_PATH`. This is what bounds the `requests` counter's cardinality. Labeling with
    `scope["path"]` instead would let any unauthenticated caller mint an unbounded number of
    permanent Counter children (`GET /aaaa1`, `/aaaa2`, ...) and exhaust the process's memory;
    `POST /token` needs no credential, so nothing upstream stops them reaching this middleware.

    FastAPI's `APIRoute.matches` puts the matched route on the scope, which is the cheap path.
    Plain Starlette routes and `Mount`s (the `/diagrams` static assets) do not, so those are
    resolved by asking the router itself; anything still unmatched is a genuine 404.
    """
    if scope.get(DENIED_ROUTE):
        return UNMATCHED_PATH
    route = scope.get("route")
    if getattr(route, "name", None) == PRIVATE_ROUTE_NAME:
        return PRIVATE_PATH
    path_format = getattr(route, "path_format", None)
    return (
        path_format
        if isinstance(path_format, str) and path_format
        else _match_against_router(scope)
    )


def _match_against_router(scope: Scope) -> str:
    """Resolve the route template by re-running the router's own matching.

    Bounded by the number of registered routes, and only reached when the framework did not
    already record the match. Deliberately uses `route.matches` rather than reimplementing path
    matching, so this can never disagree with where the request was actually dispatched.
    """
    routes = getattr(scope.get("app"), "routes", None) or ()
    for route in routes:
        matches = getattr(route, "matches", None)
        path_format = getattr(route, "path_format", None)
        if matches is None or not isinstance(path_format, str) or not path_format:
            continue
        try:
            match, _ = matches(scope)
        except Exception:  # a route that cannot answer is simply not the match
            continue
        if getattr(match, "name", "") == "FULL":
            return path_format
    return UNMATCHED_PATH


def _metrics_of(scope: Scope) -> Metrics | None:
    """Best-effort lookup of `Metrics` off the ASGI scope's app state; None if unset or the wrong
    type (e.g. a bare test double without `create_app`'s wiring)."""
    app = scope.get("app")
    state = getattr(app, "state", None)
    metrics = getattr(state, "metrics", None)
    return metrics if isinstance(metrics, Metrics) else None


class _CatalogCollector:
    """A `prometheus_client` custom collector that exposes the catalog service's cache counters."""

    def __init__(self, get_service: Callable[[], Any]) -> None:
        self._get_service = get_service

    def collect(self) -> Iterable[Any]:
        """Called by `prometheus_client` once per `/metrics` scrape."""
        service = self._get_service()
        counters = getattr(service, "counters", None)
        if counters is None:
            return
        yield CounterMetricFamily(
            "screamingface_engine_catalog_cache_hits",
            "Catalog served from a fresh cache entry.",
            value=counters.hits,
        )
        yield CounterMetricFamily(
            "screamingface_engine_catalog_cache_misses",
            "Catalog fetched from aigateway.",
            value=counters.misses,
        )
        yield CounterMetricFamily(
            "screamingface_engine_catalog_stale_serves",
            "Stale catalog served because a refresh failed.",
            value=counters.stale_serves,
        )
        yield CounterMetricFamily(
            "screamingface_engine_catalog_errors",
            "Upstream catalog fetches that failed.",
            value=counters.errors,
        )
        yield CounterMetricFamily(
            "screamingface_engine_catalog_bulkhead_waits",
            "Catalog fetches that waited on the upstream concurrency bulkhead.",
            value=counters.bulkhead_waits,
        )
        yield GaugeMetricFamily(
            "screamingface_engine_catalog_entries",
            "Cached catalog entries currently held.",
            value=float(getattr(service, "entry_count", 0)),
        )


def register_catalog_metrics(metrics: Metrics, get_service: Callable[[], Any]) -> None:
    """Register a `_CatalogCollector` for `get_service` on `metrics.registry`."""
    metrics.registry.register(_CatalogCollector(get_service))


class _ReaperCollector:
    """A `prometheus_client` custom collector for the orphan reaper's counters (OME-890)."""

    def __init__(self, get_reaper: Callable[[], Any]) -> None:
        self._get_reaper = get_reaper

    def collect(self) -> Iterable[Any]:
        """Called by `prometheus_client` once per `/metrics` scrape."""
        reaper = self._get_reaper()
        if reaper is None:
            return
        yield CounterMetricFamily(
            "screamingface_engine_orphan_runs_reaped",
            "Runs stopped for having no WebSocket subscriber.",
            value=reaper.reaped_total,
        )
        # WHY a gauge beside the counter: a value that never returns to zero is the only signal
        # that distinguishes "the sweep task died" from "no orphans happened" — the counter reads
        # identically in both cases.
        yield GaugeMetricFamily(
            "screamingface_engine_orphan_runs_armed",
            "Runs currently inside their no-subscriber grace window.",
            value=float(reaper.armed_count),
        )


def register_reaper_metrics(metrics: Metrics, get_reaper: Callable[[], Any]) -> None:
    """Register a `_ReaperCollector` for `get_reaper` on `metrics.registry`."""
    metrics.registry.register(_ReaperCollector(get_reaper))


class _FairShareCollector:
    """A `prometheus_client` custom collector for the local fair-share gate (OME-908).

    WHY no per-run labels: topics are unbounded and attacker-mintable (`POST /token` needs no
    credential), so labeling by run would let anyone mint permanent gauge children — the same
    cardinality discipline `_route_label` enforces for the request counter. The snapshot carries
    per-run detail for tests and logs; the scrape surface stays totals-only.
    """

    def __init__(self, get_gate: Callable[[], Any]) -> None:
        self._get_gate = get_gate

    def collect(self) -> Iterable[Any]:
        gate = self._get_gate()
        if gate is None:
            return
        snapshot = gate.snapshot()
        yield CounterMetricFamily(
            "screamingface_engine_fair_share_granted_total",
            "Downstream fetch permits the local fair-share gate has granted.",
            value=snapshot.granted_total,
        )
        yield GaugeMetricFamily(
            "screamingface_engine_fair_share_in_flight",
            "Downstream fetch permits currently held by local runs.",
            value=float(snapshot.in_flight),
        )
        yield GaugeMetricFamily(
            "screamingface_engine_fair_share_waiting",
            "Local-run fetches currently queued for a fair-share permit.",
            value=float(sum(entry.waiting for entry in snapshot.runs)),
        )
        yield GaugeMetricFamily(
            "screamingface_engine_fair_share_active_runs",
            "Local runs currently holding or waiting on fair-share permits.",
            value=float(len(snapshot.runs)),
        )


def register_fair_share_metrics(metrics: Metrics, get_gate: Callable[[], Any]) -> None:
    """Register a `_FairShareCollector` for `get_gate` on `metrics.registry`."""
    metrics.registry.register(_FairShareCollector(get_gate))


class _QueueCollector:
    """A `prometheus_client` custom collector for the run queue's own signals (OME-1092).

    The queue is the substrate's admission and liveness surface: depth is how far behind the
    fleet is, and the oldest-unclaimed age is the run that has waited longest for a worker —
    the alert that would have fired on 2026-09-01, when a stuck pool left runs queued forever.
    Both are read from the queue runner's CACHED snapshot (sync, no broker round trip at
    scrape time).

    INVARIANT: both count only runs no worker has claimed yet. A RUNNING run stays in the
    queue stream until its ack at the run's end, so the stream's message count is NOT the
    depth (docs/spec/2026-11-10-queue-depth-unclaimed.md).
    """

    def __init__(self, get_runner: Callable[[], Any]) -> None:
        self._get_runner = get_runner

    def collect(self) -> Iterable[Any]:
        runner = self._get_runner()
        snapshot = getattr(runner, "queue_snapshot", None)
        if snapshot is None:
            return
        depth, oldest_age = snapshot()
        # WHY depth is OMITTED (not rendered as 0) when unknown, like `oldest_age` (review
        # follow-up): before the first refresh the snapshot has no reading, and a confident
        # `queue_depth 0` is indistinguishable from a genuinely empty queue — a scrape at
        # cold start (a rolling restart, when the queue may hold a backlog no worker has
        # reported on yet) would mask it. An absent series says "no reading yet"; an alert
        # on depth must be conditioned on the series existing.
        if depth is not None:
            yield GaugeMetricFamily(
                "screamingface_engine_queue_depth",
                "Runs queued but not yet claimed by a worker.",
                value=float(depth),
            )
        if oldest_age is not None:
            yield GaugeMetricFamily(
                "screamingface_engine_queue_oldest_unclaimed_age_s",
                "Seconds since the oldest unclaimed run was published to the queue.",
                value=float(oldest_age),
            )


class _SyncHoldersCollector:
    """The sync requests waiting on a run right now (uniform executor PRD 02).

    Read from the connection registry at scrape time (sync, in memory). Each one keeps its run's
    audience alive, so this is also how many runs the orphan reaper is holding off for callers
    that are still waiting.
    """

    def __init__(self, get_registry: Callable[[], Any]) -> None:
        self._get_registry = get_registry

    def collect(self) -> Iterable[Any]:
        holders = getattr(self._get_registry(), "sync_holders", None)
        if holders is None:
            return
        yield GaugeMetricFamily(
            "screamingface_engine_sync_holders",
            "Sync GET /?q= requests currently waiting for a run's terminal frame.",
            value=float(holders),
        )


def register_sync_metrics(metrics: Metrics, get_registry: Callable[[], Any]) -> None:
    """Register a `_SyncHoldersCollector` for `get_registry` on `metrics.registry`."""
    metrics.registry.register(_SyncHoldersCollector(get_registry))


def register_queue_metrics(metrics: Metrics, get_runner: Callable[[], Any]) -> None:
    """Register a `_QueueCollector` for `get_runner` on `metrics.registry`."""
    metrics.registry.register(_QueueCollector(get_runner))


class _LostRunsCollector:
    """The runs the lost-run sweep failed, per reason (OME-2058 spec D5).

    Both reasons are always rendered once a sweeper exists, so a 0 is a real reading and an
    alert on the series never waits for the first loss to exist.
    """

    def __init__(self, get_sweeper: Callable[[], Any]) -> None:
        self._get_sweeper = get_sweeper

    def collect(self) -> Iterable[Any]:
        sweeper = self._get_sweeper()
        if sweeper is None:
            return
        family = CounterMetricFamily(
            "screamingface_engine_queue_lost_runs_total",
            "Accepted runs the queue would never start, failed by the lost-run sweep.",
            labels=["reason"],
        )
        for reason, count in sweeper.lost_total.items():
            family.add_metric([reason], float(count))
        yield family


def register_lost_run_metrics(metrics: Metrics, get_sweeper: Callable[[], Any]) -> None:
    """Register a `_LostRunsCollector` for `get_sweeper` on `metrics.registry`."""
    metrics.registry.register(_LostRunsCollector(get_sweeper))


class _RunnerDemandCollector:
    """The runner-demand snapshot as gauges for operators (runner-pool autoscaling, spec D3).

    Read from the sampler's LAST GOOD sample (sync, no broker round trip at scrape time). The
    scale signal itself is `GET /runner-demand`, not this scrape: production has no Prometheus.

    WHY absent before the first sample, like the queue gauges: a confident 0 at cold start is
    the false reading the endpoint refuses to give. The series stay after a failed sample, and
    `..._sample_age_s` keeps growing, so an operator sees a stuck sampler.

    With the runners' slot reports (OME-2133), four more gauges show the broker's count next to
    the reported counts, present only while the table gives counts.
    """

    def __init__(self, get_sampler: Callable[[], Any]) -> None:
        self._get_sampler = get_sampler

    def collect(self) -> Iterable[Any]:
        sampler = self._get_sampler()
        snapshot = getattr(sampler, "snapshot", None)
        if snapshot is None:
            return
        last = snapshot()
        if last is None:
            return
        demand = last[0]
        for suffix, help_text, value in (
            (
                "",
                "Runs a runner pod could work on now: running plus claimable (the scale signal).",
                demand.demand,
            ),
            (
                "_running",
                "Runs delivered to a worker and not yet acked (executing), "
                "over the bucket consumers.",
                demand.running,
            ),
            (
                "_claimable",
                "Queued runs a new worker could claim now, inside each bucket's "
                "max_ack_pending headroom.",
                demand.claimable,
            ),
            (
                "_queued",
                "Runs not yet delivered to a worker, over the bound bucket consumers "
                "(held-back runs included).",
                demand.queued,
            ),
            (
                "_unbound_buckets",
                "Bucket consumers no worker has bound yet; they add 0 to the demand.",
                demand.unbound_buckets,
            ),
        ):
            yield GaugeMetricFamily(
                f"screamingface_engine_runner_demand{suffix}", help_text, value=float(value)
            )
        if demand.reported is not None:
            for name, help_text, value in (
                (
                    "screamingface_engine_runner_demand_running_broker",
                    "Runs delivered to a worker and not yet acked, as the broker counts them.",
                    demand.broker_count,
                ),
                (
                    "screamingface_engine_runner_demand_running_reported",
                    "Busy slots that the live runners report.",
                    demand.reported.live_busy,
                ),
                (
                    "screamingface_engine_runner_demand_running_draining",
                    "Busy slots that the draining runners report; not in the demand.",
                    demand.reported.draining_busy,
                ),
                (
                    "screamingface_engine_runner_demand_reporting_runners",
                    "Live runners with a current slot report.",
                    demand.reported.live_runners,
                ),
            ):
                yield GaugeMetricFamily(name, help_text, value=float(value))
        age = sampler.age_s()
        if age is not None:
            yield GaugeMetricFamily(
                "screamingface_engine_runner_demand_sample_age_s",
                "Seconds since the last good runner-demand sample.",
                value=float(age),
            )


def register_runner_demand_metrics(metrics: Metrics, get_sampler: Callable[[], Any]) -> None:
    """Register a `_RunnerDemandCollector` for `get_sampler` on `metrics.registry`."""
    metrics.registry.register(_RunnerDemandCollector(get_sampler))


class _MaxDeliveriesCollector:
    """A `prometheus_client` custom collector for the max-deliveries advisories (OME-1092).

    Each advisory is a run the queue gave up on after `max_deliver` attempts — the queue's
    terminal failure signal. The counter is the Observability section's max-deliveries
    advisory metric.
    """

    def __init__(self, get_advisor: Callable[[], Any]) -> None:
        self._get_advisor = get_advisor

    def collect(self) -> Iterable[Any]:
        advisor = self._get_advisor()
        if advisor is None:
            return
        yield CounterMetricFamily(
            "screamingface_engine_max_deliveries_advisories_total",
            "Runs the queue gave up on after max_deliver attempts.",
            value=float(getattr(advisor, "advisories_total", 0)),
        )


def register_max_deliveries_metrics(metrics: Metrics, get_advisor: Callable[[], Any]) -> None:
    """Register a `_MaxDeliveriesCollector` for `get_advisor` on `metrics.registry`."""
    metrics.registry.register(_MaxDeliveriesCollector(get_advisor))


class _PreparedCollector:
    """A `prometheus_client` custom collector for prepared root GETs (Unit 6, C14): proposals
    that name an admission no kind was committed for, and appends that found a terminal of
    another kind already ending the stream.

    INVARIANT: no labels: a topic or an admission id never reaches a metric. Each series is
    absent while its component is not wired (prepared stops off).
    """

    def __init__(self, get_stops: Callable[[], Any], get_outcomes: Callable[[], Any]) -> None:
        self._get_stops = get_stops
        self._get_outcomes = get_outcomes

    def collect(self) -> Iterable[Any]:
        outcomes = self._get_outcomes()
        if outcomes is not None:
            yield CounterMetricFamily(
                "screamingface_engine_prepared_proposal_unbound_total",
                "Prepared terminal proposals naming an admission no kind was committed for.",
                value=float(getattr(outcomes, "unbound_proposals", 0)),
            )
        stops = self._get_stops()
        if stops is not None:
            yield CounterMetricFamily(
                "screamingface_engine_prepared_terminal_mismatch_total",
                "Prepared terminal appends that found a terminal of another kind already there.",
                value=float(getattr(stops, "terminal_mismatches", 0)),
            )


def register_prepared_metrics(
    metrics: Metrics, get_stops: Callable[[], Any], get_outcomes: Callable[[], Any]
) -> None:
    """Register a `_PreparedCollector` for `get_stops` and `get_outcomes` on `metrics.registry`."""
    metrics.registry.register(_PreparedCollector(get_stops, get_outcomes))


def publish_conflicts_family(conflicts: Mapping[str, int]) -> CounterMetricFamily:
    """Build the `..._publish_conflicts_total` family (I-EV3) from a writer -> count mapping.

    Shared by the App's `_EventsStoreCollector` and the worker's `_PublishConflictsCollector`
    (`worker/metrics.py`): one builder rather than two copies of the same family. It lives here,
    in the control plane, rather than beside `job_env`/`subjects`, because `check_layering.py`
    only forbids the CONTROL PLANE from importing the worker — a worker module importing a
    control-plane one is unrestricted, so the worker imports this function from here.
    """
    family = CounterMetricFamily(
        "screamingface_engine_events_publish_conflicts_total",
        "Appends a non-child writer (the App tombstone, the supervisor) retried "
        "after `Nats-Expected-Last-Subject-Sequence` did not match (I-EV3).",
        labels=["writer"],
    )
    for writer, count in conflicts.items():
        family.add_metric([writer], float(count))
    return family


class _EventsStoreCollector:
    """A `prometheus_client` custom collector for the shared events stream's own signals
    (uniform executor, PRD 01 §4 Observability): store use, and the two kinds of contention
    a shared stream introduces that a per-run stream never had.

    `get_stream` and `get_publisher` are getters, like every other collector here: the
    collector re-reads `app.state` at scrape time rather than capturing a value built at
    startup, so it reflects whatever is wired (a stream-only App has a stream but no queue
    publisher; a `runner="none"` App may have neither).
    """

    def __init__(self, get_stream: Callable[[], Any], get_publisher: Callable[[], Any]) -> None:
        self._get_stream = get_stream
        self._get_publisher = get_publisher

    def collect(self) -> Iterable[Any]:
        stream = self._get_stream()
        snapshot = getattr(stream, "store_snapshot", None)
        # WHY omitted rather than rendered as 0 (same rule as `_QueueCollector.collect`):
        # before the first `refresh_store_usage()` the stream has no reading, and a confident
        # `..._bytes 0` is indistinguishable from a genuinely empty store at cold start.
        if snapshot is not None:
            used, ratio = snapshot
            yield GaugeMetricFamily(
                "screamingface_engine_events_store_bytes",
                "Bytes currently held in the shared events stream (url4-events).",
                value=float(used),
            )
            yield GaugeMetricFamily(
                "screamingface_engine_events_store_utilization_ratio",
                "Events store bytes held divided by its configured max_bytes. An alert fires "
                "at >= 0.8 for 5m: the oldest frames of some run are about to be dropped.",
                value=ratio,
            )
        purges = getattr(stream, "subject_purges", None)
        if purges is not None:
            yield CounterMetricFamily(
                "screamingface_engine_events_subject_purges_total",
                "Run subjects purged by this App (DELETE /); the runner's own teardown "
                "purges are not counted.",
                value=float(purges),
            )
        publisher = self._get_publisher()
        conflicts = getattr(publisher, "publish_conflicts", None)
        if conflicts is not None:
            yield publish_conflicts_family(conflicts)


def register_events_metrics(
    metrics: Metrics, get_stream: Callable[[], Any], get_publisher: Callable[[], Any]
) -> None:
    """Register an `_EventsStoreCollector` for `get_stream`/`get_publisher` on
    `metrics.registry`."""
    metrics.registry.register(_EventsStoreCollector(get_stream, get_publisher))


class _ActiveRunsCollector:
    """A `prometheus_client` custom collector for in-process runs in flight (OME-942).

    `InProcessJobRunner.active_count()` is the admission gate's own input — the number
    `max_concurrent_runs` is compared against — and its docstring claimed to be what `/metrics`
    reports while nothing ever read it. An operator watching runs get refused had no series to
    look at; this is that series.
    """

    def __init__(self, get_runner: Callable[[], Any]) -> None:
        self._get_runner = get_runner

    def collect(self) -> Iterable[Any]:
        runner = self._get_runner()
        active_count = getattr(runner, "active_count", None)
        # WHY absence rather than a confident 0 (the same call `_QueueCollector` makes about
        # depth): the QUEUE runner's runs execute in the worker pool and it keeps no in-process
        # count, so a 0 here would read as "nothing is running" for a saturated fleet. Where
        # the count DOES exist it is authoritative from the first moment, so a genuine 0 is
        # reported as 0 rather than omitted.
        if active_count is None:
            return
        yield GaugeMetricFamily(
            "screamingface_engine_active_runs",
            "Runs executing in this App process right now (in-process runner only).",
            value=float(active_count()),
        )


def register_active_runs_metrics(metrics: Metrics, get_runner: Callable[[], Any]) -> None:
    """Register an `_ActiveRunsCollector` for `get_runner` on `metrics.registry`."""
    metrics.registry.register(_ActiveRunsCollector(get_runner))
