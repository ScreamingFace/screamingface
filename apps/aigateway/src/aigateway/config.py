from __future__ import annotations

from ipaddress import IPv4Network, IPv6Network, ip_network
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# WHY the leaf and not `core.blob_upload` / `core.media_store`: core modules import this one, so
# settings read the shared upload numbers from a module that imports nothing from the app.
from .core.blob_limits import (
    DEFAULT_BLOB_MEMORY_MAX_BYTES,
    DEFAULT_DISPATCH_INFLIGHT_MAX_BYTES,
    DEFAULT_RESOLVED_REQUEST_MAX_BYTES,
    ENTRY_OVERHEAD_BYTES,
    MAX_BLOB_UPLOAD_BYTES,
    SCOPE_OVERHEAD_BYTES,
    base64_length,
    smallest_blob_memory_total,
    upload_reservation_bytes,
)

AuthMode = Literal["jwt", "cloudflare_headers", "disabled"]

# FEATURE (OME-1756): the room one frozen-copy entry keeps for the recorded response, on top of the
# request cap. An entry is the request (the body after the `cache` control is popped) plus the
# response the caller received, both re-serialised as compact JSON, where a base64 picture counts
# once, byte for byte.
# WHY 2 MiB: twice the 1,000,000 B response bound of the local and remote-endpoint transports and
# the request cache; a chat answer is text, so even a very long one is well under it.
# LIMITATION: this fits every picture Case we run (MMMU's largest is 3.78 MB), not every call the
# gateway accepts. Two kinds of call are answered but their capture reports `failed`:
#   1. a cloud-provider response over 2 MiB: only the local and remote-endpoint transports bound a
#      response; cloud providers have no byte bound (a 3 MiB answer to an 8 MiB - 4 KiB picture
#      request was not stored);
#   2. a request that grows when re-serialised: the request cap counts wire bytes, the entry counts
#      the re-serialised JSON, and Python writes the exponent float `1e9` as `1000000000.0`, so a
#      body packed with such numbers went from 3,400,175 B on the wire to 11,050,175 B stored.
FROZEN_COPY_RESPONSE_HEADROOM_BYTES = 2 * 1024 * 1024


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AIGW_",
        env_file=".env",
        extra="ignore",
        populate_by_name=True,
    )

    host: str = "127.0.0.1"
    port: int = 9105
    log_level: str = "info"
    database_url: SecretStr = Field(
        default=SecretStr("sqlite://./aigateway.sqlite3"),
        validation_alias="AIGATEWAY_DATABASE_URL",
    )
    jwt_secret: SecretStr | None = Field(default=None, validation_alias="AIGATEWAY_JWT_SECRET")
    admin_password: SecretStr | None = Field(
        default=None, validation_alias="AIGATEWAY_ADMIN_PASSWORD"
    )
    provisioning_token: SecretStr | None = Field(
        default=None, validation_alias="AIGATEWAY_PROVISIONING_TOKEN"
    )
    auth_enabled: bool = Field(default=True, validation_alias="AIGATEWAY_AUTH_ENABLED")
    """LEGACY. Supplies the default for :attr:`auth_mode`; new deployments set the mode directly."""

    auth_mode: AuthMode = Field(default="jwt", validation_alias="AIGW_AUTH_MODE")
    """How the gateway establishes who is calling. The single source of truth in code.

    - ``jwt`` — verify the gateway's own bearer token (the historical behavior).
    - ``cloudflare_headers`` — trust the identity header Envoy injects after re-verifying
      Cloudflare Access's assertion (:mod:`aigateway.core.auth.cloudflare_identity`). Sound ONLY
      while this port is unreachable except through that chain.
    - ``disabled`` — every caller is anonymous. Loopback-only, enforced by
      :class:`AuthDisabledLocalOnlyMiddleware`.

    WHY a mode rather than a second boolean: with ``auth_enabled`` plus a hypothetical
    ``trust_headers`` flag, "false/false" would mean authenticate-nobody-and-trust-nothing — a
    configuration that reads like the safe one and is in fact the most permissive. Three named
    states make "trust everything" unreachable by accident.
    """
    # WHY `NoDecode`: pydantic-settings JSON-decodes complex field types read from the environment,
    # so without it `AIGW_ALLOWED_NETWORKS=10.0.0.0/8` fails as malformed JSON before the validator
    # below ever runs. The value is a comma-separated list, not JSON.
    allowed_networks: Annotated[tuple[IPv4Network | IPv6Network, ...], NoDecode] = Field(
        default=(), validation_alias="AIGW_ALLOWED_NETWORKS"
    )
    """Peers that may present an identity header, as CIDR networks. Only read in
    ``cloudflare_headers`` mode, where it is mandatory.

    INVARIANT: this is defence in depth BEHIND the deployment's NetworkPolicy, and the only half of
    that pair which cannot be declined — a NetworkPolicy restricts nothing unless the cluster's CNI
    enforces it, and where it does not, `X-User-Email` alone would let any reachable caller become
    any principal.
    """

    # WHY `NoDecode`: same trap as `allowed_networks` above — pydantic-settings would JSON-decode
    # this before the validator runs, so `AIGATEWAY_ADMIN_EMAILS=a@x,b@y` would fail as malformed
    # JSON. The value is a comma-separated list, not JSON.
    admin_emails: Annotated[frozenset[str], NoDecode] = Field(
        default=frozenset(), validation_alias="AIGATEWAY_ADMIN_EMAILS"
    )
    """Addresses allowed to reach ``/v1/admin``. Empty (the default) disables that API entirely.

    WHY a second gate on top of identity: `cloudflare_headers` mode makes EVERY caller who clears
    Cloudflare Access an ordinary `Account`. That is right for the inference surface and wrong for
    an administrative one, where a caller reads and mutates OTHER accounts' credentials.

    INVARIANT: membership here grants no account. An admin is not a tenant — see
    :mod:`aigateway.core.auth.admin`.
    """

    frozen_copy_claim_networks: Annotated[tuple[IPv4Network | IPv6Network, ...], NoDecode] = Field(
        default=(), validation_alias="AIGW_FROZEN_COPY_CLAIM_NETWORKS"
    )
    """Peers that may call the frozen copy claim route, and no other route (OME-1947).

    WHY a separate list: a peer on `allowed_networks` may name any user in `X-User-Email` on every
    authenticated route. The scoreboard is outside the mesh and must reach the claim route; with its
    pods on `allowed_networks`, a fault in the scoreboard could act as any user. A peer on this list
    is trusted by `require_copy_claimer` only, and `current_account` never reads it.
    """

    jwt_ttl_seconds: int = Field(default=86_400, validation_alias="AIGATEWAY_JWT_TTL_SECONDS")
    public_url: str | None = Field(default=None, validation_alias="AIGATEWAY_PUBLIC_URL")

    # Encryption-at-rest for credential_blobs (SF-221). secret_key is the master
    # key for the default `local` AES-GCM provider; when unset in local dev it is
    # auto-generated and persisted in the secret_master_keys table. Multi-worker /
    # hosted deployments MUST set AIGATEWAY_SECRET_KEY so every worker shares one key.
    #
    # Content (base64 + exactly-32-bytes) is intentionally NOT validated here: a
    # field_validator that raises would let Pydantic capture the rejected key in
    # the ValidationError (input_value=), leaking it into startup logs despite the
    # SecretStr type. The single source of truth for key validation is
    # ``secrets.master_key._decode_key``, which runs at startup (in the lifespan,
    # for the providers that actually use the key) and raises a clean RuntimeError
    # that never echoes the value.
    secret_key: SecretStr | None = Field(default=None, validation_alias="AIGATEWAY_SECRET_KEY")
    secret_provider: str = Field(default="local", validation_alias="AIGATEWAY_SECRET_PROVIDER")

    retry_max_attempts: int = Field(default=3, validation_alias="AIGW_RETRY_MAX_ATTEMPTS")
    retry_backoff_base_seconds: float = Field(
        default=0.5, validation_alias="AIGW_RETRY_BACKOFF_BASE"
    )
    retry_backoff_max_seconds: float = Field(default=8.0, validation_alias="AIGW_RETRY_BACKOFF_MAX")
    retry_max_total_wait_seconds: float = Field(
        default=30.0, validation_alias="AIGW_RETRY_MAX_WAIT"
    )
    retry_jitter_seconds: float = Field(default=0.25, validation_alias="AIGW_RETRY_JITTER")
    provider_execution_timeout_s: float = Field(
        default=600.0,
        gt=0,
        allow_inf_nan=False,
        validation_alias="AIGW_PROVIDER_EXECUTION_TIMEOUT_S",
    )
    provider_queue_timeout_s: float | None = Field(
        default=None,
        gt=0,
        allow_inf_nan=False,
        validation_alias="AIGW_PROVIDER_QUEUE_TIMEOUT_S",
    )

    provider_max_concurrency: int = Field(
        default=4, validation_alias="AIGW_PROVIDER_MAX_CONCURRENCY"
    )
    # Per-provider overrides to the global cap. Gemini Code Assist's
    # per-account quota is so tight (~1 concurrent req) that the default of 4
    # still 429s on collection fan-outs — set ``{"gemini": 1}`` here while
    # leaving claude/codex at the global default. The key may be the family
    # name (``gemini``) or the full derived provider string (``gemini-cli``);
    # both match. JSON-parsed from the env var.
    provider_max_concurrency_overrides: dict[str, int] = Field(
        default_factory=dict,
        validation_alias="AIGW_PROVIDER_MAX_CONCURRENCY_OVERRIDES",
    )

    # Persistent response cache for deterministic chat completions (SF-265, global as of OME-305).
    #
    # WHY the default stays False while the per-call default became opt-OUT: with the flag on, this
    # is one GLOBAL cache shared by every caller of the gateway — a data-sharing posture, not a
    # performance knob. It is turned on deliberately in hosted config
    # (`config.requestCache.enabled` in the chart, on in `values-prod.yaml`), so the decision is
    # visible in the rendered manifest rather than inherited from a code default.
    request_cache_enabled: bool = Field(
        default=False, validation_alias="AIGW_REQUEST_CACHE_ENABLED"
    )
    request_cache_default_ttl_seconds: int = Field(
        default=600, gt=0, validation_alias="AIGW_REQUEST_CACHE_TTL_SECONDS"
    )
    request_cache_max_ttl_seconds: int = Field(
        default=3600, gt=0, validation_alias="AIGW_REQUEST_CACHE_MAX_TTL_SECONDS"
    )
    request_cache_max_response_bytes: int = Field(
        default=1_000_000, gt=0, validation_alias="AIGW_REQUEST_CACHE_MAX_RESPONSE_BYTES"
    )

    # FEATURE: hosted BYOM — private endpoint TOML read at startup; unset is none, unusable fails.
    remote_endpoints_config: Path | None = Field(
        default=None, validation_alias="AIGW_REMOTE_ENDPOINTS_CONFIG"
    )

    # FEATURE (OME-1542): the request body cap, app-wide, on the bytes actually delivered. Over
    # it: 413 naming the limit.
    # WHY 12 MiB (PR #1588, HupBaHa's review 2026-11-13, epic OME-1529): url4 admits up to
    # 8,000,000 decoded attachment bytes per run (`MAX_ATTACHMENT_BYTES`) and sends them base64
    # inline, 4/3 of that = 10,666,668 bytes. The old 8 MiB cap refused a legal 6.5 MB image.
    # INVARIANT: this default is at least url4's attachment cap in base64 plus the prompt and JSON
    # envelope; 12,582,912 leaves 1,916,244 bytes for them. Lower it only with url4's cap.
    max_request_bytes: int = Field(
        default=12 * 1024 * 1024, gt=0, validation_alias="AIGW_MAX_REQUEST_BYTES"
    )

    # FEATURE (OME-1970, PR 4): the in-memory store of uploaded Case files (`core/media_store.py`),
    # the most base64 bytes it holds across every run, least recently used dropped first.
    # WHY 40,100,000, and PROVISIONAL: two of the largest files the upload route takes in one
    # run, charged as the store charges them: 2 × (20,000,000 of base64 + 1,024 per file) +
    # 1,024 for the run = 40,003,072, rounded up. (40,000,000 held one: the second largest upload
    # of a run dropped the first, review of #2067.) The real value is set with the byte budget
    # (OME-1970 PR 6) from a measurement of a Linux gateway pod's idle memory; the only number so
    # far is ~259 MiB idle on macOS, against a 512 Mi pod limit in prod.
    # INVARIANT: at least one largest file in base64 plus the store's per-file and per-run
    # overheads (refused below otherwise), or the largest legal upload could never be stored.
    blob_store_max_bytes: int = Field(
        default=40_100_000, gt=0, validation_alias="AIGW_BLOB_STORE_MAX_BYTES"
    )
    # FEATURE (OME-1970, PR 4): how long the files of one run stay usable after the run's first
    # upload. The gateway knows no run deadline, so it takes its own.
    # WHY 58,800 s (16 h + 20 min): the same number as the Engine's run capability lifetime
    # (`capability_lifetime_s=58_800`: the 16 h job deadline, `job_deadline_s=57600`, plus 20 min
    # of slack), so the files of an attached run outlive the run. An older text here said
    # "16 h + 1 h", which was a wrong sum.
    # AIDEV-NOTE (OME-2130): this is NOT a limit on the length of a run. A Candidate of a detached
    # Run runs up to 7 days (OME-2085) and meets this expiry about each 16 h 20 min: its next call
    # gets 503 `blob_unknown` before any spend, the Engine uploads the file again and repeats the
    # call, and that upload starts a new lifetime (`MediaStore.put`; pinned by
    # `test_an_expired_scope_starts_a_new_lifetime_when_its_run_uploads_again`). Owner decision
    # 2026-12-14: keep this number; do not raise it for a long run and do not take a lifetime from
    # the caller (docs/spec/2026-12-14-run-file-lifetime-detached-candidate.md).
    blob_scope_ttl_seconds: int = Field(
        default=58_800, gt=0, validation_alias="AIGW_BLOB_SCOPE_TTL_SECONDS"
    )
    # FEATURE (OME-1970, PR 4): the memory every upload being read may hold at once
    # (`core/upload_gate.py`). Each upload reserves its measured peak, 2.7 × its declared size
    # (`core/blob_limits.py`), before its body is read; one that does not fit waits briefly and
    # is then answered a retryable 503 (review of #2067: four largest uploads at once peaked at
    # 160 MB). WHY 60,000,000, and PROVISIONAL like the store: one largest upload (40,565,536)
    # beside smaller ones; with the store's 40,100,000 the upload path holds at most ~100 MB.
    # INVARIANT: at least one largest upload's reservation (refused below otherwise), or the
    # largest legal upload could never be admitted.
    blob_upload_inflight_max_bytes: int = Field(
        default=60_000_000, gt=0, validation_alias="AIGW_BLOB_UPLOAD_INFLIGHT_MAX_BYTES"
    )
    # FEATURE (OME-1970, PR 5): the most a chat or frozen-copy replay request with Case files by
    # reference may weigh once each reference becomes its `data:` URI; over it, 413
    # `request_too_large` before any cache key or digest. WHY its own setting and 30,000,000:
    # the cap follows the path (owner, 2026-11-11), and the largest request any OpenRouter host
    # answers (`core/blob_limits.py::DEFAULT_RESOLVED_REQUEST_MAX_BYTES`).
    # INVARIANT: at least `max_request_bytes` (refused below otherwise), so a reference request
    # can always carry what its inline twin can.
    blob_resolved_request_max_bytes: int = Field(
        default=DEFAULT_RESOLVED_REQUEST_MAX_BYTES,
        gt=0,
        validation_alias="AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES",
    )
    # FEATURE (OME-1970, PR 6): the dispatch byte budget (`core/dispatch_budget.py`), the most
    # resolved bytes every chat call with Case files by reference may hold at once, from before its
    # upstream slot to the end of its dispatch; a call that does not fit waits its turn. Named as
    # the upload twin above (`blob_upload_inflight_max_bytes`): both bound blob bytes in flight.
    # WHY the default: measured, see `core/blob_limits.py::DEFAULT_DISPATCH_INFLIGHT_MAX_BYTES`.
    # INVARIANT: at least `blob_resolved_request_max_bytes` (refused below otherwise), or a
    # request the route accepts could never be admitted and would only time out.
    blob_dispatch_inflight_max_bytes: int = Field(
        default=DEFAULT_DISPATCH_INFLIGHT_MAX_BYTES,
        gt=0,
        validation_alias="AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES",
    )
    # FEATURE (OME-1970, PR 6, review of #2164): the one memory total the file store, the uploads
    # in flight and the resolved calls share (`core/blob_memory.py`), in estimated bytes of memory
    # above the process at rest: the store's charged bytes, each upload's reservation and 7.7 x
    # each resolved call's size. The three settings above stay each pool's own ceiling.
    # WHY the default: measured, see `core/blob_limits.py::DEFAULT_BLOB_MEMORY_MAX_BYTES`.
    # INVARIANT: at least one call at `blob_resolved_request_max_bytes` plus its file in the store
    # (refused below otherwise), so such a call can always run once nothing else holds memory.
    blob_memory_max_bytes: int = Field(
        default=DEFAULT_BLOB_MEMORY_MAX_BYTES,
        gt=0,
        validation_alias="AIGW_BLOB_MEMORY_MAX_BYTES",
    )

    # FEATURE: OME-1307 — one frozen-copy entry (request plus response JSON) is at most this many
    # bytes. A larger one is not stored; the capture is reported as `failed` (design F3).
    # INVARIANT (OME-1756): by default the cap is the request cap plus the response headroom (14 MiB
    # with the 12 MiB request cap), so a call fits unless its response is over 2 MiB or its request
    # grows when re-serialised (the two exceptions listed at `FROZEN_COPY_RESPONSE_HEADROOM_BYTES`;
    # both still answer the caller). It is computed from the validated request cap, so raising
    # `AIGW_MAX_REQUEST_BYTES` raises it too; declared after `max_request_bytes` because the
    # factory reads that field. An explicit `AIGW_FROZEN_COPY_MAX_ENTRY_BYTES` still wins.
    frozen_copy_max_entry_bytes: int = Field(
        default_factory=lambda fields: (
            fields["max_request_bytes"] + FROZEN_COPY_RESPONSE_HEADROOM_BYTES
        ),
        gt=0,
        validation_alias="AIGW_FROZEN_COPY_MAX_ENTRY_BYTES",
    )

    # FEATURE (OME-1947): the frozen copy retention sweep. Owner decision Q22 said "no switch";
    # on 2026-12-21 the sweep was paused: it runs only when `frozen_copy_sweep_enabled` is true,
    # and the default is false (spec docs/spec/2026-12-21-frozen-copy-sweep-pause.md). The default
    # is the off value so that a deploy stops the sweep with no infra change. Interval = time
    # between two periodic runs; idle time = an open copy with no new entry for this long becomes
    # `abandoned`; budget = most entries one run deletes.
    # AIDEV-NOTE: advice, not a check (the idle time has no lower limit tied to the engine, Q18):
    # keep the idle time above the longest engine run, a detached Run's Candidate (up to 7 days,
    # OME-2085), or the sweep abandons the copy of a run that is still in progress (spec
    # prd/copy-sweep.md section 4.1). 8 days is the same as the engine run queue retention. This
    # replaces Q5 (24 hours) of the retention spec (OME-2141).
    # TODO(frozen-copy-sweep-pause): set the default back to True when the pause ends.
    frozen_copy_sweep_enabled: bool = Field(
        default=False, validation_alias="AIGW_FROZEN_COPY_SWEEP_ENABLED"
    )
    frozen_copy_sweep_interval_seconds: int = Field(
        default=3600, ge=60, validation_alias="AIGW_FROZEN_COPY_SWEEP_INTERVAL_SECONDS"
    )
    frozen_copy_open_idle_seconds: int = Field(
        default=691_200, gt=0, validation_alias="AIGW_FROZEN_COPY_OPEN_IDLE_SECONDS"
    )
    frozen_copy_sweep_max_entries: int = Field(
        default=100_000, ge=1, validation_alias="AIGW_FROZEN_COPY_SWEEP_MAX_ENTRIES"
    )

    # Admin cache-snapshot upload cap (OME-952): the COMPRESSED archive size accepted by
    # POST /v1/admin/cache/snapshots. Deliberately on the compressed bytes — that is what
    # crosses the wire and fills the spool directory — and deliberately generous: the DRACO
    # corpus is ~35 MB gzipped today and snapshots grow with the table.
    cache_upload_max_bytes: int = Field(
        default=268_435_456, gt=0, validation_alias="AIGW_CACHE_UPLOAD_MAX_BYTES"
    )

    # Weekly response-cache snapshot to Garage (OME-1021). Opt-in by default: the archive
    # lands in a blob bucket shared by every deployment's snapshots, so the posture is
    # deliberate — the chart turns it on where it deploys a bundled Garage. Storage is
    # required when enabled (refused below, fail-fast at construction).
    cache_snapshot_enabled: bool = Field(
        default=False, validation_alias="AIGW_CACHE_SNAPSHOT_ENABLED"
    )
    # The weekly UTC schedule the snapshot runs on. v1 accepts exactly this one form and
    # refuses anything else at construction — an unsupported schedule must never silently
    # become no schedule at all.
    cache_snapshot_cron: str = Field(
        default="0 5 * * 5", validation_alias="AIGW_CACHE_SNAPSHOT_CRON"
    )
    cache_snapshot_s3_endpoint_url: str | None = Field(
        default=None, validation_alias="AIGW_CACHE_SNAPSHOT_S3_ENDPOINT_URL"
    )
    # The dedicated snapshot bucket and prefix are fixed by design (spec §1): snapshots can
    # never collide with the Engine's artifact keys, so the bucket default is stable.
    cache_snapshot_s3_bucket: str = Field(
        default="screamingface-cache-snapshots",
        validation_alias="AIGW_CACHE_SNAPSHOT_S3_BUCKET",
    )
    cache_snapshot_s3_region: str = Field(
        default="garage", validation_alias="AIGW_CACHE_SNAPSHOT_S3_REGION"
    )
    cache_snapshot_s3_access_key: SecretStr | None = Field(
        default=None, validation_alias="AIGW_CACHE_SNAPSHOT_S3_ACCESS_KEY"
    )
    cache_snapshot_s3_secret_key: SecretStr | None = Field(
        default=None, validation_alias="AIGW_CACHE_SNAPSHOT_S3_SECRET_KEY"
    )
    cache_snapshot_timeout_s: float = Field(
        default=600.0, gt=0, allow_inf_nan=False, validation_alias="AIGW_CACHE_SNAPSHOT_TIMEOUT_S"
    )
    # Spool cap for one archive — protects the pod temp directory shared with the database.
    # Deliberately equal to cache_upload_max_bytes: both count the COMPRESSED archive bytes,
    # so an export that fits this cap is always restorable through the admin upload path
    # (OME-952); the validator below refuses a pair that breaks that contract.
    cache_snapshot_max_bytes: int = Field(
        default=256 * 1024 * 1024, gt=0, validation_alias="AIGW_CACHE_SNAPSHOT_MAX_BYTES"
    )

    # Bounded public-catalog discovery behind /v1/model-parameters (OME-479 §5.2,
    # §5.3). Enabled by default: the evidence it gathers can only RESTRICT what a
    # contract claims, so running without it is the more permissive state, not the
    # safer one. The shared runtime never touches the chat path, never sees a
    # credential, and degrades to the static observations when a source is
    # unreachable. The switch also covers the one credentialed per-account read
    # (Codex's model list on its refusal path, OME-1634) via configure_discovery.
    discovery_enabled: bool = Field(default=True, validation_alias="AIGW_DISCOVERY_ENABLED")
    discovery_cache_ttl_seconds: float = Field(
        default=900.0,
        gt=0,
        allow_inf_nan=False,
        validation_alias="AIGW_DISCOVERY_CACHE_TTL_SECONDS",
    )
    # How long a last-good snapshot may still be served, LABELLED STALE, after the
    # TTL expires and the source fails. Zero disables fail-soft entirely.
    discovery_cache_stale_ttl_seconds: float = Field(
        default=3600.0,
        ge=0,
        allow_inf_nan=False,
        validation_alias="AIGW_DISCOVERY_CACHE_STALE_TTL_SECONDS",
    )
    # Suppress repeated sequential dials during a source outage without delaying
    # recovery for more than a small, operator-controlled window.
    discovery_cache_failure_ttl_seconds: float = Field(
        default=5.0,
        ge=0,
        allow_inf_nan=False,
        validation_alias="AIGW_DISCOVERY_CACHE_FAILURE_TTL_SECONDS",
    )
    discovery_cache_max_entries: int = Field(
        default=512, gt=0, validation_alias="AIGW_DISCOVERY_CACHE_MAX_ENTRIES"
    )
    discovery_timeout_seconds: float = Field(
        default=3.0,
        gt=0,
        allow_inf_nan=False,
        validation_alias="AIGW_DISCOVERY_TIMEOUT_SECONDS",
    )
    discovery_max_bytes: int = Field(
        default=1_000_000, gt=0, validation_alias="AIGW_DISCOVERY_MAX_BYTES"
    )

    # FEATURE (OME-1217, OME-1453): routes whose server span is never exported — health-check
    # probes by default. Raw comma-separated, anchored regexes over ROUTE TEMPLATES; `None` (unset)
    # means the probe default `^/healthz$`, blank means exclude nothing. Parsed, never raising, by
    # `span_exclusion.SpanExclusion.from_setting`.
    # WHY not `OTEL_PYTHON_EXCLUDED_URLS`: operators set it cluster-wide with unanchored values for
    # the stock instrumentors, which against route templates would drop real routes (`/v1/models`).
    trace_excluded_routes: str | None = Field(
        default=None, validation_alias="AIGW_TRACE_EXCLUDED_ROUTES"
    )

    @model_validator(mode="after")
    def _reconcile_auth_mode(self) -> Settings:
        """Derive the mode from the legacy flag, and refuse a configuration that means both.

        An existing deployment sets only ``AIGATEWAY_AUTH_ENABLED``, so that alone must keep
        producing the behavior it always did — ``false`` there means anonymous, i.e. ``disabled``.

        The two settings disagreeing is a hard error rather than a precedence rule: silently
        preferring either one would leave an operator who wrote ``AUTH_ENABLED=false`` alongside
        ``AUTH_MODE=cloudflare_headers`` believing something about their auth posture that is false.
        """
        explicit_mode = "auth_mode" in self.model_fields_set
        if not explicit_mode:
            if not self.auth_enabled:
                self.auth_mode = "disabled"
            return self
        if not self.auth_enabled and self.auth_mode != "disabled":
            raise ValueError(
                "AIGATEWAY_AUTH_ENABLED=false conflicts with "
                f"AIGW_AUTH_MODE={self.auth_mode!r} — drop AIGATEWAY_AUTH_ENABLED and let "
                "AIGW_AUTH_MODE be the only auth setting"
            )
        return self

    @field_validator("allowed_networks", "frozen_copy_claim_networks", mode="before")
    @classmethod
    def _parse_allowed_networks(cls, value: object) -> object:
        """Parse the comma-separated CIDR list.

        `strict=True` deliberately: it rejects a value with host bits set (`192.168.0.0/8`) instead
        of widening it to the enclosing network (`192.0.0.0/8`), which would silently trust sixteen
        million addresses the operator never named.
        """
        if not isinstance(value, str):
            return value
        return tuple(
            ip_network(entry, strict=True) for part in value.split(",") if (entry := part.strip())
        )

    @field_validator("admin_emails", mode="before")
    @classmethod
    def _parse_admin_emails(cls, value: object) -> object:
        """Parse the comma-separated address list into a case-folded set.

        Lowercased to match `CloudflareIdentity.username`, which lowercases because mail domains
        are case-insensitive. An allowlist stored in a different normal form than the identity it
        is compared against would silently fail to match the first operator who typed a capital.

        Empty entries are dropped rather than kept: a trailing comma would otherwise put `""` in
        the set, which a blank header could match if one ever reached the comparison.
        """
        if not isinstance(value, str):
            return value
        return frozenset(entry.lower() for part in value.split(",") if (entry := part.strip()))

    @model_validator(mode="after")
    def _validate_blob_store_fits_one_file(self) -> Settings:
        """Refuse a file store too small to hold the largest file the upload route accepts."""
        smallest: int = (
            base64_length(MAX_BLOB_UPLOAD_BYTES) + ENTRY_OVERHEAD_BYTES + SCOPE_OVERHEAD_BYTES
        )
        if self.blob_store_max_bytes < smallest:
            raise ValueError(
                f"AIGW_BLOB_STORE_MAX_BYTES ({self.blob_store_max_bytes}) is below {smallest}, the "
                f"base64 size of the largest upload ({MAX_BLOB_UPLOAD_BYTES} bytes) plus the "
                "store's per-file and per-run overheads; the store could never hold such a file"
            )
        return self

    @model_validator(mode="after")
    def _validate_blob_upload_inflight_fits_one_upload(self) -> Settings:
        """Refuse an in-flight budget too small to admit the largest upload's reservation."""
        smallest: int = upload_reservation_bytes(MAX_BLOB_UPLOAD_BYTES)
        if self.blob_upload_inflight_max_bytes < smallest:
            raise ValueError(
                f"AIGW_BLOB_UPLOAD_INFLIGHT_MAX_BYTES ({self.blob_upload_inflight_max_bytes}) is "
                f"below {smallest}, the memory one upload of the largest file "
                f"({MAX_BLOB_UPLOAD_BYTES} bytes) reserves while it is read; such an upload could "
                "never be admitted"
            )
        return self

    @model_validator(mode="after")
    def _validate_resolved_request_cap_fits_an_inline_body(self) -> Settings:
        """Refuse a reference request cap below the inline body cap."""
        if self.blob_resolved_request_max_bytes < self.max_request_bytes:
            raise ValueError(
                f"AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES ({self.blob_resolved_request_max_bytes}) "
                f"is below AIGW_MAX_REQUEST_BYTES ({self.max_request_bytes}); a request with its "
                "Case files by reference must be able to carry at least what an inline one can"
            )
        return self

    @model_validator(mode="after")
    def _validate_dispatch_budget_fits_one_resolved_request(self) -> Settings:
        """Refuse a dispatch byte budget too small for one request at the resolved-size cap.

        WHY only a value the environment set (OME-2004, PR 3): an unset budget is sized at startup
        (`main._with_sized_blob_memory`), which runs this same check on the sized value. Checking
        the default here would refuse a raised cap on a value the operator never set.
        """
        if "blob_dispatch_inflight_max_bytes" not in self.model_fields_set:
            return self
        if self.blob_dispatch_inflight_max_bytes < self.blob_resolved_request_max_bytes:
            raise ValueError(
                f"AIGW_BLOB_DISPATCH_INFLIGHT_MAX_BYTES ({self.blob_dispatch_inflight_max_bytes}) "
                f"is below AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES "
                f"({self.blob_resolved_request_max_bytes}); a request the chat route accepts with "
                "its Case files by reference could never be admitted to dispatch"
            )
        return self

    @model_validator(mode="after")
    def _validate_memory_total_fits_one_resolved_request(self) -> Settings:
        """Refuse a memory total too small for one call at the resolved-size cap and its file.

        e.g. cap 30,000,000 → 231,000,000 for the call (7.7 x) + 30,000,000 + 1,024 + 1,024 for its
        file as the store charges it = 261,002,048; the default 262,000,000 passes.
        WHY only a value the environment set (OME-2004, PR 3): an unset total is sized at startup
        (`main._with_sized_blob_memory`), which runs this same check on the sized value.
        """
        if "blob_memory_max_bytes" not in self.model_fields_set:
            return self
        cap: int = self.blob_resolved_request_max_bytes
        smallest: int = smallest_blob_memory_total(cap)
        if self.blob_memory_max_bytes < smallest:
            raise ValueError(
                f"AIGW_BLOB_MEMORY_MAX_BYTES ({self.blob_memory_max_bytes}) is below {smallest}, "
                f"the memory of one call at AIGW_BLOB_RESOLVED_REQUEST_MAX_BYTES ({cap}) with its "
                "file stored; such a call could never be admitted to dispatch"
            )
        return self

    @model_validator(mode="after")
    def _validate_request_cache_ttls(self) -> Settings:
        if self.request_cache_default_ttl_seconds > self.request_cache_max_ttl_seconds:
            raise ValueError("request cache default TTL must not exceed the max TTL")
        return self

    @field_validator("jwt_secret", "provisioning_token")
    @classmethod
    def _validate_secret_length(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return value
        if len(value.get_secret_value()) < 32:
            raise ValueError("secret must be at least 32 characters")
        return value

    @field_validator("admin_password")
    @classmethod
    def _validate_admin_password(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return value
        size = len(value.get_secret_value().encode("utf-8"))
        if not 8 <= size <= 72:
            raise ValueError("password must be 8-72 UTF-8 bytes")
        return value

    @field_validator("public_url")
    @classmethod
    def _validate_public_url(cls, value: str | None) -> str | None:
        if value is None:
            return value
        normalized = value.strip().rstrip("/")
        if not normalized:
            return None
        parsed = urlsplit(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("public_url must be an absolute http(s) URL")
        if parsed.query or parsed.fragment:
            raise ValueError("public_url must not include query or fragment")
        return normalized

    @field_validator("secret_provider")
    @classmethod
    def _validate_secret_provider(cls, value: str) -> str:
        normalized = value.lower()
        if normalized not in {"local", "kms"}:
            raise ValueError("AIGATEWAY_SECRET_PROVIDER must be 'local' or 'kms'")
        return normalized

    @field_validator("secret_key", mode="before")
    @classmethod
    def _empty_secret_key_is_unset(cls, value: object) -> object:
        """Exactly ``""`` means "no key", because that is what an empty env var means.

        INVARIANT: only the empty string. A blank-but-nonempty value like ``" "`` is a WRONG key,
        not an absent one, and must keep reaching ``secrets.master_key._decode_key`` and crashing
        there at startup. Hence no ``.strip()`` — stripping would silently downgrade a misconfigured
        deployment into the auto-generated-key posture while looking helpful — and no rejecting
        validator, because a raise here would let Pydantic capture the value in
        ``ValidationError(input_value=…)`` and leak it into startup logs (SF-221 review #5).
        """
        return None if value == "" else value

    @model_validator(mode="after")
    def _validate_cache_snapshot(self) -> Settings:
        """Refuse an unsupported schedule, and refuse an enabled snapshot without storage.

        Both fail at construction, which is the startup path (``create_app`` builds
        ``Settings``): an enabled-but-unconfigured snapshot must never boot into a feature
        that silently does nothing every Friday, and an unknown cron must never become no
        schedule at all.
        """
        cron = self.cache_snapshot_cron.strip()
        if cron != "0 5 * * 5":
            raise ValueError(
                "AIGW_CACHE_SNAPSHOT_CRON must be '0 5 * * 5' (every Friday 05:00 UTC); "
                f"got {cron!r}"
            )
        if not self.cache_snapshot_enabled:
            return self
        missing: list[str] = []
        if not (self.cache_snapshot_s3_endpoint_url or "").strip():
            missing.append("AIGW_CACHE_SNAPSHOT_S3_ENDPOINT_URL")
        if (
            self.cache_snapshot_s3_access_key is None
            or not (self.cache_snapshot_s3_access_key.get_secret_value() or "").strip()
        ):
            missing.append("AIGW_CACHE_SNAPSHOT_S3_ACCESS_KEY")
        if (
            self.cache_snapshot_s3_secret_key is None
            or not (self.cache_snapshot_s3_secret_key.get_secret_value() or "").strip()
        ):
            missing.append("AIGW_CACHE_SNAPSHOT_S3_SECRET_KEY")
        if missing:
            raise ValueError(
                "cache snapshot export is enabled but its storage is not configured: "
                + ", ".join(missing)
                + " — set the keys or disable AIGW_CACHE_SNAPSHOT_ENABLED"
            )
        # The exporter speaks Postgres COPY on its own connection; every other scheme
        # (notably the sqlite:// default when AIGATEWAY_DATABASE_URL is unset) would boot
        # "scheduler armed" and then fail the same deterministic error every Friday —
        # refused here instead, where the rest of the feature's misconfiguration surfaces.
        # The DSN itself is never echoed: it carries credentials.
        dsn = self.database_url.get_secret_value()
        scheme = dsn.split("://", 1)[0].lower() if "://" in dsn else ""
        if scheme not in {"postgres", "postgresql"}:
            raise ValueError(
                "cache snapshot export is enabled but the database is not PostgreSQL: the "
                "export speaks Postgres COPY, so AIGATEWAY_DATABASE_URL must be a "
                "postgres:// DSN (unset, it defaults to sqlite:// — arm-then-fail-every-"
                "Friday); disable AIGW_CACHE_SNAPSHOT_ENABLED or point at PostgreSQL"
            )
        if self.cache_snapshot_max_bytes > self.cache_upload_max_bytes:
            # The restore contract (OME-952): the admin upload path refuses archives above
            # cache_upload_max_bytes, and both caps count the same compressed artifact — so
            # an export cap above the upload cap can publish a snapshot this deployment can
            # never restore. Refused here, at construction, rather than discovered at the
            # first restore attempt.
            raise ValueError(
                f"AIGW_CACHE_SNAPSHOT_MAX_BYTES ({self.cache_snapshot_max_bytes}) exceeds "
                f"AIGW_CACHE_UPLOAD_MAX_BYTES ({self.cache_upload_max_bytes}) — a published "
                "snapshot must stay restorable through the admin upload path; raise both "
                "together or lower the export cap"
            )
        return self
