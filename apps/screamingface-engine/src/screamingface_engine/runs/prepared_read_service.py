"""The App's answer to a run's prepared input request (C14, Unit 6).

FEATURE: Unit 6 prepared Router inputs. A run asks on `subjects.PREPARED_INPUT_READ_SUBJECT` with
the grant its worker's claim got (`prepared_input_wire`). This service names the run's sources
and asks the claim fence (`ClaimAuthority`), which verifies the grant and rechecks the slot's
claim, hold, generation and revocation in the same transaction that reads.

INVARIANT: a malformed request or source reaches no store step.
INVARIANT: bytes larger than one answer are refused, never cut: one reply per group, measured
against the connection's negotiated payload limit.
INVARIANT: a store that cannot answer is an outage, never a guess.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Protocol
from uuid import UUID

from screamingface_engine import prepared_input_wire as wire
from screamingface_engine.runs.db import UNAVAILABLE_ERRORS
from screamingface_engine.runs.prepared_authority_rules import Refusal, Released
from screamingface_engine.world.router_prepared_input import SourceBinding

# WHY these and no wider: a programming error must surface, not read as a store that is down.
_OUTAGES: Final = (TimeoutError, *UNAVAILABLE_ERRORS)


class ReadAuthority(Protocol):
    async def authorize(
        self, token: str, refs: Sequence[SourceBinding]
    ) -> tuple[UUID, ...] | Refusal: ...

    async def read(
        self, token: str, generation_id: UUID, refs: Sequence[SourceBinding]
    ) -> Released | Refusal: ...


@dataclass(frozen=True, slots=True)
class ReadAnswer:
    """One answer: ``ok`` with its body, or one of `prepared_input_wire.REFUSALS` with none.

    ``leave_by``: for read bytes, the App's monotonic instant past which none of them may leave
    (`Released.leave_by`); None for an answer that releases no input bytes.

    Raises:
        ValueError: any other status, or a refusal with a body or an instant.
    """

    status: str
    body: bytes = b""
    leave_by: float | None = None

    def __post_init__(self) -> None:
        refused = self.status in wire.REFUSALS and not self.body and self.leave_by is None
        if not (self.status == wire.OK or refused):
            raise ValueError("an answer has one known status, and a body only when ok")


_UNAVAILABLE: Final = ReadAnswer(Refusal.UNAVAILABLE.value)
_OUTAGE: Final = ReadAnswer("outage")


class ReadService:
    """Answers one request at a time; holds no state between requests."""

    def __init__(self, authority: ReadAuthority) -> None:
        self._authority = authority

    async def answer(self, body: bytes, room: int) -> ReadAnswer:
        """The answer to request ``body``, whose body is at most ``room`` bytes."""
        request = wire.decode_request(body)
        sources = None if request is None else _sources(request.refs)
        if request is None or sources is None:
            return _UNAVAILABLE
        try:
            answer = await self._answer(request, sources)
        except _OUTAGES:
            return _OUTAGE
        return answer if len(answer.body) <= room else _UNAVAILABLE

    async def _answer(
        self, request: wire.ReadRequest, sources: tuple[SourceBinding, ...]
    ) -> ReadAnswer:
        if request.generation is None:
            generations = await self._authority.authorize(request.grant, sources)
            if isinstance(generations, Refusal):
                return ReadAnswer(generations.value)
            return ReadAnswer(wire.OK, wire.encode_generations(generations))
        data = await self._authority.read(request.grant, request.generation, sources)
        return _read_answer(data)


def _read_answer(data: Released | Refusal) -> ReadAnswer:
    """A read's answer: its refusal, or its bytes with the instant they must leave by."""
    if isinstance(data, Refusal):
        return ReadAnswer(data.value)
    return ReadAnswer(wire.OK, data, data.leave_by)


def _sources(refs: Sequence[wire.Ref]) -> tuple[SourceBinding, ...] | None:
    """``refs`` as the world's validated sources, or None when any is not one."""
    sources: list[SourceBinding] = []
    for binding, kind, digest in refs:
        if kind not in ("definition", "question"):
            return None
        try:
            sources.append(SourceBinding(binding, kind, digest))
        except ValueError:
            return None
    return tuple(sources)


__all__ = ["ReadAnswer", "ReadAuthority", "ReadService"]
