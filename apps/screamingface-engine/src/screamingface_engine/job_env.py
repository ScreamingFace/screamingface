"""Every env var a Runner Job reads, and which side supplies it.

One image runs both modes now (`screamingface-engine serve` /
`screamingface-engine run`), so this is a single module rather than the two
hand-synced copies it replaces. Two sources feed a Job's environment, and the run
mode cannot tell them apart — it just reads its environment:

- PER-RUN, written by the App onto the Job spec (:data:`WRITTEN_BY_APP`). None of it exists
  until a request arrives, which is exactly why Helm cannot supply it.
- PER-DEPLOY, named AND valued by the Helm chart and injected wholesale with ``envFrom``
  (:data:`DEPLOY_TIME`). The App never writes these — the chart is the only writer, so there is
  nothing to keep in sync.

These names are screamingface-engine's, not the engine's: half are aigateway-specific and the rest
describe how this app schedules a run. None of it is part of the url4 language or its wire
format.
"""

from __future__ import annotations

import json
import logging
import math
import re
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Literal, cast
from urllib.parse import unquote_plus
from uuid import UUID

from url4.streaming.protocol import CachePolicy

_RETIRED_ENV_KEYS = frozenset({"AIGATEWAY_PROFILE"})


def without_retired_keys(env: Mapping[str, str]) -> dict[str, str]:
    """Copy an environment without retired per-run carriers."""
    return {name: value for name, value in env.items() if name not in _RETIRED_ENV_KEYS}


# --- per-run: written by the App onto the Job spec -------------------------------------------
TOPIC = "URL4_CLOUD_TOPIC"
EXPRESSION = "URL4_CLOUD_EXPRESSION"
JOB_DEADLINE_S = "URL4_CLOUD_JOB_DEADLINE_S"
JOB_DEADLINE_AT = "URL4_CLOUD_JOB_DEADLINE_AT"
"""OME-2085 spec C3: the moment, UTC ISO 8601, at which a detached Run's Candidate must end.

Written only for a Candidate of a detached Run. ``JOB_DEADLINE_S`` stays in the message, so an
older worker that does not read this key runs the Candidate for ``JOB_DEADLINE_S``, as before.
The worker reads it (:func:`deadline_left_s`); the child does not.
"""
MIN_DEADLINE_LEFT_S = 1
"""WHY: the lowest time left that the worker writes into a child's ``JOB_DEADLINE_S``. The child
refuses a value of 0 or less (`runner.main._deadline_from_env`)."""
TRACEPARENT = "URL4_CLOUD_TRACEPARENT"

IDENTITY_HEADER_ENV: Mapping[str, str] = MappingProxyType(
    {
        "X-User-Email": "URL4_CLOUD_IDENTITY_USER_EMAIL",
    }
)
"""The caller's VERIFIED identity, and the env name it travels under.

https://pulse.dev.openmined.org/docs/products/gateway-identity-flow/ — Cloudflare Access
authenticates the caller at the edge, and Envoy re-verifies that assertion against Cloudflare's
JWKS before clearing any client-supplied copy of this header and re-injecting it from the verified
claims. By the time it reaches the App it is trustworthy and a client cannot forge it.

WHY only the email: aigateway keys a caller's account on it, and an email is globally unique — so
the flow's tenant header adds nothing to a key built from it. Cloudflare service tokens (which carry
a `common_name` and no email) are out of scope until the gateway issues its own API keys, so
automation is not identified here at all rather than half-identified.

INVARIANT: this table is the ONLY place the header↔env correspondence is written. Both adapters
render a Job's env from it and the run mode reads its env back through it, so a header added here
reaches aigateway without touching either half.

WHY plain env and not a Secret: this is identity, not a credential — it authorizes nothing on its
own, and a Secret would imply a confidentiality it does not have. The accepted cost
is that ``get jobs`` RBAC reveals the caller's email.

INVARIANT: this is now the ONLY thing screamingface-engine forwards about a caller. aigateway runs
either ``cloudflare_headers`` (deployed — reads this header) or ``disabled`` (local — anonymous).
Neither reads ``Authorization``, so the Engine sends no bearer token to aigateway. The one token the
Engine carries is a caller's source credential (:data:`SOURCE_CREDENTIALS`, from the
`URL4-Auth-Token` header, owner decision A2, 2026-12-05). It is plain text (owner decision N5), only
the `/syfthub` route reads it, and the Engine never forwards it to aigateway.
"""


def identity_from_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """The identity headers present on an inbound request, canonical name → value.

    ``headers`` must look up case-insensitively (Starlette's ``Headers`` does); HTTP header names
    are case-insensitive on the wire, but the value returned here is keyed by the canonical casing
    so the outgoing request renders one spelling regardless of what arrived.

    A present-but-blank header is dropped: it carries no identity, and forwarding it would let a
    downstream reader see the header and conclude the caller is of that kind.
    """
    return {
        header: stripped
        for header in IDENTITY_HEADER_ENV
        if (stripped := (headers.get(header) or "").strip())
    }


def identity_to_env(identity: Mapping[str, str]) -> dict[str, str]:
    """Render an identity mapping as the Job env keys that carry it. Unknown headers are dropped."""
    return {
        IDENTITY_HEADER_ENV[header]: value
        for header, value in identity.items()
        if value and header in IDENTITY_HEADER_ENV
    }


def identity_from_env(env: Mapping[str, str]) -> dict[str, str]:
    """Read an identity mapping back out of a run's environment, canonical header name → value."""
    return {
        header: stripped
        for header, name in IDENTITY_HEADER_ENV.items()
        if (stripped := (env.get(name) or "").strip())
    }


def identity_for_forwarding(identity: Mapping[str, str]) -> dict[str, str]:
    """Retain only canonical verified-identity headers for an outbound request."""
    return {
        header: value
        for header, value in identity.items()
        if value and header in IDENTITY_HEADER_ENV
    }


def upstream_headers(identity: Mapping[str, str], traceparent: str | None) -> dict[str, str]:
    """The headers for one caller-scoped gateway request: verified identity, then trace context.

    INVARIANT: the Engine-owned headers are written LAST. ``identity`` is built from inbound
    request headers, and although the mesh guarantees the identity header itself is not forged,
    nothing guarantees the mapping holds ONLY that key — so a caller cannot displace this
    request's own trace by sending their own. A caller adding headers of its own writes them
    after this, for the same reason.
    """
    headers = identity_for_forwarding(identity)
    if traceparent is not None:
        headers["traceparent"] = traceparent
    return headers


SOURCE_CREDENTIALS = "URL4_CLOUD_SOURCE_CREDENTIALS"
"""The caller's source credentials, host -> token, as compact JSON with sorted keys (SyftHub
route, spec D6.5, plan PD8).

The App reads them from the `URL4-Auth-Token` request header and writes this key. The run reads it
back into `RequestScope.source_credentials`, and only the `/syfthub` route uses it. The JSON form
lives in `source_credentials.py`: one encoder for this key and for the Run row. The key is absent
when the request has no credential.

INVARIANT (owner decision N5): plain text, here as in the queue message and the Run row; no seal
and no Secret. It is in WRITTEN_BY_APP, so a warm child's base environment never keeps one
(`worker.warm_pool.deploy_env`). It is never logged and never forwarded to aigateway.
"""

CACHE_PARTICIPATE = "URL4_CLOUD_CACHE_PARTICIPATE"
"""Whether this run may participate in the gateway's response cache — `"true"` / `"false"`.

Per-run because it does not exist until a caller states it, so Helm cannot supply it and the App
must. INVARIANT: it is written per RUN and never onto shared
world configuration — the run mode's ``AigatewayConfig`` describes the gateway for every run in the
process, and a per-run value parked there is one caller's directive another caller's run can read.

Absent means the App stated nothing, which the run mode carries through as
"not stated" rather than resolving: the D1 default belongs to convergence
(:mod:`screamingface_engine.rest.cache_policy`) and is decided exactly once, there.
"""

ANSWER_SEED = "URL4_CLOUD_ANSWER_SEED"
"""The run's declared answer seed — one integer stamped onto every answer call (OME-1038).

Per-run because it does not exist until a caller declares it, so Helm cannot supply it and the App
must. Absent means the run declared nothing, and the
connector then adds NO seed param at all — egress stays byte-identical to an unseeded run's,
which is what keeps every request-keyed replay fixture valid.
"""

CAPTURE = "URL4_CLOUD_CAPTURE"
"""Whether this run captures a frozen copy — `"1"`, or absent for a normal run.

FEATURE: OME-1307. Per-run, like the answer seed beside it: the caller states it and the App
writes it. INVARIANT: never read from the ambient environment of a shared process — a leftover
value would turn another caller's normal run into a capture.
"""

REPLAY_FROZEN_COPY = "URL4_CLOUD_REPLAY_FROZEN_COPY"
"""The id of the frozen copy a replay run answers from — a lowercase hyphenated UUID.

FEATURE: OME-1307. Per-run, with the same invariant as :data:`CAPTURE`: a leftover id would turn
another caller's paid run into a replay. Absent means a normal run.
"""

LOCAL_RUNTIME = "URL4_LOCAL_RUNTIME"
"""Whether this run executes on the local runtime — `"1"`, or absent for a hosted run.

FEATURE: E14 Q23. Written by ``local.py`` for every run it starts, and by no other App. A local
capture is never reproducible: the local app may point at the hosted gateway. A capture on the local
runtime is `partial` with reason `local`. INVARIANT: a hosted App never writes it, so a hosted run
reads it as absent.
"""

FROZEN_COPY_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
"""The one shape of a frozen copy id. Shared by the header and env readers so the two carriers
can never disagree about what an id is."""

CACHE_MAX_AGE_S = "URL4_CLOUD_CACHE_MAX_AGE_S"
"""The caller's freshness bound in whole seconds, when they stated one.

url4-INTERNAL: it is never sent to the gateway, whose cache-control grammar is closed to a single
key and BYPASSES on any other. It travels only so the value survives to read-back, where an entry's
age can be compared against it.
"""

RUN_SHAPE = "URL4_CLOUD_RUN_SHAPE"
"""What the run's EXPRESSION is (uniform executor PRD 04, erd.md §2): ``expression`` — a url4
expression the run evaluates as a DAG — or ``direct`` — a mount call, ``<mount path>?<raw query>``,
that runs ONE registered handler through ``url4.peer.dispatch_direct`` and never a DAG (D1).
``chat`` runs the internal chat turn route on a Candidate URL4 (POST /v1/chat/completions).
Absent means ``expression``, so a message from before the change still decodes."""

CHAT_INPUT = "URL4_CLOUD_CHAT_INPUT"
"""The blob ref (`blob:sha256/<hex>`) of a chat run's CHAT_INPUT record.

Written only for shape `chat`, and required for it (chat-run erd §2.2).
"""

SPEC_VERSION = "URL4_CLOUD_SPEC_VERSION"
"""The run message's major version (erd.md §2). Absent means ``1``. A worker refuses an unknown
major version with a ``failed`` terminal frame, code ``unsupported_spec_version``."""

CURRENT_SPEC_VERSION = "2"
DRIVER_SPEC_VERSION = "3"
"""The version of a message that carries `RESULT_PREFIX` and `EXCLUSIVE` (E5 P2 spec R15), unless
its run needs `ROUTER_SPEC_VERSION`. Every other message stays version 2, so the runner pool rolls
before the App and an older worker refuses only the runs it could not finish correctly."""
ROUTER_SPEC_VERSION = "4"
"""The version of a message whose run can hold a Router or a C19 mark (C12), driver-started or not.
A worker that lists it has the member route, the C18 Gate readers and the C19 parser."""
SUPPORTED_SPEC_MAJORS = frozenset({"1", "2", DRIVER_SPEC_VERSION, ROUTER_SPEC_VERSION})

ROUTER_ROUTE_PREFIX = "/ensemble/router/v1"
"""What every Router step's route starts with (`world.router_steps.ROUTER_PREFIX`)."""
AT_MOST_ONE_MARKER = "expand.at_most_one"
"""The C19 source key, as url4's grammar spells it.

WHY both texts are repeated here: the queue encoder may import only shared leaves, so neither the
world nor url4's grammar. `test_router_spec_version_fence.py` pins them to the originals."""
_NODE_ADDRESS = "/v1"
RECIPE_ADDRESSES = (
    ROUTER_ROUTE_PREFIX,
    _NODE_ADDRESS,
    "/benchmarks/candidate",
    "/ensemble/corrective/v1/member",
    "/ensemble/corrective/v1/role",
)
"""What every address that can run a Router, or that is given a recipe to run, starts with
(`world.recipe_routes`): `test_router_fence_hidden_address.py` pins them to the originals."""
_FENCE_DECODE_ROUNDS = 8  # as url4's own remote-call precheck (`url4.dag._remote_walk`)

_ADDRESS_CUTS = {address[:end] for address in RECIPE_ADDRESSES for end in range(1, len(address))}
# WHY not after a letter: there a slash is inside a longer address, `/openrouter/v1/...`.
# The last form is an address that the run completes: `/v$s` can become the node's own.
_RECIPE_ADDRESS = re.compile(
    rf"(?<!\w){_NODE_ADDRESS}"
    rf"|{'|'.join(address for address in RECIPE_ADDRESSES if address != _NODE_ADDRESS)}"
    rf"|(?<!\w)(?:{'|'.join(sorted(_ADDRESS_CUTS))})\$",
    re.ASCII,
)


def _spellings(url4: str) -> Iterator[str]:
    """``url4`` and each text that percent-decoding makes of it, as it is and with no backslash.

    WHY every round: a Candidate can ride percent-encoded inside another call's query, once per
    level. WHY no backslash: url4 quoting escapes with it at any depth. WHY as it is too: without
    its backslash, an address can join the word before it.
    """
    text = url4
    for _ in range(_FENCE_DECODE_ROUNDS + 1):
        yield text
        if "\\" in text:
            yield text.replace("\\", "")
        decoded = unquote_plus(text)
        if decoded == text:
            return
        text = decoded


def _names_router(text: str) -> bool:
    return ROUTER_ROUTE_PREFIX in text or AT_MOST_ONE_MARKER in text


def spells_router(url4: str) -> bool:
    """Whether ``url4`` spells a Router call or a C19 mark, in a prompt too: a text test."""
    return any(map(_names_router, _spellings(url4)))


def needs_router_spec_version(url4: str) -> bool:
    """Whether the run of ``url4`` can hold a Router call or a C19 mark: a text test, never a parse.

    INVARIANT: it errs toward True. A prompt that only quotes a marker, or an ordinary recipe at
    one of `RECIPE_ADDRESSES`, makes an older worker refuse one run during a rollout; a missed
    call lets that worker run a Router it cannot finish.
    WHY an address too: the recipe that it is given can be built by the run from parts that spell
    no Router, and so can the address itself.
    NOTE: a marker or an address encoded more than `_FENCE_DECODE_ROUNDS` times is not found.
    """
    return any(
        _names_router(text) or _RECIPE_ADDRESS.search(text) is not None for text in _spellings(url4)
    )


def router_fence_env(url4: str, shape: RunShape) -> dict[str, str]:
    """The version a run that can hold a Router adds to its message; nothing for any other run,
    so its message stays byte for byte what it was.

    WHY a ``direct`` run is asked only for what it spells: it runs the one handler of a Model or
    data mount and no recipe, so the child refuses the node's own address and a Benchmark's.
    """
    needed = spells_router(url4) if shape == "direct" else needs_router_spec_version(url4)
    return {SPEC_VERSION: ROUTER_SPEC_VERSION} if needed else {}


RESULT_PREFIX = "URL4_CLOUD_RESULT_PREFIX"
"""Where the runner writes the run's result in the run-results store, ``runs/{run_id}/{index}``
(E5 P2 spec D9a). Set only by the Engine's driver."""

EXCLUSIVE = "URL4_CLOUD_EXCLUSIVE"
"""``1`` when a worker must claim the run's topic before it runs it (E5 P2 spec D7, R3). Set only
by the Engine's driver, which may send one start twice."""


def driver_start_env(result_prefix: str | None, exclusive: bool) -> dict[str, str]:
    """The keys a driver-started run adds to its message, and its version; nothing for any other
    run, so its message stays byte for byte what it was."""
    env: dict[str, str] = {}
    if result_prefix is not None:
        env[RESULT_PREFIX] = result_prefix
    if exclusive:
        env[EXCLUSIVE] = "1"
    if env:
        env[SPEC_VERSION] = DRIVER_SPEC_VERSION
    return env


def result_prefix_from_env(env: Mapping[str, str]) -> str | None:
    return env.get(RESULT_PREFIX) or None


def exclusive_from_env(env: Mapping[str, str]) -> bool:
    return env.get(EXCLUSIVE) == "1"


PREPARED_ADMISSION = "URL4_PREPARED_ADMISSION"
"""The admission id of a run that reads prepared Router inputs (Unit 6, C14). Set only by the App.
It routes the start to the worker's begin and authorizes nothing: only the grant that begin
returns does, and a marked run never runs without one."""


def prepared_from_env(env: Mapping[str, str]) -> bool:
    """Whether a run is a prepared one.

    WHY presence, not value: a marked run that cannot name its admission fails closed at its
    begin, never runs as an ordinary one.
    """
    return PREPARED_ADMISSION in env


def prepared_get_from_env(env: Mapping[str, str]) -> bool:
    """Whether a run is a prepared root GET, whose terminal is the App's to append (Unit 6, C14).

    WHY the result prefix: a Run's Candidate is marked too, and its terminal is its own.
    """
    return prepared_from_env(env) and result_prefix_from_env(env) is None


def prepared_admission_env(admission: UUID | None) -> dict[str, str]:
    """Render an admitted run's admission id for its message; nothing for any other run, so its
    message stays byte for byte what an old worker reads."""
    return {} if admission is None else {PREPARED_ADMISSION: str(admission)}


WORLD_DIGEST = "URL4_CLOUD_WORLD_DIGEST"
"""The sha256 of the world config file the App that accepted the run serves (OME-1770 review).

Written only by an App that knows it. A worker whose own world file has another digest refuses the
run with a ``failed`` terminal frame, code ``world_config_mismatch``, rather than run it under a
revision the App never served; absent, the run proceeds as before."""
RECLAIM_OWNER = "URL4_CLOUD_RECLAIM_OWNER"
"""Who reclaims a finished run's subject: absent (the run process itself, after its grace — a
standalone `run`) or ``worker`` (the supervising worker, per process — the worker pool).

WHY the worker: a child that sleeps its grace before it exits holds a WORKER SLOT for the whole
grace (60 s) after its run is over. Under load every slot sat idle in grace and claims stopped —
found by the kind suite (K6). The worker purges after the grace in a detached task, off the slot.
A per-PROCESS key, set by the worker on the children it starts."""

DIRECT_STREAM_GRACE_S = 5.0
"""The reclaim grace of a DIRECT run: the child's wait between its terminal frame and its purge.

WHY not :data:`DEFAULT_STREAM_GRACE_S` (60 s): that grace lets an attached WebSocket client drain
the final frames. Nobody attaches to a mount run — the App reads its frames in-process and has
answered by then — and the child holds a WORKER SLOT through the grace, so a 60 s grace would
make every simple call occupy a slot for a minute after it answered."""
MAX_DIRECT_TARGET_BYTES = 16 * 1024
"""The longest ``<mount path>?<raw query>`` a direct run carries (erd.md §2; 414 over it).

WHY 16 KiB (OME-2196): raised from 8 KiB with the root limit
(``rest.routes.MAX_ROOT_TARGET_BYTES``), on the owner's decision that every route with a target
limit takes the same value."""

RunShape = Literal["expression", "direct", "chat"]


def run_shape_from_env(env: Mapping[str, str]) -> RunShape:
    """The run's shape; absent is ``expression``. An unknown value raises ``ValueError``."""
    shape = env.get(RUN_SHAPE, "expression")
    if shape not in ("expression", "direct", "chat"):
        raise ValueError(f"{RUN_SHAPE}={shape!r} is not 'expression', 'direct' or 'chat'")
    return cast("RunShape", shape)


def chat_input_from_env(env: Mapping[str, str]) -> str | None:
    """The CHAT_INPUT blob ref of a chat run; None for any other shape (chat-run CR-S9).

    Raises:
        ValueError: shape `chat` without the key (or with an empty value), or the key with
            another shape.
    """
    shape = run_shape_from_env(env)
    ref = env.get(CHAT_INPUT)
    if shape == "chat" and not ref:
        raise ValueError(f"{RUN_SHAPE}=chat needs {CHAT_INPUT}")
    if shape != "chat" and CHAT_INPUT in env:
        raise ValueError(
            f"{CHAT_INPUT} is set, but {RUN_SHAPE}={shape!r}; only a chat run carries it"
        )
    return ref if shape == "chat" else None


def shape_env(shape: RunShape, chat_input: str | None) -> dict[str, str]:
    """The run-shape keys of a run message, for both adapters (chat-run CR-S9).

    RUN_SHAPE is written for `direct` and `chat` (absent means `expression`); CHAT_INPUT only
    for `chat`.

    Raises:
        ValueError: shape `chat` with no chat input (None or empty), or a chat input with
            another shape.
    """
    if shape == "chat" and not chat_input:
        raise ValueError(f"{RUN_SHAPE}=chat needs {CHAT_INPUT}")
    if shape != "chat" and chat_input is not None:
        raise ValueError(
            f"{CHAT_INPUT} is given, but {RUN_SHAPE}={shape!r}; only a chat run carries it"
        )
    env: dict[str, str] = {}
    if shape != "expression":
        env[RUN_SHAPE] = shape
    if shape == "chat" and chat_input:
        env[CHAT_INPUT] = chat_input
    return env


EXTRA_MODELS = "URL4_CLOUD_EXTRA_MODELS"
"""Dynamically admitted model ids this run's world must ALSO route (OME-880).

A JSON array of gateway model ids. Per-run for the same reason the identity is: the overlay
does not exist until the gateway admits something, so Helm cannot supply it — the App writes
the CURRENT overlay onto every scheduled run, which is what lets a model admitted a second
ago reach the very next run. The run mode merges these ADDITIVELY into the declared world
(:func:`screamingface_engine.world.config.parse_config`); an id already declared keeps its declared
spec, so the overlay can never weaken a compiled route.
"""


def extra_models_to_env(ids: Sequence[str]) -> dict[str, str]:
    """Render the admitted overlay as the Job env key that carries it.

    An empty overlay renders NOTHING — the common case (no dynamic admission
    this deployment) leaves the Job spec exactly as it was before OME-880.
    """
    if not ids:
        return {}
    return {EXTRA_MODELS: json.dumps(sorted(ids))}


_TRUE, _FALSE = "true", "false"


def cache_policy_to_env(policy: CachePolicy | None) -> dict[str, str]:
    """Render a run's cache policy as the Job env keys that carry it.

    Args:
        policy: The run's RESOLVED policy, or ``None`` when this hop was told nothing — a Job
            scheduled directly rather than through the REST edge. ``None`` renders NOTHING, so an
            unstated policy stays distinguishable from a stated one all the way down.

    Returns:
        Only the fields the policy actually states. A `None` field is silence, and rendering it as
        a literal would turn "nobody said" into "somebody said the default".
    """
    if policy is None:
        return {}
    env: dict[str, str] = {}
    if policy.participate is not None:
        env[CACHE_PARTICIPATE] = _TRUE if policy.participate else _FALSE
    if policy.max_age is not None:
        env[CACHE_MAX_AGE_S] = str(policy.max_age)
    return env


def cache_policy_from_env(env: Mapping[str, str]) -> CachePolicy:
    """Read a run's cache policy back out of its environment. Total — it never raises.

    Returns a policy rather than ``CachePolicy | None`` because an all-unstated
    policy already IS "nothing declared":
    :func:`screamingface_engine.world.cache.policy_to_body_field` renders it as an
    absent `cache` field, which the gateway reads as participation. So a Job whose env
    carries no policy behaves like every other one WITHOUT the run mode re-deciding
    what silence means.

    An unreadable ``CACHE_PARTICIPATE`` resolves to **opt out**, not to silence. This env is
    App-written, so an unrecognised value is a bug rather than caller input, and of the two wrong
    answers the cheap one — a missed hit — is the one to take: the expensive one serves a run a
    shared, permanent answer it may have explicitly refused. An unreadable bound is simply dropped;
    it is advisory and cannot be got wrong in a direction that costs anything.
    """
    raw_participate = env.get(CACHE_PARTICIPATE)
    raw_max_age = env.get(CACHE_MAX_AGE_S)
    return CachePolicy(
        participate=None if raw_participate is None else raw_participate.strip().lower() == _TRUE,
        max_age=int(raw_max_age) if raw_max_age is not None and raw_max_age.isdigit() else None,
    )


def answer_seed_to_env(answer_seed: int | None) -> dict[str, str]:
    """Render a run's declared answer seed as the Job env key that carries it.

    ``None`` renders NOTHING — an undeclared seed stays distinguishable from a declared one
    all the way down, so the connector can express absence as an unchanged request body.
    """
    if answer_seed is None:
        return {}
    return {ANSWER_SEED: str(answer_seed)}


def answer_seed_from_env(env: Mapping[str, str]) -> int | None:
    """Read a run's declared answer seed back out of its environment.

    WHY this one RAISES where the cache/io readers are total: their cheap failure is a missed
    cache hit or a default budget, but a run silently executed WITHOUT its declared seed would
    publish a score claiming a sitting it never had — the exact dishonesty answer seeds exist
    to end. This env is App-written, so a non-integer value is a bug, and the loud answer is
    the safe one. Negative seeds are legal: aigateway's ``seed`` is an arbitrary integer.

    Raises:
        ValueError: the variable is present but not an integer.
    """
    raw = env.get(ANSWER_SEED)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{ANSWER_SEED} must be an integer, got {raw!r}") from exc


def capture_env(capture: bool) -> dict[str, str]:
    """Render a run's capture flag as the Job env key that carries it.

    ``False`` renders NOTHING, so a normal run's env is byte-identical to today's.
    """
    return {CAPTURE: "1"} if capture else {}


def capture_from_env(env: Mapping[str, str]) -> bool:
    """Read a run's capture flag back out of its environment.

    Raises like :func:`answer_seed_from_env`, for the same reason: a run that was meant to capture
    and silently ran uncaptured would publish a score that claims otherwise. This env is
    App-written, so a malformed value is a bug and the loud answer is safe.

    Raises:
        ValueError: the variable is present but is not ``1``.
    """
    raw = env.get(CAPTURE)
    if raw is None:
        return False
    if raw != "1":
        raise ValueError(f"{CAPTURE} must be 1, got {raw!r}")
    return True


def replay_frozen_copy_env(copy_id: str | None) -> dict[str, str]:
    """Render a run's replay copy id as the Job env key that carries it.

    ``None`` renders NOTHING, so a normal run's env is byte-identical to today's.
    """
    if copy_id is None:
        return {}
    return {REPLAY_FROZEN_COPY: copy_id}


def replay_frozen_copy_from_env(env: Mapping[str, str]) -> str | None:
    """Read a run's replay copy id back out of its environment.

    Raises for the same reason as :func:`capture_from_env`: a run that was meant to replay and
    silently ran as a normal, paid run would bill someone and publish a result that claims
    otherwise.

    Raises:
        ValueError: the variable is present but is not a frozen copy id.
    """
    raw = env.get(REPLAY_FROZEN_COPY)
    if raw is None:
        return None
    if FROZEN_COPY_ID.fullmatch(raw) is None:
        raise ValueError(f"{REPLAY_FROZEN_COPY} must be a frozen copy id, got {raw!r}")
    return raw


def local_runtime_from_env(env: Mapping[str, str]) -> bool:
    """Read a run's local-runtime marker back out of its environment. Absent means a hosted run."""
    return env.get(LOCAL_RUNTIME) == "1"


def io_concurrency_from_env(env: Mapping[str, str]) -> int | None:
    """Read a run's downstream in-flight budget back out of its environment. Total — never raises.

    Absent, malformed, or below 1 resolves to ``None``, which the executor renders by OMITTING
    the ``concurrency`` kwarg entirely — URL4's own default then applies, the exact behavior a
    pre-OME-908 run had. WHY total rather than raising: `build_executor` runs inside
    `InProcessJobRunner.schedule`, where an exception takes down the caller's request with
    nothing on the stream, and the env is App-written anyway (a garbage value is an operator
    bug, and the safe reading of it is the historic default — same reasoning as an unreadable
    cache bound above). Local mode never carries the variable at all (`InProcessJobRunner._env`
    pops it); it exists for one-shot Job Pods.
    """
    raw = env.get(IO_CONCURRENCY)
    if raw is None or not raw.strip().isdigit():
        return None
    value = int(raw)
    return value if value >= 1 else None


def deadline_at_to_env(deadline_at: datetime | None) -> dict[str, str]:
    """Render a run's `deadline_at` for its env (OME-2085 spec C3).

    None renders nothing, so a message without a deadline stays today's message, byte for byte.

    INVARIANT: the App gives an aware time (the registry's times are aware UTC). A naive time is
    a programming error and is refused here, before the run is published, not later in a
    comparison with an aware time.
    """
    if deadline_at is None:
        return {}
    if deadline_at.tzinfo is None:
        raise ValueError("deadline_at must be timezone-aware")
    return {JOB_DEADLINE_AT: deadline_at.astimezone(UTC).isoformat()}


def deadline_at_from_env(env: Mapping[str, str]) -> datetime | None:
    """Read a run's `deadline_at` back out of its environment. Total: never raises.

    An absent or unreadable value reads as None, as the other per-run readers do. A naive time
    reads as UTC, as the worker reads the enqueue stamp (`worker.supervisor._published_at`).
    """
    raw = env.get(JOB_DEADLINE_AT)
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def deadline_left_s(env: Mapping[str, str], now: datetime) -> float | None:
    """The seconds from ``now`` to a run's `deadline_at` (OME-2085 spec C4). Total: never raises.

    The value is 0 or less once the deadline has passed. None for a message without a readable
    `deadline_at`: that run keeps the ``JOB_DEADLINE_S`` its message carries, as before.
    """
    deadline_at = deadline_at_from_env(env)
    return None if deadline_at is None else (deadline_at - now).total_seconds()


def child_deadline_s(left_s: float) -> int:
    """The ``JOB_DEADLINE_S`` a child gets for ``left_s`` seconds to its `deadline_at`.

    INVARIANT: whole seconds, rounded up, and never below ``MIN_DEADLINE_LEFT_S``. The worker
    and local mode use this one rule, so a run gets the same limit in both.
    """
    return max(MIN_DEADLINE_LEFT_S, math.ceil(left_s))


def number_from_env[N: (int, float)](
    env: Mapping[str, str], name: str, default: N, *, log: logging.Logger
) -> N:
    """One tolerant env-number parser, shared by every deploy-time int/float knob.

    ``type(default)`` decides whether this parses an ``int`` or a ``float``, so one function
    serves every deploy-time knob (`runner.main`, the worker).

    INVARIANT: never raises. These are typo'd-knob readers for boot-time settings, and the
    shipped default is the safe answer to a typo — the alternative is a pod that cannot start.

    Args:
        log: the caller's own logger, required so the warning is attributed to the module that
            owns the setting (for example `runner.main`) rather than to `job_env` itself.
    """
    raw = env.get(name)
    if raw is None:
        return default
    try:
        return type(default)(raw)  # type: ignore[return-value]
    except ValueError:
        log.warning("ignoring unparseable %s=%r", name, raw)
        return default


# --- per-deploy: named by the chart, injected via envFrom ------------------------------------
NATS_URL = "URL4_CLOUD_NATS_URL"
AIGATEWAY_BASE_URL = "AIGATEWAY_BASE_URL"

AIGATEWAY_MODEL = "AIGATEWAY_MODEL"
"""Overrides the default route declared in the image's `url4.toml` (`config.aigatewayModel`)."""

AIGATEWAY_BLOB_REFS = "AIGATEWAY_BLOB_REFS"
"""``true`` sends Case files by blob reference (OME-1970); the chart's ``config.aigatewayBlobRefs``,
rendered ``true`` by default since OME-1970 PR 9. Overrides ``[aigateway] blob_refs`` in the image's
`url4.toml`; unset, that key decides, and with no key the world config's default (on) applies."""

TAVILY_API_KEY = "TAVILY_API_KEY"
"""Injected from the Tavily Secret by `envFrom`, so the Secret's KEY must be this exact name.
Absent => web tools stay off."""

STREAM_GRACE_S = "URL4_CLOUD_STREAM_GRACE_S"
"""How long the Runner waits after its run ends before deleting the run's stream, so a client
still draining the final frames is not cut off.

WHY the App writes it rather than Helm: the App must ALSO widen the Job's
``activeDeadlineSeconds`` to cover this wait, and two independently-set values would silently
disagree — a grace longer than the deadline slack is a pod SIGKILLed mid-teardown, which is the
leak this whole mechanism exists to close. One writer, one source of truth."""

DEFAULT_STREAM_GRACE_S = 60.0
"""Fallback for an unset :data:`STREAM_GRACE_S`, matching ``iat_window_s`` — the widest window in
which any client can still hold a valid ticket and be attached to the run."""

RUNNER_CONFIG = "URL4_RUNNER_CONFIG"
"""Path to the declared world (:mod:`screamingface_engine.world.config`). Baked into
the image; the App never writes it."""

ARTIFACTS_DIR = "URL4_CLOUD_ARTIFACTS_DIR"
"""Directory where over-threshold results are spilled as content-addressed files and from
which ``GET /artifacts/{id}`` serves them (OME-892). One name read by BOTH the Runner (write
side, via :func:`runner.main.build_executor`) and the App's ``Settings.artifacts_dir`` (serve
side) so the two halves cannot be pointed at different directories by a one-sided edit.

AIDEV-NOTE: this is the LOCAL-mode store only. In the `k8s` backend the Runner Job and the
App are separate pods with separate disks, so a filesystem store there loses every over-cap
result (OME-929) — which is why that pairing is now refused at startup. Deployed artifact
storage is object storage; see :data:`ARTIFACT_STORE`."""

DEFAULT_ARTIFACTS_DIR = str(Path(tempfile.gettempdir()) / "screamingface-engine" / "artifacts")
"""Fallback for an unset :data:`ARTIFACTS_DIR`. A temp path on purpose: artifacts are
short-lived hand-offs (swept by TTL), not an archive.

AIDEV-NOTE: fetching does NOT delete them — that was removed on OME-892 review (content
addressing means one file backs many tickets, and a Range request must leave the rest
fetchable). TTL is the only cleanup."""

# --- artifact storage backend (OME-929) -----------------------------------------------------
# WHY these are DEPLOY_TIME and not derived: the Runner cannot see the cluster topology it runs
# in, so the chart states it. The App CAN see it (`Settings.runner`), and refuses to start when
# `runner="k8s"` is paired with filesystem storage — the combination that IS the OME-929 bug.
#
# INVARIANT: each name here must equal `Settings`' env alias for the same value, i.e.
# `URL4_CLOUD_` + the field name, uppercased. `test_artifact_storage_selection.py` pins that,
# because a one-sided rename would point the writer and the reader at different buckets — the
# same class of failure as OME-929, in a form the 404 message would not even hint at.
ARTIFACT_STORE = "URL4_CLOUD_ARTIFACT_STORE"
"""filesystem" (local: one process, one disk) or "s3" (deployed: separate pods).

Absent means "filesystem", which is right for local and WRONG for `k8s` — so the App refuses
that pairing rather than defaulting into it silently, the way OME-929 did."""

ARTIFACT_S3_ENDPOINT_URL = "URL4_CLOUD_ARTIFACT_S3_ENDPOINT_URL"
"""Base URL of the S3-compatible endpoint, e.g. the bundled Garage Service."""

ARTIFACT_S3_BUCKET = "URL4_CLOUD_ARTIFACT_S3_BUCKET"
"""Bucket holding the content-addressed result objects."""

ARTIFACT_S3_REGION = "URL4_CLOUD_ARTIFACT_S3_REGION"
"""Signing region. Arbitrary but must match what the endpoint expects; Garage's default is
its own configured region name, NOT an AWS one."""

DEFAULT_ARTIFACT_S3_REGION = "garage"

ARTIFACT_S3_ACCESS_KEY = "URL4_CLOUD_ARTIFACT_S3_ACCESS_KEY"
"""Access key id. Travels by Secret, like :data:`TAVILY_API_KEY`."""

ARTIFACT_S3_SECRET_KEY = "URL4_CLOUD_ARTIFACT_S3_SECRET_KEY"
"""Secret access key. INVARIANT: Secret only — never a ConfigMap, never logged. A ConfigMap is
readable by anything with `get` on it and is printed in plain text by `helm get manifest`."""

ARTIFACT_SIGNING_KEY = "URL4_CLOUD_ARTIFACT_SIGNING_KEY"
"""Shared HMAC key for short-lived artifact URLs (OQ-3.2, contracts.md C6).

The App SIGNS a mount result's 303 `Location` and VERIFIES it on `GET /artifacts/{id}`
(uniform executor PRD 04). One name, so the signer and the verifier cannot be pointed at
different keys by a one-sided edit — the same one-name invariant :data:`ARTIFACTS_DIR` states.

INVARIANT: Secret only — a signing key is authorization material (a holder can mint a fetch
credential for any artifact id), so it must never travel by ConfigMap or be logged.

AIDEV-NOTE: not yet in :data:`DEPLOY_TIME`, though the chart does render this Secret
(`deploy/helm/templates/secret-artifact-signing.yaml`). An unset key means the tier refuses to
sign (a 502 at spill time, never an unsigned redirect)."""

# --- run blob store backend (OME-1540; #1603 review, owner decision 2026-11-03) -------------
# FEATURE: uploaded blobs get their OWN store, so a client filling it fails uploads and never the
# result delivery a paid run depends on. Same shape as the artifact names above, same INVARIANT:
# each equals `Settings`' env alias for the field (`URL4_CLOUD_` + field name, uppercased).
BLOB_STORE = "URL4_CLOUD_BLOB_STORE"
"""filesystem" or "s3": the blob store's OWN backend, read by the App (upload/fetch) and the
Runner (model-call reads) alike.

Absent means "follow the artifact store" — blobs under the `blobs/` prefix of the artifact
directory or bucket, the pre-review layout. The chart always renders it, so a deployment always
gets a separate store; the follow mode remains for a bare local process."""

BLOBS_DIR = "URL4_CLOUD_BLOBS_DIR"
"""Directory of the filesystem blob store when :data:`BLOB_STORE` is "filesystem"."""

RUN_RESULTS_STORE = "URL4_CLOUD_RUN_RESULTS_STORE"
"""The run-results store (E5 P2 spec D9a): ``s3`` on a deployment, ``filesystem`` locally, unset
when there is none. A run that carries a `RESULT_PREFIX` on a pool with none fails
``result_store_missing`` before any model call (R5)."""
RUN_RESULT_WRITE_BUDGET_S = "URL4_CLOUD_RUN_RESULT_WRITE_BUDGET_S"
"""How long the runner retries a refused write to the run-results store (R5), in seconds."""
RUN_RESULTS_DIR = "URL4_CLOUD_RUN_RESULTS_DIR"
"""The folder of a ``filesystem`` run-results store."""
RUN_RESULTS_S3_ENDPOINT_URL = "URL4_CLOUD_RUN_RESULTS_S3_ENDPOINT_URL"
RUN_RESULTS_S3_BUCKET = "URL4_CLOUD_RUN_RESULTS_S3_BUCKET"
RUN_RESULTS_S3_REGION = "URL4_CLOUD_RUN_RESULTS_S3_REGION"
RUN_RESULTS_S3_ACCESS_KEY = "URL4_CLOUD_RUN_RESULTS_S3_ACCESS_KEY"
RUN_RESULTS_S3_SECRET_KEY = "URL4_CLOUD_RUN_RESULTS_S3_SECRET_KEY"
"""The bucket of an ``s3`` run-results store. INVARIANT: never the artifact bucket, which
expires everything after 2 days; the runner pool's key may only write (§8)."""

DEFAULT_BLOBS_DIR = str(Path(tempfile.gettempdir()) / "screamingface-engine" / "blobs")
"""Fallback for an unset :data:`BLOBS_DIR`: a sibling of :data:`DEFAULT_ARTIFACTS_DIR`, never
inside it, so the two stores never share a directory tree."""

BLOB_S3_ENDPOINT_URL = "URL4_CLOUD_BLOB_S3_ENDPOINT_URL"
"""Base URL of the blob store's S3 endpoint — by default the chart's second bundled Garage."""

BLOB_S3_BUCKET = "URL4_CLOUD_BLOB_S3_BUCKET"
"""Bucket holding the run blobs."""

BLOB_S3_REGION = "URL4_CLOUD_BLOB_S3_REGION"
"""Signing region of the blob endpoint; defaults to :data:`DEFAULT_ARTIFACT_S3_REGION`."""

BLOB_S3_ACCESS_KEY = "URL4_CLOUD_BLOB_S3_ACCESS_KEY"
"""Access key id of the blob store. Travels by Secret, like :data:`ARTIFACT_S3_ACCESS_KEY`."""

BLOB_S3_SECRET_KEY = "URL4_CLOUD_BLOB_S3_SECRET_KEY"
"""Secret access key of the blob store. INVARIANT: Secret only — never a ConfigMap, never
logged."""

RESULT_INLINE_CAP_BYTES = "URL4_CLOUD_RESULT_INLINE_CAP_BYTES"
"""Largest result body (UTF-8 bytes) that rides the result frame inline; anything larger is
spilled whole to :data:`ARTIFACTS_DIR`. Replaces the pre-OME-892 truncation cap."""

DEFAULT_RESULT_INLINE_CAP_BYTES = 524_288
"""512 KiB — half the historical 1 MiB wire cap, with the excess as envelope headroom.

WHY not 1 MiB (the measured failure this fixes, OME-949): the inline gate compares the RAW
UTF-8 result against this cap, but what is PUBLISHED is the CloudEvent envelope wrapping it
— ids, source, subject, time, plus JSON re-escaping of the result string. Measured on real
DRACO aggregates the envelope inflates the frame ≈6% over the raw result (619,026-byte
result → 657,732-byte frame), and a broker at the common 1 MiB `max_payload` default then
REJECTS the publish with ``nats: maximum payload exceeded`` — at the run's final frame,
after every model call has already been paid for. A raw result in roughly
(0.94 MiB, 1.00 MiB] therefore failed deterministically while both smaller (inline, fits)
and larger (spilled to an artifact reference, tiny) results succeeded. 512 KiB leaves two
times the observed envelope cost as margin; anything in (512 KiB, hard cap] spills to
:data:`ARTIFACTS_DIR`, which the SDK redeems transparently.
"""

RESULT_HARD_CAP_BYTES = "URL4_CLOUD_RESULT_HARD_CAP_BYTES"
"""Absolute result ceiling: past this the run FAILS with ``result_too_large`` instead of
spilling. The result is already in Runner RAM when checked (string + encoded copy ≈ 2-3× its
size), so size this to pod memory, not disk."""

BRIDGE_MEMORY_BUDGET_BYTES = "URL4_CLOUD_BRIDGE_MEMORY_BUDGET_BYTES"
"""Memory ceiling for the runner's event-bridge backlog: past it the run FAILS with
``BridgeOverflowError`` instead of buffering on. Converted to an event count at 512 B per
event (see ``runner.executor.EVENT_SIZE_ESTIMATE_BYTES``) — a bound on what the backlog may
COST, not on how wide a DAG may be (OME-906)."""

DEFAULT_BRIDGE_MEMORY_BUDGET_BYTES = 67_108_864
"""64 MiB ≈ 131 072 events at the 512 B estimate — 30× the widest burst measured (OME-906)
and 1/16 of :data:`DEFAULT_RESULT_HARD_CAP_BYTES`, in the same process."""

DEFAULT_RESULT_HARD_CAP_BYTES = 1_073_741_824
"""1 GiB — clears a plausible full-benchmark-scale report while catching runaway output."""

DEFAULT_NATS_URL = "nats://localhost:4222"
"""Fallback for an unset :data:`NATS_URL`. Lives beside the name it defaults so the two cannot
drift — every reader of the variable needs the same answer for "and if it is absent?"."""

IO_CONCURRENCY = "URL4_CLOUD_IO_CONCURRENCY"
"""Per-run downstream in-flight budget (OME-908): how many fetches this run may hold
against the gateway at once.

Deployed mode: the App writes it onto every Job from `Settings.runner_io_concurrency`
(a static per-run bound — each Job is its own process, so no shared scheduler exists to
be dynamic), and `build_executor` passes it to `url4.dag.run(concurrency=…)` where
URL4's own `BoundedIOLayer` enforces it.

Local mode NEVER writes it: the in-process runner instead fair-shares one gate across
its concurrent runs (`runner.fair_share`), which replaces — not stacks under — the
per-run bound. `InProcessJobRunner._env` pops any ambient copy for exactly that reason.

Not a secret: a concurrency hint, readable by design like every other per-run knob."""

SYFTHUB_URL = "URL4_CLOUD_SYFTHUB_URL"
"""The SyftHub Hub origin of the `/syfthub` route (plan PD2). Absent: the public Hub. The chart
renders it only when `config.syfthubUrl` is set (plan PD18)."""

SYFTHUB_SPACE_URL = "URL4_CLOUD_SYFTHUB_SPACE_URL"
"""The ONE Syft Space origin the `/syfthub` route may query (spec D7). Absent: the route refuses
with `syfthub_unconfigured`. The chart renders it only when `config.syfthubSpaceUrl` is set."""

# --- the sets the adapters and their tests are keyed off -------------------------------------
SECRET: frozenset[str] = frozenset()
"""Values that must NEVER appear literally in a Job spec.

A Job object is not a secret store — it is readable with ``get jobs`` RBAC alone, echoed by
``kubectl describe``/``-o yaml``, and captured in the create-call audit log. Anything listed here
must travel by reference (``valueFrom.secretKeyRef``); `test_job_env_contract.py` pins that, keyed
off this set.

Currently EMPTY, and that is the point: the caller's bearer token was the only member, and no run
carries one any more (see :data:`IDENTITY_HEADER_ENV`). The caller's source credential
(:data:`SOURCE_CREDENTIALS`) is deliberately NOT a member: owner decision N5 (2026-12-05) accepts it
as plain text in the run env and the queue message, so it travels as a literal, as the identity
does. The set stays so the contract test keeps holding — re-adding a per-run secret must go through
it rather than around it.
"""

REQUIRED = frozenset({TOPIC, EXPRESSION})
"""Absent ⇒ run mode raises ``runner.main.RunnerConfigError`` at boot (the PER-RUN env error; a
bad declared world is ``world.config.WorldConfigError``). Every adapter must write these."""

WRITTEN_BY_APP = frozenset(
    {
        TOPIC,
        EXPRESSION,
        JOB_DEADLINE_S,
        JOB_DEADLINE_AT,
        STREAM_GRACE_S,
        TRACEPARENT,
        ANSWER_SEED,
        CAPTURE,
        REPLAY_FROZEN_COPY,
        LOCAL_RUNTIME,
        CACHE_PARTICIPATE,
        CACHE_MAX_AGE_S,
        EXTRA_MODELS,
        IO_CONCURRENCY,
        RUN_SHAPE,
        CHAT_INPUT,
        SPEC_VERSION,
        WORLD_DIGEST,
        RESULT_PREFIX,
        EXCLUSIVE,
        PREPARED_ADMISSION,
        SOURCE_CREDENTIALS,
        *IDENTITY_HEADER_ENV.values(),
    }
)
"""The per-run subset. A key the App writes that is NOT in here reaches nothing.

AIDEV-NOTE (corrected on OME-929): this used to claim "the direction that breaks silently is an
unread WRITE, not an unwritten READ (which simply falls back)". That reasoning is what let
`ARTIFACTS_DIR` sit in `DEPLOY_TIME` — documented as Helm-owned — while Helm set nothing, and
both halves fell back to their own pod-local `/tmp`. An unwritten READ falls back SILENTLY, and
whether that is benign depends entirely on what the fallback means: a byte count has a safe
default, a storage LOCATION does not. Both directions are now checked —
`test_deploy_time_chart_contract.py` asserts the chart actually writes these."""

ACTIVITY_LEVEL = "URL4_CLOUD_ACTIVITY_LEVEL"
"""Deployment-owned full/off activity policy; absent means full, never request-controlled."""

DEPLOY_TIME = frozenset(
    {
        NATS_URL,
        AIGATEWAY_BASE_URL,
        AIGATEWAY_MODEL,
        AIGATEWAY_BLOB_REFS,
        TAVILY_API_KEY,
        RUNNER_CONFIG,
        ARTIFACTS_DIR,
        RESULT_INLINE_CAP_BYTES,
        RESULT_HARD_CAP_BYTES,
        BRIDGE_MEMORY_BUDGET_BYTES,
        ACTIVITY_LEVEL,
        ARTIFACT_STORE,
        ARTIFACT_S3_ENDPOINT_URL,
        ARTIFACT_S3_BUCKET,
        ARTIFACT_S3_REGION,
        ARTIFACT_S3_ACCESS_KEY,
        ARTIFACT_S3_SECRET_KEY,
        BLOB_STORE,
        BLOBS_DIR,
        BLOB_S3_ENDPOINT_URL,
        BLOB_S3_BUCKET,
        BLOB_S3_REGION,
        BLOB_S3_ACCESS_KEY,
        BLOB_S3_SECRET_KEY,
        RUN_RESULTS_STORE,
        RUN_RESULTS_S3_ENDPOINT_URL,
        RUN_RESULTS_S3_BUCKET,
        RUN_RESULTS_S3_REGION,
        RUN_RESULTS_S3_ACCESS_KEY,
        RUN_RESULTS_S3_SECRET_KEY,
        RUN_RESULT_WRITE_BUDGET_S,
        SYFTHUB_URL,
        SYFTHUB_SPACE_URL,
    }
)
"""Helm owns these end-to-end. The App writing one would make it two sources of truth again."""

__all__ = [
    "AIGATEWAY_BASE_URL",
    "AIGATEWAY_BLOB_REFS",
    "AIGATEWAY_MODEL",
    "ARTIFACTS_DIR",
    "BRIDGE_MEMORY_BUDGET_BYTES",
    "CACHE_MAX_AGE_S",
    "CACHE_PARTICIPATE",
    "CHAT_INPUT",
    "DEFAULT_ARTIFACTS_DIR",
    "DEFAULT_BRIDGE_MEMORY_BUDGET_BYTES",
    "DEFAULT_NATS_URL",
    "DEFAULT_RESULT_HARD_CAP_BYTES",
    "DEFAULT_RESULT_INLINE_CAP_BYTES",
    "DEFAULT_STREAM_GRACE_S",
    "ARTIFACT_S3_ACCESS_KEY",
    "ARTIFACT_S3_BUCKET",
    "ARTIFACT_S3_ENDPOINT_URL",
    "ARTIFACT_S3_REGION",
    "ARTIFACT_S3_SECRET_KEY",
    "ARTIFACT_SIGNING_KEY",
    "ARTIFACT_STORE",
    "AT_MOST_ONE_MARKER",
    "BLOBS_DIR",
    "BLOB_S3_ACCESS_KEY",
    "BLOB_S3_BUCKET",
    "BLOB_S3_ENDPOINT_URL",
    "BLOB_S3_REGION",
    "BLOB_S3_SECRET_KEY",
    "BLOB_STORE",
    "DEFAULT_ARTIFACT_S3_REGION",
    "DEFAULT_BLOBS_DIR",
    "DEPLOY_TIME",
    "DRIVER_SPEC_VERSION",
    "EXCLUSIVE",
    "EXPRESSION",
    "EXTRA_MODELS",
    "IDENTITY_HEADER_ENV",
    "IO_CONCURRENCY",
    "JOB_DEADLINE_S",
    "JOB_DEADLINE_AT",
    "MIN_DEADLINE_LEFT_S",
    "NATS_URL",
    "PREPARED_ADMISSION",
    "REQUIRED",
    "RESULT_HARD_CAP_BYTES",
    "RESULT_PREFIX",
    "RECIPE_ADDRESSES",
    "ROUTER_ROUTE_PREFIX",
    "ROUTER_SPEC_VERSION",
    "RUN_RESULT_WRITE_BUDGET_S",
    "RUN_RESULTS_DIR",
    "RUN_RESULTS_S3_ACCESS_KEY",
    "RUN_RESULTS_S3_BUCKET",
    "RUN_RESULTS_S3_ENDPOINT_URL",
    "RUN_RESULTS_S3_REGION",
    "RUN_RESULTS_S3_SECRET_KEY",
    "RUN_RESULTS_STORE",
    "RESULT_INLINE_CAP_BYTES",
    "RUNNER_CONFIG",
    "STREAM_GRACE_S",
    "SECRET",
    "SOURCE_CREDENTIALS",
    "SYFTHUB_SPACE_URL",
    "SYFTHUB_URL",
    "TAVILY_API_KEY",
    "TOPIC",
    "TRACEPARENT",
    "WRITTEN_BY_APP",
    "cache_policy_from_env",
    "io_concurrency_from_env",
    "cache_policy_to_env",
    "chat_input_from_env",
    "child_deadline_s",
    "deadline_at_from_env",
    "deadline_at_to_env",
    "deadline_left_s",
    "driver_start_env",
    "exclusive_from_env",
    "extra_models_to_env",
    "identity_from_env",
    "identity_from_headers",
    "identity_for_forwarding",
    "identity_to_env",
    "needs_router_spec_version",
    "number_from_env",
    "prepared_admission_env",
    "prepared_from_env",
    "result_prefix_from_env",
    "router_fence_env",
    "shape_env",
    "spells_router",
    "upstream_headers",
]
