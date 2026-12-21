"""The App's answer to a prepared input begin: a grant for the claim's holder, and nobody else.

FEATURE: Unit 6 prepared Router inputs (C14). A worker that won a run's claim signs its begin with
the key whose public half its confirming write put in the claim record (`prepared_begin`). The
App reads that record, checks the begin names the claim as it stands and is signed by its key for
the inbox the begin arrived on, binds the claim in the store (`ClaimAuthority.begin`), reads the
record again, and only then confirms the grant.

INVARIANT: a begin that fails a check reaches no store step.
INVARIANT: a claim that changed between the two reads is never confirmed. A takeover that lands
after the second read is fenced by the store: the new holder's begin bumps the slot's epoch, and
the old grant then reads as superseded (`prepared_authority_rules.release_refusal`).
INVARIANT: a bucket or store that cannot answer is an outage, never a grant and never a fallback.
"""

from __future__ import annotations

import asyncio
from typing import Final, Protocol
from uuid import UUID

from screamingface_engine.prepared_begin import (
    BeginAnswer,
    BeginRequest,
    claim_id_for,
    decode_begin,
    verify_begin,
)
from screamingface_engine.runs.db import UNAVAILABLE_ERRORS
from screamingface_engine.runs.prepared_authority import Minted
from screamingface_engine.runs.prepared_authority_rules import Refusal
from screamingface_engine.topic_claims import Claim, TopicClaimsUnavailable

DEFAULT_BUDGET_S: Final = 5.0
_UNAVAILABLE: Final = BeginAnswer(refusal=Refusal.UNAVAILABLE.value)
_OUTAGE: Final = BeginAnswer(refusal="outage")
# WHY these and no wider: a programming error must surface, not read as a broker that is down.
_OUTAGES: Final = (TopicClaimsUnavailable, TimeoutError, *UNAVAILABLE_ERRORS)


class ClaimReader(Protocol):
    async def read(self, topic: str) -> Claim | None: ...


class BeginAuthority(Protocol):
    async def begin(self, topic: str, worker: str, claim_id: UUID) -> Minted | Refusal: ...

    async def confirm(self, minted: Minted) -> str | Refusal: ...


class BeginService:
    """Answers one begin at a time; holds no state between begins."""

    def __init__(
        self,
        claims: ClaimReader,
        authority: BeginAuthority,
        *,
        budget_s: float = DEFAULT_BUDGET_S,
    ) -> None:
        self._claims = claims
        self._authority = authority
        self._budget_s = budget_s

    async def answer(self, body: bytes, reply: str | None) -> BeginAnswer:
        """The grant for a begin ``body`` that arrived with answer inbox ``reply``."""
        decoded = decode_begin(body)
        if decoded is None or not reply or not _own_id(decoded[0]):
            return _UNAVAILABLE
        try:
            return await self._answer(*decoded, reply)
        except _OUTAGES:
            return _OUTAGE

    async def _answer(self, request: BeginRequest, signature: str, reply: str) -> BeginAnswer:
        claim = await self._verified(request, signature, reply)
        if claim is None:
            return _UNAVAILABLE
        minted = await self._authority.begin(request.topic, request.worker, request.claim_id)
        if isinstance(minted, Refusal):
            return BeginAnswer(refusal=minted.value)
        return await self._confirmed(request.topic, claim, minted)

    async def _verified(self, request: BeginRequest, signature: str, reply: str) -> Claim | None:
        """The claim as it stands, if ``request`` names it and its key signed it for ``reply``."""
        claim = await self._read(request.topic)
        if claim is None or not _holds(claim, request):
            return None
        return claim if verify_begin(claim.begin_key, request, reply, signature) else None

    async def _confirmed(self, topic: str, claim: Claim, minted: Minted) -> BeginAnswer:
        # WHY read again: a takeover between the first read and the store's bind must not be
        # confirmed. The minted row left behind is never readable: reads need an active grant.
        if await self._read(topic) != claim:
            return _UNAVAILABLE
        grant = await self._authority.confirm(minted)
        if isinstance(grant, Refusal):
            return BeginAnswer(refusal=grant.value)
        return BeginAnswer(grant=grant)

    async def _read(self, topic: str) -> Claim | None:
        # INVARIANT (R3): a bucket that never answers is bounded like one that refuses.
        async with asyncio.timeout(self._budget_s):
            return await self._claims.read(topic)


def _own_id(request: BeginRequest) -> bool:
    """Whether ``request`` carries its claim revision's own claim id."""
    return request.claim_id == claim_id_for(request.topic, request.worker, request.revision)


def _holds(claim: Claim, request: BeginRequest) -> bool:
    """Whether ``claim`` is ``request``'s worker's live, keyed claim at its revision."""
    return (
        claim.holder == request.worker
        and claim.revision == request.revision
        and not claim.finished
        and claim.begin_key is not None
    )


__all__ = ["DEFAULT_BUDGET_S", "BeginAuthority", "BeginService", "ClaimReader"]
