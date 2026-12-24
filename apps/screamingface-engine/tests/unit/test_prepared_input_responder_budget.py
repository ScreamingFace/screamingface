"""The App sends a read's bytes only with whole milliseconds left, and names them (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs (C14). A read's bytes carry the instant past which none of
them may leave the App; the responder reads its clock right before it hands the answer to the
connection.
INVARIANT: bytes with at least one whole millisecond left leave with that budget, floored, at most
`MAX_BUDGET_MS`.
INVARIANT: bytes with less left leave as ``expired`` with no body, and the suppression is logged
as `READ_SUPPRESSED`: zero bytes of them reach the wire.
INVARIANT: an answer that releases no input bytes (an authorize, a refusal) carries no budget.
"""

from __future__ import annotations

import logging

import pytest
from test_prepared_input_responder import _Rig

from screamingface_engine.adapters.prepared_input_nats import (
    READ_SUPPRESSED,
    PreparedInputResponder,
)
from screamingface_engine.prepared_input_wire import BUDGET_HEADER, MAX_BUDGET_MS, STATUS_HEADER
from screamingface_engine.subjects import PREPARED_INPUT_READ_SUBJECT

pytestmark = pytest.mark.asyncio

# WHY zero: the remaining time is then the instant itself, with no float rounding at the boundary.
NOW = 0.0


class _Leaving(_Rig):
    """The rig, its read answering ``status`` with bytes that must leave by ``leave_by``, on a
    clock that reads `NOW`."""

    def __init__(self, leave_by: float | None, status: str) -> None:
        super().__init__()

        async def read(body: bytes, room: int) -> tuple[str, bytes, float | None]:
            return status, b"bytes" if status == "ok" else b"", leave_by

        self.responder = PreparedInputResponder(
            "nats://unused",
            begin=self.handlers.begin,
            read=read,
            connect=self._connect,
            retry_delay_s=0.01,
            clock=lambda: NOW,
        )


async def _answer(leave_by: float | None, status: str = "ok") -> tuple[bytes, object]:
    async with _Leaving(leave_by, status) as rig:
        rig.conn.deliver(PREPARED_INPUT_READ_SUBJECT, b"read-body", "_INBOX.c.1")
        _, payload, headers = await rig.answer()
    return payload, headers


@pytest.mark.parametrize(
    ("left_s", "budget"),
    [
        pytest.param(12.3456, "12345", id="floored"),
        pytest.param(0.001, "1", id="one-millisecond"),
        pytest.param(0.0019, "1", id="under-two"),
        pytest.param(1e8, str(MAX_BUDGET_MS), id="at-most-the-maximum"),
    ],
)
async def test_bytes_with_a_millisecond_left_leave_with_their_whole_milliseconds(
    left_s: float, budget: str
) -> None:
    payload, headers = await _answer(NOW + left_s)

    assert (payload, headers) == (b"bytes", {STATUS_HEADER: "ok", BUDGET_HEADER: budget})


@pytest.mark.parametrize(
    "left_s",
    [0.0009, 0.0, -1.0],
    ids=["under-a-millisecond", "at-the-cutoff", "past-the-cutoff"],
)
async def test_bytes_with_no_whole_millisecond_left_leave_as_expired_with_no_body(
    left_s: float, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)

    payload, headers = await _answer(NOW + left_s)

    assert (payload, headers) == (b"", {STATUS_HEADER: "expired"})
    assert [r.getMessage().startswith(READ_SUPPRESSED) for r in caplog.records].count(True) == 1


@pytest.mark.parametrize("status", ["ok", "revoked"], ids=["authorize", "refusal"])
async def test_an_answer_that_releases_no_input_bytes_carries_no_budget(status: str) -> None:
    payload, headers = await _answer(None, status)

    assert headers == {STATUS_HEADER: status}
    assert payload == (b"bytes" if status == "ok" else b"")
