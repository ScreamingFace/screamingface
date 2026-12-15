"""The Engine's declared world — ``url4.toml``, read once at startup.

Both the control plane and Runner consume this module. Discovery must project onto the exact
configuration the Runner executes; a second partial TOML reader would let the two disagree.

Endpoints are DECLARED, never discovered. A route path is exactly
``"/" + gateway_id``: no renaming and no synthesized aliases. Gateway ids are unique by
construction (they are aigateway's own registry keys), so route uniqueness is inherited
rather than re-derived.

WHY declared: the aliasing this replaces derived a bare name via ``split("/", 1)[-1]``, which
turned ``openrouter/openai/gpt-5.5`` into ``/openai/gpt-5.5`` (reads as the OpenAI API, bills
OpenRouter) and ``openrouter/anthropic/claude-opus-4.8`` into ``/anthropic/claude-opus-4.8``.
Aliases were also collision-dependent, so adding a model elsewhere in the catalog could
silently REMOVE an alias an expression depended on.

The file format mirrors ``url4 serve``'s (``url4.cli._serve``), one way stricter: a model id here
must also be renderable as a URL4 expression path (see ``models.registry.ROUTE_ID_RE``).

The MODEL LIST itself lives in
:data:`screamingface_engine.world.models.builtins.BUILTIN_MODEL_WORLD`, seeded from every
aigateway provider plugin (OME-859). This module merges that world with the optional,
additive ``[[aigateway.models]]`` array, so one function still produces the single
world both halves consume.

``[data]``, ``[holdings]`` and ``[identities]`` are parsed here (F3, prd/02) and delegated to
url4's own resolvers, so provider semantics have exactly one owner. ``[commands]`` stays reserved:
its argv templates are exec mounts and a mount call has no sandbox for them, so declaring one is
a loud error — a config that looks like it works must not silently serve nothing. A
``command``-backed provider is refused in EVERY read-side section for the same reason (R12):
url4 runs a subprocess for it wherever it is declared, so ``[data]``, ``[holdings]`` and
``[identities]`` all reject it at load rather than expose the exec surface to mount calls.

# AIDEV-NOTE: delegation to url4's `_config` resolvers replaces the old duplication of
# `_serve.py`'s parsing (F3). The provider rules — value/file/command, the `default` shelf, the
# exact-then-default collection fallback — are url4's product contract, and a second parser here
# would let the engine and `url4 serve` disagree about the same file with no test able to see it.
"""

from __future__ import annotations

import hashlib
import json
import tomllib
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from ipaddress import ip_address
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import SplitResult, urlsplit

from screamingface_engine import job_env
from screamingface_engine.world.models.builtins import BUILTIN_MODEL_WORLD
from screamingface_engine.world.models.registry import (
    LOCAL_MODEL_PROVIDERS,
    ROUTE_ID_RE,
    ModelRegistry,
    decode_route_id,
    encode_route_id,
    is_route_legal,
)

# F3 (prd/02): the read-side section vocabularies are url4's, taken verbatim from its own serve
# config rather than re-declared. The `default`-shelf normalisation, the value/file/command
# provider rules, and the exact-then-default collection fallback are all owned there, so the
# engine cannot drift from what `url4 serve` would do with the same file. The private names are a
# deliberate cross-module reach, the same one url4's own `render.py`/`server.py` make, for the
# same reason: re-declaring them would let the two disagree.
from url4.cli._config import (
    ConfigError as Url4ConfigError,
)
from url4.cli._config import (
    ProviderSpec,
    _toml_data_map,
    _toml_identity_map,
    _toml_shelf_map,
)

if TYPE_CHECKING:
    from screamingface_engine.world.routing_config import RoutingProfile

DEFAULT_CONFIG_PATH = "/etc/url4/url4.toml"

"""Where the declared world lives unless :data:`job_env.RUNNER_CONFIG` overrides it. Image-level
wiring: the App never writes that variable — the file is baked into the image."""

DEFAULT_WEB_TOOL_MAX_ITERATIONS = 5

# WHY Engine names, not the SDK's SYFTHUB_URL/SYFTHUB_TOKEN: an ambient SDK variable must never
# configure the `/syfthub` route (spec D5). The Hub token is never read from the environment here.
# The names live in `job_env.DEPLOY_TIME` (the chart renders them, plan PD18).
DEFAULT_SYFTHUB_URL = "https://syfthub.openmined.org"
# WHY (F4): httpx drops a scheme's default port from a request URL, so an origin compared
# with a request origin must drop it too.
_DEFAULT_PORT_SUFFIX = {"http": ":80", "https": ":443"}

_AIGATEWAY_KEYS = frozenset(
    {
        "base_url",
        "default_route",
        "models",
        "allow_outbound",
        "timeout_s",
        "queue_timeout_s",
        "web_tool_max_iterations",
        "blob_refs",
    }
)
_MODEL_KEYS = frozenset({"id", "web_search", "public_schema"})
# F3 (prd/02): `[commands]` is the ONE section still reserved. `[data]`, `[holdings]` and
# `[identities]` are now parsed (see `_parse_read_side`), so they are top-level keys, not reserved
# names — a declaration under one of them reaches url4's resolvers rather than a blanket error.
_RESERVED_TABLES = frozenset({"commands"})
_READ_SIDE_TABLES = frozenset({"data", "holdings", "identities"})
_TOP_LEVEL_KEYS = frozenset({"aigateway", "routing"} | _READ_SIDE_TABLES)


class WorldConfigError(ValueError):
    """The Runner's configuration is unusable — raised at startup, before any run."""


WEB_SEARCH_NATIVE_PROVIDERS = frozenset({"openrouter"})
"""Providers whose aigateway plugin carries a native web-search envelope.

A route served by one of these delegates retrieval to the provider; every other searching
route runs the Tavily tool loop here instead.

WHY only `openrouter`: `web_search` is declared by exactly one aigateway plugin
(`plugins/openrouter_provider/parameters.py`). The other plugins register bespoke
`custom_llm_provider` handlers — `codex` (OpenAI Codex OAuth), `gemini-cli` (Google Code
Assist), `antigravity`, and aigateway's own `anthropic` — rather than litellm's stock vendor
routes, so litellm's `web_search_options` is not reachable through them and a request
carrying an undeclared parameter is refused by the parameter contract.

AIDEV-NOTE: adding an entry here is NOT sufficient on its own. The provider's aigateway
plugin must first declare the parameter, build the envelope from one pure function shared by
the dispatch path and the cache-key projection, key the fields, and bump the cache adapter
revision (OME-777 invariant I1). This set is the LAST step of that work, not the first.
"""


_UNPREFIXED_PROVIDER = "anthropic"


def provider_of(model_id: str) -> str:
    """The provider that serves a route: the segment before the first `/`.

    WHY the segment and not a substring of the whole id: `openrouter/anthropic/claude-opus-4.8`
    is an OpenRouter route and must take OpenRouter's envelope. A substring test hands it to
    any future `anthropic` entry and silently sends it down the wrong provider's mechanism.

    INVARIANT: an id with no `/` is Anthropic's — aigateway's catalog leaves exactly that one
    provider unprefixed (`claude-haiku-4-5`), the `anthropic/` prefix appearing only in
    litellm_params.

    AIDEV-NOTE (OME-859): that INVARIANT is DOUBTFUL and the fallback looks unreachable. Every
    id `models/builtins.py` declares carries its provider prefix, because
    `models.registry.canonical_id` mirrors aigateway's `canonical_model_id`, which has NO
    per-provider exemption — the served id IS `anthropic/claude-haiku-4-5`, and believing
    otherwise is exactly what OME-795 was. The fallback is kept here only because
    `test_web_search_routing.py` pins it; removing it is a separate unit, not this one's
    business. If you touch this, settle the question rather than re-deriving the belief.
    """
    prefix, separator, _ = model_id.partition("/")
    return prefix if separator else _UNPREFIXED_PROVIDER


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """One declared route: the gateway id, plus whether it may search the web.

    A route is addressed as a table rather than a bare id so capabilities are declared WHERE
    the route is, not in a parallel list that can silently disagree with it.

    WHY only THAT it searches, never HOW: which mechanism a model can carry is a property of
    its provider, not a choice an operator should have to encode per route. Declaring the
    mechanism made the operator the keeper of that knowledge and let a route claim one its
    provider could not serve. The mechanism is therefore derived, and this file states intent.

    WHY the default is True: a deployment that supplies a Tavily key wants retrieval. The
    previous per-route opt-in meant a route stayed silently non-searching until somebody
    remembered to declare it. A route that must not search says so with `web_search = false`.

    FEATURE (OME-1770): `public_schema = false` keeps an executable route off every surface the
    Engine shares with all callers (`world.publication`). The default is today's behavior, and
    privacy is never inferred from the id: a configured-endpoint route says so explicitly.
    """

    id: str
    web_search: bool = True
    public_schema: bool = True

    @property
    def uses_native_web_search(self) -> bool:
        """The provider performs the search; the Runner only sets `web_search` on the body."""
        return self.web_search and provider_of(self.id) in WEB_SEARCH_NATIVE_PROVIDERS

    @property
    def uses_web_tools(self) -> bool:
        """The Runner performs the search itself, through the Tavily tool loop.

        INVARIANT: this and `uses_native_web_search` are mutually exclusive, and their
        disjunction is `web_search` — a searching route has exactly one mechanism.
        """
        return self.web_search and not self.uses_native_web_search


@dataclass(frozen=True, slots=True)
class SyftHubSettings:
    """The `/syfthub` route's two settings: the Hub origin and the one permitted Space origin."""

    hub_url: str = DEFAULT_SYFTHUB_URL
    space_url: str | None = None

    @property
    def credential_key(self) -> str:
        """The `source_credentials` key of the Hub: its host in lower case, with a port that is not
        the scheme's default (PD7)."""
        parts = urlsplit(self.hub_url)
        return _origin_netloc(parts.scheme.lower(), parts.netloc)

    def credential(self, credentials: Mapping[str, str]) -> str | None:
        """The caller's token for the Hub in ``credentials`` (`{host: token}`), or None.

        WHY not a plain lookup of `credential_key`: a caller can write the host with the default
        port of the Hub scheme (`hub.example.org:443`). That is the same Hub. Only the Engine
        knows the scheme, so the Engine removes that port here.
        """
        scheme = urlsplit(self.hub_url).scheme.lower()
        key = self.credential_key
        for host, token in credentials.items():
            if _origin_netloc(scheme, host) == key:
                return token
        return None


def url_origin(url: str) -> str:
    """``scheme://host[:port]`` in lower case, without the scheme's default port: the one origin
    form the route compares."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    return f"{scheme}://{_origin_netloc(scheme, parts.netloc)}"


def _origin_netloc(scheme: str, netloc: str) -> str:
    """The lower-case ``host[:port]``, without the scheme's default port.

    WHY a suffix test and not ``urlsplit(...).port``: ``.port`` raises ValueError on a bad port,
    and this also reads a ``space_url`` that the Hub sends.
    """
    lowered = netloc.lower()
    suffix = _DEFAULT_PORT_SUFFIX.get(scheme)
    return lowered.removesuffix(suffix) if suffix else lowered


def syfthub_settings(env: Mapping[str, str]) -> SyftHubSettings:
    """Read the two settings from ``env``. A blank value is absence.

    Raises:
        WorldConfigError: a value that is not an origin, or an http origin that is neither a
            loopback host nor a local-runtime run (spec D7).
    """
    hub = _syfthub_origin(env, job_env.SYFTHUB_URL)
    space = _syfthub_origin(env, job_env.SYFTHUB_SPACE_URL)
    if hub is None:
        return SyftHubSettings(space_url=space)
    return SyftHubSettings(hub_url=hub, space_url=space)


def _syfthub_origin(env: Mapping[str, str], name: str) -> str | None:
    raw = (env.get(name) or "").strip()
    if not raw:
        return None
    parts = urlsplit(raw)
    is_origin = (
        parts.scheme in ("http", "https")
        and bool(parts.hostname)
        and parts.username is None
        and parts.password is None
        and parts.path in ("", "/")
        and not parts.query
        and not parts.fragment
    )
    if not is_origin or not _is_callable_netloc(parts):
        raise WorldConfigError(f"{name} must be an origin such as https://host, got {raw!r}")
    # WHY https: the token goes to the Hub, so plain http is allowed only where nothing crosses a
    # network (spec D7).
    # INVARIANT (WRM-4): the local-runtime marker is a per-run key, and the hosted warm phase
    # loads this world before its run is known. So the marker is read LAST, only for a plain-http
    # origin that is not loopback. A valid hosted world never reads it; a hosted App never writes
    # it, so for such an origin the result is the same configuration error either way.
    if (
        parts.scheme == "http"
        and not _is_loopback_host(parts.hostname or "")
        and not job_env.local_runtime_from_env(env)
    ):
        raise WorldConfigError(
            f"{name} must use https; http is accepted only for a loopback host or a local run, "
            f"got {raw!r}"
        )
    return raw.rstrip("/")


def _is_callable_netloc(parts: SplitResult) -> bool:
    """False for a port that is not a port number, or a host with a letter that is not ASCII.

    WHY at load: httpx refuses such a URL only when the route makes its first call, and the
    operator would then see the cause only in run errors.
    """
    try:
        parts.port  # noqa: B018 - the read raises ValueError for a bad port
    except ValueError:
        return False
    return (parts.hostname or "").isascii()


def _is_loopback_host(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True, slots=True)
class AigatewaySection:
    """One declared aigateway world: which routes exist, and how to reach them."""

    base_url: str
    default_model: str
    models: tuple[ModelSpec, ...]
    allow_outbound: bool = True
    timeout_s: float = 60.0
    queue_timeout_s: float | None = None
    web_tool_max_iterations: int = DEFAULT_WEB_TOOL_MAX_ITERATIONS
    # FEATURE (OME-1970 PR 7): send Case files by blob reference (`world/case_file_refs.py`).
    # WHY on by default (owner, 2 Dec 2026): the Engine chart has rendered
    # `AIGATEWAY_BLOB_REFS=true` since PR 9 (#2212), so every pod already sends references; a run
    # with no env var and no `blob_refs` key (`serve --local`, the local stack, a notebook) now does
    # too, instead of refusing a Case over the inline cap (12,320,768 bytes) at run admission.
    # Safe for an older gateway: if a run's first upload finds no upload route, that run sends
    # inline (`world/case_file_refs.py`). A reference request keeps today's cache key (OME-1970
    # decision 2), so no cached answer or pinned copy is lost. `blob_refs = false` (or
    # `AIGATEWAY_BLOB_REFS=false`) still sends today's inline bytes.
    blob_refs: bool = True
    # FEATURE (SyftHub route, plan PD2): the `/syfthub` settings. They come only from the
    # environment (no url4.toml key, spec D12), read in `_apply_env`.
    syfthub: SyftHubSettings = field(default_factory=SyftHubSettings)


@dataclass(frozen=True, slots=True)
class WorldConfig:
    """The whole declared world. ``aigateway is None`` is a legitimate tokenless world.

    ``data``/``holdings``/``identities`` are url4's own read-side registries, delegated verbatim
    (F3, prd/02). They are THIN wrappers: the engine keeps no provider semantics of its own, so a
    value/file/command decision is made in exactly one place (url4.cli._config) for both the node
    tier and a bare `url4 serve` node.

    ``routing`` holds the `[routing.profiles.<id>]` tables (OME-1822), parsed by
    `world.routing_config` against this world's own routes.
    """

    aigateway: AigatewaySection | None = None
    routing: Mapping[str, RoutingProfile] = field(default_factory=dict)
    data: Mapping[str, ProviderSpec] = field(default_factory=dict)
    holdings: Mapping[str | None, ProviderSpec] = field(default_factory=dict)
    identities: Mapping[str, Mapping[str | None, ProviderSpec]] = field(default_factory=dict)


def routes_for(models: Sequence[ModelSpec]) -> dict[str, ModelSpec]:
    """Map each route path — ``"/" + id``, 1:1, no aliases — to the spec that declared it.

    The VALUE is the whole spec, not the bare id: the endpoint that serves a route needs the
    capability declared alongside it (`web_search`), and resolving it from the same lookup
    that resolves the id is what keeps a route and its capability from being fetched through
    two different paths that can disagree.
    """
    return {"/" + model.id: model for model in models}


def declared_model_ids(
    env: Mapping[str, str], *, registry: ModelRegistry = BUILTIN_MODEL_WORLD
) -> frozenset[str]:
    """Return the REAL gateway ids from the same fully validated world the Runner consumes.

    WHY decoded: this is what discovery compares against aigateway's own `GET /v1/models`
    response, whose `id` field is always the real (colon-bearing) id — `section.models[*].id`
    is the url4-ROUTE form (OME-873), and the two would never match for the 29 otherwise.
    """

    return real_model_ids(load_config(env, registry=registry))


def real_model_ids(world: WorldConfig) -> frozenset[str]:
    """:func:`declared_model_ids` for a world already read, so a caller holding one read of the
    file never needs a second (OME-1770 review)."""
    section = world.aigateway
    if section is None:
        return frozenset()
    return frozenset(decode_route_id(model.id) for model in section.models)


def config_path(env: Mapping[str, str]) -> Path:
    """Where the declared world lives: ``env``'s override, or :data:`DEFAULT_CONFIG_PATH`.

    THE one place this is computed — both `load_config` and :func:`config_file_digest` read
    the same file through it, so a digest and the world it describes can never be taken from
    two different paths.
    """
    return Path(env.get(job_env.RUNNER_CONFIG, DEFAULT_CONFIG_PATH))


def config_file_digest(env: Mapping[str, str]) -> str | None:
    """sha256 of the declared-world file, or ``None`` when it cannot be read.

    Both tiers report it on ``/healthz`` (erd.md §2, contracts.md C2) so a rolling deploy where
    the App and the node briefly read different configs is visible (R11).

    WHY the FILE bytes and not the resolved object: both tiers read the same file from the same
    image, so the file hash is the one value they can compare without agreeing on a serialization.
    """
    try:
        return hashlib.sha256(config_path(env).read_bytes()).hexdigest()
    except OSError:
        return None


@dataclass(frozen=True)
class WorldFile:
    """One read of the declared-world file: the validated world and the sha256 of those bytes."""

    config: WorldConfig
    digest: str


def read_world_file(
    env: Mapping[str, str],
    *,
    registry: ModelRegistry = BUILTIN_MODEL_WORLD,
    include_extra_models: bool = False,
) -> WorldFile:
    """Read and validate the declared world ONCE, and digest the same bytes.

    WHY one read (OME-1770 review): a mounted file can change between two reads, since the
    kubelet live-updates a projected ConfigMap or Secret, so a world and a digest taken from two
    reads can describe two different files. The App reads the file through here once, and its
    catalog, private set, mounts and `/healthz` digest all come from that one read.
    """
    path = config_path(env)
    try:
        data = path.read_bytes()
        # `tomllib.load` decodes the same way, so a non-UTF-8 file fails exactly as it did.
        raw = tomllib.loads(data.decode())
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise WorldConfigError(f"cannot read world config {str(path)!r}: {exc}") from exc
    config = parse_config(raw, env, registry=registry, include_extra_models=include_extra_models)
    return WorldFile(config=config, digest=hashlib.sha256(data).hexdigest())


def load_config(
    env: Mapping[str, str],
    *,
    registry: ModelRegistry = BUILTIN_MODEL_WORLD,
    include_extra_models: bool = False,
) -> WorldConfig:
    """Read and validate the declared world from ``env``'s config path."""
    return read_world_file(env, registry=registry, include_extra_models=include_extra_models).config


def parse_config(
    raw: Mapping[str, object],
    env: Mapping[str, str],
    *,
    registry: ModelRegistry = BUILTIN_MODEL_WORLD,
    include_extra_models: bool = False,
) -> WorldConfig:
    """Validate a parsed TOML mapping into a :class:`WorldConfig`. Fail-fast.

    INVARIANT: ``registry`` is the base world and the TOML array layers on top of it. Both the
    App and the Runner call through here, so their views of the world cannot diverge — the
    property that lets discovery promise exactly what execution accepts.

    ``include_extra_models`` (review F3): ``URL4_CLOUD_EXTRA_MODELS`` is a JOB-scoped
    key the App writes onto each scheduled run — only the Runner-boot path opts in.
    Default-off means the App's own parse (``declared_model_ids``) physically cannot
    absorb an ambient value: a leftover key can neither 503 discovery nor smuggle
    un-admitted ids into the declared projection.
    """
    # WHY imported here: `routing_config` builds on this module's section type and error, so a
    # module-level import would be circular.
    from screamingface_engine.world.routing_config import parse_routing

    _reject_unsupported_tables(raw)
    data, holdings, identities = _parse_read_side(raw)
    table = raw.get("aigateway")
    if table is not None and not isinstance(table, Mapping):
        raise WorldConfigError(f"[aigateway] must be a table, got {table!r}")
    section = (
        None
        if table is None
        else _parse_aigateway(table, env, registry, include_extra_models=include_extra_models)
    )
    return WorldConfig(
        aigateway=section,
        routing=parse_routing(raw.get("routing"), section),
        data=data,
        holdings=holdings,
        identities=identities,
    )


def _parse_read_side(
    raw: Mapping[str, object],
) -> tuple[
    dict[str, ProviderSpec],
    dict[str | None, ProviderSpec],
    dict[str, dict[str | None, ProviderSpec]],
]:
    """Parse `[data]`/`[holdings]`/`[identities]` through url4's own resolvers (F3).

    WHY delegate rather than re-implement: the provider kinds and the ``default``-shelf rule are
    url4's product contract; a second parser here would let the engine and `url4 serve` disagree
    about the same file with no test able to see it. url4 raises `ConfigError`, so it is translated
    to the engine's `WorldConfigError` at this boundary — callers catch one type.
    """
    try:
        data = _toml_data_map(raw.get("data"))
        holdings = _toml_shelf_map(raw.get("holdings"), "holdings")
        identities = _toml_identity_map(raw.get("identities"))
    except Url4ConfigError as exc:
        raise WorldConfigError(f"invalid world config: {exc}") from exc
    _reject_disallowed_read_side_providers(data, holdings, identities)
    _reject_data_under_eval_path(data)
    return data, holdings, identities


ALLOWED_PROVIDER_KINDS = ("value", "file")
"""The only read-side provider kinds a served world may register (FX-53).

WHY an allowlist and not a ``command`` denylist: a denylist admits any kind url4 adds later BY
DEFAULT, while an allowlist admits nothing a mount call cannot serve un-sandboxed until this
tuple says so. ``command`` is today's only excluded kind — url4's ``_provide`` runs
``asyncio.create_subprocess_exec`` for it regardless of the mount kind (``cli/_serve.py``), the
same unsandboxed exec surface ``[commands]`` is rejected for — but a future provider kind is
refused by the same rule with no code change needed here. Both the check
(:func:`_reject_disallowed_read_side_providers`) and its error message read this ONE tuple, so
they cannot drift apart.
"""


def _provider_kind(spec: ProviderSpec) -> str:
    """The source kind ``spec`` declares, or ``"unknown"`` when it declares none.

    url4's ``_as_provider`` (``url4.cli._config``) always sets exactly one source, so
    ``"unknown"`` is unreachable from a parsed file today. WHY it exists anyway (B3 review R5): a
    spec with no source is refused under its own name, never mislabelled as an exec mount.
    """
    declared = {"value": spec.value, "file": spec.file, "command": spec.command}
    return next((kind for kind, source in declared.items() if source is not None), "unknown")


def _reject_disallowed_read_side_providers(
    data: Mapping[str, ProviderSpec],
    holdings: Mapping[str | None, ProviderSpec],
    identities: Mapping[str, Mapping[str | None, ProviderSpec]],
) -> None:
    """Refuse a read-side provider whose kind is not in :data:`ALLOWED_PROVIDER_KINDS` (FX-53).

    WHY reject rather than skip: a skipped mount becomes a production 404 with no explanation,
    while this names each offending declaration, and its kind, so the operator fixes it.

    WHY every read-side section and not just ``[data]``: D2's table restricts only ``[data]``,
    but a disallowed provider is an exec surface wherever it is declared, so a
    ``[holdings]``/``[identities]`` command is the same unsandboxed subprocess on the same
    network-reachable mount surface that F3 rejects for ``[commands]``. R12 (test-plan §2) names a
    command-backed provider explicitly; resolving the spec inconsistency in R12's direction is
    what keeps its mitigation true.
    """
    offenders = sorted(
        (label, kind)
        for label, spec in _read_side_providers(data, holdings, identities)
        if (kind := _provider_kind(spec)) not in ALLOWED_PROVIDER_KINDS
    )
    if not offenders:
        return
    named = [f"{label} ({kind!r})" for label, kind in offenders]
    allowed = " or ".join(repr(kind) for kind in ALLOWED_PROVIDER_KINDS)
    message = (
        f"{named} do not use an allowed provider kind — only {allowed} providers may be "
        "declared in a served world"
    )
    # item 7 (B6 review): the exec-mount sentence is true of a `command` offender, not of an
    # `unknown` one (no source declared at all) — appending it unconditionally mislabelled an
    # `unknown` offender as an exec mount, contradicting `_provider_kind`'s own contract that a
    # sourceless spec is refused under its own name, never as a command.
    if any(kind == "command" for _label, kind in offenders):
        message += "; a command-backed provider is an exec mount with no sandbox"
    raise WorldConfigError(message)


DEFAULT_EVAL_PATH = "/v1"
"""The engine's node eval path — never overridden (D3: every ``Url4Node`` the engine builds keeps
url4's own default).

WHY one engine constant and not url4's: url4 publishes no constant for it — the default is a
literal in ``Url4Node.__init__`` and in ``url4.cli._config.ServeConfig``. The config check and
``world.serving`` both read THIS name, so the engine states the value once, and
``tests/unit/test_world_mount_guard.py`` pins it equal to ``Url4Node``'s default."""


def _reject_data_under_eval_path(data: Mapping[str, ProviderSpec]) -> None:
    """Reject a ``[data]`` route under the eval path's self-holdings qualifier namespace (FX-52).

    WHY: mirrors url4's own pre-bind rule, ``url4.cli._config.ServeConfig.validate`` —
    ``{eval_path}/…`` is reserved for self-holdings qualifiers (spec §5.6.3.1;
    ``GET /v1/science?q=(@)!'…'`` scopes ``@`` to the "science" shelf), and endpoints match
    first in dispatch, so a data route there would shadow every qualifier below it. That
    ``validate()`` cannot be called directly here: it requires a fully assembled
    ``ServeConfig`` (non-empty ``commands`` among other fields), which the engine's
    ``[data]``-only declarations never have — so the one relevant rule is replicated, not
    reused.
    """
    prefix = f"{DEFAULT_EVAL_PATH}/"
    shadowed = sorted(path for path in data if path.startswith(prefix))
    if not shadowed:
        return
    raise WorldConfigError(
        f"[data] routes {shadowed} live under the eval path {DEFAULT_EVAL_PATH!r}, which is "
        "reserved for self-holdings qualifiers (@ collections) — mount them elsewhere"
    )


def _read_side_providers(
    data: Mapping[str, ProviderSpec],
    holdings: Mapping[str | None, ProviderSpec],
    identities: Mapping[str, Mapping[str | None, ProviderSpec]],
) -> Iterator[tuple[str, ProviderSpec]]:
    """Every declared read-side provider as ``(label, spec)``, label naming section and shelf.

    The label is what the rejection error reports, so an operator sees ``[holdings] 'secret'``
    rather than a bare provider kind they cannot locate in the file.
    """
    for path, spec in data.items():
        yield f"[data] {path!r}", spec
    for collection, spec in holdings.items():
        yield f"[holdings] {shelf_label(collection)}", spec
    for name, shelves in identities.items():
        for collection, spec in shelves.items():
            yield f"[identities.{name}] {shelf_label(collection)}", spec


def shelf_label(collection: str | None) -> str:
    """One label for a holdings/identity collection — the default shelf, or a named one.

    FX-55: the ONE shelf-label helper. ``world.factory`` imports this rather than keeping its
    own copy, so a shelf's log line and its config-error label can never say it differently.
    """
    return "default" if collection is None else repr(collection)


def _reject_unsupported_tables(raw: Mapping[str, object]) -> None:
    declared = set(map(str, raw))
    reserved = sorted(declared & _RESERVED_TABLES)
    if reserved:
        raise WorldConfigError(
            f"{reserved} is not supported — read-side mounts are declared with [data], [holdings] "
            "and [identities]; [commands] registers argv templates as exec mounts, which is "
            "deferred deliberately (not forgotten) until a sandboxed tier can run them"
        )
    unknown = sorted(declared - _TOP_LEVEL_KEYS - _RESERVED_TABLES)
    if unknown:
        raise WorldConfigError(
            f"unknown top-level table(s) {unknown} (expected {sorted(_TOP_LEVEL_KEYS)})"
        )


def _parse_aigateway(
    table: Mapping[str, object],
    env: Mapping[str, str],
    registry: ModelRegistry,
    *,
    include_extra_models: bool = False,
) -> AigatewaySection:
    unknown = sorted(set(map(str, table)) - _AIGATEWAY_KEYS)
    if unknown:
        raise WorldConfigError(
            f"[aigateway] has unknown key(s) {unknown} (expected {sorted(_AIGATEWAY_KEYS)})"
        )
    models = _merge(registry, _declared_models(table.get("models")))
    section = AigatewaySection(
        base_url=_str(table, "base_url", "http://127.0.0.1:9105"),
        default_model=_normalize_id(_str(table, "default_route", "")),
        models=models,
        allow_outbound=_bool(table, "allow_outbound", default=True),
        timeout_s=_positive_budget(table, "timeout_s", 60.0),
        queue_timeout_s=(
            _positive_budget(table, "queue_timeout_s", 60.0) if "queue_timeout_s" in table else None
        ),
        web_tool_max_iterations=_positive_int(
            table,
            "web_tool_max_iterations",
            DEFAULT_WEB_TOOL_MAX_ITERATIONS,
        ),
        # WHY default True: the section default above, so a file without the key matches it.
        blob_refs=_bool(table, "blob_refs", default=True),
    )
    section = _apply_env(section, env)
    if include_extra_models:
        section = _apply_extra_models(section, env)
    _reject_unroutable_default(section.default_model)
    # WHY `section.models` and not the local `models` (review F2): the default may
    # legitimately arrive via the admitted overlay — validating against the
    # pre-overlay tuple would refuse a world that DOES declare it.
    _require_declared(section.default_model, section.models)
    return section


def _apply_extra_models(section: AigatewaySection, env: Mapping[str, str]) -> AigatewaySection:
    """Merge dynamically admitted ids (OME-880) into the world — ADDITIVELY only.

    The App writes ``URL4_CLOUD_EXTRA_MODELS`` onto a run when the gateway has
    dynamically admitted models this deployment; the run's world must route them
    or the pre-spend admission promise breaks mid-run. An id already declared
    keeps its declared spec (the overlay can never weaken a compiled route);
    unknown ids are appended with the same defaults a compiled OpenRouter route
    gets (``ModelSpec`` defaults, ``web_search=True``).

    WHY malformed fails LOUD: see :func:`extra_model_ids`.
    """
    value = extra_model_ids(env)
    if not value:
        return section
    declared_ids = {model.id for model in section.models}
    extras = tuple(
        ModelSpec(
            id=model_id,
            # INVARIANT: local declares no tools; Ollama declares tools but not
            # `tool_choice`. Engine retrieval needs both, so neither route may claim it.
            web_search=model_id.partition("/")[0] not in LOCAL_MODEL_PROVIDERS,
        )
        for model_id in value
        if model_id not in declared_ids
    )
    if not extras:
        return section
    return replace(section, models=section.models + extras)


def extra_model_ids(env: Mapping[str, str]) -> tuple[str, ...]:
    """The admitted overlay's model ids (OME-880), in route form; empty when none is stated.

    INVARIANT: the ONE parser of ``URL4_CLOUD_EXTRA_MODELS``. The world merge and the local
    shared-world check (`world.factory.shared_world_serves`) both read the overlay through it, so
    they cannot disagree about which ids an overlay names.

    WHY malformed fails LOUD: this env is App-written, never caller input, so an unreadable value
    is a bug — dropping it silently would resurface as a mid-run 404 with no trail back to the
    cause.

    Raises:
        WorldConfigError: the value is not a JSON array of strings, or an entry cannot be a url4
            route.
    """
    raw = env.get(job_env.EXTRA_MODELS)
    if raw is None or not raw.strip():
        return ()
    try:
        value = json.loads(raw)
    except ValueError as exc:
        raise WorldConfigError(f"{job_env.EXTRA_MODELS} is not valid JSON: {raw!r}") from exc
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise WorldConfigError(
            f"{job_env.EXTRA_MODELS} must be a JSON array of model ids, got {raw!r}"
        )
    for model_id in value:
        if ":" in model_id or not is_route_legal(model_id):
            raise WorldConfigError(
                f"{job_env.EXTRA_MODELS} entry {model_id!r} cannot be a url4 route"
            )
    return tuple(value)


def _apply_env(section: AigatewaySection, env: Mapping[str, str]) -> AigatewaySection:
    """Env beats the file, per field — a deployment overrides without rebuilding the image.

    The token is deliberately NOT here: it is a secret and never lands in a config file.
    """
    if env.get(job_env.AIGATEWAY_BASE_URL):
        section = replace(section, base_url=env[job_env.AIGATEWAY_BASE_URL])
    if env.get(job_env.AIGATEWAY_MODEL):
        section = replace(section, default_model=_normalize_id(env[job_env.AIGATEWAY_MODEL]))
    # WHY present, not truthy: an empty value meant off when off was the default; it is now a
    # config error (`_env_flag`) rather than silently the new default, on.
    if job_env.AIGATEWAY_BLOB_REFS in env:
        section = replace(section, blob_refs=_env_flag(env, job_env.AIGATEWAY_BLOB_REFS))
    # WHY always: the defaults are a valid setting (the public Hub, no Space), so a world without
    # the two variables still gets explicit settings, and a bad value fails at load (spec D7).
    section = replace(section, syfthub=syfthub_settings(env))
    return section


def _env_flag(env: Mapping[str, str], name: str) -> bool:
    """A ``true``/``false`` environment value; anything else is a config error, never a guess."""
    value: str = env[name].strip().lower()
    if value not in ("true", "false"):
        raise WorldConfigError(f"{name} must be 'true' or 'false', got {env[name]!r}")
    return value == "true"


def _reject_unroutable_default(default_model: str) -> None:
    """A `default_route` naming the REAL (colon-bearing) form of an id can never resolve.

    WHY a distinct error: `_require_declared` would report it as "not a declared model" beside
    a list of 88+ ids, which reads like a typo. The real cause is that the operator wrote the
    gateway's own id verbatim — the declared world only ever holds the `~`-encoded route form
    (OME-873), so this can never be a membership miss by coincidence.
    """
    if ":" in default_model:
        raise WorldConfigError(
            f"default_route {'/' + default_model!r} cannot be a route — it contains ':', which "
            f"no URL4 path segment may contain; use {'/' + encode_route_id(default_model)!r} "
            "(the same id with ':' encoded as '~') instead"
        )


def _require_declared(default_model: str, models: tuple[ModelSpec, ...]) -> None:
    ids = sorted(model.id for model in models)
    if default_model not in ids:
        # WHY truncate: the declared world is ~88 ids now that it comes from the compiled
        # registry, and a full dump buries the one id the operator got wrong.
        shown = ids[:10]
        suffix = f" (+{len(ids) - len(shown)} more)" if len(ids) > len(shown) else ""
        raise WorldConfigError(
            f"default_route {'/' + default_model!r} is not a declared model — "
            f"declared: {shown}{suffix}"
        )


def _declared_models(value: object) -> tuple[ModelSpec, ...]:
    """The `[[aigateway.models]]` array — OPTIONAL, because the registry is the base world.

    WHY it stayed after OME-859 moved the list into code: ollama discovers its models at run
    time and two provider seed lists are env-overridable
    (`AIGW_OPENROUTER_DEFAULT_MODELS`, `AIGW_HUGGINGFACE_DEFAULT_MODELS`), so a deployment must
    still be able to declare a route the compiled registry cannot know about.
    """
    if value is None:
        return ()
    if not isinstance(value, list):
        raise WorldConfigError(f"[aigateway] models must be a list, got {value!r}")
    models: list[ModelSpec] = []
    seen: set[str] = set()
    for entry in value:
        spec = _model_spec(entry)
        if spec.id in seen:
            raise WorldConfigError(f"[aigateway] declares duplicate model id {spec.id!r}")
        seen.add(spec.id)
        models.append(spec)
    return tuple(models)


def _merge(registry: ModelRegistry, declared: tuple[ModelSpec, ...]) -> tuple[ModelSpec, ...]:
    """The registry's routable AND aigateway-only ids, with the TOML array layered on top.

    INVARIANT: exactly one spec per ROUTE id. `routes_for` maps `"/" + id`, so a second spec
    for one route id would collapse silently and whichever lost would take its capability
    with it. The dict is keyed by the route id — `encode_route_id` of the real id — for every
    source, so a TOML override of an `aigateway_only` model (which can only ever name the
    encoded form; `ROUTE_ID_RE` bars a literal ':') lines up with the compiled entry it means
    to replace without any special-casing (OME-873).

    `ModelSpec.id` is therefore ALWAYS the url4-route form, for every entry, whether it came
    from the registry or from TOML. The real gateway id is recovered with `decode_route_id`
    exactly where a real request or a comparison against aigateway's own catalog needs it
    (`world/connector.py`, `catalog/executable.py`) — nowhere else needs to know the
    distinction.

    A TOML entry for a registry id REPLACES that spec, which is how `web_search = false` reaches
    a compiled route. A TOML entry for an unknown id is appended. Nothing removes an id: the
    declared world is exhaustive over aigateway's compiled seeds (OME-859 D1).
    """
    merged: dict[str, ModelSpec] = {
        model_id: ModelSpec(id=model_id) for model_id in sorted(registry.routable)
    }
    for model_id in sorted(registry.aigateway_only):
        route_id = encode_route_id(model_id)
        merged[route_id] = ModelSpec(id=route_id)
    for spec in declared:
        merged[spec.id] = spec
    if not merged:
        raise WorldConfigError(
            "[aigateway] must declare at least one model — neither the built-in world nor "
            "[[aigateway.models]] names one, and a world with no routes can serve nothing"
        )
    return tuple(merged.values())


def _model_spec(entry: object) -> ModelSpec:
    """One `[[aigateway.models]]` entry — a table, or a bare id string as shorthand.

    The string form is exactly ``{ id = "<it>" }``. It stays supported because "declare a
    plain route" should not require a table, and because both spellings take `web_search`'s
    default of true, so the two spellings cannot mean different things.
    """
    if isinstance(entry, Mapping):
        return _model_table(entry)
    if isinstance(entry, str):
        return ModelSpec(id=_model_id(entry))
    raise WorldConfigError(
        f"[aigateway] model entry must be a table or an id string, got {entry!r}"
    )


def _model_table(table: Mapping[str, object]) -> ModelSpec:
    unknown = sorted(set(map(str, table)) - _MODEL_KEYS)
    if unknown:
        raise WorldConfigError(
            f"[[aigateway.models]] has unknown key(s) {unknown} (expected {sorted(_MODEL_KEYS)})"
        )
    raw_id = table.get("id")
    if raw_id is None:
        raise WorldConfigError("[[aigateway.models]] entry is missing its `id`")
    return ModelSpec(
        id=_model_id(str(raw_id)),
        web_search=_model_flag(table, "web_search"),
        public_schema=_model_flag(table, "public_schema"),
    )


def _model_flag(table: Mapping[str, object], key: str) -> bool:
    value = table.get(key, True)
    if not isinstance(value, bool):
        raise WorldConfigError(f"[[aigateway.models]] {key} must be a boolean, got {value!r}")
    return value


def _model_id(model: str) -> str:
    if not model:
        raise WorldConfigError("[aigateway] declares an empty model id")
    if model.startswith("/"):
        raise WorldConfigError(
            f"model id {model!r} must not start with '/' — the route path is derived as '/' + id"
        )
    if ROUTE_ID_RE.fullmatch(model) is None:
        raise WorldConfigError(
            f"model id {model!r} is not a valid URL4 expression path — each segment may contain "
            "only ASCII letters, digits, '-', '_', '.', or '~'"
        )
    return model


def _normalize_id(value: str) -> str:
    """Accept both ``/codex/gpt-5.5`` and ``codex/gpt-5.5`` — one leading slash only."""
    return value.removeprefix("/")


def _str(table: Mapping[str, object], key: str, default: str) -> str:
    value = table.get(key)
    return default if value is None else str(value)


def _bool(table: Mapping[str, object], key: str, *, default: bool) -> bool:
    value = table.get(key)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise WorldConfigError(f"[aigateway] {key} must be a boolean, got {value!r}")
    return value


def _float(table: Mapping[str, object], key: str, default: float) -> float:
    value = table.get(key)
    if value is None:
        return default
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise WorldConfigError(f"[aigateway] {key} must be a number, got {value!r}") from None


def _positive_budget(table: Mapping[str, object], key: str, default: float) -> float:
    value = _float(table, key, default)
    if not 0 < value < float("inf") or isinstance(table.get(key), bool):
        raise WorldConfigError(f"[aigateway] {key} must be finite and positive")
    return value


def _positive_int(table: Mapping[str, object], key: str, default: int) -> int:
    value = table.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise WorldConfigError(f"[aigateway] {key} must be a positive integer, got {value!r}")
    return value


__all__ = [
    "ALLOWED_PROVIDER_KINDS",
    "DEFAULT_CONFIG_PATH",
    "DEFAULT_EVAL_PATH",
    "DEFAULT_SYFTHUB_URL",
    "AigatewaySection",
    "SyftHubSettings",
    "WorldConfig",
    "WorldConfigError",
    "WorldFile",
    "config_file_digest",
    "config_path",
    "declared_model_ids",
    "extra_model_ids",
    "load_config",
    "parse_config",
    "read_world_file",
    "real_model_ids",
    "routes_for",
    "shelf_label",
    "syfthub_settings",
    "url_origin",
]
