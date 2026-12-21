"""The worker's begin for a prepared start, and the step it takes before any child exists.

FEATURE: Unit 6 prepared Router inputs (C14). A worker that confirmed its claim of a prepared run
asks the App to bind that claim (`subjects.PREPARED_INPUT_BEGIN_SUBJECT`), signing the begin with
the claim's own key for the inbox it listens on (`prepared_begin`). The App answers the run's
grant, or why there is none, and the answer decides the step:

- grant: spawn the child, the grant in its RUN_SPEC and nowhere else;
- superseded: another claim has the run; ack the copy away, with no proposal;
- terminal: the run's outcome is committed. Ack once its terminal frame is on the stream; until
  then no spawn, no proposal and no ack: the App writes the frame from the committed outcome, and
  a redelivery acks. Never inferred as a cancel;
- released: another claim's run read its inputs; propose failed(worker_lost), never a second
  execution;
- expired: the inputs' read window passed; propose failed(queue_expired), or worker_lost for a
  redelivery;
- anything else, or no confirmed claim to prove: release the claim and leave the message for
  redelivery; no spawn, no proposal, no ack.

INVARIANT: only a grant spawns. There is no grantless fallback.
"""

from __future__ import annotations

import asyncio
from enum import StrEnum
from typing import Any, Final, Protocol

from nats.aio.client import NO_RESPONDERS_STATUS
from nats.errors import Error as NatsError
from nats.js.api import Header

from screamingface_engine.prepared_begin import (
    BeginAnswer,
    ClaimProof,
    decode_answer,
    encode_begin,
)
from screamingface_engine.subjects import PREPARED_INPUT_BEGIN_SUBJECT

_OUTAGE: Final = BeginAnswer(refusal="outage")
_UNAVAILABLE: Final = BeginAnswer(refusal="unavailable")

BEGIN_BUDGET_S: Final = 10.0
"""How long the deployed worker waits for the App's answer to a begin.

WHY twice the App's own 5 s: the App answers or refuses within its budget, and the rest covers the
round trip, so an answer given in time is never read as an outage. A begin runs before the run's
first heartbeat, well inside the queue's default 60 s acknowledgement wait.
"""


class Step(StrEnum):
    """What the worker does with a prepared start before any child exists."""

    SPAWN = "spawn"
    ACK = "ack"
    TERMINAL = "terminal"
    LOST = "lost"
    EXPIRED = "expired"
    RELEASE = "release"


_REFUSED: Final = {
    "superseded": Step.ACK,
    "terminal": Step.TERMINAL,
    "released": Step.LOST,
    "expired": Step.EXPIRED,
}


def pre_spawn(answer: BeginAnswer | None, *, redelivered: bool) -> Step:
    """The step for begin ``answer``; None when there was no confirmed claim to begin with."""
    if answer is not None and answer.grant is not None:
        return Step.SPAWN
    step = Step.RELEASE if answer is None else _REFUSED.get(answer.refusal or "", Step.RELEASE)
    # WHY: a redelivery may follow a run that started on a lost worker (OME-2085 spec C8).
    return Step.LOST if step is Step.EXPIRED and redelivered else step


class PreparedStarts(Protocol):
    """Where a worker asks the App for a prepared run's grant (`PreparedBegin`)."""

    async def begin(self, proof: ClaimProof) -> BeginAnswer: ...


async def begin_step(
    starts: PreparedStarts | None, proof: ClaimProof | None, *, redelivered: bool
) -> tuple[Step, str | None]:
    """The step for a prepared start, and its grant when the step is SPAWN.

    INVARIANT: no confirmed claim to prove, or no way to ask, is no grant: the claim is released
    and the message left for redelivery.
    """
    if starts is None or proof is None:
        return Step.RELEASE, None
    answer = await starts.begin(proof)
    step = pre_spawn(answer, redelivered=redelivered)
    return step, answer.grant if step is Step.SPAWN else None


class _Core(Protocol):
    """The slice of a core NATS client a begin needs."""

    def new_inbox(self) -> str: ...

    async def subscribe(self, subject: str, *, max_msgs: int = 0) -> Any: ...

    async def publish(self, subject: str, payload: bytes = b"", reply: str = "") -> None: ...


class PreparedBegin:
    """Asks the App for one claim's grant, bounded by ``budget_s``."""

    def __init__(self, nc: _Core, *, budget_s: float) -> None:
        self._nc = nc
        self._budget_s = budget_s

    async def begin(self, proof: ClaimProof) -> BeginAnswer:
        """The App's answer to ``proof``'s begin; an outage when there is none in time."""
        try:
            async with asyncio.timeout(self._budget_s):
                return await self._ask(proof)
        except (TimeoutError, NatsError):
            return _OUTAGE

    async def _ask(self, proof: ClaimProof) -> BeginAnswer:
        # WHY an inbox of our own and not `request`: the signature covers the answer's inbox,
        # so the worker must know it before it signs. A begin replayed onto another inbox fails.
        inbox = self._nc.new_inbox()
        sub = await self._nc.subscribe(inbox, max_msgs=1)
        try:
            request, signature = proof.begin(inbox)
            await self._nc.publish(
                PREPARED_INPUT_BEGIN_SUBJECT, encode_begin(request, signature), reply=inbox
            )
            msg = await sub.next_msg(timeout=None)
        finally:
            await _let_go(sub)
        # WHY: with no App subscribed, the server answers the inbox itself, with an empty body and
        # the no-responders status. Nobody refused this begin; nobody heard it.
        if not msg.data and (msg.headers or {}).get(Header.STATUS) == NO_RESPONDERS_STATUS:
            return _OUTAGE
        return decode_answer(msg.data) or _UNAVAILABLE


async def _let_go(sub: Any) -> None:
    # INVARIANT: a failed unsubscribe must not hide the begin's own answer or error; the inbox
    # dies with the connection anyway.
    try:
        await sub.unsubscribe()
    except NatsError:
        return


__all__ = ["BEGIN_BUDGET_S", "PreparedBegin", "PreparedStarts", "Step", "begin_step", "pre_spawn"]
