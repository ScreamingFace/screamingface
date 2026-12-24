"""A Run's prepared admission: written in its registration's transaction (C14, Unit 6).

FEATURE: Unit 6 prepared Router inputs. A ``POST /runs`` whose Candidates read prepared Router
definitions writes its `run` admission with the Run: the decision, one slot and claim fence at
each such Candidate's own index, one hold per input generation, and each slot's bindings.
INVARIANT: the decision is the Run's own: its ``run_id``, no topic and no duplicate horizon; the
horizons are fixed offsets of its insert's DB clock.
INVARIANT: the fingerprint hashes the Run's ``client_key`` identity as canonical JSON bytes.
INVARIANT: a refusal leaves no row, hold or charge; the authority refuses before the inputs.
"""

from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import DEFINITION, KEY, OTHER_KEY, open_authority, sha
from prepared_input_support import ALICE, BOB, SCHEMA, World, body, on_postgres, world
from router_support import ROUTER, fixed_definition
from run_registry_support import (
    DEADLINE,
    LOST_AFTER,
    ORPHAN_GRACE,
    T0,
    Clock,
    postgres_server,
    start_spec,
)
from test_prepared_get_admission import _counts, _current, _holds_of

from screamingface_engine.router_definition import canonical
from screamingface_engine.runs.ids import new_run_id
from screamingface_engine.runs.prepared_admission_holds import AdmissionRefusal, AdmissionRefused
from screamingface_engine.runs.prepared_authority import MAX_SOURCES
from screamingface_engine.runs.prepared_run_admission import (
    RUN_CLEANUP_SPAN,
    RUN_READ_SPAN,
    RunAdmission,
    RunSlot,
    admit_run,
    run_fingerprint,
)
from screamingface_engine.runs.records import ContextRef, owner_key
from screamingface_engine.runs.store import TortoiseRunStore
from screamingface_engine.world.router_prepared_input import SourceBinding

__all__ = ["orm_cache_cleared", "postgres_server", "world"]

FIRST_ROUTER = SourceBinding("router_1", "definition", sha(DEFINITION))
SECOND_ROUTER = SourceBinding("router_2", "definition", sha(DEFINITION))
FINGERPRINT = "sha256:" + "cd" * 32

# WHY literal bytes: the fingerprint is pinned to the exact canonical form, never recomputed here.
_START = (
    b'{"answer_seed":null,"capture":false,"replay_frozen_copy":null,'
    b'"url4":"openai/gpt-5?q=Hi","use_cache":true}'
)
IDENTITY = (
    b'{"benchmark":"gsm8k","candidates":["alpha","beta"],"case_count":10,"detach":false,'
    b'"starts":[' + _START + b"," + _START + b"]}"
)
NAMED_DEADLINE = (
    b'{"benchmark":"gsm8k","candidates":["alpha","beta"],"case_count":10,'
    b'"deadline_us":90000000,"detach":true,"starts":[' + _START + b"," + _START + b"]}"
)


def _hash(identity: bytes) -> str:
    return "sha256:" + hashlib.sha256(identity).hexdigest()


# --- the fingerprint ---------------------------------------------------------------------------


def test_the_fingerprint_hashes_the_runs_identity_as_canonical_json() -> None:
    assert run_fingerprint(start_spec("alpha", "beta")) == _hash(IDENTITY)


def test_a_named_deadline_is_identity_and_the_default_one_is_not() -> None:
    named = start_spec("alpha", "beta", detach=True, deadline=timedelta(seconds=90))
    unnamed = start_spec("alpha", "beta", detach=True)

    assert run_fingerprint(named) == _hash(NAMED_DEADLINE)
    assert run_fingerprint(unnamed) == _hash(
        NAMED_DEADLINE.replace(b'"deadline_us":90000000,', b"")
    )


def test_the_fingerprint_keeps_text_as_utf8() -> None:
    spec = start_spec("caf\u00e9", "beta")

    assert run_fingerprint(spec) == _hash(IDENTITY.replace(b'"alpha"', '"caf\u00e9"'.encode()))


def test_context_client_version_and_owner_email_are_not_identity() -> None:
    spec = start_spec("alpha", "beta")
    other = replace(
        spec,
        client_version="9.9.9",
        owner_email=None,
        context=ContextRef("ab" * 32, 12),
        run_id=new_run_id(),
    )

    assert run_fingerprint(other) == run_fingerprint(spec)


def test_the_order_and_every_start_are_identity() -> None:
    spec = start_spec("alpha", "beta")
    swapped = start_spec("beta", "alpha")
    other_start = replace(spec, starts=(spec.starts[0], replace(spec.starts[1], use_cache=False)))

    assert len({run_fingerprint(s) for s in (spec, swapped, other_start)}) == 3


# --- the admission's shape ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "sources",
    [(), (FIRST_ROUTER,) * (MAX_SOURCES + 1)],
    ids=["no source", "more than one run names"],
)
def test_a_slot_holds_1_to_256_sources(sources: tuple[SourceBinding, ...]) -> None:
    with pytest.raises(ValueError, match="1 to 256"):
        RunSlot(0, sources)


def test_a_slot_is_a_candidate_index() -> None:
    with pytest.raises(ValueError, match="Candidate index"):
        RunSlot(-1, (FIRST_ROUTER,))


@pytest.mark.parametrize(
    "slots",
    [(), (RunSlot(1, (FIRST_ROUTER,)), RunSlot(1, (SECOND_ROUTER,)))],
    ids=["no slot", "one index twice"],
)
def test_a_run_admission_has_one_slot_per_distinct_candidate(slots: tuple[RunSlot, ...]) -> None:
    with pytest.raises(ValueError, match="slot"):
        RunAdmission("r" * 26, ALICE, FINGERPRINT, slots)


# --- an admitted Run ---------------------------------------------------------------------------


async def _run(world: World, *names: str) -> str:
    """A registered Run of ``names``: the row its admission's decision points at."""
    store = TortoiseRunStore(
        clock=Clock(),
        lost_after=LOST_AFTER,
        outcomes_survive_restart=True,
        started_at=T0,
        orphan_grace=ORPHAN_GRACE,
        default_deadline=DEADLINE,
        context=world.context,
    )
    return (await store.create(owner_key(ALICE), start_spec(*names))).id


async def _admit(world: World, admission: RunAdmission, key_id: str = KEY.key_id) -> UUID:
    return await world.store().transact(lambda conn: admit_run(conn, key_id, admission))


async def _refused(world: World, admission: RunAdmission, key_id: str = KEY.key_id) -> object:
    with pytest.raises(AdmissionRefused) as refused:
        await _admit(world, admission, key_id)
    return refused.value.refusal


@on_postgres
async def test_a_run_admission_writes_sparse_slots_fences_one_hold_and_bindings(
    world: World,
) -> None:
    incarnation = await open_authority(world.conn, key_id=KEY.key_id)
    definition = await _current(world.conn, DEFINITION, "definition")
    run_id = await _run(world, "c0", "c1", "c2")
    slots = (RunSlot(0, (FIRST_ROUTER,)), RunSlot(2, (FIRST_ROUTER, SECOND_ROUTER)))
    before = await world.db_now()

    admission_id = await _admit(world, RunAdmission(run_id, ALICE, FINGERPRINT, slots))

    after = await world.db_now()
    row = await world.conn.fetchrow(
        f"SELECT * FROM {SCHEMA}.admission_decisions WHERE admission_id = $1", admission_id
    )
    assert row is not None
    assert (row["admission_kind"], row["run_id"], row["topic"]) == ("run", run_id, None)
    assert (row["principal_key"], row["intent_fingerprint"]) == (ALICE, FINGERPRINT)
    assert before <= row["t0"] <= after
    assert row["t_read"] - row["t0"] == RUN_READ_SPAN == timedelta(seconds=230_490)
    assert row["t_cleanup"] - row["t0"] == RUN_CLEANUP_SPAN == timedelta(seconds=234_090)
    assert (row["horizon_version"], row["duplicate_until"], row["terminal_kind"]) == (1, None, None)
    fences = await world.conn.fetch(
        "SELECT f.slot_index, s.admission_kind, f.incarnation, f.key_id "
        f"FROM {SCHEMA}.claim_fences f JOIN {SCHEMA}.admission_slots s "
        "USING (admission_id, slot_index) WHERE admission_id = $1 ORDER BY f.slot_index",
        admission_id,
    )
    assert [tuple(fence) for fence in fences] == [
        (0, "run", incarnation, KEY.key_id),
        (2, "run", incarnation, KEY.key_id),
    ]
    holds = await world.conn.fetch(
        f"SELECT generation_id, principal_key, input_kind, hold_until FROM {SCHEMA}.input_holds "
        "WHERE admission_id = $1",
        admission_id,
    )
    assert [tuple(hold) for hold in holds] == [(definition, ALICE, "definition", row["t_cleanup"])]
    assert await _holds_of(world.conn, definition) == 1
    bindings = await world.conn.fetch(
        "SELECT slot_index, router_binding, generation_id FROM "
        f"{SCHEMA}.input_bindings WHERE admission_id = $1 ORDER BY slot_index, router_binding",
        admission_id,
    )
    assert [tuple(binding) for binding in bindings] == [
        (0, "router_1", definition),
        (2, "router_1", definition),
        (2, "router_2", definition),
    ]


@on_postgres
async def test_a_first_run_hold_moves_the_charge_to_held(world: World) -> None:
    await open_authority(world.conn, key_id=KEY.key_id)
    data = canonical(fixed_definition())
    await world.store().put_definition(ALICE, sha(data), len(data), body(data))
    run_id = await _run(world, "c0")
    slot = RunSlot(0, (SourceBinding(ROUTER, "definition", sha(data)),))

    await _admit(world, RunAdmission(run_id, ALICE, FINGERPRINT, (slot,)))

    usage = await world.usage()
    assert (usage["committed_objects"], usage["held_objects"]) == (0, 1)
    assert usage["held_bytes"] == len(data)


@on_postgres
@pytest.mark.parametrize(
    ("key_id", "is_open"),
    [(None, True), (KEY.key_id, False), (OTHER_KEY.key_id, True)],
    ids=["no authority", "closed", "another key"],
)
async def test_an_unusable_authority_refuses_before_the_inputs_and_leaves_nothing(
    world: World, key_id: str | None, is_open: bool
) -> None:
    if key_id is not None:
        await open_authority(world.conn, key_id=key_id, is_open=is_open)
    run_id = await _run(world, "c0")
    before = await world.usage()
    # WHY no stored definition: the inputs would refuse too, and the authority answers first.
    admission = RunAdmission(run_id, ALICE, FINGERPRINT, (RunSlot(0, (FIRST_ROUTER,)),))

    assert await _refused(world, admission) == AdmissionRefusal.AUTHORITY_UNAVAILABLE
    assert set((await _counts(world.conn)).values()) == {0}
    assert await world.usage() == before


@on_postgres
@pytest.mark.parametrize("owner", [ALICE, BOB], ids=["never stored", "another caller's"])
async def test_a_definition_the_caller_cannot_hold_refuses_and_leaves_nothing(
    world: World, owner: str
) -> None:
    await open_authority(world.conn, key_id=KEY.key_id)
    definition = await _current(world.conn, DEFINITION, "definition") if owner == BOB else None
    run_id = await _run(world, "c0", "c1")
    slots = (RunSlot(1, (FIRST_ROUTER,)),)

    refusal = await _refused(world, RunAdmission(run_id, owner, FINGERPRINT, slots))

    assert refusal == AdmissionRefusal.INPUT_UNAVAILABLE
    assert set((await _counts(world.conn)).values()) == {0}
    if definition is not None:
        assert await _holds_of(world.conn, definition) == 0
