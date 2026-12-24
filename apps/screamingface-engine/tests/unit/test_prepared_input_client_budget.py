"""A run hands its read's bytes on only strictly within their budget (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. The App sends an ``ok`` read with its budget: the whole
milliseconds its bytes may still be used for, measured right before it sends them. The run counts
that budget from before it asked, caps it at its own request timeout, and checks it when the
bytes are handed on, not when they are received.
INVARIANT: an ``ok`` read with no budget, or one that is not canonical ASCII digits of at least
one millisecond, is refused: None, never bytes.
INVARIANT: bytes handed on at or past their deadline are refused (strict ``<``), whether the
answer was late in transit or the run resumed late after it arrived.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

import pytest
from test_prepared_input_client import GRANT, ROUTER_1, _bound, _Core, _Reply

from screamingface_engine.prepared_input_wire import BUDGET_HEADER, STATUS_HEADER
from screamingface_engine.runner.prepared_input_client import PreparedInputClient

pytestmark = pytest.mark.asyncio

DATA = b'{"policy":"router-policy"}'
# WHY 50 ms against 120 ms late: wide enough that no scheduler jitter can make either side pass.
BUDGET_MS = "50"
LATE_S = 0.12
T0 = 100.0


def _within(budget: str, data: bytes = DATA) -> _Reply:
    return _Reply(data, {STATUS_HEADER: "ok", BUDGET_HEADER: budget})


@dataclass
class _Late(_Core):
    """A core whose answer reaches the run ``late_s`` after it asked: late in transit, or
    received at once while the run's loop is busy for ``late_s`` before the run resumes."""

    late_s: float = 0.0
    busy: bool = False

    async def request(self, subject: str, payload: bytes = b"", timeout: float = 0.5) -> _Reply:
        reply = await super().request(subject, payload, timeout)
        if not self.busy:
            await asyncio.sleep(self.late_s)
            return reply
        loop = asyncio.get_running_loop()
        arrived: asyncio.Future[_Reply] = loop.create_future()
        loop.call_soon(arrived.set_result, reply)
        # WHY a blocking callback after it: the run's wake-up is queued behind it, so the answer
        # is received in time and handed on only once the loop is free again.
        loop.call_soon(time.sleep, self.late_s)
        return await arrived


async def test_bytes_within_their_budget_are_handed_on() -> None:
    core = _Core([_within("60000")])

    assert await PreparedInputClient(core, GRANT).read_verified(_bound(ROUTER_1)) == DATA


async def test_an_ok_read_with_no_budget_is_none() -> None:
    core = _Core([_Reply(DATA, {STATUS_HEADER: "ok"})])

    assert await PreparedInputClient(core, GRANT).read_verified(_bound(ROUTER_1)) is None


@pytest.mark.parametrize(
    "budget",
    ["", "0", "00", "01", "-1", "+1", " 1", "1 ", "1.5", "1e3", "0x10", "\uff11", "1" * 11],
    ids=[
        "empty",
        "zero",
        "zeros",
        "leading-zero",
        "negative",
        "signed",
        "leading-space",
        "trailing-space",
        "fraction",
        "exponent",
        "hex",
        "non-ascii-digit",
        "too-long",
    ],
)
async def test_an_ok_read_whose_budget_is_not_whole_milliseconds_is_none(budget: str) -> None:
    core = _Core([_within(budget)])

    assert await PreparedInputClient(core, GRANT).read_verified(_bound(ROUTER_1)) is None


@pytest.mark.parametrize("busy", [False, True], ids=["late-in-transit", "resumed-late"])
async def test_bytes_handed_on_past_their_budget_are_none(busy: bool) -> None:
    core = _Late([_within(BUDGET_MS)], late_s=LATE_S, busy=busy)

    assert await PreparedInputClient(core, GRANT).read_verified(_bound(ROUTER_1)) is None


class _Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> float:
        return self.now


@dataclass
class _Ticking(_Core):
    """A core whose answer is handed on at ``then`` on ``clock``, which read ``T0`` before."""

    clock: _Clock = field(default_factory=_Clock)
    then: float = T0

    async def request(self, subject: str, payload: bytes = b"", timeout: float = 0.5) -> _Reply:
        reply = await super().request(subject, payload, timeout)
        self.clock.now = self.then
        return reply


@pytest.mark.parametrize(
    ("budget", "timeout_s", "then", "handed"),
    [
        pytest.param("50", 10.0, T0 + 0.049, True, id="just-before-the-budget"),
        pytest.param("50", 10.0, T0 + 0.05, False, id="at-the-budget"),
        pytest.param("60000", 2.5, T0 + 2.49, True, id="just-before-the-timeout"),
        pytest.param("60000", 2.5, T0 + 2.5, False, id="at-the-timeout-cap"),
    ],
)
async def test_bytes_are_handed_on_strictly_before_the_earlier_of_budget_and_timeout(
    budget: str, timeout_s: float, then: float, handed: bool
) -> None:
    core = _Ticking([_within(budget)], then=then)
    client = PreparedInputClient(core, GRANT, timeout_s=timeout_s, clock=core.clock)

    data = await client.read_verified(_bound(ROUTER_1))

    assert data == (DATA if handed else None)
