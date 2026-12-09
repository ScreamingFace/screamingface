"""Operational and reference endpoints: liveness/readiness probes, the Prometheus scrape, and the
unified Scalar-based API reference pages (OpenAPI + AsyncAPI)."""

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from screamingface_engine.metrics import Metrics
from screamingface_engine.readiness import stream_readiness
from screamingface_engine.runner_demand import RunnerDemandSampler
from screamingface_engine.schemas import build_asyncapi

router = APIRouter()


# WHY: one Scalar reference (a static single-page embed that fetches specs at runtime; one script
# tag, no build dependency) with a document switcher — REST (OpenAPI) + Stream (AsyncAPI 3.x, which
# Scalar renders like OpenAPI since v1.61) via the `sources` array, rather than the `@asyncapi`
# web component (OME-566).
_DOCS_HTML = """\
<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>screamingface-engine API reference</title>
  </head>
  <body>
    <div id="app"></div>
    <script src="https://cdn.jsdelivr.net/npm/@scalar/api-reference"></script>
    <script>
      Scalar.createApiReference('#app', {
        sources: [
          { url: '/openapi.json', title: 'REST', default: true },
          { url: '/asyncapi.json', title: 'Stream (AsyncAPI)' },
        ],
      })
    </script>
  </body>
</html>
"""


def _scalar_page(title: str, spec_url: str) -> str:
    """Render a single-spec Scalar reference page pointed at `spec_url`."""
    return f"""\
<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>{title}</title>
  </head>
  <body>
    <div id="app"></div>
    <script src="https://cdn.jsdelivr.net/npm/@scalar/api-reference"></script>
    <script>
      Scalar.createApiReference('#app', {{ url: '{spec_url}' }})
    </script>
  </body>
</html>
"""


@router.get("/livez", tags=["Ops"], summary="Liveness probe", include_in_schema=False)
def livez() -> dict[str, str]:
    """Liveness probe: reports whether the process is up."""
    return {"status": "live"}


@router.get("/readyz", tags=["Ops"], summary="Readiness probe", include_in_schema=False)
async def readyz(request: Request) -> Response:
    """Readiness probe: 200 when this pod's event stream can serve, 503 when it cannot.

    WHY this asks the stream (OME-942): until now it was the literal `{"status": "ready"}`, so
    the probe could not fail whatever the state of the pod's NATS connection. That defect is
    established by reading this endpoint and the chart — NO incident is claimed, here or in the
    ledger. A probe that cannot fail is a constant the operator mistakes for evidence.

    SCOPE, stated exactly (review round 2): this asks `app.state.stream`, the App's JetStream
    CONSUMER — its frame bridge. The queue runner (`QueueJobRunner`) holds SEPARATE NATS
    connections (`RunQueue`, `JetStreamPublisher`, `ControlClient`) and is NOT probed. A pod
    whose runner connections are dead while the consumer's is live therefore still reports
    ready. That is a deliberate limit, not an oversight: widening the probe widens the blast
    radius of a broker outage across every endpoint this Service fronts (ledger D7).

    INVARIANT: the rendered `reason` is never adapter- or transport-authored text. It is capped
    and scrubbed by `stream_readiness`, and the detail is logged server-side — `/readyz` has no
    auth dependency and the chart routes a single `/` PathPrefix here, so this body is public.

    INVARIANT: readiness only, never liveness — `/livez` above stays broker-blind on purpose.
    A broker outage must take pods OUT OF ROTATION, not restart every one of them.

    DECISION (ledger D8, owner): readiness gates the COLD START only. The probe asks the stream
    until the first ready answer, then latches ready for the life of this App and never asks
    again. WHY: the chart pins the App to ONE replica, so there is nothing to route around — a
    NATS blip that emptied the Service would 503 every route, including those that need no
    broker (token mint, catalog REST, `/docs`, artifact GETs). What stays is the rollout gate:
    a new pod that cannot reach NATS never takes traffic. A later broker outage surfaces where
    it belongs — the stream's own logs and the run paths that need it — not as a whole-API 503.

    AIDEV-NOTE: the latch is per App (`app.state`), not module-global, so a second App in the
    same process starts un-latched.
    """
    state = request.app.state
    if getattr(state, "stream_ready_latched", False):
        return JSONResponse({"status": "ready"})
    reason = await stream_readiness(getattr(state, "stream", None))
    if reason is not None:
        return JSONResponse({"status": "not_ready", "reason": reason}, status_code=503)
    state.stream_ready_latched = True
    return JSONResponse({"status": "ready"})


@router.get("/metrics", tags=["Ops"], summary="OpenMetrics scrape", include_in_schema=False)
def metrics(request: Request) -> Response:
    """Serve the OpenMetrics scrape. Returns 503 if `app.state.metrics` isn't wired."""
    state_metrics = getattr(request.app.state, "metrics", None)
    if not isinstance(state_metrics, Metrics):  # pragma: no cover - always wired by create_app
        return Response(status_code=503)
    return Response(generate_latest(state_metrics.registry), media_type=CONTENT_TYPE_LATEST)


@router.get("/runner-demand", tags=["Ops"], summary="Runner pool demand", include_in_schema=False)
async def runner_demand(request: Request) -> JSONResponse:  # noqa: PLR0911 - one exit per status
    """The claimable runner demand for the KEDA `metrics-api` trigger (spec D3).

    - 200 with a fresh sample that read at least one bound bucket consumer. The body also has a
      `runners` object when the App has runner reports (OME-2133). The other keys keep their
      meaning, so the KEDA trigger is unchanged.
    - 503 `stale` when there is no sample or it is older than `runner_demand_stale_s`. The KEDA
      scaler then fails and the HPA keeps the current count.
    - 503 `unbound` when the fresh sample found no bound bucket consumer (no worker has bound
      yet, or the consumers were deleted). It read no demand, and a 0 would scale a loaded pool
      down. The HPA still applies minReplicas, so a cold start comes up.
    - 404 when the sampler is off.

    INVARIANT: it never answers a demand (least of all 0) it did not read. A false 0 scales a
    loaded pool down to its minimum.

    INVARIANT: same exposure class as `/metrics` and `/readyz`: no auth dependency, the chart's
    single `/` route, Cloudflare Access at the edge. The body holds aggregate counts only, no
    caller, topic or bucket identity.
    """
    sampler: RunnerDemandSampler | None = getattr(request.app.state, "runner_demand", None)
    if sampler is None:
        return JSONResponse({"status": "disabled"}, status_code=404)
    fresh = sampler.fresh()
    if fresh is None:
        age = sampler.age_s()
        return JSONResponse(
            {"status": "stale", "age_s": None if age is None else round(age, 3)},
            status_code=503,
        )
    demand, sampled_at, age_s = fresh
    if not sampler.bound():
        return JSONResponse({"status": "unbound", "age_s": round(age_s, 3)}, status_code=503)
    body: dict[str, Any] = {
        "demand": demand.demand,
        "running": demand.running,
        "claimable": demand.claimable,
        "queued": demand.queued,
        "unbound_buckets": demand.unbound_buckets,
        "sampled_at": _utc_z(sampled_at),
        "age_s": round(age_s, 3),
    }
    if demand.reported is not None:
        # WHY only with reports: without them the body is the one the KEDA trigger has always read.
        body["runners"] = {
            "source": demand.running_source,
            "running_broker": demand.broker_count,
            "running_reported": demand.reported.live_busy,
            "running_draining": demand.reported.draining_busy,
            "reporting": demand.reported.live_runners,
            "draining": demand.reported.draining_runners,
        }
    return JSONResponse(body)


def _utc_z(moment: datetime) -> str:
    """An RFC 3339 UTC timestamp with a `Z` suffix and whole seconds."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@router.get("/docs", tags=["Ops"], summary="Unified API reference", include_in_schema=False)
def docs() -> HTMLResponse:
    """Serve the unified Scalar reference with a switcher between the REST and Stream specs."""
    return HTMLResponse(_DOCS_HTML)


@router.get("/scalar", tags=["Ops"], summary="OpenAPI reference", include_in_schema=False)
def scalar() -> HTMLResponse:
    """Serve the Scalar reference for the OpenAPI (REST) spec."""
    return HTMLResponse(_scalar_page("screamingface-engine API reference", "/openapi.json"))


@router.get("/asyncapi", tags=["Ops"], summary="AsyncAPI reference", include_in_schema=False)
def asyncapi_reference() -> HTMLResponse:
    """Serve the Scalar reference for the AsyncAPI (WS stream) spec."""
    return HTMLResponse(_scalar_page("screamingface-engine AsyncAPI reference", "/asyncapi.json"))


@router.get("/asyncapi.json", tags=["Ops"], summary="AsyncAPI 3.0 doc", include_in_schema=False)
def asyncapi() -> JSONResponse:
    """Serve the AsyncAPI 3.0 document describing the `/ws` CloudEvents channel."""
    doc: dict[str, Any] = build_asyncapi()
    return JSONResponse(doc)
