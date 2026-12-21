"""A prepared root GET's pending response, decided by its committed terminal kind (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. While a prepared GET's response is pending (a synchronous
wait, or a `Prefer: respond-async` start whose publish was confirmed), three sources wake it: the
run's frames, the commit signal of its admission from any App (`runs.prepared_signals`), and a
poll every `POLL_S` for a signal that was lost. None depends on an append. Each wake reads the
committed kind, one statement with no lock.

INVARIANT: the last read of the committed kind decides the response; a stop that commits after it
is not this response's. A committed ``stopped`` or ``failed`` read there is never a 202, nor one
read before a read that failed: a committed kind never changes.
INVARIANT: ``stopped`` answers at once; ``succeeded`` once its result frame is read; ``failed``
once a failed or timed-out terminal frame is read. At the end of the wait ``failed`` answers from
the commit, and anything else, a kind that could not be read included, is a 202.
INVARIANT (C14): confirmation uses the remaining synchronous wait: no read outlasts it, so a store
that does not answer in time is the 202 fallback, never a longer wait.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Final, Protocol
from uuid import UUID

from screamingface_engine.auth.problem import ProblemException
from screamingface_engine.rest.prepared_get import stopped_problem, unconfirmed_problem
from screamingface_engine.rest.runs_boundary import problem
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_stops import INTERNAL_ERROR, committed_frame
from screamingface_engine.runs.prepared_terminals import Kind, committed_kind_in
from url4.streaming.interfaces import EventConsumer
from url4.streaming.protocol import ResultEvent, TerminatedEvent

_logger = logging.getLogger(__name__)

POLL_S: Final = 1.0
"""How often a pending response reads its committed kind with no signal."""
FINAL_READ_S: Final = 0.25
"""The last part of a synchronous wait, kept for its final read (half of a shorter wait)."""
_FAILED_FRAMES: Final = frozenset({"failed", "timed_out"})


class Answer(Enum):
    """What a pending prepared GET answers."""

    STOPPED = "stopped"
    """``409 cancelled``."""
    RESULT = "result"
    """``200`` with the result frame."""
    FRAME = "frame"
    """The failed or timed-out terminal frame's own problem."""
    FAILED = "failed"
    """``502`` from the commit, with no frame."""
    ACCEPTED = "accepted"
    """``202``: a committed ``succeeded`` whose body travels on the stream."""
    UNSET = "unset"
    """No kind stands, or none could be read: ``202`` after a confirmed start, else
    ``503 start_unconfirmed``."""


@dataclass(frozen=True, slots=True)
class Pending:
    """A decided answer, with the frame it is built from, if any."""

    answer: Answer
    result: ResultEvent | None = None
    terminal: TerminatedEvent | None = None


@dataclass(slots=True)
class _Frames:
    result: ResultEvent | None = None
    terminal: TerminatedEvent | None = None


def ready(
    kind: Kind | None, result: ResultEvent | None, terminal: TerminatedEvent | None
) -> Pending | None:
    """The answer before the wait ends, or None to keep waiting."""
    decided: Pending | None = None
    if kind == "stopped":
        decided = Pending(Answer.STOPPED)
    elif kind == "succeeded" and result is not None:
        decided = Pending(Answer.RESULT, result=result)
    elif kind == "failed" and terminal is not None and terminal.data.status in _FAILED_FRAMES:
        decided = Pending(Answer.FRAME, terminal=terminal)
    return decided


def final(
    kind: Kind | None, result: ResultEvent | None, terminal: TerminatedEvent | None
) -> Pending:
    """The answer at the end of the wait."""
    decided = ready(kind, result, terminal)
    if decided is not None:
        return decided
    return Pending(_AT_THE_END[kind] if kind is not None else Answer.UNSET)


_AT_THE_END: Final[dict[Kind, Answer]] = {
    "failed": Answer.FAILED,
    "succeeded": Answer.ACCEPTED,
    "stopped": Answer.STOPPED,
}


def problem_for(decided: Pending, *, confirmed: bool) -> ProblemException | None:
    """The problem a decided answer is, None for one with a body (``200``, ``202``, a frame's).

    ``confirmed`` is whether the start's publish was confirmed.
    """
    problems: dict[Answer, Callable[[], ProblemException]] = {
        Answer.STOPPED: stopped_problem,
        Answer.FAILED: _failed_problem,
    }
    if not confirmed:
        problems[Answer.UNSET] = unconfirmed_problem
    build = problems.get(decided.answer)
    return None if build is None else build()


def _failed_problem() -> ProblemException:
    """A committed ``failed`` read with no frame: ``502`` with the commit's fixed code and
    message, the ones every writer but the winner appends (`committed_frame`)."""
    _, error = committed_frame("failed")
    return problem(
        status=502,
        title="Bad Gateway",
        detail=None if error is None else error.message,
        code=INTERNAL_ERROR,
    )


class Signals(Protocol):
    """`runs.prepared_signals.TerminalSignals`, as a pending response uses it."""

    def waiting(
        self, admission_id: UUID, wake: asyncio.Event
    ) -> contextlib.AbstractContextManager[None]: ...


class PendingGets:
    """Waits for a prepared GET's committed kind in its store.

    ``signals`` is None when this App hears no commit signal; the poll alone then wakes it.
    """

    def __init__(
        self, store: PreparedInputStore, signals: Signals | None, *, poll_s: float = POLL_S
    ) -> None:
        self._store = store
        self._signals = signals
        self._poll_s = poll_s

    async def wait(
        self, stream: EventConsumer, topic: str, admission_id: UUID, bound_s: float
    ) -> Pending:
        """Decide the response within ``bound_s`` seconds; 0 reads the kind once.

        INVARIANT (C14): a wait with a budget reads only within it: a read its end cuts is a kind
        that could not be read, and its pauses end `FINAL_READ_S` (half of a shorter wait) before
        it, so the final read is made within it too. A wait of zero still reads once, bounded by
        the store alone, so a committed stop answers a ``respond-async`` start at once.
        """
        loop = asyncio.get_running_loop()
        frames, wake = _Frames(), asyncio.Event()
        follower = (
            asyncio.ensure_future(_follow(stream, topic, frames, wake)) if bound_s > 0 else None
        )
        try:
            with self._waiting(admission_id, wake):
                if bound_s <= 0:
                    return final(await self._kind(admission_id, None), None, None)
                end = loop.time() + bound_s
                final_at = end - min(FINAL_READ_S, bound_s / 2)
                kind: Kind | None = None
                while True:
                    # WHY cleared before the read: a wake during the read is not lost.
                    wake.clear()
                    # WHY `or`: a committed kind never changes, so a read that fails keeps it.
                    kind = await self._kind(admission_id, end) or kind
                    decided = ready(kind, frames.result, frames.terminal)
                    if decided is not None:
                        return decided
                    if loop.time() >= final_at:
                        return final(kind, frames.result, frames.terminal)
                    with contextlib.suppress(TimeoutError):
                        async with asyncio.timeout_at(min(loop.time() + self._poll_s, final_at)):
                            await wake.wait()
        finally:
            if follower is not None:
                follower.cancel()
                # WHY wait, not await: the follower's own cancel is not raised here, while a cancel
                # of this task still is.
                await asyncio.wait({follower})

    def _waiting(
        self, admission_id: UUID, wake: asyncio.Event
    ) -> contextlib.AbstractContextManager[None]:
        if self._signals is None:
            return contextlib.nullcontext()
        return self._signals.waiting(admission_id, wake)

    async def _kind(self, admission_id: UUID, end: float | None) -> Kind | None:
        """The committed kind; None while none stands, and when the store cannot answer by
        ``end``, on the loop's clock (None: the store's own bound alone)."""
        try:
            async with asyncio.timeout_at(end):
                return await committed_kind_in(self._store, admission_id)
        except Exception as exc:
            # INVARIANT: the type only; a driver's text is not this log's to keep.
            _logger.warning("prepared GET kind not read (%s)", type(exc).__name__)
            return None


async def _follow(stream: EventConsumer, topic: str, frames: _Frames, wake: asyncio.Event) -> None:
    """Record the run's result and terminal frames as they arrive, waking the wait on each."""
    try:
        async for event in stream.subscribe(topic, from_sequence=None):
            if isinstance(event, ResultEvent):
                frames.result = event
            elif isinstance(event, TerminatedEvent):
                frames.terminal = event
            else:
                continue
            wake.set()
            if frames.terminal is not None:
                return
    except Exception as exc:
        # WHY not raised: the poll still decides; the frames only answer sooner.
        _logger.warning("prepared GET frames not read topic=%s (%s)", topic, type(exc).__name__)


__all__ = [
    "FINAL_READ_S",
    "POLL_S",
    "Answer",
    "Pending",
    "PendingGets",
    "Signals",
    "final",
    "problem_for",
    "ready",
]
