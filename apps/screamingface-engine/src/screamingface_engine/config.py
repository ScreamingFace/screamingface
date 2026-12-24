"""Typed settings for the screamingface-engine App, loaded from `URL4_CLOUD_*`
environment variables."""

import json
from collections.abc import Mapping
from typing import Annotated, Any, Literal, Self

from pydantic import Field, PrivateAttr, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from screamingface_engine import job_env, runner_queue, subjects
from screamingface_engine.artifacts.blobs import ATTACHMENT_MEDIA_TYPES, DEFAULT_BLOB_MAX_BYTES
from screamingface_engine.candidate_outcomes import DEFAULT_OUTCOMES_MAX_AGE_S

RunnerBackend = Literal["none", "queue"]
ArtifactStoreBackend = Literal["filesystem", "s3"]
"""Which ``JobRunner`` substrate the deployed App schedules runs on (spec §9).

``queue`` is the OME-1086 substrate (one durable run queue + a fixed worker pool; the
adapter exists and is selectable since OME-1090, the cutover is OME-1092), and ``none`` a
stream-only App that mints tokens and bridges NATS but schedules nothing. The k8s Job
backend was retired at the cutover.
"""

# The worker's per-run address-space cap (OME-1089). 2 GiB — see the field's comment for why it
# sits above the old 1 GiB k8s cgroup limit.
DEFAULT_WORKER_MEMORY_BUDGET_BYTES = 2 * 1024**3

# WHY a named module constant (not a bare literal) for the insecure default: the prod guard in
# app.py (_require_prod_secret) compares against this same sentinel so the two never drift. If the
# default changes and the guard isn't updated, a prod boot would silently proceed on the weak
# secret.
INSECURE_DEFAULT_JWT_SECRET = "dev-insecure-change-me"

# WHY a named module constant (not a bare literal) for the local gateway address: it is the
# DEFAULT of `local_aigateway_base_url` below, and naming it lets a test pin the loopback value
# without restating the literal — the same shape as INSECURE_DEFAULT_JWT_SECRET above.
LOCAL_AIGATEWAY_BASE_URL = "http://127.0.0.1:9105"

# FEATURE (OME-1308, E18 · A local app): the origins the Studio frontend calls the Engine from —
# its Next.js dev server (`devUrl` in `src-tauri/tauri.conf.json`) and the Tauri 2 packaged
# webview on macOS/Linux, Windows, and Windows with `useHttpsScheme`.
#
# INVARIANT: Studio's origins only. Another frontend adds its origin through the env var, not here.
STUDIO_CORS_ORIGINS = (
    "http://localhost:3000",
    "tauri://localhost",
    "http://tauri.localhost",
    "https://tauri.localhost",
)

# FEATURE (C12, Unit 6): capability IDs recognized by this release when explicitly configured in
# `URL4_CLOUD_ADVERTISED_CAPABILITIES`. The default remains `[]` (dormant); an operator advertises
# these IDs only after every App replica, eligible worker, and Gateway is qualified.
# Placement recognition is for isolated tests until C18 and the mixed-worker fence are qualified.
# `e4c-branch-v1` remains refused.
ROUTER_CAPABILITY_ID = "router-v1"
# WHY 1 h (OME-2085 spec C7): a Candidate does not end at its last allowed second. The driver adds
# a backstop to a detached Run's deadline, the worker then tears the child down, and the broker
# reports a lost worker one `ack_wait` later. These are minutes; 1 h is a wide margin, the same
# as the claims bucket's (`_CLAIM_MARGIN_S`).
_RUN_END_MARGIN_S = 3600.0
CLASSIFY_FROZEN_COPY_CAPABILITY_ID = "classify-frozen-copy-v1"
# FEATURE (C12, prepared Router inputs C14): this fleet reads a Router's prepared inputs by
# reference. WHY recognized but dormant: the default `[]` advertises nothing; an operator adds it
# with `router-v1` only once every App replica, eligible worker, and Gateway is qualified.
# INVARIANT: the prepared input store opens on this same ID
# (`runs.prepared_inputs.PREPARED_INPUT_CAPABILITY_ID`).
ROUTER_INPUT_REF_CAPABILITY_ID = "router-input-ref-v1"
ROUTER_PLACEMENT_CAPABILITY_ID = "router-placement-v1"
# FEATURE (SyftHub route, spec D16.6, plan PD30): this fleet can run the `/syfthub` route in a
# benchmark Candidate and in a recipe. WHY a setting and not on by default: an id is a claim of
# the deployment. The operator advertises it together with the Space setting
# (`URL4_CLOUD_SYFTHUB_SPACE_URL`). It needs no other id.
SYFTHUB_SOURCE_CAPABILITY_ID = "syfthub-source-v1"
RECOGNIZED_CAPABILITY_IDS: frozenset[str] = frozenset(
    {
        ROUTER_CAPABILITY_ID,
        CLASSIFY_FROZEN_COPY_CAPABILITY_ID,
        ROUTER_INPUT_REF_CAPABILITY_ID,
        ROUTER_PLACEMENT_CAPABILITY_ID,
        SYFTHUB_SOURCE_CAPABILITY_ID,
    }
)
# INVARIANT (C12): dependent capability IDs require their base ID in the same advertised set;
# rollback withdraws dependent IDs before the base ID.
_CAPABILITY_DEPENDENCIES: Mapping[str, frozenset[str]] = {
    CLASSIFY_FROZEN_COPY_CAPABILITY_ID: frozenset({ROUTER_CAPABILITY_ID}),
    ROUTER_INPUT_REF_CAPABILITY_ID: frozenset({ROUTER_CAPABILITY_ID}),
    ROUTER_PLACEMENT_CAPABILITY_ID: frozenset({ROUTER_CAPABILITY_ID}),
}


def _reject_duplicate_capabilities(value: list[str]) -> None:
    seen: set[str] = set()
    duplicates: list[str] = []
    for capability in value:
        if capability in seen and capability not in duplicates:
            duplicates.append(capability)
        seen.add(capability)
    if duplicates:
        raise ValueError(
            f"advertised_capabilities={value!r}: duplicate capability ID(s) {duplicates!r}"
        )


def _reject_missing_capability_dependencies(value: list[str], configured: frozenset[str]) -> None:
    for capability in sorted(configured):
        missing = sorted(_CAPABILITY_DEPENDENCIES.get(capability, frozenset()) - configured)
        if missing:
            required = ", ".join(repr(dep) for dep in missing)
            raise ValueError(
                f"advertised_capabilities={value!r}: capability {capability!r} requires {required}"
            )


class Settings(BaseSettings):
    """Environment-backed configuration for the App: auth, NATS, job-runner backend selection,
    and model-catalog cache tuning."""

    model_config = SettingsConfigDict(env_prefix="URL4_CLOUD_")

    # INVARIANT: deployment policy, never a per-run request parameter.
    activity_level: Literal["off", "full"] = "full"
    _activity_level_explicit: bool = PrivateAttr(default=False)

    def __init__(self, **values: Any) -> None:
        super().__init__(**values)
        # WHY: model_fields_set includes environment values, losing caller provenance.
        self._activity_level_explicit = "activity_level" in values

    @property
    def activity_level_is_explicit(self) -> bool:
        return self._activity_level_explicit

    def model_copy(self, *, update: Mapping[str, Any] | None = None, deep: bool = False) -> Self:
        copied = super().model_copy(update=update, deep=deep)
        if update is not None and "activity_level" in update:
            copied._activity_level_explicit = True
        return copied

    # WHY: HS256 signing secret for the JWT topic-capability token (spec §4). Never logged.
    #
    # The prod guard in app.py rejects the insecure DEFAULT, but sentinel equality alone would
    # pass any short string — a 4-character production secret is brute-forceable and satisfied it.
    # RFC 7518 §3.2 requires an HMAC key at least as long as the hash output; below that, PyJWT
    # itself warns. Enforced here so a weak secret fails at startup rather than at the first
    # forged token.
    jwt_secret: str = INSECURE_DEFAULT_JWT_SECRET
    # WHY the shared constant and not a literal: `job_env` states the fallback beside the variable
    # name so serve and run cannot be pointed at different brokers by a one-sided edit.
    nats_url: str = job_env.DEFAULT_NATS_URL
    # FEATURE: deliver large results in full instead of cutting them off at 1 MiB (OME-892).
    # Same env var (URL4_CLOUD_ARTIFACTS_DIR) the Runner's spill side reads — one name, so the
    # writer and the `GET /artifacts/{id}` server cannot be pointed at different directories.
    artifacts_dir: str = job_env.DEFAULT_ARTIFACTS_DIR
    # FEATURE (OME-1308): browser origins granted CORS on the REST surface. The env var
    # (`URL4_CLOUD_CORS_ALLOWED_ORIGINS`, a JSON list) REPLACES the default; `[]` grants none.
    cors_allowed_origins: list[str] = Field(default_factory=lambda: list(STUDIO_CORS_ORIGINS))
    # FEATURE (C12, Unit 6): the capability IDs `GET /v1/capabilities` advertises, one JSON string
    # array in `URL4_CLOUD_ADVERTISED_CAPABILITIES`, default `[]` (dormant).
    #
    # INVARIANT: an ID states what the whole fleet can run (every App replica, every worker that
    # can take current or queued work, and the Gateway), and configuration alone never proves it.
    # `classify-frozen-copy-v1`, `router-input-ref-v1` and `router-placement-v1` each require
    # `router-v1`. `syfthub-source-v1` is independent. The default stays `[]`; startup refuses
    # duplicates, unknown IDs and missing dependencies.
    # WHY `NoDecode`: the env source reads JSON `null` as unset and falls back to the default; the
    # validator below decodes the text itself, so `null` is refused like any other non-array.
    advertised_capabilities: Annotated[list[str], NoDecode] = Field(default_factory=list)
    # FEATURE: over-cap results survive the Runner Job on a multi-pod deployment (OME-929).
    #
    # INVARIANT: every field below reads the env var `job_env` declares for it, by construction —
    # `env_prefix` + the field name, uppercased. `test_artifact_storage_selection.py` pins that
    # equality, because a one-sided rename would point the Runner's writer and the App's reader at
    # different buckets, which is OME-929 again in a shape the 404 would not hint at.
    #
    # WHY a choice and not derived from `runner`: the Runner cannot see its own cluster topology,
    # so the chart states this for both halves. The App CAN see it, and `create_app` refuses
    # `runner="k8s"` paired with filesystem storage — that pairing IS the bug, and it used to be
    # the default.
    artifact_store: ArtifactStoreBackend = "filesystem"
    artifact_s3_endpoint_url: str = ""
    artifact_s3_bucket: str = ""
    artifact_s3_region: str = job_env.DEFAULT_ARTIFACT_S3_REGION
    artifact_s3_access_key: str = ""
    # AIDEV-NOTE: credential material. Never logged, never rendered into a ConfigMap — it
    # reaches the pod from a Secret, the same way `TAVILY_API_KEY` does.
    artifact_s3_secret_key: str = ""
    # FEATURE (OQ-3.2, uniform executor PRD 04): the HMAC key this App signs a mount result's
    # short-lived artifact URL with (the 303 over 1 MiB) and verifies it against.
    #
    # WHY empty by default: an unconfigured key must DISABLE signed fetches, not become a
    # universal credential. `artifacts.signing.verify_artifact_signature` refuses an empty key,
    # and a mount result over 1 MiB streams inline instead of a 303 — so the bare
    # capability-token path is unaffected until the secret is wired.
    # INVARIANT: Secret only. A holder can mint a fetch credential for any artifact id.
    artifact_signing_key: str = ""
    # WHY 48h: long enough for any client that survived its run to come back for the parcel
    # (a run itself is bounded by job_deadline_s = 16h, or by its Run's deadline for a detached
    # Run's Candidate), short enough that crashed runs
    # cannot pool disk for more than two days. Swept at App startup AND periodically.
    artifact_ttl_s: int = 172_800
    # WHY periodic and not startup-only: a hosted Engine pod can stay up for weeks, and a
    # startup-only sweep would let abandoned parcels pool until the next redeploy (owner
    # decision on OME-892). Hourly is far finer than the 48h TTL it enforces, and one
    # directory scan an hour costs nothing.
    artifact_sweep_interval_s: float = 3600.0
    # FEATURE: the run blob store (OME-1540; spec OME-1535 F1b, §4). Owner decision 2026-10-28
    # (Q4a): one blob is at most the spec's per-run attachment total, and only the five spec
    # attachment types are kept. Over the cap → 413 `x.blob_too_large`; any other type → 415
    # `x.blob_unsupported_media_type`. Blobs share `artifact_ttl_s` and its sweep.
    # INVARIANT (#1603 review round 3): never above DEFAULT_BLOB_MAX_BYTES. The Runner's
    # `blob_store_from_env` reads with the default policy, so a larger App cap would store a
    # blob the Runner then refuses as `x.blob_digest_mismatch`; it is refused at config load.
    blob_max_bytes: int = Field(default=DEFAULT_BLOB_MAX_BYTES, gt=0, le=DEFAULT_BLOB_MAX_BYTES)
    blob_media_types: list[str] = Field(
        default_factory=lambda: [
            "image/png",
            "image/jpeg",
            "image/gif",
            "image/webp",
            "application/pdf",
        ]
    )
    # FEATURE: the run blob store's OWN storage (#1603 review, owner decision 2026-11-03) — a
    # client filling it fails uploads and never touches result delivery. Every field reads the
    # `job_env.BLOB_*` name (`URL4_CLOUD_` + field name), so the App and the Runner resolve one
    # store through `artifacts.wiring.blob_objects_from_values`.
    #
    # INVARIANT (#1603 review round 2, owner decision 2026-11-04): `None` = NO blob store — blob
    # upload and fetch are off (the App's blob routes answer 503). Never the artifact store. The
    # chart always sets it.
    # INVARIANT: an explicit "s3" never borrows the artifact bucket or credentials.
    blob_store: ArtifactStoreBackend | None = None
    blobs_dir: str = ""
    blob_s3_endpoint_url: str = ""
    blob_s3_bucket: str = ""
    blob_s3_region: str = job_env.DEFAULT_ARTIFACT_S3_REGION
    blob_s3_access_key: str = ""
    # AIDEV-NOTE: credential material — Secret only, never logged, never in a ConfigMap.
    blob_s3_secret_key: str = ""
    # The run-results store (E5 P2 spec D9a): every result of a driver-started run, and each
    # Run's context, for the Run's 30 days. Every field reads the `job_env.RUN_RESULTS_*` name, so
    # the App and the runner pool resolve one store (`artifacts.wiring.run_results_from_values`).
    # `None` on a deployment means no store; local mode keeps a folder beside its database.
    run_results_store: ArtifactStoreBackend | None = None
    run_results_dir: str = ""
    run_results_s3_endpoint_url: str = ""
    run_results_s3_bucket: str = ""
    run_results_s3_region: str = job_env.DEFAULT_ARTIFACT_S3_REGION
    run_results_s3_access_key: str = ""
    # AIDEV-NOTE: credential material — Secret only, never logged, never in a ConfigMap.
    run_results_s3_secret_key: str = ""
    # FEATURE: tie a run's lifetime to its audience (OME-890).
    #
    # WHY 120s: a run whose last WebSocket subscriber disconnects gets this long to get one back
    # before the App stops it. Uvicorn needs up to ws_ping_interval + ws_ping_timeout (~40s on
    # its defaults) to notice a partitioned peer, so anything much below a minute reaps mostly on
    # clean closes while starting to risk live runs on slow reconnects. 0 disables the reaper.
    #
    # INVARIANT: this bounds SPEND, not correctness — job_deadline_s (16h) remains the backstop.
    # Raising it costs money per orphaned run; lowering it risks stopping a live one.
    orphan_grace_s: float = Field(default=120.0, ge=0.0)
    # FEATURE: warn the client about an unclaimed queued run (under OME-1086).
    #
    # WHY 300s: a queued run with no frame after this long gets ONE generic WARN notice ("the
    # runner service is at capacity; your run is queued and has not started yet"). A healthy
    # claim takes seconds — the publish sends a wake-up nudge an idle pull answers at once — so
    # five minutes is two orders of magnitude above it and fires only on a pool that is
    # saturated or absent. That is the lesson of the removed queue-position notice, which fired
    # on every run of a healthy stack. It also sits above `orphan_grace_s`, so a client whose
    # socket died is reaped before it could be warned. 0 disables the warner.
    #
    # INVARIANT: advisory only — the run is never failed or stopped by this bound.
    unclaimed_run_warn_s: float = Field(default=300.0, ge=0.0)
    # FEATURE: runner pool autoscaling on claimable queue demand (spec D2).
    #
    # WHY 15 s: the KEDA HPA reads `/runner-demand` every 15 s, so one sample per poll is enough
    # and a read is at most one sample old (owner decision 2026-11-10). One sample is one
    # `CONSUMER.INFO` per bucket (16, about 1 per second), small next to the workers' own fetch
    # loop. 0 disables the sampler; the endpoint then answers 404.
    runner_demand_sample_s: float = Field(default=15.0, ge=0.0)
    # WHY 30 s: two missed samples (the validator's floor is 2 x the sample interval). A sample
    # older than this makes `/runner-demand` answer 503, so the KEDA scaler errors and the HPA
    # keeps the replica count.
    #
    # INVARIANT: the endpoint never answers a demand it did not read; a stale reading is an
    # error, never a 0 (a false 0 scales a loaded pool down to its minimum).
    runner_demand_stale_s: float = Field(default=30.0, gt=0.0)
    # INVARIANT: stateless iat window (seconds) — now a CLOCK-SKEW tolerance only: a mint
    # from more than one window in the future is rejected. It never bounds lifetime.
    iat_window_s: int = 60
    # INVARIANT: capability-token lifetime (seconds) — `exp = iat + this` at mint (spec §6
    # S1, OME-1016). WHY 58_800: the 16 h Job deadline (job_deadline_s) plus 20 min slack
    # (16 h 20 min; an older text here said "plus 1 h", which was a wrong sum), so a
    # Run's owner can always re-attach, stop, or redeem for the Run's whole life (D1).
    capability_lifetime_s: int = 58_800
    # WHY: sync-hold cap; a run outliving it degrades to 202 async (spec §5).
    sync_max_wait_s: float = 30.0
    # FEATURE: POST /v1/chat/completions (prd/chat-completion.md §4): how long a chat request
    # waits for its run; the run deadline is int(limit) + 5.
    chat_max_wait_s: float = Field(default=600.0, gt=0.0)
    # FEATURE: POST /v1/chat/completions with stream true (prd/streaming.md §4): the interval of the
    # ": keep-alive" comment lines while a streamed request waits for its run.
    chat_keepalive_s: float = Field(default=15.0, gt=0.0)
    # WHY: idle interval between WS HeartbeatEvents for liveness (spec §6).
    ws_heartbeat_s: float = 15.0
    # INVARIANT: k8s Job activeDeadlineSeconds ceiling = 16h (spec §3). The run deadline is
    # still a setting: the worker's hard wall derives from it, and the queue drops a run whose
    # capability expired while it sat queued.
    job_deadline_s: int = 57600
    # WHY: the run substrate is deployment-shaped, not code-shaped — the helm chart sets `queue`.
    # Default `none` keeps a bare `Settings()` from reaching for a broker.
    runner: RunnerBackend = "none"
    # WHY: the model catalog forwards the CALLER's credential to aigateway directly, and this is
    # its ONLY consumer (`catalog/__init__.py:build_catalog_service`). The run's own aigateway
    # address is deploy-time: the chart values `AIGATEWAY_BASE_URL` in the runner-env ConfigMap
    # the worker inherits wholesale, so the App never names it. `None` disables the model-catalog
    # endpoint (503 "not configured").
    aigateway_base_url: str | None = None
    # FEATURE (OME-908): the per-run downstream in-flight budget written onto every Runner Job
    # as `URL4_CLOUD_IO_CONCURRENCY` and enforced by URL4's `BoundedIOLayer`.
    #
    # WHY a STATIC bound in deployed mode: each run is its own Job Pod, so no process sees
    # enough of the fleet to schedule it dynamically — the fair-share gate exists only in local
    # mode (`local_io_capacity`). The static value shapes each run's ARRIVALS at the gateway's
    # per-provider FIFO, which is what keeps one benchmark-sized run from monopolizing it.
    #
    # WHY 4 and not the URL4 default of 32: with the gateway admitting 4 per provider
    # (`AIGW_PROVIDER_MAX_CONCURRENCY`), a 32-wide run keeps the queue continuously full for
    # hours, so a second run's calls wait behind a wall of the first run's requests. 4 matches
    # the provider ceiling exactly — a run can saturate its provider but never pile a backlog
    # behind it, so a second run's calls interleave as soon as the first run's in-flight calls
    # complete. 32 restores the previous behavior exactly — that is the revert switch.
    # INVARIANT (pinned by `test_job_env_contract`): the App writes it on EVERY run, so a stale
    # copy left in the Helm ConfigMap can never reach a run through `envFrom`.
    runner_io_concurrency: int = Field(default=4, ge=1)

    # --- model catalog (OME-625). The catalog endpoint forwards the CALLER's
    # credential, so there is deliberately NO credential setting here:
    # screamingface-engine holds no aigateway secret. `aigateway_base_url` above is
    # the only precondition for the feature.
    #
    # WHY a TTL at all: the catalog is a provider registry — it changes on deploy, not on traffic.
    models_cache_ttl_s: float = 300.0
    # WHY a ceiling on stale service: an outage should not empty every client's model list, but an
    # indefinitely stale catalog would advertise models that may since have been retired.
    models_cache_stale_max_s: float = 3600.0
    # WHY: single-flight collapses CONCURRENT misses; this bounds SEQUENTIAL retries so a warm
    # caller polling through an aigateway outage does not hit upstream on every request.
    models_cache_error_backoff_s: float = 30.0
    # INVARIANT: cache keys derive from credentials screamingface-engine does not
    # verify, so the entry count must be bounded rather than left to the caller
    # population (spec §7).
    models_cache_max_entries: int = 256
    # INVARIANT: distinct credentials bypass single-flight entirely, so this bulkhead is the only
    # thing bounding concurrent upstream catalog fetches. The apigw is the rate limiter in front;
    # this is the in-app backstop.
    models_upstream_concurrency: int = 8

    # --- local mode (`screamingface-engine serve --local`). Ignored by every other
    # backend: these bound resources that only a single-process deployment has to
    # bound for itself.
    #
    # INVARIANT: local mode is selected by ARGV, never by these settings — they tune it, they do
    # not enable it. See the mode invariant in `cli.py`.
    #
    # WHY a concurrency cap at all: k8s spreads Jobs across a cluster and queues the surplus, but
    # every local run shares one event loop and one process, so admitting without bound degrades
    # the runs already in flight instead of delaying new ones.
    #
    # WHY 32 and not a tighter number: a ceiling at one caller's fan-out leaves no headroom — one
    # ordinary Evaluation fills the runner exactly and the next start 503s — and an abandoned run
    # holds its slot until `job_deadline_s` (16h), or until its Run's deadline when the Run is
    # detached (OME-2085). INVARIANT (pinned by
    # `tests/unit/test_local_capacity_contract.py`): this stays strictly above the per-caller
    # in-flight cap (`run_queue_caller_inflight_cap`), and equal to `DEFAULT_MAX_CONCURRENT_RUNS`
    # so capacity does not depend on which path built the runner.
    local_max_concurrent_runs: int = 32
    # WHY: the in-memory stream has no retention policy of its own (JetStream does), so a
    # long-lived dev server would accumulate every frame of every run it ever served.
    local_stream_max_frames: int = 10_000
    # WHY bounded run history: `status()` answers from finished tasks, so they are retained past
    # completion — this caps how many, the way `ttlSecondsAfterFinished` caps retained Jobs.
    local_max_run_history: int = 1000
    # FEATURE (OME-908): the shared downstream capacity every local run fair-shares through
    # `runner.fair_share.FairShareGate` — the dynamic, work-conserving counterpart of the
    # deployed mode's static `runner_io_concurrency`.
    #
    # WHY dynamic here and static in deployed mode: local mode's runs share one event loop and
    # one process, so ONE gate can watch every active run — a solo run gets the whole capacity,
    # two runs split it near-evenly, and a finished run's share reverts instantly. Deployed Jobs
    # are separate processes and get the static per-run bound instead.
    #
    # WHY 32: equal to URL4's `DEFAULT_RUN_CONCURRENCY`, so a solo local run's ceiling — and
    # therefore its speed — is unchanged from before this feature existed. Lower it to shape
    # local arrivals the same way `runner_io_concurrency` shapes a Job's.
    local_io_capacity: int = Field(default=32, ge=1)
    # WHY a SECOND gateway address rather than defaulting `aigateway_base_url` itself: that field
    # is read by the model catalog too, where `None` is a meaningful state (the endpoint answers
    # 503 "not configured"). Defaulting it to loopback would silently switch the local catalog on
    # and point it at a gateway that may not be running. This field says the narrower thing —
    # where local-mode CONNECTION operations go when nothing else was stated.
    #
    # INVARIANT: `aigateway_base_url` still wins. `create_local_app` substitutes this only when
    # that field is unset, so one explicit `URL4_CLOUD_AIGATEWAY_BASE_URL` continues to point the
    # whole App — catalog and connections alike — at one gateway.
    #
    # WHY loopback, like `LOCAL_HOST`: local mode is a single-process developer deployment, and
    # the gateway it manages credentials through is the one running beside it.
    local_aigateway_base_url: str = LOCAL_AIGATEWAY_BASE_URL

    # --- the Run registry (OME-1785, E5 P1) ---------------------------------------------------
    # FEATURE: first-class Runs. The registry's database: SQLite locally, the `engine` database
    # on the shared Postgres server hosted (spec D2). Empty means Runs are off on a hosted App.
    # AIDEV-NOTE: credential material (it carries the password). It reaches the pod from a
    # Secret, never a ConfigMap, and is never logged.
    database_url: str = ""
    # WHY 30 days (spec R7): long enough to come back to last month's runs; the hourly sweep
    # deletes Runs created before it.
    run_retention_s: float = Field(default=30 * 86_400.0, gt=0, allow_inf_nan=False)
    # WHY 48 h (spec R6; OME-2085 spec section 4.4): past the outcome stream's 24 h retention and
    # past two job deadlines (a 16 h start window plus a 16 h run) plus 1 h, so reconcile settles
    # a Candidate `lost` only once no run can still end (`_lost_after_outlasts_retention`).
    # AIDEV-NOTE: the run queue keeps an unclaimed message longer than this (8 days). A worker
    # that pulls such a message refuses it and sends a `failed` outcome. The registry ignores an
    # outcome for a Candidate that is not live any more, so `lost` stays.
    run_lost_after_s: float = Field(default=48 * 3600.0, gt=0, allow_inf_nan=False)
    # How often the App sweeps the registry (spec R6, R7), after the sweep it runs at start.
    run_sweep_interval_s: float = Field(default=3600.0, gt=0, allow_inf_nan=False)

    # --- the Engine's driver (OME-1837, E5 P2) ------------------------------------------------
    # FEATURE: a detached Run. How many of one owner's Candidates, across their Runs, are in
    # flight at once is the runner's per-caller cap (`run_queue_caller_inflight_cap`, spec R1),
    # so it has no setting.
    # WHY 60 s (spec R4): renewed every third of it, so two missed renewals still hold the lease,
    # and a dead App's Runs are taken over within a minute.
    run_driver_lease_s: float = Field(default=60.0, gt=0, allow_inf_nan=False)
    # How often the driver stops Runs past their deadline or unfollowed and remakes owed stops.
    run_driver_tick_s: float = Field(default=15.0, gt=0, allow_inf_nan=False)
    # WHY 120 s (spec R7): how long after a run's terminal frame its own outcome may still land
    # before the driver settles the Candidate from that frame.
    run_outcome_grace_s: float = Field(default=120.0, gt=0, allow_inf_nan=False)
    # How long a runner retries a failed write to the run-results store before it fails the run
    # `result_store_unavailable` (spec R5).
    run_result_write_budget_s: float = Field(default=60.0, gt=0, allow_inf_nan=False)
    # The runner pool's whole claim step for a driver-started run (spec R3): well inside the
    # queue's `ack_wait`. Past it, or with the claims bucket unreachable, the worker runs.
    topic_claim_budget_s: float = Field(default=5.0, gt=0, allow_inf_nan=False)
    # How often the Run event stream reads the registry (spec §4.2).
    run_events_poll_s: float = Field(default=1.0, gt=0, allow_inf_nan=False)
    # How often the Run event stream holds a followed Run (spec R10); a shorter `orphan_grace_s`
    # shortens it (`follow_stamp_s`).
    run_follow_stamp_s: float = Field(default=30.0, gt=0, allow_inf_nan=False)
    # The Client's context, and the whole `POST /runs` body (spec D9b, §4.1).
    run_context_max_bytes: int = Field(default=4 * 1024**2, gt=0)
    run_request_max_bytes: int = Field(default=8 * 1024**2, gt=0)
    # A detached Run's deadline when it names none, and the longest it may name (spec D11).
    run_detached_deadline_s: float = Field(default=48 * 3600.0, gt=0, allow_inf_nan=False)
    run_detached_deadline_max_s: float = Field(default=7 * 86_400.0, gt=0, allow_inf_nan=False)
    # The key that seals each Run's owner email at rest (spec R16): 32 bytes, base64. A hosted App
    # with Runs on refuses to start without it (`runs.wiring`). Never logged.
    run_email_key: SecretStr | None = None
    # The App's key for the grants it gives a worker's prepared Router input begin (Unit 6, C14):
    # at least 32 bytes, held by the App alone and never by a worker or its runs. Unset, no
    # prepared input is served; set but shorter, the App refuses to start
    # (`runs.prepared_input_serving`). Never logged.
    prepared_input_grant_key: SecretStr | None = None
    # FEATURE (Unit 6, C14): the fleet switch for prepared Router inputs, off by default. On, this
    # fleet admits them or is draining what it admitted, so every hosted App on PostgreSQL decides
    # their stops, settles their outcomes and serves their reads, advertised or not. Off, it never
    # enabled them or has conclusively drained: stops, reaps and outcomes take the legacy path,
    # with no lookup. WHY a switch and not the advertisement: one App's configuration cannot prove
    # that a fleet drained. INVARIANT: a hosted App with Runs on that advertises
    # `router-input-ref-v1` while this is off refuses to start (`runs.prepared_wiring`).
    # On, every such App also claims each ordinary root topic's kind before starting it, and
    # refuses one a prepared GET owns (`runs.topic_owners`); an owner it cannot read fails the
    # start closed (503). A hosted App with this on and no PostgreSQL Runs database cannot claim,
    # so it refuses to start (`runs.prepared_wiring`). Rollout: turn it on for every App while none
    # advertises, and advertise only after the longest signed capability lifetime, the accepted
    # future issue time and the clock skew have passed since the last App without it stopped
    # accepting root GETs. Roll back to an Engine that does not claim only behind closed ingress,
    # once prepared work drained.
    prepared_input_fleet_enabled: bool = False
    # The outcome stream `url4-candidate-outcomes` (spec R11), declared by the App and the runner
    # pool at startup from these values (`candidateOutcomes.*` in the chart). When it is full, a
    # publish is refused rather than an older, unwritten outcome dropped.
    candidate_outcomes_max_age_s: float = Field(
        default=DEFAULT_OUTCOMES_MAX_AGE_S, gt=0, allow_inf_nan=False
    )
    candidate_outcomes_max_bytes: int = Field(default=512 * 1024**2, gt=0)

    # --- shared events stream (uniform executor, PRD 01) --------------------------------------
    # ONE stream holds every run's frames (`url4-events`, subject `url4-cloud.<topic>`). The App
    # and the worker declare it at startup from these values and apply a changed limit; no
    # other process rewrites it. `max_bytes` must fit the JetStream file store, or startup
    # fails naming `events.maxBytes`. When the store is full, the OLDEST frames are dropped
    # (ans:Q11) and `screamingface_engine_events_store_utilization_ratio` shows it.
    events_max_bytes: int = Field(default=1024**3, ge=1)
    events_max_msgs_per_subject: int = Field(default=20_000, ge=1)
    events_max_age_s: float = Field(default=86_400.0, gt=0)
    events_replicas: int = Field(default=1, ge=1)

    # --- durable run queue (OME-1088) -------------------------------------------------------
    # WHY a queue at all: OME-1086 replaces one-Job-per-run scheduling with a fixed worker pool
    # pulling from a durable work queue. THIS unit adds the queue substrate only — no worker,
    # no cutover — so these settings are the substrate's knobs, not the worker's.
    #
    # INVARIANT: the stream name must NOT begin with `url4-cloud_` — `admin purge-legacy-streams`
    # deletes any stream `owns_stream()` accepts, and the queue is the one stream an accepted run
    # may not be lost from. `subjects.owns_stream` excludes it explicitly; the default here is the
    # same constant, so the two cannot drift. The invariant is ENFORCED below by
    # `_reject_sweepable_run_queue_stream` (review follow-up V-8): a comment could not stop an
    # operator or a composition root from naming the queue into the sweepable prefix, and the
    # exclusion in `owns_stream` only holds where the CONFIGURED name actually reaches it.
    run_queue_stream: str = subjects.RUN_QUEUE_STREAM
    run_queue_subject_prefix: str = subjects.RUN_QUEUE_SUBJECT_PREFIX
    # WHY a window at all: a retried submission (a client retrying a timed-out request) must
    # not become a second run. The broker deduplicates `Nats-Msg-Id` within this window; 120s
    # is far beyond any retry interval and far below the queue's own lifetime.
    run_queue_duplicate_window_s: float = runner_queue.DEFAULT_DUPLICATE_WINDOW_S
    # WHY a backstop and not a correctness mechanism: `max_age` is the storage backstop for a
    # run nobody ever pulled (a worker outage). It must be GENEROUS — an accepted run may not
    # be lost, and the queue is the only record of it.
    # INVARIANT (OME-2085 spec C7): it must exceed `run_detached_deadline_max_s` by 1 h or more.
    # The broker deletes a message at `max_age` also while a worker holds it, and a run whose
    # message is gone is never delivered again when its worker dies
    # (`_run_queue_outlasts_the_longest_run`).
    run_queue_max_age_s: float = runner_queue.DEFAULT_QUEUE_MAX_AGE_S
    # WHY a setting and not the constant alone: the replica count is a property of the BROKER's
    # topology, which this code cannot see. A single-node broker refuses `replicas > 1` outright
    # with `ServerError 10074` — and that is not a `BadRequestError`, so `ensure_stream` does not
    # tolerate it: it escapes into the worker's claim loop, which logs and retries forever while
    # every run is refused. The seam existed from the start; without this field nothing could
    # reach it, so the constraint was expressible only in tests.
    #
    # INVARIANT: the default IS `QUEUE_REPLICAS`, so a deployment that states nothing gets
    # exactly what `RunQueue` would have used on its own — the two cannot drift.
    run_queue_replicas: int = Field(default=runner_queue.QUEUE_REPLICAS, ge=1)
    run_queue_ack_wait_s: float = runner_queue.DEFAULT_ACK_WAIT_S
    run_queue_max_deliver: int = runner_queue.DEFAULT_MAX_DELIVER
    # WHY replicas × worker_slots: `max_ack_pending` bounds how many unacked messages one
    # worker may hold; with `QUEUE_REPLICAS` replicas of the stream and `worker_slots` runs per
    # worker, that is the most a single worker can legitimately have in flight.
    run_queue_worker_slots: int = runner_queue.DEFAULT_WORKER_SLOTS
    run_queue_max_ack_pending: int = runner_queue.DEFAULT_MAX_ACK_PENDING
    # WHY a ceiling at all: the serving half must stop accepting when the queue is deeper than
    # the fleet can drain in a reasonable time, rather than piling up unbounded work. THIS unit
    # only declares the setting; the admission decision lands with the cutover (OME-1086).
    # It bounds the UNCLAIMED backlog — runs no worker has claimed yet — not the queue
    # stream's held messages, which also hold every running run until its end
    # (docs/spec/2026-11-10-queue-depth-unclaimed.md D6).
    run_queue_depth_ceiling: int = Field(default=runner_queue.DEFAULT_DEPTH_CEILING, ge=1)
    # FEATURE (OME-1091): how many bucket subjects the queue is split into for per-caller
    # fairness. The worker pulls round-robin across buckets, so one caller's runs cannot be
    # claimed ahead of another's; more buckets mean fewer caller collisions (two callers
    # sharing a bucket share its cap and its round-robin slot), at the cost of more subjects
    # the worker must poll each pull.
    run_queue_bucket_count: int = Field(default=runner_queue.DEFAULT_BUCKET_COUNT, ge=1)
    # FEATURE (OME-1091): the per-caller in-flight cap — how many of one caller's runs may be
    # admitted at once, so one caller cannot occupy every slot. Default 24 (OME-1314). The
    # Client reads the enforced value from `GET /v1/limits` and sizes its fan-out from it.
    run_queue_caller_inflight_cap: int = Field(
        default=runner_queue.DEFAULT_CALLER_INFLIGHT_CAP, ge=1
    )

    # --- worker (OME-1089) -----------------------------------------------------------------
    # WHY a worker at all: OME-1086 replaces one-Job-per-run scheduling with a fixed pool of
    # worker Pods pulling from the durable run queue. THIS unit adds the worker mode itself: a
    # slot pool that claims runs from the queue and forks the run entrypoint as a supervised
    # child process, so the crash domain stays one run.
    #
    # INVARIANT: the worker's slot count is `run_queue_worker_slots` (above) — the same value
    # the queue settings derive `max_ack_pending` from — so the worker's concurrency and the
    # queue's ack-pending bound cannot disagree. There is deliberately no second `worker_slots`
    # field for the same number.
    #
    # WHY a grace at all: on SIGTERM the worker stops pulling but keeps its in-flight children
    # alive, still heartbeating, so a run that is about to finish is not killed for nothing.
    # After the grace the remaining children are SIGTERM'd and each publishes
    # `Terminated(stopped)` with a `worker_draining` reason.
    worker_drain_grace_s: float = 30.0
    # WHY a per-run budget and not a shared gate: the fair-share gate is in-process only, and
    # subprocess isolation means it cannot span runs — each child is its own process. The
    # budget therefore travels by env: the worker writes it onto every child as
    # `URL4_CLOUD_IO_CONCURRENCY`, overriding whatever the message carried, so the worker is
    # the authority on how wide a run may fan out at the gateway.
    worker_io_capacity: int = Field(default=4, ge=1)
    # WHY a per-run address-space cap at all: an over-allocating run must fail ALONE. Each
    # child is spawned under its own `RLIMIT_AS` (via the exec wrapper, never `preexec_fn`),
    # so a run that blows its budget dies with a MemoryError instead of triggering a Pod OOM
    # that kills its co-tenants. 2 GiB is deliberately above the old 1 GiB k8s cgroup limit:
    # `RLIMIT_AS` bounds VIRTUAL address space (heap + mapped libraries), which is larger than
    # the RSS a cgroup limit measures.
    worker_memory_budget_bytes: int = Field(default=DEFAULT_WORKER_MEMORY_BUDGET_BYTES, ge=1)
    # The per-run RESIDENT budget (OME-1607): the worker reads each run's process-tree RSS and
    # stops a run that goes past it with a permanent `memory_budget_exceeded`. WHY next to the
    # address-space cap above and not instead of it: native libraries reserve address space they
    # never touch (pyarrow's mimalloc 1 GiB, OpenBLAS per CPU), so RLIMIT_AS alone killed a run
    # with 459 MiB resident; RSS is what the pod's cgroup limit counts. None (the default, and
    # local mode) watches nothing; the chart sets it to `perRunCharge.memoryLimitMi`.
    worker_resident_budget_bytes: int | None = Field(default=None, ge=1)
    # Warm children per worker (uniform executor PRD 03): child processes that already did
    # their per-process work and wait for a run. None (the default) means one per slot; 0
    # spawns on the claim — through the same READY/spec/ACK protocol. Capped at the slots.
    # Each idle warm child holds its imports in memory (see the chart's memory request).
    worker_warm_children: int | None = Field(default=None, ge=0)
    # The worker's Prometheus /metrics port (OME-1092): `prometheus_client.start_http_server`
    # serves the pool's own metrics (slots, claim latency, run duration, redeliveries, child
    # exit codes) on this port. The chart exposes it on the runner pool Deployment. 0 disables
    # the endpoint.
    worker_metrics_port: int = Field(default=9109, ge=0)

    # FEATURE (OME-1931): the worker writes its busy slot count as its OWN pod's
    # `controller.kubernetes.io/pod-deletion-cost` annotation, so a ReplicaSet scale-down deletes
    # an idle pod first (`worker/deletion_cost.py`, `worker/kube_pod.py`). The chart sets all three
    # together (`runnerPool.deletionCost.enabled`; the pod name and namespace come from the
    # downward API). WHY no validator: the feature on with a missing name or namespace is a
    # fail-open case (spec D4) - `worker/kube_pod.py` logs one warning and the worker runs without
    # the feature, because a crash loop of the runner pool would stop all runs.
    worker_deletion_cost_enabled: bool = False
    worker_pod_name: str | None = None
    worker_pod_namespace: str | None = None

    @field_validator("blob_store", "run_results_store", mode="before")
    @classmethod
    def _empty_blob_store_is_unset(cls, value: object) -> object:
        # WHY: an env var rendered empty means "not set", not an invalid backend name.
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("advertised_capabilities", mode="before")
    @classmethod
    def _capabilities_are_one_json_array(cls, value: object) -> object:
        """The env text decoded as JSON; only a flat list of strings is admitted.

        WHY no catch: `json.JSONDecodeError` is a `ValueError`, which pydantic already reports as
        this field's validation error, so malformed text refuses startup like any other value.
        WHY explicit list/str checks: rejects non-array Python values (sets/tuples/dicts) and
        non-string elements (such as bytes) that pydantic's default `list[str]` coercion accepts.
        """
        decoded = json.loads(value) if isinstance(value, str) else value
        if not isinstance(decoded, list) or not all(isinstance(item, str) for item in decoded):
            raise ValueError(
                "advertised_capabilities must be a JSON array of capability ID strings"
            )
        return list(decoded)

    @field_validator("advertised_capabilities")
    @classmethod
    def _capabilities_are_recognized_and_consistent(cls, value: list[str]) -> list[str]:
        """INVARIANT (C12): default is dormant ``[]``; an explicit list admits only unique IDs
        recognized by this release, with every dependent ID paired with its required base ID.
        """
        if not value:
            return value
        _reject_duplicate_capabilities(value)
        configured = frozenset(value)
        unknown = sorted(configured - RECOGNIZED_CAPABILITY_IDS)
        if unknown:
            allowed = ", ".join(sorted(RECOGNIZED_CAPABILITY_IDS))
            raise ValueError(
                f"advertised_capabilities={value!r}: unrecognized capability ID(s) {unknown!r}; "
                f"this release recognizes only [{allowed}]"
            )
        _reject_missing_capability_dependencies(value, configured)
        return value

    @field_validator("blob_media_types")
    @classmethod
    def _blob_media_types_are_attachment_types(cls, value: list[str]) -> list[str]:
        """Refuse any type outside `ATTACHMENT_MEDIA_TYPES` (#1603 review, owner 2026-11-03).

        INVARIANT: the setting can only NARROW the five attachment types. `text/html` or
        `image/svg+xml` would have the engine serve uploaded script from its own origin, and
        every type here has a magic-byte signature the store verifies at ingest.
        """
        normalized = [t.strip().lower() for t in value]
        unknown = [t for t in normalized if t not in ATTACHMENT_MEDIA_TYPES]
        if unknown:
            raise ValueError(
                f"blob_media_types may only list attachment types "
                f"({', '.join(sorted(ATTACHMENT_MEDIA_TYPES))}); refused: "
                + ", ".join(repr(t) for t in unknown)
            )
        return normalized

    @field_validator("run_queue_stream")
    @classmethod
    def _reject_sweepable_run_queue_stream(cls, value: str) -> str:
        """Refuse a queue stream named under the per-run `url4-cloud_` prefix.

        `admin purge-legacy-streams` deletes every stream `owns_stream()` accepts; a queue so
        named is one rejected publish away from being deleted with an accepted run on it.
        The exact-name exclusion in `owns_stream` guards the sites that RECEIVE the
        configured name; this validator makes the hazard impossible at its source, so a
        wiring gap (a site built from the default constant) can only ever produce a
        split — loud — never a purged queue.
        """
        if value.startswith(f"{subjects.PREFIX}_"):
            raise ValueError(
                "run_queue_stream must not live under the per-run prefix 'url4-cloud_': "
                "the orphan sweep deletes any stream it owns, and the queue is the one "
                "stream an accepted run may not be lost from"
            )
        return value

    @field_validator("artifacts_dir", mode="before")
    @classmethod
    def _blank_artifacts_dir_means_unset(cls, value: object) -> object:
        """An empty or whitespace value falls back to the default instead of becoming `Path("")`.

        WHY (OME-929): `Path("")` is the WORKING DIRECTORY, not an error — so a ConfigMap that
        renders the key with no value would silently relocate the store to wherever the process
        happens to be, which for a read-only rootfs also fails at write time rather than here.
        The chart omits the key when it has no value; this makes the same intent safe even if
        some other deployment path renders it blank.
        """
        if isinstance(value, str) and not value.strip():
            return job_env.DEFAULT_ARTIFACTS_DIR
        return value

    @property
    def follow_stamp_s(self) -> float:
        """How often the Run event stream holds a followed Run: `run_follow_stamp_s`, or half of
        a shorter `orphan_grace_s`.

        INVARIANT (E5 P2 spec R10): a follower holds its Run at least twice per grace, so one
        late hold never lets the Run reach its deadline. WHY derived, not refused: a deployment
        that sets a short grace alone, as P1 allowed, still starts.
        """
        if self.orphan_grace_s:
            return min(self.run_follow_stamp_s, self.orphan_grace_s / 2)
        return self.run_follow_stamp_s

    @model_validator(mode="after")
    def _run_limits_are_ordered(self) -> Self:
        """The default deadline is one a Run may name, and the context fits in the body."""
        if self.run_detached_deadline_s > self.run_detached_deadline_max_s:
            raise ValueError(
                f"run_detached_deadline_s={self.run_detached_deadline_s} must not exceed "
                f"run_detached_deadline_max_s ({self.run_detached_deadline_max_s} s)"
            )
        if self.run_context_max_bytes >= self.run_request_max_bytes:
            raise ValueError(
                f"run_context_max_bytes={self.run_context_max_bytes} must be below "
                f"run_request_max_bytes ({self.run_request_max_bytes})"
            )
        return self

    @model_validator(mode="after")
    def _tombstone_outlasts_a_runnable_message(self) -> Self:
        """INVARIANT (E5 P1 spec D12): a cancel's tombstone is the only thing that keeps a queued
        run from executing, so the events stream must keep it until the run's deadline. A bound
        run's deadline counts from its bind, which precedes any cancel of it, so the deadline
        alone is the bound. WHY not the queue's retention: it counts from the publish, which can
        come after the tombstone."""
        if self.events_max_age_s <= self.job_deadline_s:
            raise ValueError(
                f"events_max_age_s={self.events_max_age_s} must exceed job_deadline_s "
                f"({self.job_deadline_s} s), or a canceled run can execute after its tombstone "
                f"expires"
            )
        return self

    @model_validator(mode="after")
    def _run_queue_outlasts_the_longest_run(self) -> Self:
        """INVARIANT (OME-2085 spec C7): the broker deletes a queued message at the stream's
        `max_age`, also a message that a worker holds. When that worker dies, the message is not
        delivered again, so nothing reports the run's end. The retention must exceed the longest
        Candidate, a detached Run's deadline, by the margin for the run's end."""
        longest = self.run_detached_deadline_max_s + _RUN_END_MARGIN_S
        if self.run_queue_max_age_s < longest:
            raise ValueError(
                f"run_queue_max_age_s={self.run_queue_max_age_s} must be at least "
                f"run_detached_deadline_max_s plus {_RUN_END_MARGIN_S:.0f} s ({longest} s), or the "
                f"queue deletes a live run's message and a lost worker is never reported"
            )
        return self

    @model_validator(mode="after")
    def _lost_after_outlasts_retention(self) -> Self:
        """INVARIANT (spec R6; OME-2085 spec section 4.4): reconcile settles a Candidate `lost` only
        once no outcome can still arrive and no queued run can still start. A queued run starts
        only inside its start window (`job_deadline_s` from its enqueue) and then runs at most
        `job_deadline_s`, so two job deadlines plus the margin for the run's end bound it. The
        queue's retention no longer does."""
        two_deadlines = 2 * self.job_deadline_s + _RUN_END_MARGIN_S
        retained = max(self.candidate_outcomes_max_age_s, two_deadlines)
        if self.run_lost_after_s <= retained:
            raise ValueError(
                f"run_lost_after_s={self.run_lost_after_s} must exceed the outcome stream's "
                f"retention and two job deadlines ({retained} s), or reconcile settles a "
                f"Candidate `lost` before its outcome can arrive"
            )
        return self

    @model_validator(mode="after")
    def _enforce_ack_wait_floor(self) -> Self:
        """INVARIANT: the worker's heartbeat cadence is derived as ``ack_wait / 3`` (capped
        at 20s), and it must never collapse below ~1s or the in-progress cadence hammers the
        broker — and must always stay well under ``ack_wait``, or JetStream redelivers a
        STILL-RUNNING run to a second worker and it executes twice. The derivation guarantees
        the ratio for every legal value; this floor bounds the legal range so the derived
        cadence stays sane. Refused at startup rather than as a mid-flight double execution.
        """
        if self.run_queue_ack_wait_s < 3.0:
            raise ValueError(
                f"run_queue_ack_wait_s={self.run_queue_ack_wait_s} is below the floor of 3s — "
                f"the worker derives its heartbeat as ack_wait/3 and refuses to run one that "
                f"would hammer the broker or fall behind the redelivery clock"
            )
        return self

    @model_validator(mode="after")
    def _demand_staleness_outlasts_two_samples(self) -> Self:
        """INVARIANT (runner-pool autoscaling, plan change 4): with the sampler on, a sample must
        survive one slow read. A stale window under two intervals turns one late sample into a
        503, and the autoscaler into a no-op, on a healthy broker."""
        if (
            self.runner_demand_sample_s > 0
            and self.runner_demand_stale_s < 2 * self.runner_demand_sample_s
        ):
            raise ValueError(
                f"runner_demand_stale_s={self.runner_demand_stale_s} must be at least twice "
                f"runner_demand_sample_s ({self.runner_demand_sample_s} s), or one slow read "
                f"turns /runner-demand into a 503"
            )
        return self
