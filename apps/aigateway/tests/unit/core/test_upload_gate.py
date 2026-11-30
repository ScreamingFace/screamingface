"""The upload byte gate: uploads in flight never reserve more than the budget (OME-1970).

FEATURE: Case files by blob reference (OME-1970, PR 4; review of #2067).
STORY: as the gateway operator, five Engines uploading their largest PDFs at once cannot push the
pod past its memory limit; the uploads that do not fit wait briefly, then get a retryable 503.
INVARIANT: the bytes reserved never pass the budget, and every reservation comes back, on success,
on a refusal and on cancellation.
"""

from __future__ import annotations

import asyncio

import pytest

from aigateway.core.upload_gate import UploadByteGate, UploadGateBusy


def test_a_reservation_that_fits_is_held_and_given_back() -> None:
    async def scenario() -> tuple[int, int]:
        gate = UploadByteGate(max_bytes=100, wait_seconds=1)
        async with gate.reserve(60):
            during: int = gate.held_bytes
        return during, gate.held_bytes

    assert asyncio.run(scenario()) == (60, 0)


def test_a_reservation_that_does_not_fit_waits_until_room_comes_back() -> None:
    async def scenario() -> list[str]:
        gate = UploadByteGate(max_bytes=100, wait_seconds=5)
        order: list[str] = []
        first_in = asyncio.Event()

        async def first() -> None:
            async with gate.reserve(70):
                first_in.set()
                order.append("first in")
                await asyncio.sleep(0.05)
                order.append("first out")

        async def second() -> None:
            await first_in.wait()
            async with gate.reserve(70):
                order.append("second in")

        await asyncio.gather(first(), second())
        return order

    assert asyncio.run(scenario()) == ["first in", "first out", "second in"]


def test_a_small_reservation_passes_beside_a_large_one() -> None:
    # WHY: a small file must not queue behind the largest one while the budget has room for it.
    async def scenario() -> int:
        gate = UploadByteGate(max_bytes=100, wait_seconds=0.01)
        async with gate.reserve(70), gate.reserve(30):
            return gate.held_bytes

    assert asyncio.run(scenario()) == 100


def test_a_full_budget_refuses_after_the_bounded_wait_and_holds_nothing_for_it() -> None:
    async def scenario() -> tuple[float, int]:
        gate = UploadByteGate(max_bytes=100, wait_seconds=0.05)
        loop = asyncio.get_running_loop()
        async with gate.reserve(70):
            started: float = loop.time()
            with pytest.raises(UploadGateBusy):
                async with gate.reserve(40):
                    raise AssertionError("an over-budget reservation was admitted")
            waited: float = loop.time() - started
            held_while_first_runs: int = gate.held_bytes
        return waited, held_while_first_runs

    waited, held = asyncio.run(scenario())
    assert 0.04 <= waited < 1.0
    assert held == 70


def test_a_reservation_is_given_back_when_its_body_raises() -> None:
    async def scenario() -> int:
        gate = UploadByteGate(max_bytes=100, wait_seconds=1)
        with pytest.raises(RuntimeError):
            async with gate.reserve(60):
                raise RuntimeError("the read failed")
        return gate.held_bytes

    assert asyncio.run(scenario()) == 0


def test_a_cancelled_waiter_reserves_nothing_and_a_cancelled_holder_gives_back() -> None:
    async def scenario() -> int:
        gate = UploadByteGate(max_bytes=100, wait_seconds=5)
        holding = asyncio.Event()

        async def holder() -> None:
            async with gate.reserve(70):
                holding.set()
                await asyncio.sleep(10)

        async def waiter() -> None:
            async with gate.reserve(70):
                raise AssertionError("the waiter was admitted over budget")

        held = asyncio.create_task(holder())
        await holding.wait()
        waiting = asyncio.create_task(waiter())
        await asyncio.sleep(0.01)
        waiting.cancel()
        held.cancel()
        await asyncio.gather(held, waiting, return_exceptions=True)
        return gate.held_bytes

    assert asyncio.run(scenario()) == 0


def test_a_reservation_larger_than_the_whole_budget_is_a_wiring_error() -> None:
    async def scenario() -> None:
        gate = UploadByteGate(max_bytes=100, wait_seconds=1)
        async with gate.reserve(101):
            raise AssertionError("never admitted")

    with pytest.raises(ValueError, match="budget"):
        asyncio.run(scenario())


@pytest.mark.parametrize(("max_bytes", "wait_seconds"), [(0, 1.0), (100, -1.0)])
def test_a_gate_needs_a_positive_budget_and_a_non_negative_wait(
    max_bytes: int, wait_seconds: float
) -> None:
    with pytest.raises(ValueError):
        UploadByteGate(max_bytes=max_bytes, wait_seconds=wait_seconds)
