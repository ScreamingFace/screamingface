"""A prepared GET's synchronous wait reads its committed kind within its budget (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. The doubles of ``test_prepared_pending``, with a store
whose reads are slow or never answer.
STORY: as an SDK caller waiting on a prepared GET, a slow store never holds my answer past my
wait: past it, a confirmed start is the ``202``.

INVARIANT: every read of a wait with a budget ends by the wait's end; the final read is made
within it. A read the end cuts keeps the kind read before it: a committed kind never changes.
INVARIANT: a wait of zero still reads the kind once, bounded by the store alone.
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

from test_prepared_pending import ASYNC, TOPIC, _pending, _Store, _Stream, _stream

from screamingface_engine.rest.prepared_pending import Answer, problem_for
from screamingface_engine.runs.prepared_terminal_rows import Kind


class _SlowStore(_Store):
    """`_Store`, whose reads answer after ``delay_s``; once ``answered`` reads answered, the rest
    never do. ``started`` counts the reads begun, ``reads`` the reads answered."""

    def __init__(
        self, kind: Kind | None = None, *, delay_s: float = 0.0, answered: int | None = None
    ) -> None:
        super().__init__(kind)
        self.delay_s = delay_s
        self.answered = answered
        self.started = 0

    async def transact(self, work: Any) -> Kind | None:
        self.started += 1
        if self.answered is not None and self.reads >= self.answered:
            await asyncio.Event().wait()
        await asyncio.sleep(self.delay_s)
        return await super().transact(work)


@ASYNC
async def test_a_store_that_never_answers_cannot_hold_a_wait_past_its_bound() -> None:
    """WHY (C14): confirmation uses the remaining wait; past it a confirmed start is the 202."""
    store = _SlowStore(answered=0)

    async with asyncio.timeout(2):
        decided = await _pending(store, poll_s=0.01).wait(_stream(_Stream()), TOPIC, uuid4(), 0.05)

    assert decided.answer is Answer.UNSET
    assert problem_for(decided, confirmed=True) is None


@ASYNC
async def test_a_slow_store_answers_within_the_wait_and_reads_nothing_after_it() -> None:
    """Reads of 80 ms and a wait of 20 ms: the answer comes before one read could end."""
    store = _SlowStore(delay_s=0.08)
    loop = asyncio.get_running_loop()
    began = loop.time()

    decided = await _pending(store).wait(_stream(_Stream()), TOPIC, uuid4(), 0.02)

    assert decided.answer is Answer.UNSET
    assert loop.time() - began < 0.08
    assert (store.started, store.reads) == (1, 0)


@ASYNC
async def test_a_kind_read_before_a_cut_read_still_decides_the_end() -> None:
    """WHY: a committed kind never changes, so a read the end cuts keeps the kind read before it;
    a committed failure is never a 202."""
    store = _SlowStore("failed", answered=1)

    async with asyncio.timeout(2):
        decided = await _pending(store, poll_s=0.01).wait(_stream(_Stream()), TOPIC, uuid4(), 0.05)

    assert (decided.answer, decided.terminal) == (Answer.FAILED, None)
    assert store.started >= 2


@ASYNC
async def test_the_final_read_is_made_within_the_wait() -> None:
    """WHY the last part of the wait is the final read's: a stop committed just before the end
    is read while the wait still has time for that read."""
    store = _SlowStore(delay_s=0.01)
    store.on_read = [None, "stopped"]

    decided = await _pending(store).wait(_stream(_Stream()), TOPIC, uuid4(), 0.1)

    assert decided.answer is Answer.STOPPED
    assert store.reads == 2


@ASYNC
async def test_a_zero_wait_reads_its_kind_whatever_the_read_takes() -> None:
    """WHY: a respond-async start answers a committed stop at once (C14); its one read is bounded
    by the store, never by a wait of zero."""
    store = _SlowStore("stopped", delay_s=0.05)

    decided = await _pending(store).wait(_stream(_Stream()), TOPIC, uuid4(), 0.0)

    assert decided.answer is Answer.STOPPED
    assert store.reads == 1
