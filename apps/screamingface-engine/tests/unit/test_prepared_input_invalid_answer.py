"""Corrupt held bytes over the read channel: the App answers ``invalid``; the run fails (C14).

FEATURE: Unit 6 prepared Router inputs. STORY: as a researcher whose prepared definition or
question was corrupted in storage, my run fails with ``router_input_invalid`` (permanent), not
with the ``router_input_unavailable`` a missing, denied or expired input gets.

INVARIANT: ``invalid`` is one known answer with no body; the run's client raises
`PreparedInputInvalid` for it, from an authorize and from a read alike.
INVARIANT: a question read presents it as a permanent ``router_input_invalid`` failure document;
a definition read raises it to the executor unchanged.
INVARIANT: every other refusal keeps its own meaning: a read refused for any other reason is
still None (unavailable), and the App's ``outage`` is still an outage.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from uuid import UUID

import pytest

from screamingface_engine import prepared_input_wire as wire
from screamingface_engine.runner.prepared_input_client import PreparedInputClient
from screamingface_engine.runs.prepared_authority_rules import Refusal, Released
from screamingface_engine.runs.prepared_read_service import ReadAnswer, ReadService
from screamingface_engine.world.router_prepared_input import (
    INPUT_INVALID,
    BoundSource,
    PreparedInputInvalid,
    PreparedInputOutage,
    SourceBinding,
    resolve_authorized_definitions,
)
from screamingface_engine.world.router_question import read_question

pytestmark = pytest.mark.asyncio

GRANT = "v1.grant-body.grant-mac"
GENERATION = UUID("6f1c2f0e-8a8b-4c3d-9e2f-0a1b2c3d4e5f")
DIGEST = "c" * 64
QUESTION_SOURCE = SourceBinding("question", "question", DIGEST)
ROOM = 1024


@dataclass
class _Reply:
    data: bytes
    headers: Mapping[str, str] | None


class _Authority:
    """The claim fence as the read service sees it: grants the generation, refuses the read."""

    def __init__(self, read: Released | Refusal) -> None:
        self._read = read

    async def authorize(
        self, token: str, refs: Sequence[SourceBinding]
    ) -> tuple[UUID, ...] | Refusal:
        return tuple(GENERATION for _ in refs)

    async def read(
        self, token: str, generation_id: UUID, refs: Sequence[SourceBinding]
    ) -> Released | Refusal:
        return self._read


@dataclass
class _Channel:
    """The read channel in one process: each request is the App's `ReadService` answer, with its
    status in the header the App's responder writes it to."""

    service: ReadService
    asked: list[bytes] = field(default_factory=list[bytes])

    async def request(self, subject: str, payload: bytes = b"", timeout: float = 0.5) -> _Reply:
        self.asked.append(payload)
        answer = await self.service.answer(payload, ROOM)
        headers = {wire.STATUS_HEADER: answer.status}
        if answer.status == wire.OK:
            headers[wire.BUDGET_HEADER] = "5000"
        return _Reply(answer.body, headers)


@dataclass
class _Scripted:
    """A channel that answers each request with the next status."""

    statuses: list[str]

    async def request(self, subject: str, payload: bytes = b"", timeout: float = 0.5) -> _Reply:
        status = self.statuses.pop(0)
        body = wire.encode_generations([GENERATION]) if status == wire.OK else b""
        return _Reply(body, {wire.STATUS_HEADER: status})


def _bound(source: SourceBinding) -> tuple[BoundSource, ...]:
    return (BoundSource(source, str(GENERATION), GENERATION),)


def _op(body: bytes) -> str:
    request = wire.decode_request(body)
    assert request is not None
    return request.op


async def test_the_read_service_answers_invalid_with_no_body() -> None:
    service = ReadService(_Authority(Refusal.INVALID))

    answer = await service.answer(
        wire.encode_read(GRANT, GENERATION, (("question", "question", DIGEST),)), ROOM
    )

    assert answer == ReadAnswer("invalid")
    assert answer.body == b""
    assert answer.leave_by is None


async def test_an_invalid_answer_carries_no_body() -> None:
    assert ReadAnswer("invalid").status == "invalid"
    with pytest.raises(ValueError, match="one known status"):
        ReadAnswer("invalid", b"corrupt bytes")


async def test_an_invalid_read_raises_invalid_at_the_run() -> None:
    client = PreparedInputClient(_Scripted(["invalid"]), GRANT)

    with pytest.raises(PreparedInputInvalid) as raised:
        await client.read_verified(_bound(QUESTION_SOURCE))

    assert (raised.value.code, raised.value.permanent) == (INPUT_INVALID, True)


async def test_an_invalid_authorize_raises_invalid_at_the_run() -> None:
    client = PreparedInputClient(_Scripted(["invalid"]), GRANT)

    with pytest.raises(PreparedInputInvalid):
        await client.authorize((QUESTION_SOURCE,))


@pytest.mark.parametrize(
    "status", ["superseded", "terminal", "expired", "revoked", "unavailable", "released"]
)
async def test_every_other_refused_read_is_still_none(status: str) -> None:
    client = PreparedInputClient(_Scripted([status]), GRANT)

    assert await client.read_verified(_bound(QUESTION_SOURCE)) is None


async def test_the_apps_outage_is_still_an_outage() -> None:
    client = PreparedInputClient(_Scripted(["outage"]), GRANT)

    with pytest.raises(PreparedInputOutage):
        await client.read_verified(_bound(QUESTION_SOURCE))


async def test_a_corrupt_question_fails_the_run_invalid_and_permanent() -> None:
    channel = _Channel(ReadService(_Authority(Refusal.INVALID)))

    document = await read_question(PreparedInputClient(channel, GRANT), DIGEST)

    assert json.loads(document) == {"failed": {"code": INPUT_INVALID, "permanent": True}}
    assert [_op(body) for body in channel.asked] == ["authorize", "read"]


async def test_a_corrupt_definition_raises_invalid_to_the_executor() -> None:
    channel = _Channel(ReadService(_Authority(Refusal.INVALID)))

    with pytest.raises(PreparedInputInvalid):
        await resolve_authorized_definitions(
            PreparedInputClient(channel, GRANT), {"router_1": "sha256:" + "d" * 64}
        )
