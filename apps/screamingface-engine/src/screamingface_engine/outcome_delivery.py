"""One Candidate outcome handed to the App's writer, and what the writer may do with it.

FEATURE: first-class Runs (OME-1785), E5 P1 spec R4. LAYERING: a shared leaf, standard library only.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from screamingface_engine.candidate_outcomes import CandidateOutcome


@dataclass(frozen=True, slots=True)
class OutcomeDelivery:
    """One outcome handed to the writer. INVARIANT (spec R4): the writer calls `ack` only after
    its commit; an outcome never acked is delivered again."""

    topic: str
    outcome: CandidateOutcome
    _ack: Callable[[], Awaitable[None]] = field(repr=False, compare=False)
    key: str = field(default="", compare=False)
    """Names the outcome on its stream, the same in each delivery of it. Empty: not known."""
    _extend: Callable[[], Awaitable[None]] | None = field(default=None, repr=False, compare=False)
    _release: Callable[[], None] | None = field(default=None, repr=False, compare=False)

    async def ack(self) -> None:
        await self._ack()

    async def extend(self) -> None:
        """The writer still holds it: do not deliver it again for one more `ack_wait`. One that is
        lost costs a second delivery, never a second write that counts."""
        if self._extend is not None:
            await self._extend()

    def release(self) -> None:
        """The writer gave it up without an ack: it no longer counts as held, and is delivered
        again once its `ack_wait` ends."""
        if self._release is not None:
            self._release()


__all__ = ["OutcomeDelivery"]
