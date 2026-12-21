"""A Run's prepared admission, written in its registration's transaction (C14, Unit 6).

FEATURE: Unit 6 prepared Router inputs. A ``POST /runs`` whose Candidates read prepared Router
definitions is admitted with the Run itself: one transaction writes the Run, its Candidates, the
`run` admission, one slot and claim fence at each such Candidate's own index, one retention hold
per input generation and each slot's bindings. A Candidate that reads none has no slot.

INVARIANT (order): the decision, then the DB clock, then the authority, then the inputs. Every
refusal raises inside the transaction, so it leaves no Run, row, hold or charge.
INVARIANT: the decision is the Run's: its ``run_id``, no topic and no duplicate horizon; the Run's
``client_key`` is what a repeat is matched by (`runs/store.py`), never this row.
INVARIANT: the admission row is written once: ``t0`` is its insert's DB clock and the horizons are
fixed offsets of it.
INVARIANT: the fingerprint is the Run's ``client_key`` identity as canonical JSON: the Benchmark,
the Case count, the Candidates and their starts in order, ``detach``, and a deadline only when the
request names one. The context, the Client version and the owner's email are not identity.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Final
from uuid import UUID, uuid4

from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.runs.prepared_admission import HORIZON_VERSION
from screamingface_engine.runs.prepared_admission_holds import (
    bind,
    held_generations,
    hold,
    open_authority,
    write_slot,
)
from screamingface_engine.runs.prepared_authority import MAX_SOURCES
from screamingface_engine.runs.prepared_input_quota import SCHEMA
from screamingface_engine.runs.prepared_input_rows import db_now
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.records import RunSpec
from screamingface_engine.runs.registry import WriteRun
from screamingface_engine.runs.store_core import start_to_json
from screamingface_engine.world.router_prepared_input import SourceBinding

# The `run` horizons (C14): the last read and the cleanup, after t0. Version 1, immutable.
RUN_READ_SPAN: Final = timedelta(seconds=230_490)
RUN_CLEANUP_SPAN: Final = timedelta(seconds=234_090)
_MICROSECOND: Final = timedelta(microseconds=1)


@dataclass(frozen=True, slots=True)
class RunSlot:
    """The prepared inputs one Candidate's run reads, at that Candidate's index."""

    index: int
    sources: tuple[SourceBinding, ...]

    def __post_init__(self) -> None:
        if self.index < 0:
            raise ValueError("a slot is a Candidate index")
        # WHY: a slot that holds nothing is no prepared run; more than one run names is none.
        if not 0 < len(self.sources) <= MAX_SOURCES:
            raise ValueError("a prepared slot holds 1 to 256 sources")


@dataclass(frozen=True, slots=True)
class RunAdmission:
    """One Run's prepared admission: ``principal_key`` is its owner key, ``slots`` its Candidates
    that read prepared inputs."""

    run_id: str
    principal_key: str
    intent_fingerprint: str
    slots: tuple[RunSlot, ...]

    def __post_init__(self) -> None:
        indexes = [slot.index for slot in self.slots]
        if not indexes or len(set(indexes)) != len(indexes):
            raise ValueError("a Run admission has one slot per Candidate, and at least one slot")


def run_fingerprint(spec: RunSpec) -> str:
    """``"sha256:"`` and the hex digest of ``spec``'s ``client_key`` identity (module INVARIANT)."""
    identity: dict[str, Any] = {
        "benchmark": spec.benchmark,
        "case_count": spec.case_count,
        "candidates": list(spec.candidates),
        "starts": [start_to_json(start) for start in spec.starts],
        "detach": spec.detach,
    }
    if spec.deadline is not None:
        # WHY microseconds: a timedelta's own resolution, so the duration is exact.
        identity["deadline_us"] = spec.deadline // _MICROSECOND
    data = json.dumps(
        identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return "sha256:" + hashlib.sha256(data.encode()).hexdigest()


async def register_admitted(
    store: PreparedInputStore, key_id: str, admission: RunAdmission, write: WriteRun
) -> None:
    """``write`` the Run, then admit it, in one bounded store transaction.

    Raises:
        AdmissionRefused: as `admit_run`; nothing stands.
        TimeoutError: the transaction did not end within the store's bound (`transact`).
    """

    async def work(conn: BaseDBAsyncClient) -> None:
        await write(conn)
        await admit_run(conn, key_id, admission)

    await store.transact(work)


async def admit_run(conn: BaseDBAsyncClient, key_id: str, admission: RunAdmission) -> UUID:
    """Admit ``admission`` on ``conn``, the transaction that registers its Run, under the
    authority of grant key ``key_id``; answer its admission id.

    Raises:
        AdmissionRefused: ``AUTHORITY_UNAVAILABLE`` or ``INPUT_UNAVAILABLE``; the caller's
            transaction must roll back, and nothing it wrote stands.
    """
    admission_id = uuid4()
    (decided,) = await conn.execute_query_dict(
        f"INSERT INTO {SCHEMA}.admission_decisions (admission_id, admission_kind, run_id, "
        "principal_key, intent_fingerprint, t0, t_read, t_cleanup, horizon_version) "
        "SELECT $1, 'run', $2, $3, $4, c.now, c.now + $5::interval, c.now + $6::interval, $7 "
        "FROM (SELECT clock_timestamp() AS now) AS c RETURNING t_cleanup",
        [admission_id, admission.run_id, admission.principal_key, admission.intent_fingerprint]
        + [RUN_READ_SPAN, RUN_CLEANUP_SPAN, HORIZON_VERSION],
    )
    now = await db_now(conn)
    authority = await open_authority(conn, key_id)
    sources = [source for slot in admission.slots for source in slot.sources]
    generations = await held_generations(conn, admission.principal_key, sources, now)
    for slot in sorted(admission.slots, key=lambda slot: slot.index):
        await write_slot(conn, admission_id, "run", slot.index, authority)
    await hold(conn, admission_id, admission.principal_key, decided["t_cleanup"], generations)
    for slot in admission.slots:
        await bind(conn, admission_id, slot.index, slot.sources, generations)
    return admission_id


__all__ = [
    "RUN_CLEANUP_SPAN",
    "RUN_READ_SPAN",
    "RunAdmission",
    "RunSlot",
    "admit_run",
    "register_admitted",
    "run_fingerprint",
]
