"""The Chat Run reasoning collector: the reasoning text of each model step of one chat turn.

FEATURE (OME-2160). A chat reply returns the reasoning text its Final Step wrote. The text is
in the gateway reply of that step, but the chat turn builds its result from the Candidate
Invocation record, which never carries it (a Benchmark artifact must not hold reasoning). So the
turn binds this collector for its evaluation, the model endpoint adds one entry per model step at
its terminal round, and the turn reads the entry of the Final Step when it builds the result.

Stages, in execution order:

1. The chat turn binds a fresh collector (`step_reasoning_scope`) around the evaluation.
2. Each model step's terminal round calls `record_step_reasoning` with the reply's reasoning
   text. The entry is keyed by the call's request identity (path, sorted params), the same
   fingerprint the operation attribution joins on. A text over `MAX_REASONING_BYTES` is kept as
   None, so the reply says null rather than a truncated or an earlier step's text.
3. The turn asks `reasoning_of(fingerprint)` for the Final Step: the LAST entry of that
   fingerprint, as attribution takes the last call of a one-claimant binding.

Worked example: a one-model recipe on `/openrouter/moonshotai/kimi-k2.6` runs one step; its reply
carries 10,697 bytes of reasoning, so the collector holds one entry under
`("/openrouter/moonshotai/kimi-k2.6", ())` and the reply's `message.reasoning` is that text.

INVARIANT: the collector exists only inside a chat turn. Outside one (a Benchmark run, a grading
call) `record_step_reasoning` keeps nothing, so no Benchmark run holds reasoning in memory.
INVARIANT: reasoning is message content. No log line, span or run event carries it; the one log
line here names the size only.
"""

from __future__ import annotations

import contextvars
import logging
from collections.abc import Iterator
from contextlib import contextmanager

from screamingface_engine.operation_calls import current_call_fingerprint

__all__ = [
    "MAX_REASONING_BYTES",
    "StepReasonings",
    "capped_reasoning",
    "current_step_reasonings",
    "record_step_reasoning",
    "step_reasoning_scope",
]

MAX_REASONING_BYTES = 1024 * 1024
"""The largest reasoning text (UTF-8 bytes) one step may return: 1 MiB.

WHY: the whole chat result record is capped at 8 MiB, and an unbounded reasoning field would
let one verbose model step fail the reply it was only meant to annotate.
"""

type _Fingerprint = tuple[str, tuple[tuple[str, str], ...]]

_logger = logging.getLogger(__name__)


def capped_reasoning(text: str | None) -> str | None:
    """The reasoning text when it fits under `MAX_REASONING_BYTES`, else None (size logged)."""
    if text is None:
        return None
    size: int = len(text.encode("utf-8"))
    if size > MAX_REASONING_BYTES:
        # INVARIANT: the size only, never the text.
        _logger.warning(
            "chat reasoning dropped: %d bytes is over the %d-byte cap", size, MAX_REASONING_BYTES
        )
        return None
    return text


class StepReasonings:
    """The reasoning entries of one chat turn, in call order, keyed by request identity."""

    __slots__ = ("_entries",)

    def __init__(self) -> None:
        self._entries: list[tuple[_Fingerprint, str | None]] = []

    def add(self, fingerprint: _Fingerprint, reasoning: str | None) -> None:
        """Keep one step's reasoning (None when it had none or it was over the cap)."""
        self._entries.append((fingerprint, reasoning))

    def reasoning_of(self, fingerprint: _Fingerprint | None) -> str | None:
        """The reasoning of the last step with `fingerprint`, or None when there is none."""
        if fingerprint is None:
            return None
        matched: list[str | None] = [text for key, text in self._entries if key == fingerprint]
        return matched[-1] if matched else None


# WHY a ContextVar: each model step of the turn's evaluation runs in a task that inherits the
# context of the turn, as the chat-run marker and the final-step turn do.
_step_reasonings: contextvars.ContextVar[StepReasonings | None] = contextvars.ContextVar(
    "screamingface_engine_chat_step_reasonings", default=None
)


@contextmanager
def step_reasoning_scope(collector: StepReasonings) -> Iterator[StepReasonings]:
    """Bind `collector` to the enclosed model calls."""
    token = _step_reasonings.set(collector)
    try:
        yield collector
    finally:
        _step_reasonings.reset(token)


def current_step_reasonings() -> StepReasonings | None:
    """The bound collector, or None outside a chat turn."""
    return _step_reasonings.get()


def record_step_reasoning(reasoning: str | None) -> None:
    """Keep the terminal round's reasoning of the call bound to this task, inside a chat turn.

    A no-op outside a chat turn, and for a call with no bound request identity.
    """
    collector = _step_reasonings.get()
    if collector is None:
        return
    fingerprint = current_call_fingerprint()
    if fingerprint is None:
        return
    collector.add(fingerprint, capped_reasoning(reasoning))
