"""The prepared Router input path of the root ``GET /?q=`` (Unit 6, C14).

FEATURE: Router Recipe extension, Unit 6 prepared inputs. A root ``q`` is read three ways before
any prerequisite (`classify_root`): marked, proven ordinary, or ambiguous. An ambiguous one is read
once by the run's own scan, off the event loop: it is prepared when that scan finds an input, and
ordinary only when it reads all of ``q`` and finds no site. A node with no prepared input store
refuses a prepared one there with the fixed dormant ``400 invalid_request``: local, Runs off, or
the capability never advertised.
INVARIANT (order): after authentication, the selector refusal and the target limit; before the
runner check, ``q``, ``Prefer``, the subscriber gate and the header reads, so a refused prepared
request reads no source, builds no dependency, schedules nothing and holds no audience.
INVARIANT (outage vs refusal): on a dormant node a root the scan cannot read is the dormant 400 and
a busy scan the private ``503 internal_error``, both there; an enabled node answers either where a
marked root's own scan answers, after every check an ordinary ``GET`` makes.
INVARIANT: one scan per request: an ambiguous root's admission holds the reading made there.
INVARIANT (C12): a root that needs a Router capability the Engine does not advertise is ``400
engine_capability_missing``: one with no prepared input there, before any later check, so its token
can still start a run; a prepared one after the dormant refusal, where its scan answers, before the
admission. So a proven ordinary root whose text can hold a Router is scanned there too.
INVARIANT (admission order): every check an ordinary ``GET`` makes, then one static scan of the
whole ``q``, then the verified caller, then one admission transaction inside the runner's start:
its refusals, then the runner's capacity check, then its commit, and the run is queued after it.
A full or unreadable queue never masks a refusal. No topic claim, queue publish or audience hold
comes before that commit.
INVARIANT: a refusal before the commit leaves no row, hold or queued run, and names no input. Once
the admission may stand, even with its commit's answer lost, a failure is answered by that
admission's own committed kind: a stop is ``409 cancelled``, no outcome ``503 start_unconfirmed``,
which never asks for a resend; ``409 run_canceled`` is only ever sent before an admission.
INVARIANT: a ``q`` with no marker keeps every answer it gets today; the marker grants nothing.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Final, Protocol
from uuid import UUID

from fastapi import Request

from screamingface_engine.auth.problem import ProblemException
from screamingface_engine.ports import (
    PreparedAdmit,
    PreparedStartUnsupported,
    PreparedStopped,
    Reserve,
    StoppedBeforeSchedule,
)
from screamingface_engine.rest.prepared_scan import app_scan_pool
from screamingface_engine.rest.router_capability import (
    CAPABILITY_MISSING,
    CAPABILITY_MISSING_DETAIL,
    lacks_capability,
)
from screamingface_engine.rest.router_inputs import prepared_inputs
from screamingface_engine.rest.runs_boundary import (
    INVALID_REQUEST,
    PRIVATE_HEADERS,
    RUN_CANCELED,
    problem,
    request_owner,
    signed_expiry,
)
from screamingface_engine.runner_queue import RunQueueUnavailable
from screamingface_engine.runs.prepared_admission import (
    AdmissionRefusal,
    AdmissionRefused,
    AdmissionUncertain,
    GetAdmission,
    admit_get,
)
from screamingface_engine.runs.prepared_grant import usable_key_id
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_terminals import committed_kind_in
from screamingface_engine.runs.scan_pool import ScanBusy
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.gateway_endpoints import PREPARED_ROOT_UNREADABLE
from screamingface_engine.world.prepared_marker import Marking, classify_root
from screamingface_engine.world.recipe_routes import needs_reading
from screamingface_engine.world.router_admission import (
    ROUTER_START_UNREADABLE,
    StartReading,
    read_start,
)
from screamingface_engine.world.router_prepared_input import SourceBinding
from url4.streaming.interfaces import JobRunnerAtCapacity

_logger = logging.getLogger(__name__)

PREPARED_INPUT_UNAVAILABLE: Final = "a prepared input of this request is not available"
"""The one detail of a prepared GET whose inputs cannot be held (C14): it names no input."""
START_UNCONFIRMED: Final = "start_unconfirmed"
CANCELLED: Final = "cancelled"
_INTERNAL_ERROR: Final = "internal_error"
# WHY the capability check's own detail: an expired token reads the same wherever it is caught.
_EXPIRED: Final = "missing, invalid, or expired capability token"
# Refusals a runner makes before the commit: the start ran nothing and committed nothing.
_BEFORE_COMMIT: Final = (JobRunnerAtCapacity, RunQueueUnavailable, PreparedStartUnsupported)
# How long a start reads back a stop of its admission after its publish.
_STOP_READ_S: Final = 0.25


class StartPrepared(Protocol):
    """The runner's start of one prepared run, whose ``admit`` calls its capacity check and whose
    ``stopped`` it reads back after its publish."""

    def __call__(self, *, admit: PreparedAdmit, stopped: PreparedStopped) -> Awaitable[None]: ...


@dataclass(frozen=True, slots=True)
class PreparedGet:
    """A prepared root GET that passed every check before its admission: what admission writes."""

    store: PreparedInputStore
    key_id: str
    admission: GetAdmission


@dataclass(frozen=True, slots=True)
class PreparedRoot:
    """A root ``q`` admitted through ``store``, with the one reading its ambiguous form was given.

    ``sources`` is None for a marked root, scanned at its admission. ``deferred`` is the answer an
    enabled node gives there instead: an ambiguous root its scan could not read, a busy scan, or a
    Router capability the Engine does not advertise.
    """

    store: PreparedInputStore
    sources: tuple[SourceBinding, ...] | None = None
    deferred: Callable[[], ProblemException] | None = None


async def prepared_get_root(request: Request, q: str | None) -> PreparedRoot | None:
    """How a prepared ``q`` is admitted; None for a ``q`` that holds no prepared input.

    Raises:
        ProblemException: with the private cache headers, the dormant ``400 invalid_request`` for
            a prepared ``q`` or one the scan cannot read, on a node with no prepared input store;
            ``400 engine_capability_missing`` for a ``q`` with no prepared input that needs a
            Router capability this Engine does not advertise; ``400 invalid_request`` for a proven
            ordinary one whose Router calls cannot be read; ``503 internal_error`` for a busy scan
            of a proven ordinary one, or of any on a dormant node.
    """
    marking = Marking.ORDINARY if q is None else classify_root(q)
    ordinary = marking is Marking.ORDINARY
    if q is None or (ordinary and not needs_reading(q)):
        return None
    if marking is Marking.PREPARED:
        return PreparedRoot(prepared_inputs(request))
    return await _settle(request, q, ordinary=ordinary)


async def _settle(request: Request, q: str, *, ordinary: bool) -> PreparedRoot | None:
    """Read an unmarked ``q`` once with its run's own scan: None only when the scan reads all of
    ``q``, finds no prepared input and needs no capability this Engine lacks.

    WHY an ``ordinary`` one is answered here on every node: the lexical read proved it holds no
    prepared input, so no prepared path waits to answer for it.
    """
    sources: tuple[SourceBinding, ...] | None = None
    deferred: Callable[[], ProblemException] | None
    try:
        reading = await _read(request, q, marked=False)
    except ScanBusy:
        # WHY an outage, not a refusal: nothing proved the root ordinary or prepared.
        if ordinary or getattr(request.app.state, "prepared_inputs", None) is None:
            raise _internal_error() from None
        deferred = _internal_error
    except RunnerRequestError:
        # INVARIANT: never ordinary: a root the scan cannot read whole may hold a site.
        if ordinary:
            raise _unreadable(ROUTER_START_UNREADABLE) from None
        deferred = _unreadable
    else:
        sources = reading.sources
        deferred = _capability_missing if _lacks(request, reading) else None
        if sources is None and deferred is None:
            return None
        if sources is None:
            raise _capability_missing()
    return PreparedRoot(prepared_inputs(request), sources, deferred)


async def read_prepared_get(
    request: Request, claims: Mapping[str, object], root: PreparedRoot, q: str
) -> PreparedGet:
    """Scan ``q`` unless its reading was made, then name its caller, the grant key and the token's
    expiry. Writes nothing.

    Raises:
        ProblemException: ``400 invalid_request`` for a ``q`` its run cannot read; ``400
            engine_capability_missing`` for a Router this Engine does not advertise; ``401`` for no
            verified caller or no token expiry; ``503 internal_error`` for a busy scan or no
            grant key.
    """
    if root.deferred is not None:
        raise root.deferred()
    sources = root.sources if root.sources is not None else await _scan(request, q)
    owner = request_owner(request)
    key_id = _key_id(request)
    try:
        admission = GetAdmission(
            str(claims["sub"]), owner, _fingerprint(q), _expiry(claims), sources
        )
    except ValueError:
        # WHY the scan's answer: more inputs than one admission holds is a root no run reads.
        raise _unreadable() from None
    return PreparedGet(root.store, key_id, admission)


@dataclass(frozen=True, slots=True)
class Started:
    """A prepared GET whose admission committed, or may have: its id, and whether its start was
    confirmed. An unconfirmed start is answered by its committed kind, never by the failure."""

    admission_id: UUID
    confirmed: bool


async def start_prepared_get(get: PreparedGet, start: StartPrepared) -> Started:
    """Start ``get``'s run through ``start``: its admission checks the capacity after every
    refusal, then commits.

    WHY a failure after the commit is returned, not raised: a stop attempt, a queue sequence or a
    lost acknowledgement does not prove which terminal won; only the committed kind does. A commit
    whose answer was lost is returned the same way, under the admission id it may stand as.

    Raises:
        ProblemException: each refusal's answer before the commit.
    """
    attempt = _Attempt(get)
    try:
        await start(admit=attempt.admit, stopped=attempt.stopped)
    except AdmissionRefused as exc:
        raise _refused(exc.refusal) from None
    except Exception as exc:
        attempt.fail(exc)
    return attempt.started()


class _Attempt:
    """One admission inside one start: whether it began, and the admission once it may stand."""

    def __init__(self, get: PreparedGet) -> None:
        self._get = get
        self.began = False
        self.confirmed = True
        self.admission_id: UUID | None = None

    async def admit(self, reserve: Reserve) -> UUID:
        self.began = True
        get = self._get
        self.admission_id = await admit_get(get.store, get.key_id, get.admission, reserve=reserve)
        return self.admission_id

    async def stopped(self, admission_id: UUID) -> bool:
        """Whether a stop of this start's admission committed, from any App: what the runner
        reads back after its publish (`ports.PreparedStopped`).

        Raises:
            TimeoutError: no answer within `_STOP_READ_S`: the stop is unknown and frees nothing.
        """
        # WHY bounded: the response never waits a store timeout for it (C14); its own wait still
        # reads the committed kind.
        async with asyncio.timeout(_STOP_READ_S):
            return await committed_kind_in(self._get.store, admission_id) == "stopped"

    def started(self) -> Started:
        if self.admission_id is None:
            # Unreachable while the runner keeps its contract: it queues nothing it did not admit.
            raise RuntimeError("a prepared start returned with no admission")
        return Started(self.admission_id, self.confirmed)

    def fail(self, exc: Exception) -> None:
        """Mark the start unconfirmed once the admission committed; else raise ``exc``'s answer,
        or ``exc`` itself for a failure no admission or runner refusal explains."""
        topic = self._get.admission.topic
        if isinstance(exc, AdmissionUncertain):
            # WHY its own id: the commit may stand under it, so its committed stop answers this
            # GET; no row under it is an unknown outcome, never another admission's decision.
            self.admission_id = exc.admission_id
        # INVARIANT: the type only; a driver's or broker's text is not this log's to keep.
        if self.admission_id is not None:
            _logger.warning("prepared start not confirmed topic=%s (%s)", topic, type(exc).__name__)
            self.confirmed = False
            return
        if isinstance(exc, StoppedBeforeSchedule):
            raise _canceled() from None
        if self.began or isinstance(exc, _BEFORE_COMMIT):
            _logger.warning("prepared start refused topic=%s (%s)", topic, type(exc).__name__)
            raise _internal_error() from None
        raise exc


async def _scan(request: Request, q: str) -> tuple[SourceBinding, ...]:
    try:
        reading = await _read(request, q, marked=True)
    except ScanBusy:
        raise _internal_error() from None
    except RunnerRequestError:
        raise _unreadable() from None
    if reading.sources is None:
        raise _unreadable()
    if _lacks(request, reading):
        raise _capability_missing()
    return reading.sources


async def _read(request: Request, q: str, *, marked: bool) -> StartReading:
    """``q``'s one reading, off the event loop."""
    return await app_scan_pool(request).run(partial(read_start, q, marked=marked, question=True))


def _lacks(request: Request, reading: StartReading) -> bool:
    """Whether ``reading`` needs a Router capability this Engine does not advertise now (C12)."""
    return lacks_capability(request.app.state.settings.advertised_capabilities, reading.use)


def _key_id(request: Request) -> str:
    """The grant key's id the admission is written under; fails closed when no key is set."""
    key_id = usable_key_id(request.app.state.settings.prepared_input_grant_key)
    if key_id is None:
        _logger.warning("prepared GET refused: no usable prepared input grant key is set")
        raise _internal_error()
    return key_id


def _fingerprint(q: str) -> str:
    return "sha256:" + hashlib.sha256(q.encode()).hexdigest()


def _expiry(claims: Mapping[str, object]) -> datetime:
    """The token's ``exp``: a token without one cannot be admitted, as one past it cannot."""
    exp = signed_expiry(claims)
    if exp is None:
        raise _expired()
    return exp


def _refused(refusal: AdmissionRefusal) -> ProblemException:
    return _REFUSED[refusal]()


def _duplicate() -> ProblemException:
    """A topic that already has an admission, even one that ended: the ordinary 409, no code."""
    return problem(status=409, title="Conflict", detail="a run already exists")


def _expired() -> ProblemException:
    return problem(status=401, title="Unauthorized", detail=_EXPIRED)


def _input_unavailable() -> ProblemException:
    return problem(
        status=400, title="Bad Request", detail=PREPARED_INPUT_UNAVAILABLE, code=INVALID_REQUEST
    )


def _unreadable(detail: str = PREPARED_ROOT_UNREADABLE) -> ProblemException:
    return _permanent(detail, INVALID_REQUEST)


def _capability_missing() -> ProblemException:
    """A Router this Engine does not advertise (C12): no retry of the same ``q`` could pass."""
    return _permanent(CAPABILITY_MISSING_DETAIL, CAPABILITY_MISSING)


def _permanent(detail: str, code: str) -> ProblemException:
    return ProblemException(
        status=400,
        title="Bad Request",
        detail=detail,
        code=code,
        permanent=True,
        headers=dict(PRIVATE_HEADERS),
    )


def _canceled() -> ProblemException:
    """A stop that won before any admission (C14): the ordinary start's answer to it."""
    return problem(
        status=409,
        title="Conflict",
        detail="the run was canceled before it started",
        code=RUN_CANCELED,
    )


def stopped_problem() -> ProblemException:
    """A stop that landed after this GET's admission committed (C14): ``409 cancelled``, the same
    for a synchronous wait and a ``respond-async`` start, with the private cache headers."""
    return problem(status=409, title="Conflict", detail="the run was stopped", code=CANCELLED)


def unconfirmed_problem() -> ProblemException:
    """A start that may stand, with no confirmed terminal outcome (C14): ``503
    start_unconfirmed``, with no ``Retry-After`` and no advice to resend."""
    return problem(
        status=503,
        title="Service Unavailable",
        detail="the start of the run could not be confirmed",
        code=START_UNCONFIRMED,
    )


def _internal_error() -> ProblemException:
    """An outage before the commit: nothing was admitted. No ``Retry-After``, as no estimate."""
    return problem(
        status=503,
        title="Service Unavailable",
        detail="the run could not be started",
        code=_INTERNAL_ERROR,
    )


# INVARIANT: one answer per refusal; the route tests send every refusal through this table.
_REFUSED: Final[Mapping[AdmissionRefusal, Callable[[], ProblemException]]] = {
    AdmissionRefusal.DUPLICATE: _duplicate,
    AdmissionRefusal.CANCELED: _canceled,
    AdmissionRefusal.EXPIRED: _expired,
    AdmissionRefusal.AUTHORITY_UNAVAILABLE: _internal_error,
    AdmissionRefusal.INPUT_UNAVAILABLE: _input_unavailable,
}


__all__ = [
    "CANCELLED",
    "PREPARED_INPUT_UNAVAILABLE",
    "START_UNCONFIRMED",
    "PreparedGet",
    "PreparedRoot",
    "StartPrepared",
    "Started",
    "prepared_get_root",
    "read_prepared_get",
    "start_prepared_get",
    "stopped_problem",
    "unconfirmed_problem",
]
