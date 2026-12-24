"""The worker's begin for a prepared start, and what it does before any child exists.

FEATURE: Unit 6 prepared Router inputs (C14). A worker that confirmed its claim of a prepared run
signs a begin for the inbox it listens on, and asks the App for the run's grant. What it then does
follows the answer:

    grant                     spawn, the grant in the child's RUN_SPEC
    superseded                ack the copy away; no proposal
    terminal                  ack once the terminal frame is on the stream; never a cancel
    released                  propose failed(worker_lost); no spawn
    expired                   propose failed(queue_expired), or worker_lost when redelivered
    anything else, no proof   release the claim; no spawn, no proposal, no ack

INVARIANT: no answer within the budget, and any broker error, is an outage.
INVARIANT: the begin is signed for the very inbox the worker subscribed, and that inbox is let go.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from nats.aio.client import NO_RESPONDERS_STATUS
from nats.errors import ConnectionClosedError
from nats.js.api import Header

from screamingface_engine.prepared_begin import (
    BEGIN_REFUSALS,
    BeginAnswer,
    BeginKey,
    ClaimProof,
    decode_begin,
    encode_answer,
    verify_begin,
)
from screamingface_engine.subjects import PREPARED_INPUT_BEGIN_SUBJECT
from screamingface_engine.worker.prepared_start import (
    PreparedBegin,
    Step,
    begin_step,
    pre_spawn,
)

TOPIC = "c" * 64
PROOF = ClaimProof(TOPIC, "runner-0:1", 7, BeginKey())


class _Sub:
    def __init__(self) -> None:
        self.inbox: asyncio.Queue[bytes] = asyncio.Queue()
        self.unsubscribed = False

    async def next_msg(self, timeout: float | None = None) -> Any:
        data = await asyncio.wait_for(self.inbox.get(), timeout)
        return type("Msg", (), {"data": data})()

    async def unsubscribe(self) -> None:
        self.unsubscribed = True


class _Core:
    """A core connection whose App answers ``answer`` (or nothing) on the begin's reply inbox."""

    def __init__(self, answer: bytes | None = None, *, fail: Exception | None = None) -> None:
        self._answer, self._fail = answer, fail
        self.subs: dict[str, _Sub] = {}
        self.sent: list[tuple[str, bytes, str]] = []

    def new_inbox(self) -> str:
        return f"_INBOX.test.{len(self.subs)}"

    async def subscribe(self, subject: str, *, max_msgs: int = 0) -> _Sub:
        assert max_msgs == 1
        self.subs[subject] = _Sub()
        return self.subs[subject]

    async def publish(self, subject: str, payload: bytes = b"", reply: str = "") -> None:
        if self._fail is not None:
            raise self._fail
        self.sent.append((subject, payload, reply))
        if self._answer is not None:
            self.subs[reply].inbox.put_nowait(self._answer)


@pytest.mark.asyncio
async def test_the_begin_is_signed_for_the_inbox_it_listens_on() -> None:
    core = _Core(encode_answer(BeginAnswer(grant="v1.grant.mac")))

    answer = await PreparedBegin(core, budget_s=1.0).begin(PROOF)

    assert answer == BeginAnswer(grant="v1.grant.mac")
    [(subject, body, reply)] = core.sent
    assert subject == PREPARED_INPUT_BEGIN_SUBJECT
    assert list(core.subs) == [reply]
    decoded = decode_begin(body)
    assert decoded is not None
    request, signature = decoded
    assert (request.topic, request.worker, request.revision) == (TOPIC, "runner-0:1", 7)
    assert verify_begin(PROOF.key.public, request, reply, signature)
    assert core.subs[reply].unsubscribed


@pytest.mark.asyncio
async def test_no_answer_within_the_budget_is_an_outage() -> None:
    core = _Core()

    async with asyncio.timeout(5):
        answer = await PreparedBegin(core, budget_s=0.05).begin(PROOF)

    assert answer == BeginAnswer(refusal="outage")
    assert all(sub.unsubscribed for sub in core.subs.values())


@pytest.mark.asyncio
async def test_a_broker_error_is_an_outage() -> None:
    answer = await PreparedBegin(_Core(fail=ConnectionClosedError()), budget_s=1.0).begin(PROOF)

    assert answer == BeginAnswer(refusal="outage")


@pytest.mark.asyncio
async def test_an_answer_that_is_not_one_is_unavailable() -> None:
    answer = await PreparedBegin(_Core(b"garbage"), budget_s=1.0).begin(PROOF)

    assert answer == BeginAnswer(refusal="unavailable")


_NO_RESPONDERS = {Header.STATUS.value: NO_RESPONDERS_STATUS}


class _EmptySub(_Sub):
    """The begin's inbox answered with an empty body and ``headers``, as the server delivers a
    message: a real one always carries its headers, None when it has none."""

    def __init__(self, headers: dict[str, str] | None) -> None:
        super().__init__()
        self._headers = headers

    async def next_msg(self, timeout: float | None = None) -> Any:
        return SimpleNamespace(data=b"", headers=self._headers)


class _EmptyAnswer(_Core):
    def __init__(self, headers: dict[str, str] | None) -> None:
        super().__init__()
        self._headers = headers

    async def subscribe(self, subject: str, *, max_msgs: int = 0) -> _Sub:
        self.subs[subject] = _EmptySub(self._headers)
        return self.subs[subject]


@pytest.mark.asyncio
async def test_no_app_to_answer_is_an_outage_and_not_a_refusal() -> None:
    """WHY: with no App subscribed, the server answers the inbox itself. Nobody refused this
    begin; nobody heard it. The worker releases the claim; the copy is redelivered."""
    core = _EmptyAnswer(_NO_RESPONDERS)

    answer = await PreparedBegin(core, budget_s=1.0).begin(PROOF)

    assert answer == BeginAnswer(refusal="outage")
    assert len(core.sent) == 1 and all(sub.unsubscribed for sub in core.subs.values())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "headers",
    [None, {Header.STATUS.value: "408"}],
    ids=["no-headers", "another-status"],
)
async def test_any_other_empty_answer_is_unavailable(headers: dict[str, str] | None) -> None:
    """Only the server's own no-responders status reads as an outage; nothing else empty does."""
    core = _EmptyAnswer(headers)

    assert await PreparedBegin(core, budget_s=1.0).begin(PROOF) == BeginAnswer(
        refusal="unavailable"
    )


@pytest.mark.parametrize(
    ("answer", "redelivered", "step"),
    [
        (BeginAnswer(grant="g"), False, Step.SPAWN),
        (BeginAnswer(refusal="superseded"), True, Step.ACK),
        (BeginAnswer(refusal="terminal"), False, Step.TERMINAL),
        (BeginAnswer(refusal="released"), True, Step.LOST),
        (BeginAnswer(refusal="expired"), False, Step.EXPIRED),
        (BeginAnswer(refusal="expired"), True, Step.LOST),
        (BeginAnswer(refusal="outage"), False, Step.RELEASE),
        (BeginAnswer(refusal="unavailable"), True, Step.RELEASE),
        (BeginAnswer(refusal="revoked"), False, Step.RELEASE),
        (None, False, Step.RELEASE),
    ],
)
def test_the_step_before_any_child(
    answer: BeginAnswer | None, redelivered: bool, step: Step
) -> None:
    assert pre_spawn(answer, redelivered=redelivered) is step


def test_every_refusal_has_a_step_and_only_a_grant_spawns() -> None:
    steps = {pre_spawn(BeginAnswer(refusal=r), redelivered=False) for r in BEGIN_REFUSALS}

    assert Step.SPAWN not in steps


class _Starts:
    def __init__(self, answer: BeginAnswer) -> None:
        self._answer = answer
        self.proofs: list[ClaimProof] = []

    async def begin(self, proof: ClaimProof) -> BeginAnswer:
        self.proofs.append(proof)
        return self._answer


@pytest.mark.asyncio
async def test_a_grant_is_handed_on_with_the_spawn() -> None:
    starts = _Starts(BeginAnswer(grant="v1.grant.mac"))

    assert await begin_step(starts, PROOF, redelivered=False) == (Step.SPAWN, "v1.grant.mac")
    assert starts.proofs == [PROOF]


@pytest.mark.asyncio
async def test_a_refusal_hands_on_no_grant() -> None:
    starts = _Starts(BeginAnswer(refusal="released"))

    assert await begin_step(starts, PROOF, redelivered=False) == (Step.LOST, None)


@pytest.mark.asyncio
async def test_no_confirmed_claim_asks_nothing_and_releases() -> None:
    starts = _Starts(BeginAnswer(grant="v1.grant.mac"))

    assert await begin_step(starts, None, redelivered=False) == (Step.RELEASE, None)
    assert starts.proofs == []


@pytest.mark.asyncio
async def test_a_worker_that_cannot_ask_releases() -> None:
    assert await begin_step(None, PROOF, redelivered=True) == (Step.RELEASE, None)
