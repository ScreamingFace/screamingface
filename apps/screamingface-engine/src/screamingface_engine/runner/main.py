"""The `screamingface-engine run` entrypoint: reads its Job env, wires the executor
and NATS publisher, and drives one url4 run end to end via
``url4.streaming.lifecycle.run``.

Reached from :func:`screamingface_engine.cli.main` — the same console script that serves the control
plane, entered with a different subcommand. Nothing here imports the serving half; see the
layering note in :mod:`screamingface_engine.runner`.
"""

import asyncio
import functools
import logging
import os
import sys
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx

from screamingface_engine import child_protocol, job_env
from screamingface_engine.adapters.jetstream import JetStreamPublisher
from screamingface_engine.artifacts import ArtifactWriter, StreamingArtifactWriter
from screamingface_engine.artifacts.run_results import RunResultWriter
from screamingface_engine.artifacts.spool import ResultSpool
from screamingface_engine.artifacts.wiring import (
    chat_input_reader_from_env,
    result_sink_from_env,
    result_writer_from_env,
)
from screamingface_engine.benchmarks import EMPTY_BENCHMARKS, BenchmarkRegistry
from screamingface_engine.benchmarks.builtins import BUILTIN_BENCHMARKS
from screamingface_engine.candidate_outcomes import CandidateOutcome
from screamingface_engine.candidate_record import CandidateRecordFold, binding_record
from screamingface_engine.client_provenance import (
    CLIENT_VERSION_ENV,
    ProvenanceExecutor,
    valid_version,
)
from screamingface_engine.evidence_retention import subject_retained
from screamingface_engine.logs import run_scope
from screamingface_engine.observations import ObserverFactory
from screamingface_engine.process_memory import log_process_memory
from screamingface_engine.request_scope import RequestScope
from screamingface_engine.run_evidence import SettlementWatch, settlement_of
from screamingface_engine.runner.executor import Url4Executor
from screamingface_engine.runner.fair_share import FairShareGate, FairShareIOLayer
from screamingface_engine.runner.operation_capture import (
    OperationCapturingExecutor,
    new_case_result_store,
)
from screamingface_engine.runner.prepared_get_frames import FencedFrames
from screamingface_engine.runner.prepared_input_client import prepared_input_opener
from screamingface_engine.runner.summary import RunSummary
from screamingface_engine.source_credentials import source_credentials_from_env
from screamingface_engine.subjects import RUN_ROOT_NODE
from screamingface_engine.tracing.loader import load_span_sink
from screamingface_engine.tracing.relay import SpanRelay
from screamingface_engine.world.config import AigatewaySection, WorldConfig, load_config
from screamingface_engine.world.factory import (
    SharedWorld,
    World,
    build_world,
    shared_world_serves,
    world_reads_answer_seed,
)
from screamingface_engine.world.router_prepared_input import PreparedInputContext
from screamingface_engine.world.web_tools import tavily_key
from url4.streaming.interfaces import EventPublisher
from url4.streaming.lifecycle import run
from url4.streaming.protocol import CachePolicy
from url4.streaming.trace import parse_traceparent

logger = logging.getLogger(__name__)


class _SummarizingExecutor(Protocol):
    """The executor surface the runner's terminal logging needs beyond the port.

    A Protocol rather than the concrete wrapper so `_log_terminal` is testable with a fake
    that records a summary and nothing else — the function needs exactly this accessor.
    """

    def last_summary(self) -> RunSummary | None: ...


class RunnerConfigError(ValueError):
    """The per-run Job environment is missing or malformed."""


def request_scope_from_env(env: Mapping[str, str]) -> RequestScope:
    """Producer 1 (F2, AC6): the child boot's caller state, read off its Job environment.

    One run has exactly one caller, so every value the connector used to pin on the handler is
    here instead, resolved once before the world is built and bound around the run by
    `Url4Executor`. The identity is optional (absent means anonymous); the cache policy is total;
    the seed is the one value that REFUSES the run when malformed.

    Raises:
        RunnerConfigError: ``CAPTURE`` or ``REPLAY_FROZEN_COPY`` is malformed, or both are set,
            for the same reason (a capture or replay must never silently run as a normal run).
            ``ANSWER_SEED`` is present but not an integer. This is the same
            refusal `job_env.answer_seed_from_env` always produced — a run silently executed
            without its declared seed would publish a score claiming a sitting it never had.
            Also an unknown ``RUN_SHAPE``, a ``CHAT_INPUT`` that disagrees with the shape, and a
            malformed ``JOB_DEADLINE_S`` on a direct run.
            Also a ``SOURCE_CREDENTIALS`` value that is not a JSON object of host to token (SyftHub
            route); the error names the key, never the value.
    """

    try:
        answer_seed = job_env.answer_seed_from_env(env)
        capture = job_env.capture_from_env(env)
        replay_frozen_copy = job_env.replay_frozen_copy_from_env(env)
        if capture and replay_frozen_copy is not None:
            raise ValueError(
                f"{job_env.CAPTURE} and {job_env.REPLAY_FROZEN_COPY} cannot be set together"
            )
        shape = job_env.run_shape_from_env(env)
        # WHY: checks the shape/key pair (CR-S9); `build_executor` reads the value by the same rule.
        job_env.chat_input_from_env(env)
        direct = shape == "direct"
        source_credentials = source_credentials_from_env(env)
    except ValueError as exc:
        raise RunnerConfigError(str(exc)) from exc
    # FEATURE (uniform executor PRD 04, review of PRD 05): a DIRECT run is a mount call — the
    # sync surface the node tier served — so it keeps that surface's two rules. `origin="sync"`
    # lets the caller's declared `X-Answer-Seed` reach aigateway outside a candidate invocation
    # (the connector's seed rule), and the run's own deadline bounds each aigateway attempt and
    # retry (04-review-fixes §2.1) — no aigateway attempt starts past the run's own deadline.
    # FEATURE: chat-run CR-S15. A chat run gets the run deadline too, but keeps origin `run`:
    # it is not a sync surface.
    job_deadline = _deadline_from_env(env) if shape in ("direct", "chat") else None
    return RequestScope(
        identity_headers=job_env.identity_from_env(env),
        answer_seed=answer_seed,
        cache=job_env.cache_policy_from_env(env),
        origin="sync" if direct else "run",
        deadline=None if job_deadline is None else time.monotonic() + job_deadline,
        capture=capture,
        replay_frozen_copy=replay_frozen_copy,
        local_runtime=job_env.local_runtime_from_env(env),
        source_credentials=source_credentials,
    )


def stream_grace_s(env: Mapping[str, str]) -> float:
    """The drain grace before a finished run's stream is reclaimed.

    INVARIANT: never raises. A typo in this env var must not take down every Job at teardown —
    the cost of the default being wrong is a slightly late reclamation, the cost of raising is
    a leaked stream on every run.
    """
    return job_env.number_from_env(
        env, job_env.STREAM_GRACE_S, job_env.DEFAULT_STREAM_GRACE_S, log=logger
    )


def bridge_budget_from_env(env: Mapping[str, str]) -> int:
    """The Runner's event-bridge memory budget: the bytes the backlog may cost before the
    run fails with ``BridgeOverflowError`` (OME-906).

    Deploy-time like the result caps, tolerant fallback the same: of the two wrong answers
    to an unparseable value ("crash every run at boot" vs "run with the shipped default")
    the default is the one that costs nothing.
    """
    return job_env.number_from_env(
        env,
        job_env.BRIDGE_MEMORY_BUDGET_BYTES,
        job_env.DEFAULT_BRIDGE_MEMORY_BUDGET_BYTES,
        log=logger,
    )


def result_delivery_from_env(env: Mapping[str, str]) -> tuple[int, int, ArtifactWriter]:
    """The Runner's result-delivery wiring: (inline cap, hard cap, spill store).

    FEATURE: deliver large results in full instead of cutting them off at 1 MiB (OME-892),
    and have them survive this Job's own disk (OME-929).

    Reads the same URL4_CLOUD_* names the App's `Settings` serve side reads, so the writer and
    the `GET /artifacts/{id}` server resolve ONE store by construction.

    INVARIANT: an object store selected but not fully configured raises HERE. That surfaces as
    a Terminated(failed) frame on the run's topic — loudly, before any model call — rather than
    as a claim ticket that redeems to a 404 once the whole run has been paid for.

    AIDEV-NOTE: the caps fall back tolerantly (a byte count has a safe default) while the
    STORE does not. That asymmetry is the OME-929 lesson: an unwritten value falls back
    silently, and only some fallbacks are harmless.
    """
    inline_cap = job_env.number_from_env(
        env, job_env.RESULT_INLINE_CAP_BYTES, job_env.DEFAULT_RESULT_INLINE_CAP_BYTES, log=logger
    )
    hard_cap = job_env.number_from_env(
        env, job_env.RESULT_HARD_CAP_BYTES, job_env.DEFAULT_RESULT_HARD_CAP_BYTES, log=logger
    )
    # The store construction lives in `result_writer_from_env`, the one place the run path's
    # spill store is chosen.
    return inline_cap, hard_cap, result_writer_from_env(env)


def result_spools(
    store: ArtifactWriter | StreamingArtifactWriter | None, *, inline_cap: int, hard_cap: int
) -> Callable[[], ResultSpool] | None:
    """Each run's result spool over the run's result store (memory fix 3, OME-1835).

    None when the store cannot stream (a test double): such a run keeps today's whole-string
    path.
    """
    if not isinstance(store, StreamingArtifactWriter):
        return None
    return functools.partial(ResultSpool, store, inline_cap=inline_cap, hard_cap=hard_cap)


async def run_and_reclaim(
    publisher: JetStreamPublisher,
    topic: str,
    run_once: Callable[[], Awaitable[None]],
    *,
    grace_s: float = job_env.DEFAULT_STREAM_GRACE_S,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    retain: Callable[[str], Awaitable[bool]] | None = None,
    trim: Callable[[str], Awaitable[None]] | None = None,
) -> None:
    """Drive one run, then reclaim its subject on the shared events stream.

    WHY the runner owns this: `DELETE /` is the only other path that reclaims a run, and it
    needs a capability token — those expire `iat_window_s` (60s) after minting and cannot be
    re-issued for an existing topic, so any run longer than a minute could never tear its own
    subject down. Every such run left its frames on the shared stream until `max_age` (24h)
    or the store's own `max_bytes`/`max_msgs_per_subject` limits eventually dropped them.

    INVARIANT: the reclamation is in a `finally`. A run that raised is precisely the run whose
    subject would otherwise be left behind.

    `retain` (OME-946) is consulted after the grace: True skips the purge, leaving a failed
    run's frames to `max_age` for post-mortem (`evidence_retention.subject_retained`). None
    keeps the unconditional purge. `trim` (OME-1462) caps what a retained run keeps
    (`JetStreamPublisher.trim_retained`); None keeps it whole.
    """
    try:
        await run_once()
    finally:
        # WHY the delay: `delete_stream` purges the subject, KEEPING the terminal frame
        # (erd.md §5; `_JetStreamConnection.delete_stream`'s own docstring). Purging the
        # instant the terminal frame is published would still drop every EARLIER frame of the
        # subject — the ones a client that has not drained yet is still resuming through —
        # forcing its replay to fail with `stream_reclaimed` instead of finishing the read.
        await sleep(grace_s)
        try:
            # Inside the guard: a retention check that raises must not supersede the run's
            # own outcome either; the frames then simply wait for `max_age`.
            # WHY if/else and not an early `return`: a `return` inside `finally` silently
            # DISCARDS the exception propagating from a raised run.
            if retain is not None and await retain(topic):
                logger.info("kept the stream of failed run %s for post-mortem", topic)
                if trim is not None:
                    await trim(topic)
            else:
                await publisher.delete_stream(topic)
        except Exception:
            # INVARIANT: nothing here may escape. Teardown is best-effort by design and
            # `max_age` expiry is the stated backstop (EV-D13: a crashed runner that never
            # reaches this line loses nothing but the early purge), so the cost of swallowing
            # is a late reclamation. The cost of raising is far worse in BOTH directions: on the
            # success path it reports a run that published `Terminated(succeeded)` as a Failed
            # Job, and on the failure path a raise inside `finally` SUPERSEDES the exception
            # already propagating, erasing the real cause of the failure from the Job's logs.
            #
            # WHY not `except APIError`: `delete_stream` connects lazily, so it also raises
            # `NoServersError`, `ConnectionClosedError` and `nats.errors.TimeoutError` — none of
            # which are `APIError`. A broker blip is exactly when reclamation fails, so the
            # narrow clause missed the cases that actually happen.
            logger.warning("could not reclaim stream for topic %s", topic, exc_info=True)


@dataclass(frozen=True)
class RunnerParams:
    """The per-run values read off the Job's env — topic, expression, NATS URL, deadline."""

    topic: str
    url4: str
    nats_url: str
    deadline_s: float | None = None
    client_version: str | None = None
    # Set only by the Engine's driver (E5 P2 spec D9a): the run reports its record, and writes
    # its result under this prefix in the run-results store.
    result_prefix: str | None = None


def _deadline_from_env(environ: Mapping[str, str]) -> float | None:
    """Parse the run's deadline; absent means unbounded.

    WHY the run enforces this itself when k8s already sets ``activeDeadlineSeconds``: the
    substrate's deadline kills the POD, which ends the process before it can publish anything —
    leaving the topic with no terminal frame and every subscriber waiting. Self-terminating first
    is what turns the deadline into a ``Terminated(timed_out)`` a client can actually observe.
    A malformed value is refused rather than silently treated as unbounded.
    """
    raw = environ.get(job_env.JOB_DEADLINE_S)
    if raw is None:
        return None
    try:
        deadline = float(raw)
    except ValueError as exc:
        raise RunnerConfigError(f"{job_env.JOB_DEADLINE_S} is not a number: {raw!r}") from exc
    if deadline <= 0:
        raise RunnerConfigError(f"{job_env.JOB_DEADLINE_S} must be positive, got {deadline}")
    return deadline


def params_from_env(environ: Mapping[str, str]) -> RunnerParams:
    """Read required per-run env vars, turning a missing one into ``RunnerConfigError``."""
    try:
        topic = environ[job_env.TOPIC]
        url4 = environ[job_env.EXPRESSION]
    except KeyError as exc:
        raise RunnerConfigError(f"missing required runner env var: {exc.args[0]}") from exc
    return RunnerParams(
        topic=topic,
        url4=url4,
        nats_url=environ.get(job_env.NATS_URL, job_env.DEFAULT_NATS_URL),
        deadline_s=_deadline_from_env(environ),
        client_version=valid_version(environ.get(CLIENT_VERSION_ENV)),
        result_prefix=job_env.result_prefix_from_env(environ),
    )


def _seeded_world(
    env: Mapping[str, str],
    config: WorldConfig | None,
    shared: SharedWorld | None,
    build: Callable[[WorldConfig], Awaitable[World]],
) -> tuple[Callable[[], Awaitable[World]], Callable[[], RequestScope]]:
    """The run's world factory and its request-scope producer, sharing ONE seed parse.

    FEATURE (F2, prd/01): the child boot's caller state is resolved by the scope producer when
    the run starts, and bound around the run by `Url4Executor` — so the world carries nothing
    per-request and the stateless connector reads the caller's own values (AC2). Both callables
    are LAZY for the same reason the world is: a malformed seed must fail the run (a Terminated
    frame on the topic), not take down the scheduling caller before the stream exists.

    INVARIANT (FX-40, contracts.md C9): a malformed ANSWER_SEED behaves exactly as on `main`,
    for BOTH world shapes. `main` parsed the seed inside the world factory, after the empty-world
    early return and before the model world was built. So a world with no model route never reads
    the seed and the run completes; a world with model routes refuses the run in its world
    factory — before anything is built or run — so `last_summary()` is `None`. The scope is
    memoized, so the refusal and the bound scope are the same parse, whichever runs first.

    ``shared`` is local mode's shared world (its io layer AND the ``[aigateway]`` section it was
    built from), or ``None`` for a per-run world. A shared world comes back with NO teardown: its
    owner closes it, never a run. ``shared.section`` is captured once, at startup — a run on the
    shared node must not re-read ``url4.toml`` a second time just to log; a per-run world
    (``shared is None``) still reads ``resolved()`` for its own config.

    FEATURE (OME-1069, FX-68): once the world is resolved, the run writes its world line — for
    a per-run world AND for the shared node, so every run says what it ran on, as on `main`.
    """

    @functools.cache
    def resolved() -> WorldConfig:
        return config if config is not None else load_config(env, include_extra_models=True)

    @functools.cache
    def reads_seed() -> bool:
        """Whether this run's world has a model call that reads the answer seed.

        Cached so the ONE predicate (`world_reads_answer_seed`, or the per-run world's own
        ``[aigateway]`` presence) is computed once per run and shared by `scope` and by the
        world line's section expression below, rather than each re-deriving it. A shared world
        with no model route (the deny-by-default layer, a bare read-side node) is the shape of a
        run with no ``[aigateway]`` table, which never wrote the line on `main` — so its config
        is not read.
        """
        if shared is not None:
            return world_reads_answer_seed(shared.io)
        return resolved().aigateway is not None

    @functools.cache
    def scope() -> RequestScope:
        if reads_seed():
            return request_scope_from_env(env)
        return request_scope_from_env(
            {name: value for name, value in env.items() if name != job_env.ANSWER_SEED}
        )

    async def world() -> World:
        bound = scope()  # FX-40: refuse a malformed seed before the world is built or run
        built: World = (shared.io, None) if shared is not None else await build(resolved())
        # WHY `shared.section` and not `resolved()` on the shared branch: `resolved()` re-reads
        # `url4.toml` from disk. On the shared node that file was already read once, at startup,
        # to build `shared.io` — reading it again per run means a file broken or changed after
        # startup fails or misreports every later run for a line that only logs, never builds,
        # anything. A per-run world (`shared is None`) has no such prior read, so it still calls
        # `resolved()`.
        section = (
            resolved().aigateway if shared is None else (shared.section if reads_seed() else None)
        )
        if section is not None:
            _log_world(env, section, bound.cache)
        return built

    return world, scope


def _log_world(env: Mapping[str, str], section: AigatewaySection, cache: CachePolicy) -> None:
    """The run's world line — byte-identical to `main`'s, on this module's logger.

    FEATURE (OME-1069): the world's resolved shape, logged once per run. The topic comes from the
    run's own env; the trace id is appended by the run-context filter, which is bound by the time
    the world is resolved. Model ids are public catalog names; `web_tools` is derived from the
    PRESENCE of the Tavily key (`world.web_tools.tavily_key`, the world's own normalization),
    never the key itself; `cache` states whether the run declared a policy, not its content.

    WHY here and not in `world.factory` (FX-68): the cache policy is the RUN's caller state, read
    by this run's scope producer, and the world carries no caller state (F2).
    """
    logger.info(
        "runner world topic=%s models=%d default_model=%s web_tools=%s cache=%s outbound=%s",
        env.get(job_env.TOPIC),
        len(section.models),
        section.default_model,
        "enabled" if tavily_key(env.get(job_env.TAVILY_API_KEY)) is not None else "disabled",
        _cache_stated(cache),
        "allowed" if section.allow_outbound else "denied",
    )


def _cache_stated(policy: CachePolicy) -> str:
    """Whether a run's cache policy stated anything — 'stated' or 'not-stated'.

    Its own token rather than the rendered policy: "did not declare" and "declared an
    all-unset policy" are different statements, and the world log only needs the first.
    """

    if policy.participate is not None or policy.max_age is not None:
        return "stated"
    return "not-stated"


def _chat_input_or_none(env: Mapping[str, str]) -> str | None:
    """The chat input of a chat run, by job_env's one rule; None when the pair is wrong.

    The pair error is raised inside the run by `request_scope_from_env` (CR-S9), before the
    world is built, so the executor build does not raise it.
    """
    try:
        return job_env.chat_input_from_env(env)
    except ValueError:
        return None


def build_executor(
    env: Mapping[str, str],
    config: WorldConfig | None = None,
    *,
    client: httpx.AsyncClient | None = None,
    tavily_client: httpx.AsyncClient | None = None,
    benchmarks: BenchmarkRegistry = EMPTY_BENCHMARKS,
    benchmark_assets_root: Path | None = None,
    io_gate: FairShareGate | None = None,
    observers: tuple[ObserverFactory, ...] = (),
    shared_world_provider: Callable[[], SharedWorld | None] | None = None,
    prepared_inputs: PreparedInputContext | None = None,
) -> OperationCapturingExecutor:
    """Wire an executor over the DECLARED world — without building it yet.

    The world is resolved on first ``execute`` (see ``Url4Executor._resolve_world``), so a bad
    config or an unreachable gateway surfaces as a Terminated(failed) frame on the topic
    rather than as a silent Job crash before the stream exists.

    ``client`` and ``tavily_client`` are test-only injection seams: production callers leave
    them ``None`` and let ``build_aigateway_world`` construct its own ``httpx.AsyncClient``(s);
    tests pass a fake/mocked client to avoid real network calls.

    ``job_env.TAVILY_API_KEY`` is an operator secret, handled the same way as
    ``AIGATEWAY_SECRET_KEY`` — never logged. It is read here and forwarded to
    ``build_aigateway_world`` as ``tavily_api_key``; when it is unset, the built world disables
    the web-search/web-fetch tool loop entirely (deny-by-default — see
    ``web_tools.build_client``), rather than leaving it half-configured.

    ``observers`` are per-execution factories supplied by composition. The empty default
    leaves execution without observers; optional telemetry policy belongs to its adapter.

    ``shared_world_provider`` is local mode's shared world: its io layer AND the ``[aigateway]``
    section it was built from, bundled into ONE ``world.factory.SharedWorld`` (B6 review round
    2, item 2 — two independent optional providers let a caller supply the io half without the
    section half, which silently dropped the run's world line, item 1, with no signal anywhere).
    ``None`` (every non-local caller) leaves the per-run world's own ``resolved()`` read in
    place, unchanged.

    ``prepared_inputs`` opens one run's authority over its prepared Router inputs (Unit 6 C2). It
    is entered only by a run that names a prepared input; ``None`` (every caller today) serves no
    prepared question and leaves a prepared definition for ADMIT to refuse.

    The concrete return type (not the ``Executor`` port) is deliberate: the composition root
    reads the run's process-level summary back off the wrapper after the run (OME-1069), and
    the wrapper is the only executor this function ever builds.
    """

    inline_cap, hard_cap, artifact_store = result_delivery_from_env(env)

    # FEATURE (OME-908): the run's downstream admission policy. `io_gate` is LOCAL mode's
    # shared fair-share gate; when present, the run's world io is wrapped into it under the
    # run's TOPIC key and `url4_run` states `concurrency=None` explicitly (the gate replaces
    # the per-run bound). Deployed mode passes no gate and instead reads the static budget the
    # App wrote onto the Job; `None` from a clean env omits the kwarg and URL4's default holds.
    run_key = env.get(job_env.TOPIC)
    # WHY `Any` and not `IOLayer`: `runner.main` is not an engine-importing module
    # (pinned by `test_only_engine_extensions_import_url4`); the callable's precise
    # type lives where it is defined, in `runner.executor`.
    io_wrap: Callable[[Any], Any] | None = None
    if io_gate is not None and run_key:
        io_wrap = lambda io: FairShareIOLayer(io, io_gate, run_key)  # noqa: E731 - binding read
    # FEATURE (unit 3, prd/03 C8): LOCAL mode builds ONE world, mounts it as the node's ASGI
    # surface, and runs every in-process run against that same world. `shared_world_provider` is
    # how a caller hands that shared world in WITHOUT building it here: it is read at executor
    # BUILD time (once per run) rather than captured, because local mode builds the world in the
    # App's startup hook, after this factory exists. A provider rather than the world itself also
    # keeps `build_executor`'s `partial` shape intact — the local composition's `benchmarks` and
    # `observers` keywords are read by tests, and a bespoke callable would erase them.
    #
    # INVARIANT: `None` (the deployed Job, and every non-local caller) leaves the per-run world
    # factory in place, byte-identical to before. The shared world's own teardown belongs to
    # whoever built it, so its factory returns NO teardown — a run must not close a world it does
    # not own.
    shared = shared_world_provider() if shared_world_provider is not None else None
    # FEATURE (FX-30, OME-880): a model admitted after the shared node was built is not a route
    # on it. Such a run builds its own per-run world, exactly as before the shared node existed,
    # and that world owns its own teardown.
    if shared is not None and not shared_world_serves(shared.io, env):
        shared = None

    async def _build(resolved: WorldConfig) -> World:
        # FEATURE (F1, prd/01): building the world lives in the shared world package, because
        # both halves build one. This closure supplies only the run mode's per-Job wiring — the
        # Job's own env and its optional test clients. The factory stays LAZY so a bad config or
        # unreachable gateway surfaces as a Terminated frame on the topic rather than crashing
        # the scheduling caller before the stream exists.
        return await build_world(
            env=env,
            config=resolved,
            client=client,
            tavily_client=tavily_client,
            benchmarks=benchmarks,
            benchmark_assets_root=benchmark_assets_root,
        )

    world_factory, scope_factory = _seeded_world(env, config, shared, _build)
    result_sink = result_sink_from_env(env)
    # WHY (E5 P2 spec D9a): a driver-started run's spilled result streams straight into its
    # Candidate's prefix in the run-results store, the only place it is read from; any other run
    # spills into the artifact store as before.
    spill_into = artifact_store if result_sink is None else RunResultWriter(result_sink)
    shape = job_env.run_shape_from_env(env)
    # WHY lazy: the reader is built inside the run, so a run whose blob store is not configured
    # fails INSIDE the run with `chat_input_unavailable`. The pair rule of shape and key is
    # checked by `request_scope_from_env`, also inside the run.
    chat = shape == "chat"
    return OperationCapturingExecutor(
        Url4Executor(
            world_factory=world_factory,
            request_scope_factory=scope_factory,
            result_cap=inline_cap,
            hard_cap=hard_cap,
            memory_budget=bridge_budget_from_env(env),
            artifact_store=artifact_store,
            io_wrap=io_wrap,
            io_concurrency=None if io_wrap is not None else job_env.io_concurrency_from_env(env),
            run_shape=shape,
            result_sink=result_sink,
            chat_input=_chat_input_or_none(env),
            chat_input_reader=functools.partial(chat_input_reader_from_env, env) if chat else None,
            prepared_inputs=prepared_inputs,
        ),
        observers=observers,
        media_writer=artifact_store,
        # WHY local and not the artifact store: see `benchmarks.case_result_store`.
        case_results=new_case_result_store,
        result_spools=result_spools(spill_into, inline_cap=inline_cap, hard_cap=hard_cap),
    )


span_sink = load_span_sink
"""The run's span sink (OME-1130): the shared leaf's loader, kept under this name as the
module's seam. The lazy OTel import that keeps it off a Job's cold path lives there."""


def _nats_host(url: str) -> str:
    """The NATS host for a log line — never the userinfo, which may carry credentials."""

    if "://" in url:
        return urlsplit(url).hostname or url
    return url.rsplit("@", 1)[-1]


def _log_boot(params: RunnerParams, traceparent: str | None) -> None:
    """The Job's first line: what this run is, sanitized.

    The expression itself is never logged — it is the caller's and may carry prompts; its
    LENGTH is enough to tell a large Evaluation from a smoke run (the control plane's own
    precedent). The NATS URL is reduced to its host for the same reason.
    """

    logger.info(
        "runner boot topic=%s url4_chars=%d deadline_s=%s nats_host=%s traceparent=%s",
        params.topic,
        len(params.url4),
        params.deadline_s,
        _nats_host(params.nats_url),
        "present" if traceparent else "absent",
    )


def _log_terminal(executor: _SummarizingExecutor, topic: str, started: float) -> None:
    """The run's process-level outcome and summary — the operator's one-stop answer.

    Exact-only, like the stream's own cost frames: a failed run states no cost and no cache
    counts, because neither is exact. The summary's `trace_id` is the one the executor
    received from `lifecycle.run` — exactly the id on the stream frames.
    """

    summary = executor.last_summary()
    duration_s = time.monotonic() - started
    if summary is None:
        logger.warning(
            "run ended without an executor summary topic=%s duration_s=%.1f",
            topic,
            duration_s,
        )
        return
    code = f" code={summary.error_code}" if summary.error_code is not None else ""
    error_type = f" type={summary.error_type}" if summary.error_type is not None else ""
    logger.info(
        "run finished topic=%s outcome=%s%s%s duration_s=%.1f",
        topic,
        summary.outcome,
        code,
        error_type,
        duration_s,
    )
    if summary.outcome != "succeeded":
        # FEATURE (OME-940): a FAILED run leaves the evidence line too. This used to `return`
        # here, so the only line carrying `trace_id` was emitted for successes — inverted from
        # the point of durable evidence, since the failed run is the one whose record is needed
        # after the frame stream's 60 s reclamation. The cost/cache fields stay success-only
        # (they are not exact for a failure, and a partial figure reads as a complete one), so
        # this states identity and outcome and stops there.
        error = " ".join(
            part
            for part in (
                f"code={summary.error_code}" if summary.error_code is not None else "",
                f"type={summary.error_type}" if summary.error_type is not None else "",
            )
            if part
        )
        logger.info(
            "run summary topic=%s trace_id=%s outcome=%s duration_s=%.1f%s",
            topic,
            summary.trace_id or "none",
            summary.outcome,
            duration_s,
            f" {error}" if error else "",
        )
        return
    cost = (
        "unpriced"
        if summary.pricing_version == "unpriced"
        else (f"{summary.cost_usd}" if summary.cost_usd is not None else "unknown")
    )
    fields = [
        f"topic={topic}",
        f"trace_id={summary.trace_id or 'none'}",
        f"outcome={summary.outcome}",
        f"duration_s={duration_s:.1f}",
        f"cost_usd={cost}",
        f"pricing={summary.pricing_version or 'unknown'}",
    ]
    fields.extend(f"{key}={value}" for key, value in (summary.cache_attributes or {}).items())
    fields.append(f"dropped_logs={summary.dropped_logs}")
    fields.append(f"high_water={summary.high_water}")
    logger.info("run summary %s", " ".join(fields))


async def _run_and_log(
    executor: OperationCapturingExecutor,
    publisher: EventPublisher,
    params: RunnerParams,
    traceparent: str | None,
) -> CandidateOutcome:
    """Drive one run, then log its terminal outcome and summary from the executor's record.

    `lifecycle.run` publishes the terminal frame and returns normally on failure, so the
    outcome is read back from the executor rather than inferred from an exception.

    Returns the run's Candidate outcome (OME-1785), from the one classifier (spec R3) and the
    summary's exact cost.
    """

    started = time.monotonic()
    # FEATURE (memory diagnostics, OME-1314): the process baseline before any work, and what it
    # holds at the end — inside `run_scope`, so both lines carry the run's topic and trace id.
    log_process_memory("run_start")
    record = record_fold(params, traceparent)
    watch = SettlementWatch(publisher, record=record)
    # WHY bound around the task's creation: the run's executor reads the record's refusal of its
    # run summary from the task's context (OME-1988).
    with binding_record(record):
        task = asyncio.ensure_future(
            run(
                watch,
                ProvenanceExecutor(executor, params.client_version),
                params.topic,
                params.url4,
                node=RUN_ROOT_NODE,
                traceparent=traceparent,
                deadline_s=params.deadline_s,
            )
        )
    try:
        await task
    finally:
        _log_terminal(executor, params.topic, started)
        log_process_memory("run_end")
    return settlement_of(watch, task, cost_usd=_summary_cost(executor))


def record_fold(params: RunnerParams, traceparent: str | None) -> CandidateRecordFold | None:
    """The fold of a driver-started run's record (E5 P2 spec §4.3); None for any other run,
    which nobody asks for one."""
    if params.result_prefix is None:
        return None
    return CandidateRecordFold(params.url4, trace_id=parse_traceparent(traceparent))


def _summary_cost(executor: object) -> Decimal | None:
    last_summary = getattr(executor, "last_summary", None)
    summary = None if last_summary is None else last_summary()
    cost = getattr(summary, "cost_usd", None)
    return cost if isinstance(cost, Decimal) else None


@dataclass(frozen=True)
class WarmState:
    """What a warm child prepared before its run was known (PRD 03)."""

    publisher: Any
    world_ok: bool
    # The world, built ahead from per-process config (None when the config does not load).
    shared: SharedWorld | None = None
    world_aclose: Callable[[], Awaitable[None]] | None = None


async def warm_up(
    environ: Mapping[str, str],
    *,
    publisher_factory: Callable[[str], Any] = JetStreamPublisher,
) -> WarmState:
    """The warm phase: the per-PROCESS work a child can do before its run is known.

    The imports are already paid by the time this runs (this module's import graph is the
    run path's). Here: connect to the broker and declare the shared events stream, and BUILD
    the declared world from its config file — the per-run world build was the largest share of
    a simple call's latency (kind B4: ~600 ms of ~800 ms). A broken config is reported in READY.

    INVARIANT (WRM-4): no per-run key is read here — not the topic, the identity, or the io budget.
    The world holds no caller state: the request scope (identity and seed)
    is bound per run and read at call time. A run whose admitted overlay (`EXTRA_MODELS`) this
    world does not route builds its own world instead (`shared_world_serves`), as before.
    """
    publisher = publisher_factory(environ.get(job_env.NATS_URL, job_env.DEFAULT_NATS_URL))
    await publisher.ensure_stream("")
    try:
        config = load_config(environ)
        io, world_aclose = await build_world(
            env=environ, config=config, benchmarks=BUILTIN_BENCHMARKS
        )
    except Exception:
        # WHY swallow: the run will fail with its own `Terminated(failed)` when it builds the
        # world (WC-D3). READY carries the verdict so the worker can count it.
        logger.warning("warm child: the world could not be built ahead", exc_info=True)
        return WarmState(publisher=publisher, world_ok=False)
    return WarmState(
        publisher=publisher,
        world_ok=True,
        shared=SharedWorld(io=io, section=config.aigateway),
        world_aclose=world_aclose,
    )


async def _run_process(
    publisher: JetStreamPublisher | None,
    shared: SharedWorld | None = None,
    report: Callable[[CandidateOutcome], None] | None = None,
    grant: str | None = None,
) -> CandidateOutcome | None:
    """One run from this process's environment, then its reclaim.

    `publisher` and `shared` are the warm phase's (an already-connected publisher, a world
    built ahead), or None for a cold `run`.

    Returns the run's Candidate outcome when its own frames reached the stream, else None
    (OME-1785, spec R3): a run whose subject had already ended published nothing. ``report``
    gets that outcome as soon as the frames are out, before the span export on the way out.

    ``grant`` (Unit 6, C14) is the App's grant for this run's prepared Router inputs, from the
    worker's RUN_SPEC; only a run given one has an authority over them.
    """
    params = params_from_env(os.environ)
    # WHY: entry-point composition owns plugin registration; the executor stays optional.
    from screamingface_engine.observation_plugins import observation_factories

    executor = build_executor(
        os.environ,
        benchmarks=BUILTIN_BENCHMARKS,
        observers=observation_factories(os.environ),
        shared_world_provider=(lambda: shared) if shared is not None else None,
        prepared_inputs=(None if grant is None else prepared_input_opener(params.nats_url, grant)),
    )
    traceparent = os.environ.get(job_env.TRACEPARENT)
    if publisher is None:
        publisher = JetStreamPublisher(params.nats_url)
    _log_boot(params, traceparent)
    # The trace id the run's own frames will carry: parsed from the App-forwarded
    # traceparent, or None when the caller sent none (the stream then mints one, which
    # the executor records and the summary line reports). Bound for the whole run so
    # every process log line inside it carries topic and trace id.
    trace_id = parse_traceparent(traceparent)
    # FEATURE (OME-1130): the run's spans, exported to a tracing backend so SigNoz shows a
    # WATERFALL instead of a log search. The relay wraps the run's own publisher — the one
    # path every frame of every run travels, attached client or not — and is a pure
    # passthrough when no OTLP endpoint is configured, which is the default everywhere.
    #
    # `with`, not a hand-written `finally`: this process is short-lived, and an unflushed
    # batch loses the tail of every trace including its root span. See `tracing.relay`.
    #
    # `run_and_reclaim` keeps the RAW publisher: it needs `delete_stream`, which is
    # JetStream's, not the wire port's — the relay only stands where frames are published.
    #
    # FEATURE (Unit 6, C14): a prepared root GET's frames go out fenced and without its terminal,
    # which the App appends; its subject is the App's to purge, so this process reclaims nothing.
    prepared = job_env.prepared_get_from_env(os.environ)
    frames: EventPublisher = FencedFrames(publisher) if prepared else publisher
    with (
        run_scope(params.topic, trace_id),
        SpanRelay(frames, span_sink(os.environ), traceparent=traceparent) as relay,
    ):
        settled: list[CandidateOutcome | None] = []

        async def run_once() -> None:
            settled.append(await _run_and_log(executor, relay, params, traceparent))

        if prepared or os.environ.get(job_env.RECLAIM_OWNER) == "worker":
            # The supervising worker reclaims the subject after the grace, off this run's slot;
            # this process exits the moment its terminal frame is out (see RECLAIM_OWNER).
            await run_once()
            await publisher.flush()
        else:
            await run_and_reclaim(
                publisher,
                params.topic,
                run_once,
                grace_s=stream_grace_s(os.environ),
                retain=functools.partial(subject_retained, publisher.last_frame),
                trim=publisher.trim_retained,
            )
        outcome = _landed_outcome(settled, frames, params.topic)
        if outcome is not None and report is not None:
            # WHY inside the relay: its exit exports the run's spans over the network, which can
            # take seconds; the outcome must not wait on it.
            report(outcome)
    return outcome


def _landed_outcome(
    settled: list[CandidateOutcome | None], publisher: object, topic: str
) -> CandidateOutcome | None:
    """The run's outcome, unless its frames were dropped because the subject had ended."""
    dropped = getattr(publisher, "dropped", None)
    if not settled or (dropped is not None and dropped(topic)):
        return None
    return settled[0]


def main() -> None:  # pragma: no cover - real NATS + event loop (INFRA rule)
    asyncio.run(_run_process(None))


def warm_main() -> None:  # pragma: no cover - real pipes + NATS (covered by integration)
    """`screamingface-engine run --warm`: warm up, READY, read ONE RUN_SPEC, ACK, run, exit.

    The control pipe's fd comes from `child_protocol.CONTROL_FD_ENV`. Stdin EOF before a spec
    means the worker is gone: exit 0, having run nothing. A spec the child refuses gets a
    REFUSED line and exit 2 — before the ACK, so no run code has run (WC-D9).
    """
    raise SystemExit(asyncio.run(_warm_process(os.environ, sys.stdin.buffer)))


def _open_control(environ: Any) -> Any:
    """The control pipe, kept open through the run and invisible to it."""
    control = os.fdopen(int(environ[child_protocol.CONTROL_FD_ENV]), "wb", buffering=0)
    # WHY: the pipe stays open through the run; a process the run spawns must not hold it, or
    # the worker would wait for an EOF that never comes.
    os.set_inheritable(control.fileno(), False)
    # The run must not inherit a name for the control fd; this process keeps the fd itself.
    environ.pop(child_protocol.CONTROL_FD_ENV, None)
    return control


async def _warm_process(environ: Any, stdin: Any) -> int:
    control = _open_control(environ)
    try:
        state = await warm_up(environ)
        control.write(child_protocol.encode_ready(pid=os.getpid(), world_ok=state.world_ok))
        line = await asyncio.to_thread(stdin.readline, child_protocol.MAX_SPEC_BYTES + 1)
        if not line:
            return 0
        try:
            spec = child_protocol.decode_spec(line)
        except child_protocol.SpecError as exc:
            logger.error("warm child refused its run spec: %s (%s)", exc.code, exc)
            control.write(child_protocol.encode_refused(exc.code))
            return 2
        control.write(child_protocol.ACK)
        # From here the process IS the run: its environment is the one a cold child would have
        # been spawned with, and the io budget is the worker's at hand-off (WRM-18).
        environ.update(spec.env)
        environ[job_env.IO_CONCURRENCY] = str(spec.io_concurrency)
        try:
            # FEATURE (OME-1785): the run's Candidate outcome, for the worker to publish, sent
            # the moment the run's frames are out: a teardown that fails or is killed after
            # that must not cost it.
            run = functools.partial(
                _run_process,
                state.publisher,
                state.shared,
                report=lambda outcome: control.write(
                    child_protocol.encode_settled(_settled(outcome))
                ),
            )
            # WHY the grantless call unchanged: a run without a grant is the run it was before
            # grants. The grant rides the spec alone, never the environment.
            await (run() if spec.grant is None else run(grant=spec.grant))
        finally:
            # The world built ahead is this process's own; the run does not close a shared one.
            if state.world_aclose is not None:
                await state.world_aclose()
    finally:
        control.close()
    return 0


def _settled(outcome: CandidateOutcome) -> child_protocol.Settled:
    record = None if outcome.record is None else dict(outcome.record)
    return child_protocol.Settled(
        outcome.status,
        outcome.error_code,
        outcome.cost_usd,
        outcome.finished_at,
        record,
        outcome.permanent,
    )


if __name__ == "__main__":  # pragma: no cover
    main()
