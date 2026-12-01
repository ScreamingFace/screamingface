"""The dispatch byte budget: resolved reference calls never hold more bytes than it (OME-1970).

FEATURE: Case files by blob reference (OME-1970, PR 6). A reference call becomes a provider
request of up to 30,000,000 bytes only inside its upstream slot, and prod gives OpenRouter 50
slots per pod, so the slots alone do not bound the gateway's memory. Each resolved call holds its
resolved size in one gateway-wide budget for as long as it dispatches.

STORY: as the gateway operator, fifty Fusion members calling at once on an 18,346,668-byte PDF
cannot push a 512 Mi pod over its limit; the calls that do not fit wait their turn and answer.
INVARIANT: the bytes held never pass the budget; waiting is first come, first served, so a
30,000,000-byte call is never starved by a stream of small ones; every hold comes back on
success, on error and on cancellation, whether it was waiting, just granted or holding.
"""

from __future__ import annotations

import asyncio

import pytest

from aigateway.core.dispatch_budget import DispatchByteBudget

# The PR's worked example: GDP.pdf resolved (18,346,668 bytes of base64 in one request) and a call
# at the resolved-size cap, in a 60,000,000-byte budget.
PDF_CALL: int = 18_346_668
CAP_CALL: int = 30_000_000
BUDGET: int = 60_000_000


async def _until_waiting(budget: DispatchByteBudget, count: int) -> None:
    """Let the loop run until ``count`` calls are queued in ``budget``."""
    for _ in range(1_000):
        if budget.waiting == count:
            return
        await asyncio.sleep(0)
    raise AssertionError(f"expected {count} waiting calls, found {budget.waiting}")


def test_a_hold_that_fits_is_taken_and_given_back() -> None:
    async def scenario() -> tuple[int, int]:
        budget = DispatchByteBudget(max_bytes=BUDGET)
        async with budget.hold(PDF_CALL):
            during: int = budget.held_bytes
        return during, budget.held_bytes

    assert asyncio.run(scenario()) == (PDF_CALL, 0)


def test_two_calls_whose_sum_is_over_the_budget_never_hold_bytes_at_once() -> None:
    # WHY: 30,000,000 + 30,000,001 is over 60,000,000; the second waits for the first to finish.
    async def scenario() -> tuple[list[str], int]:
        budget = DispatchByteBudget(max_bytes=BUDGET)
        order: list[str] = []
        most_held: int = 0
        first_in = asyncio.Event()

        async def first() -> None:
            nonlocal most_held
            async with budget.hold(CAP_CALL):
                first_in.set()
                order.append("first in")
                await _until_waiting(budget, 1)
                most_held = max(most_held, budget.held_bytes)
                order.append("first out")

        async def second() -> None:
            nonlocal most_held
            await first_in.wait()
            async with budget.hold(CAP_CALL + 1):
                most_held = max(most_held, budget.held_bytes)
                order.append("second in")

        await asyncio.gather(first(), second())
        return order, most_held

    order, most_held = asyncio.run(scenario())
    assert order == ["first in", "first out", "second in"]
    assert most_held <= BUDGET


def test_calls_that_fit_together_hold_bytes_at_once() -> None:
    # 18,346,668 + 30,000,000 = 48,346,668 fits 60,000,000: no reason to wait.
    async def scenario() -> int:
        budget = DispatchByteBudget(max_bytes=BUDGET)
        async with budget.hold(PDF_CALL), budget.hold(CAP_CALL):
            return budget.held_bytes

    assert asyncio.run(scenario()) == PDF_CALL + CAP_CALL


def test_waiting_is_first_come_first_served_so_a_big_call_is_not_starved() -> None:
    # WHY: with 48,346,668 held, a 30,000,000-byte call waits. An 8,000,000-byte call arriving
    # after it would fit (56,346,668), but must queue behind it: otherwise a steady stream of
    # small calls could keep the big one waiting until its queue budget runs out.
    async def scenario() -> list[str]:
        budget = DispatchByteBudget(max_bytes=BUDGET)
        order: list[str] = []
        release = asyncio.Event()

        async def holder(nbytes: int, name: str) -> None:
            async with budget.hold(nbytes):
                order.append(name)
                await release.wait()

        async def caller(nbytes: int, name: str) -> None:
            async with budget.hold(nbytes):
                order.append(name)

        held = [
            asyncio.create_task(holder(PDF_CALL, "pdf a")),
            asyncio.create_task(holder(CAP_CALL, "cap a")),
        ]
        await asyncio.sleep(0)
        big = asyncio.create_task(caller(CAP_CALL, "cap b"))
        await _until_waiting(budget, 1)
        small = asyncio.create_task(caller(8_000_000, "small"))
        await _until_waiting(budget, 2)
        assert order == ["pdf a", "cap a"], "the small call did not jump the queue"
        release.set()
        await asyncio.gather(*held, big, small)
        return order

    assert asyncio.run(scenario()) == ["pdf a", "cap a", "cap b", "small"]


def test_a_cancelled_waiter_gives_nothing_back_and_lets_the_next_one_in() -> None:
    # WHY: the head of the queue blocks everyone behind it. If it leaves (the Engine gave up, the
    # client disconnected) and the next one fits, the next one must go now, not at the next release.
    async def scenario() -> tuple[int, int, int]:
        budget = DispatchByteBudget(max_bytes=BUDGET)
        release = asyncio.Event()
        small_in = asyncio.Event()

        async def holder() -> None:
            async with budget.hold(CAP_CALL + PDF_CALL):
                await release.wait()

        async def caller(nbytes: int, entered: asyncio.Event | None) -> None:
            async with budget.hold(nbytes):
                if entered is not None:
                    entered.set()
                await release.wait()

        held = asyncio.create_task(holder())
        await asyncio.sleep(0)
        big = asyncio.create_task(caller(CAP_CALL, None))
        await _until_waiting(budget, 1)
        small = asyncio.create_task(caller(8_000_000, small_in))
        await _until_waiting(budget, 2)
        big.cancel()
        await asyncio.wait_for(small_in.wait(), timeout=1)
        during: int = budget.held_bytes
        waiting: int = budget.waiting
        release.set()
        await asyncio.gather(held, small)
        with pytest.raises(asyncio.CancelledError):
            await big
        return during, waiting, budget.held_bytes

    assert asyncio.run(scenario()) == (CAP_CALL + PDF_CALL + 8_000_000, 0, 0)


def test_a_call_cancelled_just_after_its_bytes_were_granted_gives_them_back() -> None:
    # WHY: a release grants the head's bytes before the head's task runs again. A cancellation in
    # that gap (a client disconnect) must still give them back, or the budget shrinks for good.
    async def scenario() -> tuple[int, int]:
        budget = DispatchByteBudget(max_bytes=BUDGET)
        entered: list[str] = []

        async def waiter() -> None:
            async with budget.hold(CAP_CALL):
                entered.append("in")

        async with budget.hold(BUDGET):
            task = asyncio.create_task(waiter())
            await _until_waiting(budget, 1)
        # The release above granted the waiter its bytes; it has not run since.
        granted: int = budget.held_bytes
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert entered == []
        return granted, budget.held_bytes

    assert asyncio.run(scenario()) == (CAP_CALL, 0)


def test_bytes_come_back_when_the_call_fails_or_is_cancelled_while_holding() -> None:
    async def scenario() -> tuple[int, int]:
        budget = DispatchByteBudget(max_bytes=BUDGET)
        with pytest.raises(RuntimeError):
            async with budget.hold(CAP_CALL):
                raise RuntimeError("the provider failed")
        after_error: int = budget.held_bytes

        holding = asyncio.Event()

        async def call() -> None:
            async with budget.hold(CAP_CALL):
                holding.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(call())
        await asyncio.wait_for(holding.wait(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return after_error, budget.held_bytes

    assert asyncio.run(scenario()) == (0, 0)


def test_a_wait_past_its_timeout_raises_and_holds_nothing() -> None:
    async def scenario() -> tuple[int, int]:
        budget = DispatchByteBudget(max_bytes=BUDGET)
        async with budget.hold(BUDGET):
            with pytest.raises(TimeoutError):
                # The caller owns the deadline (admission's one asyncio.timeout).
                async with asyncio.timeout(0.01):
                    async with budget.hold(PDF_CALL):
                        pass
            during: int = budget.held_bytes
        return during, budget.waiting

    assert asyncio.run(scenario()) == (BUDGET, 0)


def test_a_hold_larger_than_the_whole_budget_is_refused_at_once() -> None:
    # WHY: it could never fit, so waiting would only end at the queue budget. The chat route
    # refuses it with 413 before this point; this is the budget's own backstop.
    async def scenario() -> None:
        budget = DispatchByteBudget(max_bytes=BUDGET)
        async with budget.hold(BUDGET):
            pass
        with pytest.raises(ValueError, match="cannot fit"):
            # The timeout only stops a broken budget from waiting forever; it is never reached.
            async with asyncio.timeout(1):
                async with budget.hold(BUDGET + 1):
                    pass

    asyncio.run(scenario())


@pytest.mark.parametrize("max_bytes", [0, -1])
def test_a_budget_must_be_positive(max_bytes: int) -> None:
    with pytest.raises(ValueError, match="positive"):
        DispatchByteBudget(max_bytes=max_bytes)
