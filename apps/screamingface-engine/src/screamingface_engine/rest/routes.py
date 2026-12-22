"""The run-lifecycle REST surface: mint a capability token, start a run, stop a run.

Implements the transactional-HTTP half of the screamingface-engine protocol
(spec §4/§5): a token binds the caller to one topic, ``GET /`` starts the run for
that topic (synchronously or async per RFC 7240 ``Prefer``), and ``DELETE /`` stops
it and purges its stream. The streaming half (the WebSocket the caller attaches to
observe the run) lives elsewhere; this module only schedules work onto it via
``JobRunner``/``EventConsumer`` and enforces that a subscriber is attached first.
"""

import asyncio
import logging
import math
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Annotated, Any

from fastapi import APIRouter, Header, Request, Response

from screamingface_engine import job_env, notices
from screamingface_engine.adapters.jetstream import QueueReadError
from screamingface_engine.artifacts import ArtifactStore
from screamingface_engine.auth import (
    PROBLEM_MEDIA_TYPE,
    JwtCodec,
    ProblemException,
    VerifiedClaims,
    default_clock,
    new_topic,
)
from screamingface_engine.cache_intent import parse_cache_control
from screamingface_engine.catalog.admission import RunModelAdmission, run_model_admission
from screamingface_engine.client_provenance import parse_user_agent
from screamingface_engine.config import Settings
from screamingface_engine.error_text import (
    CONTROL_PLANE_TERMINAL_CODES,
    ENGINE_ERROR_CODES,
    PUBLIC_UNVOUCHED_CODES,
    public_message,
)
from screamingface_engine.ports import IdentityAwareJobRunner, StoppedBeforeSchedule
from screamingface_engine.request_scope import (
    CAPTURE_HEADER,
    REPLAY_FROZEN_COPY_HEADER,
    FrozenCopyHeaderError,
    frozen_copy_mode_from_headers,
)
from screamingface_engine.rest.artifacts import artifact_response
from screamingface_engine.rest.cache_policy import resolve
from screamingface_engine.rest.caller_watch import WAIT_GONE, first_or_gone
from screamingface_engine.rest.interest import SubscriberGate
from screamingface_engine.rest.prepared_get import (
    Started,
    prepared_get_root,
    read_prepared_get,
    start_prepared_get,
)
from screamingface_engine.rest.prepared_pending import Answer, Pending, PendingGets, problem_for
from screamingface_engine.rest.runs_boundary import (
    PRIVATE_HEADERS_DOC,
    RUN_CANCELED,
    problem,
    request_caller,
    request_source_credentials,
    request_stopper,
)
from screamingface_engine.rest.selector import X_PROFILE_PARAMETER, refuse_selector
from screamingface_engine.rest.sessions import RunSessions
from screamingface_engine.rest.stopping import QUEUE_UNAVAILABLE_RETRY_AFTER_S, stop_root
from screamingface_engine.rest.topic_owner import claim_ordinary_topic
from screamingface_engine.runner_queue import RunQueueUnavailable
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.scheduling import (  # noqa: F401 - the start route's helper, read by its tests
    named_dynamic_models as _named_dynamic_models,
)
from screamingface_engine.scheduling import schedule_prepared_run, schedule_run
from screamingface_engine.tracing.accept import AcceptSpan
from screamingface_engine.world.wire import MALFORMED_HEADER
from url4.streaming.interfaces import (
    EventConsumer,
    JobAlreadyExists,
    JobRunnerAtCapacity,
)
from url4.streaming.protocol import CachePolicy, ErrorInfo, ResultEvent, TerminatedEvent
from url4.streaming.trace import parse_traceparent, valid_traceparent

router = APIRouter()

_logger = logging.getLogger(__name__)

_TERMINAL_PROBLEM: dict[str, tuple[int, str, str]] = {
    "failed": (502, "Bad Gateway", "the run failed"),
    "timed_out": (504, "Gateway Timeout", "the run exceeded its deadline"),
    "stopped": (409, "Conflict", "the run was stopped"),
}

_SCRUBBED_CODE = "internal_error"


def _sanitized_error(error: ErrorInfo | None) -> tuple[str | None, str | None, bool | None]:
    """Reduce a terminal frame's ``ErrorInfo`` to what may cross the HTTP boundary.

    Returns ``(code, message, permanent)``. ``permanent`` always survives: it is a bool, it
    cannot carry text, and it is the one field that tells the caller whether a retry can ever
    succeed. The other two pass TWO independent screens (OME-941, review round 2):

    1. **Authorship.** ``ErrorInfo`` is built by ``url4.streaming.lifecycle._error_info``, which
       takes ``code`` from ``getattr(exc, "code")`` and ``message`` from ``str(exc)`` of whatever
       exception ended the run — provider text verbatim for any provider-facing adapter. Only a
       code in :data:`ENGINE_ERROR_CODES` vouches for its message's author, and that set is
       reserved engine-wide: ``world/gateway_transport.py::_raise_for_status`` refuses to mint one
       of those codes from an upstream response body, so an upstream cannot borrow the vouching.
       One shared set, not a second copy that would be free to drift.
    2. **Content, regardless of authorship.** Even a vouched message goes through the same
       :func:`public_message` the benchmark result contract uses: capped, flattened to one line,
       and withheld outright if it looks like an internal path, a traceback or a credential.
       An engine-authored message is not automatically a *bounded* one — ``malformed_source``
       embeds ``{token!r}`` of the caller's expression with no limit of its own.

    A code in :data:`CONTROL_PLANE_TERMINAL_CODES` (the supervisor's own ``cancelled``,
    ``queue_expired``, ``worker_lost``, ``deadline_exceeded``, ``spawn_failed``) or in
    :data:`PUBLIC_UNVOUCHED_CODES` (``intent_error``, a refusal that may carry gateway text) is
    reported as itself, with its message withheld.

    An unvouched or withheld message yields ``None``, and the caller falls back to the fixed
    table detail for the status. NOTE that ``_SCRUBBED_CODE`` is the genuine ``internal_error``
    code, not a distinct sentinel: a withheld body is therefore INDISTINGUISHABLE from a real
    internal failure. That is deliberate — telling a caller "there is a code here we are not
    showing you" is itself a signal — but it does mean the body is not self-describing.
    """
    if error is None:
        return None, None, None
    if error.code in ENGINE_ERROR_CODES:
        return error.code, public_message(error.message, default=""), error.permanent
    # The control plane's own terminal reason keeps its code — a cancelled or expired run is not
    # an engine fault — but, like every unvouched code, never its message (`spawn_failed` carries
    # `str(exc)`). So does a refusal (`intent_error`), whose message may be gateway text. Anything
    # else is scrubbed to `internal_error`.
    public = error.code in CONTROL_PLANE_TERMINAL_CODES or error.code in PUBLIC_UNVOUCHED_CODES
    code = error.code if public else _SCRUBBED_CODE
    return code, None, error.permanent


@dataclass(frozen=True)
class _Deps:
    """The run-scheduling collaborators a route handler needs, resolved from app state."""

    stream: EventConsumer
    job_runner: IdentityAwareJobRunner
    interest: SubscriberGate
    sessions: RunSessions
    settings: Settings
    artifact_store: ArtifactStore | None = None
    # FEATURE (OME-878): admits the models a scheduled url4 names. None when the App has no
    # gateway-backed catalog (no admission exists there to ask).
    model_admission: RunModelAdmission | None = None


def _deps(request: Request) -> _Deps:
    """Resolve ``_Deps`` from app state, or raise 503 if no job runner is configured."""
    state = request.app.state
    job_runner = state.job_runner
    if job_runner is None:
        raise ProblemException(
            status=503,
            title="Service Unavailable",
            detail="run scheduling is not configured (URL4_CLOUD_RUNNER)",
        )
    return _Deps(
        stream=state.stream,
        job_runner=job_runner,
        interest=state.interest,
        # `registry` and not `interest`: the subscriber gate is a DI seam tests replace with a
        # fixed answer, while the session state is the real registry the WS transport writes an
        # attach frame's declaration into. Reading the declaration off a substituted gate would
        # make the frame carrier disappear the moment a test pinned the 428 behaviour.
        sessions=state.registry,
        settings=state.settings,
        # Direct attribute, no getattr fallback: create_app always builds the store, so
        # its absence is a wiring bug that must fail loudly, not degrade to 404s.
        artifact_store=state.artifact_store,
        model_admission=run_model_admission(state),
    )


@dataclass(frozen=True)
class _Prefer:
    """The parsed RFC 7240 ``Prefer`` header for a start-run request."""

    respond_async: bool
    wait_s: float | None


def _parse_prefer(raw: str) -> _Prefer:
    """Parse an RFC 7240 ``Prefer`` header into ``respond-async``/``wait=<seconds>`` flags.

    Unknown tokens are ignored; a malformed ``wait`` value falls back to ``None`` (the
    default synchronous bound), it never raises.
    """
    respond_async = False
    wait_s: float | None = None
    for token in raw.split(","):
        name, _, value = token.partition("=")
        key = name.strip().lower()
        if key == "respond-async":
            respond_async = True
        elif key == "wait":
            wait_s = _as_float(value)
    return _Prefer(respond_async=respond_async, wait_s=wait_s)


def _as_float(value: str) -> float | None:
    """Best-effort ``float`` parse: returns ``None`` instead of raising on bad input."""
    try:
        return float(value.strip())
    except ValueError:
        return None


def _parse_answer_seed(raw: str | None) -> int | None:
    """Read the caller's declared answer seed, or raise 400 on a non-integer (OME-1038).

    Caller input, so refused at the edge — a run silently scheduled without its declared
    seed would publish a score claiming a sitting it never had. Any integer is legal:
    aigateway's ``seed`` is an arbitrary-integer sampling control (OME-585).
    """
    if raw is None or not raw.strip():
        return None
    try:
        return int(raw.strip())
    except ValueError:
        raise ProblemException(
            status=400,
            title="Bad Request",
            detail="the X-Answer-Seed header must be an integer",
        ) from None


def _parse_frozen_copy_mode(
    capture_raw: str | None, replay_raw: str | None
) -> tuple[bool, str | None]:
    """Read the caller's frozen-copy mode, or raise 400 `malformed_header` (OME-1307).

    Caller input, so refused at the edge — a run that asked to capture or to replay and was
    scheduled as a normal run would be paid for by someone, and its result would claim otherwise.
    """
    try:
        return frozen_copy_mode_from_headers(capture_raw, replay_raw)
    except FrozenCopyHeaderError as exc:
        raise ProblemException(
            status=400, title="Bad Request", detail=str(exc), code=MALFORMED_HEADER
        ) from None


def _require_q(q: str | None) -> str:
    """Return the url4 expression, or raise 400 if the ``q`` query parameter is missing/empty."""
    if not q:
        raise ProblemException(
            status=400,
            title="Bad Request",
            detail="the url4 expression query parameter `q` is required",
        )
    return q


# FEATURE: Router Recipe extension C16 (OME-2067), the root request-target limit.
# WHY its own symbol and not `job_env.MAX_DIRECT_TARGET_BYTES`: both are 16 KiB today, but they
# bound different contracts (a root `GET /?q=` here, a direct mount there); a change of one value
# must be a decision for that contract, not a side effect.
# WHY 16 KiB (OME-2196): both limits were raised from 8 KiB on the owners' decision, because a
# compiled routing or ensemble recipe with several attempts did not fit. The value stays far below
# the pinned parser's own ceiling (65,536 bytes, `tests/unit/test_root_target_limit.py`).
# AIDEV-NOTE: an edge in front of the Engine has its own URL limit (Cloudflare documents 16 KB).
# Near this limit the edge can refuse first, with its own answer and not this 414 problem.
MAX_ROOT_TARGET_BYTES = 16 * 1024


def _root_target_bytes(scope: Mapping[str, Any]) -> int:
    """:func:`_received_target_bytes` of the root route ``/``."""
    return _received_target_bytes(scope, b"/")


def _received_target_bytes(scope: Mapping[str, Any], route_path: bytes) -> int:
    """The bytes of the origin-form ``path?query`` the server received, from the raw ASGI scope.

    INVARIANT: never a bound parameter and never a decode and re-encode; an escape counts as the
    bytes it travelled as, in the path as in the query. ``root_path`` is removed once when it
    prefixes ``raw_path`` (uvicorn prepends it). An empty query adds nothing. A server that
    omits ``raw_path`` counts ``route_path``, the path its route matched.
    """
    raw_path = scope.get("raw_path")
    if raw_path is None:
        path_bytes = len(route_path)
    else:
        root = str(scope.get("root_path") or "").encode()
        path_bytes = len(raw_path) - (len(root) if root and raw_path.startswith(root) else 0)
    query = scope.get("query_string") or b""
    return path_bytes + (1 + len(query) if query else 0)


def _refuse_oversized_target(scope: Mapping[str, Any]) -> None:
    """Raise the permanent 414 for a root target above :data:`MAX_ROOT_TARGET_BYTES`.

    INVARIANT: the detail carries counts only, never the target or ``q``: they hold the plan.
    """
    target_bytes = _root_target_bytes(scope)
    if target_bytes > MAX_ROOT_TARGET_BYTES:
        raise ProblemException(
            status=414,
            title="URI Too Long",
            detail=(
                f"The request target is {target_bytes} bytes; the limit is {MAX_ROOT_TARGET_BYTES}."
            ),
            code="uri_too_long",
            permanent=True,
        )


# INVARIANT: a run must never be scheduled before a subscriber is attached to its topic —
# otherwise the run's terminal frame could be produced with nothing observing the stream.
async def _require_subscriber(interest: SubscriberGate, topic: str) -> None:
    """Raise 428 unless a WebSocket subscriber is already attached to ``topic``."""
    if not await interest.has_subscriber(topic):
        raise ProblemException(
            status=428,
            title="Precondition Required",
            detail="attach a WebSocket to the topic before starting the run",
        )


async def _refuse_existing(deps: _Deps, topic: str) -> None:
    """Raise 409 if a run already exists for ``topic`` (503 if that cannot be read).

    WHY a step of its own, BEFORE a sync request's hold (PRD 02 SY-D5): the hold is an audience
    transition, and the orphan reaper listens to those. A duplicate request that held the topic
    for a moment would disarm and re-arm the reaper of the run already there — resetting the
    grace of a run nobody is watching.
    """
    try:
        already_exists = await deps.job_runner.exists(topic)
    except QueueReadError:
        # V-3: an unreadable queue tail is UNKNOWN, and a 409 would assert — definitively,
        # in a form clients do not retry — that a run exists for a topic that may be brand
        # new. 503 says "this server could not read the queue; retry": honest, retryable,
        # and no state change either way.
        raise ProblemException(
            status=503,
            title="Service Unavailable",
            detail="the run queue could not be read; retry",
            headers={"Retry-After": str(QUEUE_UNAVAILABLE_RETRY_AFTER_S)},
        ) from None
    if already_exists:
        raise ProblemException(status=409, title="Conflict", detail="a run already exists")


@asynccontextmanager
async def _claim_topic(deps: _Deps, topic: str) -> AsyncIterator[None]:
    """Refuse a topic already used. The whole start counts as one attempt of the topic, so the
    runner keeps a stop of it for as long as this start could still reach `schedule()`."""
    with deps.job_runner.start_attempt(topic):
        await _refuse_existing(deps, topic)
        yield


def _stopped_before_schedule() -> ProblemException:
    """A start whose topic was stopped before it was scheduled: nothing runs (E5 P1 spec D12).
    Private, as the `/runs` answers are: whether a run was canceled depends on who asks."""
    return problem(
        status=409,
        title="Conflict",
        detail="the run was canceled before it started",
        code=RUN_CANCELED,
    )


async def _schedule(
    deps: _Deps,
    topic: str,
    url4: str,
    *,
    traceparent: str | None = None,
    identity: Mapping[str, str] | None = None,
    cache: CachePolicy,
    answer_seed: int | None = None,
    client_version: str | None = None,
    shape: job_env.RunShape = "expression",
    chat_input: str | None = None,
    deadline_s: int | None = None,
    capture: bool = False,
    replay_frozen_copy: str | None = None,
    owner: str = "anonymous",
    source_credentials: Mapping[str, str] | None = None,
) -> None:
    """Schedule the run on the job runner; raise 409 if the runner reports it already exists.

    Topics are single-shot: `_refuse_existing` (the pre-check, before any hold) and the runner's
    own ``JobAlreadyExists`` guard against a race collapse into the same 409 problem.

    ``cache`` is the run's RESOLVED cache policy — the one thing both carriers converged on, and
    required rather than optional so that "nobody decided" cannot reach this hop. It travels
    beside ``identity`` because it is the same kind of value: per-RUN, captured at the REST edge,
    re-rendered onto the aigateway call by the Runner. It is deliberately NOT world config; a
    per-run value parked on the shared aigateway configuration would leak across runs.

    The admission and the schedule call are `scheduling.schedule_run`, which the Engine's driver
    shares; this maps the runner's errors to the route's Problems.
    """
    try:
        await schedule_run(
            deps.job_runner,
            deps.model_admission,
            topic,
            url4,
            deps.settings.job_deadline_s if deadline_s is None else deadline_s,
            traceparent=traceparent,
            identity=identity,
            cache=cache,
            answer_seed=answer_seed,
            client_version=client_version,
            shape=shape,
            chat_input=chat_input,
            capture=capture,
            replay_frozen_copy=replay_frozen_copy,
            source_credentials=source_credentials,
        )
        # The expression itself is the caller's, and may carry prompts — its LENGTH is
        # enough to tell a large Evaluation from a smoke run when reading back a failure.
        # FEATURE: queue visibility in the logs (OME-1924). INVARIANT: `owner` is the sha256
        # owner key (or `anonymous`), never the email. Since E5 P2 a start names no Run, so
        # `run`/`candidate` are `-`; the Engine's driver logs a Run's own starts with them.
        _logger.info(
            "run scheduled topic=%s url4_chars=%d cache=%s owner=%s run=- candidate=-",
            topic,
            len(url4),
            cache,
            owner,
        )
    except StoppedBeforeSchedule as exc:
        # Before the "scheduled" log and the accept span's enqueue: nothing was scheduled.
        raise _stopped_before_schedule() from exc
    except JobAlreadyExists as exc:
        raise ProblemException(status=409, title="Conflict", detail="a run already exists") from exc
    except JobRunnerAtCapacity as exc:
        # WHY 503 and not 429: nothing about THIS caller or request was rate-limited — the
        # substrate is saturated, and an identical retry later succeeds. Which substrates can
        # saturate, and why retrying is safe, is `JobRunnerAtCapacity`'s own contract (the
        # shapes: one shared event loop, a queue-depth ceiling, a scheduler's exhausted quota)
        # — this handler maps, it does not restate; the port's docstring stays the one source.
        #
        # WHY a derived `Retry-After` (OME-1091): the queue-backed runner attaches its drain
        # estimate — how long until the queue has room, from depth and observed throughput — so a
        # client told to retry in 1 second when the true wait is minutes does not retry into a
        # wall. A runner with no estimate (the in-process and k8s ones) keeps the constant 1.
        retry_after = exc.retry_after_s
        raise ProblemException(
            status=503,
            title="Service Unavailable",
            detail="the runner is at capacity — retry shortly",
            # CEIL at the boundary, not trust in the producer: `Retry-After` is
            # delta-seconds per RFC 7231 — a non-negative decimal INTEGER. The port
            # types the estimate as `int | None` and today's only producer ceils, but
            # the header is where the value becomes protocol, so the boundary renders
            # ANY future adapter's fractional estimate as a valid integer — rounding
            # UP, so a caller is never told to retry sooner than the estimate.
            headers={
                "Retry-After": str(math.ceil(retry_after)) if retry_after is not None else "1"
            },
        ) from exc
    except RunQueueUnavailable as exc:
        # FEATURE: an honest, retryable answer when the run queue is down (OME-948 R5's queue
        # analog, under OME-1086). Before this branch the broker's error escaped as a naked
        # plain-text 500. An identical retry is safe: the broker deduplicates it on the topic
        # within its duplicate window. The detail is generic: no broker vocabulary for the client.
        _logger.warning(
            "run start not confirmed topic=%s: the run queue is unavailable", topic, exc_info=True
        )
        raise ProblemException(
            status=503,
            title="Service Unavailable",
            detail="the run queue is unavailable — retry shortly",
            headers={"Retry-After": str(QUEUE_UNAVAILABLE_RETRY_AFTER_S)},
        ) from exc


def _mode_echo(capture: bool, replay_frozen_copy: str | None) -> dict[str, str]:
    """The header that acknowledges the frozen-copy mode this engine honoured, or nothing.

    FEATURE: OME-1307 — a run in capture or replay mode echoes its header on every start response.
    An engine that ignores the headers never sends one, which is how the SDK tells.
    """
    if replay_frozen_copy is not None:
        return {REPLAY_FROZEN_COPY_HEADER: replay_frozen_copy}
    return {CAPTURE_HEADER: "true"} if capture else {}


def _accepted(topic: str, capture: bool = False, replay_frozen_copy: str | None = None) -> Response:
    """Build the 202 Accepted response, with ``Location``/``Link``/``Preference-Applied``.

    The frozen-copy mode, when there is one, is echoed as its acknowledgement (OME-1307).
    """
    location = f"/?topic={topic}"
    return Response(
        status_code=202,
        headers={
            "Location": location,
            "Preference-Applied": "respond-async",
            "Link": f'<{location}>; rel="self"',
            **_mode_echo(capture, replay_frozen_copy),
        },
    )


async def _scan_terminal(
    stream: EventConsumer, topic: str
) -> tuple[TerminatedEvent, ResultEvent | None]:
    """Consume ``topic``'s stream from the start until its terminal frame, unbounded.

    Returns the ``TerminatedEvent`` plus the last ``ResultEvent`` seen, if any. Callers that
    need a time bound wrap this in ``_await_terminal``.
    """
    result: ResultEvent | None = None
    async for event in stream.subscribe(topic, from_sequence=None):
        if isinstance(event, ResultEvent):
            result = event
        elif isinstance(event, TerminatedEvent):
            return event, result
    # AIDEV-NOTE: unreachable in practice — EventConsumer streams always end in a terminal
    # frame (spec §5); this guards against a stream implementation that violates that.
    raise RuntimeError("stream ended before a terminal frame")  # pragma: no cover


async def _await_terminal(
    stream: EventConsumer, topic: str, bound_s: float
) -> tuple[TerminatedEvent, ResultEvent | None] | None:
    """Bound ``_scan_terminal`` by ``bound_s`` seconds; returns ``None`` on timeout."""
    try:
        return await asyncio.wait_for(_scan_terminal(stream, topic), timeout=bound_s)
    except TimeoutError:
        return None


async def _result_response(
    result: ResultEvent | None, store: ArtifactStore | None = None
) -> Response:
    """Build the 200 response body from the run's ``ResultEvent``, or an empty 200 if none.

    FEATURE: deliver large results in full (OME-892) — a result frame may carry an artifact
    reference instead of an inline body; this transactional GET path resolves it to the same
    complete bytes the streaming client would fetch from ``GET /artifacts/{id}``.
    """
    if result is None:
        return Response(status_code=200)
    artifact = result.data.artifact
    if artifact is not None:
        media_type = result.data.media_type or "application/json"
        response = (
            await artifact_response(store, artifact.id, media_type) if store is not None else None
        )
        if response is None:
            # WHY 404 and not an empty 200: the run DID produce a result; serving nothing as
            # success would be a quieter cousin of the truncation bug this feature removes.
            raise ProblemException(
                status=404,
                title="Result artifact unavailable",
                detail=f"the run's result was spilled to artifact {artifact.id!r}, which has "
                "already been fetched or swept",
            )
        return response
    return Response(
        content=result.data.body,
        media_type=result.data.media_type or "application/json",
        status_code=200,
    )


async def _terminal_response(
    terminated: TerminatedEvent,
    result: ResultEvent | None,
    store: ArtifactStore | None = None,
) -> Response:
    """Map a terminal frame to its HTTP response: the Result body on success, else a problem."""
    status = terminated.data.status
    if status == "succeeded":
        return await _result_response(result, store)
    # `.get` and not `[...]`: a terminal status added to the protocol but not mapped here would
    # otherwise surface as an unhandled KeyError — a bare 500 with a traceback, rather than a
    # response that still tells the caller the run ended and did not succeed.
    http_status, title, detail = _TERMINAL_PROBLEM.get(
        status,
        (502, "Bad Gateway", f"the run ended with an unhandled terminal status: {status}"),
    )
    # OME-941: the frame's own diagnosis, sanitized, plus the run's trace id. Without these a
    # synchronous caller reads "the run failed" and has nothing to search a trace store with,
    # while the stream that held the answer is purged moments later.
    code, message, permanent = _sanitized_error(terminated.data.error)
    raise ProblemException(
        status=http_status,
        title=title,
        detail=message or detail,
        code=code,
        permanent=permanent,
        # `parse_traceparent` is the validator, not just a parser: a malformed or all-zero
        # traceparent yields None, so the member is absent rather than junk a caller would paste
        # into a trace search. The TOPIC is never rendered here — it is a bearer capability.
        trace_id=parse_traceparent(terminated.traceparent),
    )


_OVERRIDE_WARNING = (
    "this request's Cache-Control header overrode the cache policy declared on the attach frame"
)


def _converge_cache(
    deps: _Deps, topic: str, cache_control: str | None, clock: Callable[[], datetime]
) -> CachePolicy:
    """The run's one cache policy, and a word to the client when stating it cost them theirs.

    Convergence happens BEFORE the run is scheduled, so the notice is queued ahead of any frame
    the run itself produces: a client reads "your declaration was overridden" and only then the
    run that ran under the other policy, rather than having to reinterpret what it already saw.

    The warning names both halves of the disagreement, in the same attribute vocabulary the
    re-attach warning uses, because the client's question is the same one either way — *what did I
    ask for, and what actually applies?*
    """
    resolution = resolve(parse_cache_control(cache_control), deps.sessions.cache_policy_for(topic))
    if resolution.overridden is not None:
        deps.sessions.notify(
            topic,
            notices.warn(
                topic,
                clock,
                _OVERRIDE_WARNING,
                {
                    "cache.declared": notices.rendered(resolution.overridden),
                    "cache.effective": notices.rendered(resolution.effective),
                },
            ),
        )
    return resolution.effective


async def wait_terminal_or_gone(
    stream: EventConsumer,
    topic: str,
    bound_s: float,
    is_disconnected: Callable[[], Awaitable[bool]],
) -> tuple[TerminatedEvent, ResultEvent | None] | None | object:
    """Race the run's terminal frame (bounded by `bound_s`) against the caller leaving.

    The terminal frame and its result; ``None`` when the bound passed first; ``WAIT_GONE`` when
    the caller disconnected first. Both tasks are cancelled and reaped on every exit
    (`rest/caller_watch.py`). Shared by the sync `GET /?q=` and the mount calls, which differ
    only in what they do with the answer.
    """
    return await first_or_gone(_await_terminal(stream, topic, bound_s), is_disconnected)


async def _run_sync(
    deps: _Deps,
    topic: str,
    wait_s: float | None,
    is_disconnected: Callable[[], Awaitable[bool]],
    capture: bool = False,
    replay_frozen_copy: str | None = None,
) -> Response:
    """Hold the request until the run's terminal frame, or 202-fall-back once the bound elapses
    — or stop waiting when the caller disconnects.

    The wait is capped at ``settings.sync_max_wait_s`` regardless of a caller-supplied
    ``wait_s`` (RFC 7240 ``Prefer: wait=``), so a client can shorten but never lengthen it.

    WHY watch the connection: the caller's hold keeps the run's audience alive, so a caller
    that is gone must release it promptly, or the orphan reaper would wait the full bound
    before its grace even starts. The run itself is not stopped: the token can still attach.
    """
    cap = deps.settings.sync_max_wait_s
    bound = cap if wait_s is None else min(wait_s, cap)
    outcome = await wait_terminal_or_gone(deps.stream, topic, bound, is_disconnected)
    if outcome is None or outcome is WAIT_GONE:
        # The bound passed (the client may attach a WebSocket) — or the caller is gone and
        # nobody reads this response.
        return _accepted(topic, capture, replay_frozen_copy)
    terminated, result = outcome  # type: ignore[misc]
    response = await _terminal_response(terminated, result, deps.artifact_store)
    response.headers.update(_mode_echo(capture, replay_frozen_copy))
    return response


@dataclass(frozen=True, slots=True)
class _PreparedStart:
    """A prepared GET whose admission committed, as its pending answer reads it."""

    topic: str
    store: PreparedInputStore
    started: Started
    accept: AcceptSpan | None
    mode: tuple[bool, str | None]
    """The frozen-copy mode echo: capture, replay (OME-1307)."""


async def _prepared_started(
    deps: _Deps, run: _PreparedStart, pref: _Prefer, request: Request
) -> Response:
    """The answer to a prepared GET whose admission committed (C14), decided by its committed
    kind (`rest/prepared_pending.py`): a ``respond-async`` start reads it once, a synchronous one
    within its wait, under a hold that begins only now.

    WHY a hold after the publish is safe: the orphan reaper arms when an audience LEAVES, so a run
    nobody has held yet is not armed in the moment before this hold.
    """
    if run.started.confirmed:
        _enqueued(run.accept)
    pending = PendingGets(run.store, getattr(request.app.state, "prepared_signals", None))
    wait = partial(pending.wait, deps.stream, run.topic, run.started.admission_id)
    if pref.respond_async:
        response = await _prepared_answer(deps, run, await wait(0.0))
    else:
        cap = deps.settings.sync_max_wait_s
        async with deps.sessions.hold_sync(run.topic):
            bound = cap if pref.wait_s is None else min(pref.wait_s, cap)
            decided = await first_or_gone(wait(bound), request.is_disconnected)
            # WHY a 202 for a caller who left: nobody reads this answer.
            decided = decided if isinstance(decided, Pending) else Pending(Answer.ACCEPTED)
            response = await _prepared_answer(deps, run, decided)
    # WHY again after an unconfirmed start: an answer with no problem is a committed outcome.
    _enqueued(run.accept)
    return response


async def _prepared_answer(deps: _Deps, run: _PreparedStart, decided: Pending) -> Response:
    """The response a decided prepared answer is: a problem, a body, or the ``202``."""
    if decided.answer is Answer.STOPPED:
        # WHY: a stop this GET read is committed, so the runner frees what its own read after
        # the publish could not.
        await deps.job_runner.settle_prepared_stop(run.topic, run.started.admission_id)
    problem_answer = problem_for(decided, confirmed=run.started.confirmed)
    if problem_answer is not None:
        raise problem_answer
    if decided.terminal is not None:
        response = await _terminal_response(decided.terminal, None, deps.artifact_store)
    elif decided.answer is Answer.RESULT:
        response = await _result_response(decided.result, deps.artifact_store)
    else:
        return _accepted(run.topic, *run.mode)
    response.headers.update(_mode_echo(*run.mode))
    return response


@router.post(
    "/token",
    tags=["Token"],
    summary="Mint a capability token",
    description="Generate a fresh topic and return its HS256 capability JWT (spec §4). No auth.",
)
async def mint_token(request: Request) -> dict[str, str]:
    """Mint a fresh topic and its HS256 capability JWT. Unauthenticated (see route summary)."""
    settings: Settings = request.app.state.settings
    clock = getattr(request.app.state, "clock", default_clock)
    codec = JwtCodec(
        secret=settings.jwt_secret,
        iat_window_s=settings.iat_window_s,
        capability_lifetime_s=settings.capability_lifetime_s,
    )
    return {"token": codec.sign(new_topic(), clock())}


def _problem(description: str) -> dict[str, Any]:
    """Build an OpenAPI response entry for an RFC 9457 problem, for use in ``responses=``."""
    return {
        "description": description,
        "content": {PROBLEM_MEDIA_TYPE: {"schema": {"$ref": "#/components/schemas/Problem"}}},
    }


_START_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {"description": "The run succeeded — the Result body."},
    202: {
        "description": "Accepted — async (Prefer: respond-async, or the sync bound elapsed).",
        "headers": {
            "Location": {"schema": {"type": "string"}, "description": "The run handle."},
            "Link": {"schema": {"type": "string"}, "description": "RFC 8288 self link to the run."},
            "Preference-Applied": {
                "schema": {"type": "string"},
                "description": "RFC 7240 applied preference.",
            },
        },
    },
    400: {
        **_problem(
            "The url4 expression query parameter `q` is required, or the request states the "
            "unsupported `X-Profile` header (`code: x_profile_unsupported`). "
            "A malformed `URL4-Auth-Token` header is refused with `code: malformed_header`."
        ),
    },
    409: {
        **_problem(
            "A run already exists for this topic, even one that ended (single-shot), with no "
            "code; or the topic was stopped before the run started (`code: run_canceled`). For a "
            "run that reads prepared inputs, `run_canceled` is only sent before its admission; a "
            "stop that wins after its admission while this response is pending is "
            "`code: cancelled` (detail `the run was stopped`), for a synchronous or a "
            "`respond-async` start alike."
        ),
        "headers": PRIVATE_HEADERS_DOC,
    },
    414: _problem(
        "The request target exceeds the root limit of 16,384 bytes (`code: uri_too_long`)."
    ),
    428: _problem("Attach a WebSocket to the topic before starting the run."),
    503: {
        **_problem("The run queue could not be read or is unavailable. Retry after `Retry-After`."),
        "headers": {"Retry-After": {"schema": {"type": "integer"}}},
    },
    502: _problem("The run failed."),
    504: _problem("The run exceeded its 16 h deadline."),
}
_STOP_RESPONSES: dict[int | str, dict[str, Any]] = {
    204: {
        "description": (
            "The stop is done (idempotent; the same answer for any topic). For a run that reads "
            "prepared inputs, its durable stop decision is committed and the stop operation "
            "completed, with the bound stop where one applies; no stream is purged. Otherwise "
            "the run is stopped and its stream deleted, keeping its terminal frame. A 204 does "
            "not mean that a worker received the stop."
        )
    },
    403: _problem("The capability token is not authorized for that topic."),
    503: {
        **_problem(
            "The stop could not be confirmed (the queue, or the stop decision of a run that "
            "reads prepared inputs); retrying is safe. A committed decision survives a queue "
            "failure, and a retry makes no second terminal transition."
        ),
        "headers": {"Retry-After": {"schema": {"type": "integer"}}},
    },
}


_PREFER_DESC = (
    "RFC 7240 preference. Omit → synchronous: hold until the terminal frame (bounded by "
    "SYNC_MAX_WAIT), return the Result body. `respond-async` → asynchronous: 202 + Location/Link "
    "now, Result on the WebSocket stream. `wait=<seconds>` caps the synchronous hold."
)


_CACHE_CONTROL_DESC = (
    "RFC 9111 request cache directives, scoped to this whole run — every leaf and every fan-out "
    "branch. Omit → the run participates in the gateway's response cache (the default). "
    "`no-store` / `no-cache` → it does not. `max-age=<seconds>` → participate under a freshness "
    "bound. `url4-use-cache` → participate, explicitly. Conflicting directives resolve to "
    "not participating; unknown or malformed ones are ignored — a cache directive never fails a "
    "run."
)


_START_DESC = (
    "Start the run for the token's topic (spec §5).\n\n"
    "Synchronous (default): hold until the terminal frame (bounded by ``SYNC_MAX_WAIT``) and "
    "return the Result body, or an RFC 9457 problem. Asynchronous (``Prefer: respond-async``, or "
    "once the sync bound elapses): return ``202`` + ``Location``/``Link``; the Result arrives on "
    "the WebSocket stream. ``Prefer: wait=<seconds>`` caps the synchronous hold.\n\n"
    "An inbound ``traceparent`` header, when strictly W3C-valid, is forwarded to the run so its "
    "trace is adopted downstream; absent or malformed, nothing is forwarded — a fresh trace is "
    'minted instead (W3C "restart" rule: garbage never propagates).\n\n'
    "``X-Profile`` is no longer supported: a request that states one (any nonblank value) is "
    "refused with ``400`` and ``code: x_profile_unsupported`` before anything is scheduled. "
    "Absent or blank, the run uses the caller's provider access.\n\n"
    "The caller's verified identity header (``X-User-Email``) is read off the inbound request and "
    "carried to the run, which renders it onto its aigateway calls. Envoy strips and re-injects it "
    "after re-verifying Cloudflare Access's assertion, so a client cannot forge it. Absent, the "
    "run carries no identity and an aigateway in header mode rejects it.\n\n"
    "The optional ``Cache-Control`` header declares whether this run may participate in the "
    "gateway's response cache. It is the standard field, so an intermediary may read and add to "
    "it; a malformed or unknown directive is ignored rather than refused, because a cache "
    "directive is a hint about cost and must never fail a run."
)


@router.get(
    "/",
    tags=["Execution"],
    summary="Start a url4 run",
    responses=_START_RESPONSES,
    description=_START_DESC,
)
async def start_run(  # noqa: PLR0915 - one ordered accept path; each read refuses before the claim
    request: Request,
    claims: VerifiedClaims,
    q: str | None = None,
    prefer: Annotated[str | None, Header(alias="Prefer", description=_PREFER_DESC)] = None,
    traceparent: Annotated[
        str | None,
        Header(alias="traceparent", description="W3C trace context to adopt for this run."),
    ] = None,
    # Documents the refusal in OpenAPI; `refuse_selector` below is what decides.
    _x_profile: Annotated[str | None, X_PROFILE_PARAMETER] = None,
    x_answer_seed: Annotated[
        str | None,
        Header(
            alias="X-Answer-Seed",
            description="Optional integer answer seed: stamped as the `seed` param on every "
            "answer call the run makes (calls pinning their own seed win), so N seeded runs "
            "are N labelled samples and a re-run with the same seed replays the same sitting. "
            "Absent, the run's requests are byte-identical to an unseeded run's.",
        ),
    ] = None,
    x_capture: Annotated[
        str | None,
        Header(
            alias="X-Capture",
            description="Optional `true`: the run opens a frozen copy in the AI Gateway, stores "
            "every chat answer and web-tool result in it, and seals it at the end. The accepted "
            "header is echoed back on the start response as the acknowledgement; an engine that "
            "does not echo it has ignored the header. Not valid together with "
            "`X-Replay-Frozen-Copy`.",
        ),
    ] = None,
    x_replay_frozen_copy: Annotated[
        str | None,
        Header(
            alias="X-Replay-Frozen-Copy",
            description="Optional frozen copy id (a lowercase UUID). The run answers every model "
            "call and web-tool call from that sealed copy, calls no provider and no search "
            "service. The id is echoed back on the start response as the acknowledgement. Not "
            "valid together with `X-Capture`.",
        ),
    ] = None,
    # DECLARED HERE, RESOLVED IN `_converge_cache`. The run's cache intent has two carriers — this
    # header and the WS attach frame — and the header wins when both speak. Reading it into a
    # policy is therefore not this handler's business alone: `cache_intent.parse_cache_control`
    # turns the field into intent, and convergence reconciles it with the frame's declaration
    # before the run is scheduled. The parameter lands here so the ingress contract and its
    # OpenAPI documentation are one thing, not two.
    cache_control: Annotated[
        str | None,
        Header(alias="Cache-Control", description=_CACHE_CONTROL_DESC),
    ] = None,
) -> Response:
    """Schedule the run for the token's topic, forwarding the adopted traceparent and the
    caller's verified identity; hold for the terminal frame by default, or return ``202``
    immediately under ``Prefer: respond-async``.

    A sync request needs no WebSocket: it holds the topic's audience itself while it waits
    (PRD 02). ``respond-async`` still requires an attached subscriber (428 otherwise).

    ``claims: VerifiedClaims`` is a FastAPI dependency, so JWT verification runs before this
    body executes — no code path here touches the topic without an already-verified capability
    token.
    """
    topic = str(claims["sub"])
    # FEATURE (OME-1218): the accept span covers validate + enqueue; the run is handed ITS id.
    accept = _open_accept(request, traceparent, topic)
    with _accepting(accept):
        refuse_selector(request.headers)
        # INVARIANT (C16): after auth and the selector refusal, before any application work: the
        # 503 below, `q` validation, `Prefer`, the subscriber 428, topic claim and scheduling.
        _refuse_oversized_target(request.scope)
        # INVARIANT (C14): a prepared `q` on a node that serves none is refused here, before the
        # 503 below and every later prerequisite; any other `q` goes on unchanged. An ambiguous
        # `q` is read here by one off-loop scan, whose reading its admission holds.
        prepared_root = await prepared_get_root(request, q)
        deps = _deps(request)
        url4 = _require_q(q)
        pref = _parse_prefer(prefer or "")
        if pref.respond_async:
            # The client reads this run's frames on a WebSocket, so one must be attached first.
            await _require_subscriber(deps.interest, topic)
        inbound_traceparent = valid_traceparent(traceparent)
        # WHY read identity off `request` instead of declaring another `Header(...)` param: the
        # mesh gateway owns it, not the caller, so there is no client-facing contract for a
        # signature to document. `or None`: absent identity is None, the same "nothing to
        # forward" every other optional forwarded value uses — one representation rather than
        # an empty mapping meaning it.
        identity = job_env.identity_from_headers(request.headers) or None
        # The caller's source credential (SyftHub route, spec D6.5). The shared problem+json reader
        # refuses a malformed header with 400 `malformed_header` before anything is claimed.
        source_credentials = request_source_credentials(request) or None
        answer_seed = _parse_answer_seed(x_answer_seed)
        capture, replay_frozen_copy = _parse_frozen_copy_mode(x_capture, x_replay_frozen_copy)
        clock = getattr(request.app.state, "clock", default_clock)
        client_version = (
            parse_user_agent(request.headers.get("User-Agent"))
            if len(request.headers.getlist("User-Agent")) == 1
            else None
        )
        if prepared_root is not None:
            # INVARIANT (C14): no topic claim, queue read or audience hold before the admission
            # commits; the runner commits it inside its start, after its own capacity check.
            prepared = await read_prepared_get(request, claims, prepared_root, url4)
            started = await start_prepared_get(
                prepared,
                partial(
                    schedule_prepared_run,
                    deps.job_runner,
                    deps.model_admission,
                    topic,
                    url4,
                    deps.settings.job_deadline_s,
                    traceparent=accept.traceparent if accept is not None else inbound_traceparent,
                    identity=identity,
                    cache=_converge_cache(deps, topic, cache_control, clock),
                    answer_seed=answer_seed,
                    client_version=client_version,
                    capture=capture,
                    replay_frozen_copy=replay_frozen_copy,
                    source_credentials=source_credentials,
                    # WHY claimed: a worker begins a prepared run only for a claim it confirmed.
                    exclusive=True,
                ),
            )
            run = _PreparedStart(
                topic, prepared_root.store, started, accept, (capture, replay_frozen_copy)
            )
            return await _prepared_started(deps, run, pref, request)
        # INVARIANT (C14): the topic's kind after every check above, before its claim, queue read,
        # audience hold or schedule: a prepared GET's topic is the existing 409 here.
        await claim_ordinary_topic(request, claims)
        async with _claim_topic(deps, topic):

            async def schedule() -> None:
                await _schedule(
                    deps,
                    topic,
                    url4,
                    # WHY the accept span's traceparent when one is open (owner decision, option
                    # 1): `url4.run` becomes its child. With no sink, the inbound one, as before.
                    traceparent=accept.traceparent if accept is not None else inbound_traceparent,
                    identity=identity,
                    cache=_converge_cache(deps, topic, cache_control, clock),
                    answer_seed=answer_seed,
                    client_version=client_version,
                    capture=capture,
                    replay_frozen_copy=replay_frozen_copy,
                    owner=request_caller(request) or "anonymous",
                    source_credentials=source_credentials,
                )
                # INVARIANT (OME-1218 D2): the accept ends at ENQUEUE, before any sync hold — the
                # hold is not accept latency, and counting it would hide the queue-wait gap.
                _enqueued(accept)

            if pref.respond_async:
                await schedule()
                return _accepted(topic, capture, replay_frozen_copy)
            # A sync caller is its own audience (PRD 02): the hold makes the gate pass and keeps
            # the reaper disarmed while it waits. ONE block covers gate, schedule and wait, so
            # every exit — a 503 from admission, the bound, a disconnect, an error — releases it.
            async with deps.sessions.hold_sync(topic):
                await _require_subscriber(deps.interest, topic)
                await schedule()
                return await _run_sync(
                    deps, topic, pref.wait_s, request.is_disconnected, capture, replay_frozen_copy
                )


def _open_accept(request: Request, traceparent: str | None, topic: str) -> AcceptSpan | None:
    """The submission's accept span, or ``None`` when the App exports no spans.

    INVARIANT (OME-1218 D4): no sink, no span — and then the inbound traceparent is forwarded
    untouched. A self-minted parent that nothing exports would dangle in every backend.
    `getattr`: an App assembled without `create_app` has no sink, which means "off".
    """
    sink = getattr(request.app.state, "span_sink", None)
    if sink is None:
        return None
    return AcceptSpan.open(sink, traceparent, topic=topic)


def _enqueued(accept: AcceptSpan | None) -> None:
    """End the accept span as scheduled, when one is open."""
    if accept is not None:
        accept.scheduled()


@contextmanager
def _accepting(accept: AcceptSpan | None) -> Iterator[None]:
    """End the accept span as REFUSED when the submission is answered with an error.

    Re-raises everything: this only records the outcome. A refusal after enqueue (the sync
    path's terminal problem) is a no-op — the span already ended as scheduled.
    """
    try:
        yield
    except ProblemException as exc:
        if accept is not None:
            accept.refused(exc.problem.status)
        raise
    except Exception:
        if accept is not None:
            accept.refused(500)
        raise


@router.delete(
    "/",
    tags=["Execution"],
    summary="Stop a run",
    responses=_STOP_RESPONSES,
    description=(
        "Stop the Job for the token's topic (idempotent) -> ``204`` (spec section 5). An ordinary "
        "run's stream is deleted, keeping its terminal frame; a run that reads prepared inputs is "
        "stopped by its durable decision, then its bound stop, and no stream is purged."
    ),
)
async def stop_run(request: Request, claims: VerifiedClaims, topic: str | None = None) -> Response:
    """Stop the run for the token's topic; raise 403 on a topic mismatch. An ordinary run's
    stream is deleted; a prepared run's stop purges nothing (C14)."""
    deps = _deps(request)
    sub = str(claims["sub"])
    if topic is not None and topic != sub:
        raise ProblemException(
            status=403,
            title="Forbidden",
            detail="the capability token is not authorized for that topic",
        )
    _logger.info("run stop requested topic=%s", sub)
    stops = getattr(request.app.state, "prepared_stops", None)
    await stop_root(deps.job_runner, deps.stream, stops, sub, request_stopper(request, claims))
    return Response(status_code=204)
