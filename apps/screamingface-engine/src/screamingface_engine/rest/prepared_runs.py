"""The Router checks of ``POST /runs``: prepared inputs (Unit 6, C14), then capabilities (C12).

FEATURE: Unit 6 prepared Router inputs. A Run whose Candidate starts read a prepared Router
definition is admitted with its registration: the Run, its Candidates and its `run` admission
commit in one bounded store transaction, or none of them does.
FEATURE: Router placement. A start that needs a Router capability the Engine does not advertise is
refused (`router_capability`), whether its Router is inline or prepared.

INVARIANT (order): the context, then the registry's ``client_key`` lookup, so a repeat answers its
Run and a changed one its 409 before any check here. Then one scan of every start the lexical read
did not prove ordinary or whose text can hold a Router, then the dormant node, then the advertised
capabilities, then the grant key, then the transaction: the authority, then the inputs.
INVARIANT: a definitive refusal is ``422 invalid_request`` with one fixed detail that names no
input, and no ``Retry-After``; it is given only when nothing was written. On a dormant node a start
the scan cannot read is refused with the dormant detail, unless the lexical read proved every
scanned start ordinary. An outage before the commit (a busy scan, no usable grant key, no open
authority, the store's bounds) is the registry's code-less 503 with ``Retry-After``: a retry with
the same ``client_key`` is safe. A marked start on a dormant node is refused there even when the
scan is busy: no retry could admit it.
INVARIANT (C16): a scanned start whose Router sites are all static, with one binding declared twice
or more than `MAX_ROUTERS` sites, is ``422 router_definition_invalid``, on a dormant node too.
INVARIANT (C12): a missing capability is ``422 engine_capability_missing``, the last refusal a start
gets for its own URL4, and one start refuses the whole Run.
INVARIANT: a proven-ordinary start whose text can hold no Router is read as it always was, with no
scan. A Run whose scan finds no prepared input is registered as before; in one with some, only the
Candidates whose starts read one hold a slot, each at its own index.
INVARIANT: no prepared question on a Run: a start that calls the question route is refused.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial

from fastapi import Request

from screamingface_engine.auth.problem import ProblemException
from screamingface_engine.rest.prepared_get import PREPARED_INPUT_UNAVAILABLE
from screamingface_engine.rest.prepared_scan import app_scan_pool
from screamingface_engine.rest.router_capability import (
    CAPABILITY_MISSING,
    CAPABILITY_MISSING_DETAIL,
    lacks_capability,
)
from screamingface_engine.rest.router_inputs import DORMANT_DETAIL
from screamingface_engine.rest.runs_boundary import INVALID_REQUEST, problem, registry_unavailable
from screamingface_engine.router_definition import MAX_ROUTERS
from screamingface_engine.runs.prepared_admission_holds import AdmissionRefusal, AdmissionRefused
from screamingface_engine.runs.prepared_grant import usable_key_id
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_run_admission import (
    RunAdmission,
    RunSlot,
    register_admitted,
    run_fingerprint,
)
from screamingface_engine.runs.records import OwnerKey, RunSpec
from screamingface_engine.runs.registry import PreparedRegistration, WriteRun
from screamingface_engine.runs.scan_pool import ScanBusy
from screamingface_engine.world.gateway_endpoints import PREPARED_ROOT_UNREADABLE
from screamingface_engine.world.prepared_marker import Marking, classify_root
from screamingface_engine.world.recipe_routes import needs_reading
from screamingface_engine.world.router_admission import (
    ROUTER_START_UNREADABLE,
    StartReading,
    read_start,
)
from screamingface_engine.world.router_definition_set import RouterLimitError

_LIMITS_DETAIL = (
    f"a Candidate start declares one Router binding twice, or more than {MAX_ROUTERS} Routers"
)

# Each start to scan: its index, its url4, and how the lexical read marked it.
type _Unsettled = tuple[tuple[int, str, Marking], ...]
# Each scanned start's index and reading.
type _Readings = tuple[tuple[int, StartReading], ...]


def prepared_registration(
    request: Request, owner: OwnerKey, spec: RunSpec
) -> PreparedRegistration | None:
    """How ``spec`` is registered when a Candidate start may read a prepared input or hold a Router;
    None for a Run whose every start is proven to do neither."""
    unsettled = tuple(
        (index, start.url4, marking)
        for index, start in enumerate(spec.starts)
        if (marking := classify_root(start.url4)) is not Marking.ORDINARY
        or needs_reading(start.url4)
    )
    if not unsettled:
        return None
    return _Registration(request, owner, run_fingerprint(spec), unsettled)


@dataclass(frozen=True, slots=True)
class _Registration:
    request: Request
    owner: OwnerKey
    fingerprint: str
    unsettled: _Unsettled

    async def register(self, run_id: str, write: WriteRun) -> bool:
        state = self.request.app.state
        store: PreparedInputStore | None = getattr(state, "prepared_inputs", None)
        readings = await _scan(self.request, self.unsettled, dormant=store is None)
        slots = tuple(
            RunSlot(index, reading.sources)
            for index, reading in readings
            if reading.sources is not None
        )
        if slots and store is None:
            raise _invalid(DORMANT_DETAIL)
        advertised = state.settings.advertised_capabilities
        if any(lacks_capability(advertised, reading.use) for _, reading in readings):
            raise _invalid(CAPABILITY_MISSING_DETAIL, code=CAPABILITY_MISSING)
        if store is None or not slots:
            # WHY no write here: the registry writes an ordinary Run on its own transaction.
            return False
        key_id = usable_key_id(state.settings.prepared_input_grant_key)
        if key_id is None:
            raise registry_unavailable(RuntimeError("no usable prepared input grant key is set"))
        admission = RunAdmission(run_id, self.owner, self.fingerprint, slots)
        try:
            await register_admitted(store, key_id, admission, write)
        except AdmissionRefused as exc:
            if exc.refusal is AdmissionRefusal.INPUT_UNAVAILABLE:
                raise _invalid(PREPARED_INPUT_UNAVAILABLE) from None
            raise registry_unavailable(exc) from None
        return True


async def _scan(request: Request, unsettled: _Unsettled, *, dormant: bool) -> _Readings:
    """Every unsettled start's reading, made in one job before any input is resolved."""
    markings = {marking for _, _, marking in unsettled}
    try:
        return await app_scan_pool(request).run(partial(_read, unsettled))
    except ScanBusy as exc:
        if dormant and Marking.PREPARED in markings:
            raise _invalid(DORMANT_DETAIL) from None
        raise registry_unavailable(exc) from None
    except RouterLimitError as exc:
        raise _invalid(_LIMITS_DETAIL, code=exc.code) from None
    except ValueError:
        # INVARIANT: never ordinary: a start the scan cannot read whole may hold a site.
        if markings == {Marking.ORDINARY}:
            raise _invalid(ROUTER_START_UNREADABLE) from None
        raise _invalid(DORMANT_DETAIL if dormant else PREPARED_ROOT_UNREADABLE) from None


def _read(unsettled: _Unsettled) -> _Readings:
    """Each start's reading.

    WHY a refused start does not end the read: a start over a Router limit is named wherever it
    stands among the Run's Candidates.
    """
    readings: list[tuple[int, StartReading]] = []
    refused: ValueError | None = None
    for index, url4, marking in unsettled:
        try:
            marked = marking is Marking.PREPARED
            readings.append((index, read_start(url4, marked=marked, question=False)))
        except RouterLimitError:
            raise
        except ValueError as exc:
            refused = refused or exc
    if refused is not None:
        raise refused
    return tuple(readings)


def _invalid(detail: str, *, code: str = INVALID_REQUEST) -> ProblemException:
    return problem(status=422, title="Unprocessable Content", detail=detail, code=code)


__all__ = ["prepared_registration"]
