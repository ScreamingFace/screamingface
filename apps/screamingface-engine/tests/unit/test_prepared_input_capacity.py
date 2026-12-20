"""Prepared Router input capacity on PostgreSQL: aggregate ceilings and ``Retry-After`` (C14).

FEATURE: Unit 6 prepared Router inputs, explicit preparation.
INVARIANT: every ceiling binds on the sum of a scope's 16 shard rows; uneven shard ids never
refuse below the ceiling (the legacy cap/16) nor admit above it (a per-shard cap).
INVARIANT: a principal's own ceiling refuses as 429, a shared one as 503; the narrowest refusing
scope names the status, and ``Retry-After`` is the latest estimate.
INVARIANT: a refusal comes before any body byte and charges nothing.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from prepared_input_support import (
    ALICE,
    BOB,
    POSTGRES,
    SCHEMA,
    Gate,
    World,
    body,
    digest,
    ids_on,
    no_body,
    world,
)
from run_registry_support import postgres_server

from screamingface_engine.runs.prepared_input_quota import CapacityRefused, Ceiling, QuotaLimits

pytestmark = POSTGRES
__all__ = ["postgres_server", "world"]

ROOMY = Ceiling(1_000, 1 << 30)
LAMBDA_S = 3_600


def limits(**changes: Ceiling) -> QuotaLimits:
    base = {"principal": ROOMY, "shared": ROOMY, "principal_staged": ROOMY, "shared_staged": ROOMY}
    return QuotaLimits(**{**base, **changes})


async def _fill(world: World, owner: str, count: int, *, shards: tuple[int, ...]) -> None:
    store = world.store(limits(principal=Ceiling(count, 1 << 30)), ids_on(*shards))
    for n in range(count):
        data = f"{owner} {n}".encode()
        await store.put_question(owner, digest(data), len(data), body(data))


@pytest.mark.parametrize(
    "shards", [pytest.param((5,), id="one-shard"), pytest.param((1, 2, 3), id="three-shards")]
)
async def test_the_principal_object_ceiling_is_the_sum_over_uneven_shards(
    world: World, shards: tuple[int, ...]
) -> None:
    await _fill(world, ALICE, 3, shards=shards)
    store = world.store(limits(principal=Ceiling(3, 1 << 30)), ids_on(*shards))

    with pytest.raises(CapacityRefused) as refused:
        await store.put_question(ALICE, digest(b"fourth"), 6, no_body())

    assert refused.value.principal is True
    assert (await world.usage())["committed_objects"] == 3


async def test_a_shared_ceiling_refuses_as_503_while_the_principal_has_room(world: World) -> None:
    await _fill(world, ALICE, 2, shards=(0, 9))
    store = world.store(limits(shared=Ceiling(2, 1 << 30)))

    with pytest.raises(CapacityRefused) as refused:
        await store.put_question(BOB, digest(b"b"), 1, no_body())

    assert refused.value.principal is False
    assert await world.conn.fetchval(f"SELECT count(*) FROM {SCHEMA}.logical_keys") == 2


async def test_the_byte_ceiling_counts_the_declared_length(world: World) -> None:
    store = world.store(limits(principal=Ceiling(100, 10)))
    await store.put_question(ALICE, digest(b"123456"), 6, body(b"123456"))

    with pytest.raises(CapacityRefused):
        await store.put_question(ALICE, digest(b"12345"), 5, no_body())
    assert (await store.put_question(ALICE, digest(b"1234"), 4, body(b"1234"))).size_bytes == 4


async def test_an_undeclared_body_is_counted_at_the_kind_cap(world: World) -> None:
    store = world.store(limits(principal=Ceiling(100, 16_383)))

    with pytest.raises(CapacityRefused):
        await store.put_question(ALICE, digest(b"1"), None, no_body())
    assert (await store.put_question(ALICE, digest(b"1"), 1, body(b"1"))).size_bytes == 1


async def test_live_reservations_fill_the_staged_ceilings(world: World) -> None:
    store = world.store(limits(principal_staged=Ceiling(2, 1 << 20)))
    gates = [Gate(b"a"), Gate(b"b")]
    tasks = [
        asyncio.create_task(store.put_question(ALICE, digest(g.data), 1, g.read)) for g in gates
    ]
    await asyncio.wait_for(asyncio.gather(*(g.reading.wait() for g in gates)), 10)

    with pytest.raises(CapacityRefused) as refused:
        await store.put_question(ALICE, digest(b"c"), 1, no_body())

    # A live reservation is expected to end within 60 s of its stamp: the 30 s body bound plus
    # the 30 s transaction bound.
    assert refused.value.principal is True and 59 <= refused.value.retry_after <= 60
    for gate in gates:
        gate.go.set()
    await asyncio.gather(*tasks)
    assert (await world.usage())["staged_objects"] == 0


async def test_a_full_object_ceiling_estimates_from_eligibility_plus_the_sweep_lag(
    world: World,
) -> None:
    await _fill(world, ALICE, 1, shards=(4,))
    await world.conn.execute(
        f"UPDATE {SCHEMA}.generations SET base_expiry = clock_timestamp() + interval '100 seconds'"
    )
    store = world.store(limits(principal=Ceiling(1, 1 << 30)))

    with pytest.raises(CapacityRefused) as refused:
        await store.put_question(ALICE, digest(b"new"), 3, no_body())

    assert LAMBDA_S + 99 <= refused.value.retry_after <= LAMBDA_S + 100


@pytest.mark.parametrize(
    ("age_s", "low", "high"),
    [
        pytest.param(10, 49, 50, id="live"),
        pytest.param(100, 3_619, 3_620, id="reclaimable-later"),
        pytest.param(3_800, 3_600, 3_600, id="sweep-overdue"),
    ],
)
async def test_a_stale_reservation_estimates_reclaim_plus_the_sweep_lag(
    world: World, age_s: int, low: int, high: int
) -> None:
    gate = Gate(b"a")
    first = world.store(limits(principal_staged=Ceiling(1, 1 << 20)))
    task = asyncio.create_task(first.put_question(ALICE, digest(b"a"), 1, gate.read))
    await asyncio.wait_for(gate.reading.wait(), 10)
    await world.conn.execute(
        f"UPDATE {SCHEMA}.generations SET staged_at = clock_timestamp() - $1::interval",
        timedelta(seconds=age_s),
    )

    with pytest.raises(CapacityRefused) as refused:
        await first.put_question(ALICE, digest(b"b"), 1, no_body())

    assert low <= refused.value.retry_after <= high
    gate.go.set()
    await task


async def test_the_narrowest_scope_names_the_status_and_the_latest_estimate_wins(
    world: World,
) -> None:
    await _fill(world, BOB, 1, shards=(7,))
    await world.conn.execute(
        f"UPDATE {SCHEMA}.generations SET base_expiry = clock_timestamp() + interval '500 seconds'"
    )
    gate = Gate(b"a")
    store = world.store(limits(shared=Ceiling(2, 1 << 30), principal_staged=Ceiling(1, 1 << 20)))
    task = asyncio.create_task(store.put_question(ALICE, digest(b"a"), 1, gate.read))
    await asyncio.wait_for(gate.reading.wait(), 10)

    with pytest.raises(CapacityRefused) as refused:
        await store.put_question(ALICE, digest(b"b"), 1, no_body())

    # The principal's staged ceiling (about 60 s) and the global object ceiling (500 s + lambda)
    # both refuse.
    assert refused.value.principal is True
    assert LAMBDA_S + 499 <= refused.value.retry_after <= LAMBDA_S + 500
    gate.go.set()
    await task
