"""The App's answer to a run's prepared input request: one status, and the bytes only when whole.

FEATURE: Unit 6 prepared Router inputs (C14). The read service decodes a run's request, names its
sources, and asks the claim fence (`ClaimAuthority`), which rechecks the grant every time.
INVARIANT: a malformed request or source reaches no store step.
INVARIANT: bytes that do not fit one answer are refused, never cut.
INVARIANT: a store that cannot answer is an outage, never a guess.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID, uuid4

import pytest

from screamingface_engine import prepared_input_wire as wire
from screamingface_engine.runs.prepared_authority_rules import Refusal, Released
from screamingface_engine.runs.prepared_read_service import ReadAnswer, ReadService
from screamingface_engine.world.router_prepared_input import SourceBinding

ASYNC = pytest.mark.asyncio

GRANT = "v1.eyJhIjoxfQ.00ff"
REFS = (("question", "question", "a" * 64), ("router_1", "definition", "b" * 64))
SOURCES = (
    SourceBinding("question", "question", "a" * 64),
    SourceBinding("router_1", "definition", "b" * 64),
)
GENERATION = UUID("6f1c2f0e-8a8b-4c3d-9e2f-0a1b2c3d4e5f")
LEAVE_BY = 1234.5
DATA = Released(b"the question", LEAVE_BY)
ROOM = 1024


class _Authority:
    def __init__(
        self,
        *,
        generations: tuple[UUID, ...] | Refusal = (),
        data: Released | Refusal = DATA,
        raises: Exception | None = None,
    ) -> None:
        self.calls: list[tuple[str, object]] = []
        self._generations, self._data, self._raises = generations, data, raises

    async def authorize(
        self, token: str, refs: Sequence[SourceBinding]
    ) -> tuple[UUID, ...] | Refusal:
        self.calls.append(("authorize", (token, tuple(refs))))
        if self._raises is not None:
            raise self._raises
        return self._generations

    async def read(
        self, token: str, generation_id: UUID, refs: Sequence[SourceBinding]
    ) -> Released | Refusal:
        self.calls.append(("read", (token, generation_id, tuple(refs))))
        if self._raises is not None:
            raise self._raises
        return self._data


@ASYNC
async def test_an_authorize_answers_each_refs_generation() -> None:
    generations = (uuid4(), GENERATION)
    authority = _Authority(generations=generations)

    answer = await ReadService(authority).answer(wire.encode_authorize(GRANT, REFS), ROOM)

    assert answer == ReadAnswer(wire.OK, wire.encode_generations(generations))
    assert authority.calls == [("authorize", (GRANT, SOURCES))]


@ASYNC
async def test_a_read_answers_the_whole_bytes() -> None:
    authority = _Authority()

    answer = await ReadService(authority).answer(wire.encode_read(GRANT, GENERATION, REFS), ROOM)

    assert answer == ReadAnswer(wire.OK, DATA, LEAVE_BY)
    assert authority.calls == [("read", (GRANT, GENERATION, SOURCES))]


@pytest.mark.parametrize("refusal", list(Refusal))
@ASYNC
async def test_a_refusal_is_answered_as_it_is(refusal: Refusal) -> None:
    service = ReadService(_Authority(generations=refusal, data=refusal))

    for body in (wire.encode_authorize(GRANT, REFS), wire.encode_read(GRANT, GENERATION, REFS)):
        assert await service.answer(body, ROOM) == ReadAnswer(refusal.value)


@ASYNC
async def test_bytes_that_do_not_fit_one_answer_are_refused_not_cut() -> None:
    authority = _Authority(data=Released(b"x" * (ROOM + 1), LEAVE_BY))

    answer = await ReadService(authority).answer(wire.encode_read(GRANT, GENERATION, REFS), ROOM)

    assert answer == ReadAnswer("unavailable")


@ASYNC
async def test_bytes_that_fill_the_room_exactly_are_answered() -> None:
    authority = _Authority(data=Released(b"x" * ROOM, LEAVE_BY))

    answer = await ReadService(authority).answer(wire.encode_read(GRANT, GENERATION, REFS), ROOM)

    assert answer == ReadAnswer(wire.OK, b"x" * ROOM, LEAVE_BY)


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        wire.encode_authorize(GRANT, (("question", "definition", "a" * 64),)),
        wire.encode_authorize(GRANT, (("router_1", "definition", "A" * 64),)),
        wire.encode_authorize(GRANT, (("routerX", "definition", "b" * 64),)),
    ],
)
@ASYNC
async def test_a_malformed_request_or_source_reaches_no_store_step(body: bytes) -> None:
    authority = _Authority()

    assert await ReadService(authority).answer(body, ROOM) == ReadAnswer("unavailable")
    assert authority.calls == []


@pytest.mark.parametrize("error", [OSError("refused"), TimeoutError()])
@ASYNC
async def test_a_store_outage_is_an_outage(error: Exception) -> None:
    service = ReadService(_Authority(raises=error))

    for body in (wire.encode_authorize(GRANT, REFS), wire.encode_read(GRANT, GENERATION, REFS)):
        assert await service.answer(body, ROOM) == ReadAnswer("outage")


def test_an_answer_carries_one_known_status() -> None:
    with pytest.raises(ValueError, match="status"):
        ReadAnswer("maybe")
    with pytest.raises(ValueError, match="status"):
        ReadAnswer("revoked", b"bytes")


def test_a_refusal_names_no_instant_to_leave_by() -> None:
    """INVARIANT: only read bytes carry a cutoff; a refusal with one would be sent with a budget."""
    with pytest.raises(ValueError, match="status"):
        ReadAnswer("revoked", leave_by=LEAVE_BY)
