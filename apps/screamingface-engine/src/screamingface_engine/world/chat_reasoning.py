"""The Chat Run reasoning collector: the reasoning text of each model step of one chat turn.

FEATURE (OME-2160). A chat reply returns the reasoning text its Final Step wrote. The text is
in the gateway reply of that step, but the chat turn builds its result from the Candidate
Invocation record, which never carries it (a Benchmark artifact must not hold reasoning). So the
turn binds this collector for its evaluation, and the model endpoint hands it each step's
reasoning at the step's terminal round; the collector keeps only the Final Step's.

Stages, in execution order:

1. Before the evaluation, the chat turn computes the Final Step's request identity (path, sorted
   params: the fingerprint the operation attribution joins on) and binds a collector for that
   one identity (`step_reasoning_scope`). No identity (a reducer, a shared call) → it keeps
   nothing.
2. Each model step's terminal round calls `record_step_reasoning` with the reply's reasoning.
   A step with another identity is ignored, so the turn holds at most ONE text however many
   steps the recipe runs. A text over `MAX_REASONING_BYTES` keeps its first and last 512 KiB
   with a marker between them that names how much was cut (`capped_reasoning`).
3. When the Final Step answers more than once in a turn, the LAST answer wins, as attribution
   takes the last call of a one-claimant binding: the reasoning goes with the answer the caller
   gets.

Worked example: a Fusion of three members and a synthesizer on `/prov/synth` runs four steps,
each with reasoning. The collector is bound for `("/prov/synth", ())`, ignores the three member
texts, and holds the synthesizer's 10,697 bytes; the reply's `message.reasoning` is that text.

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

_KEPT_END_BYTES = MAX_REASONING_BYTES // 2
"""How much of each end a text over the cap keeps: 512 KiB of its start, 512 KiB of its end."""

_CUT_MARKER = (
    "\n\n[… {cut:,} bytes of reasoning cut here: {total:,} bytes in total, 1 MiB kept …]\n\n"
)

type _Fingerprint = tuple[str, tuple[tuple[str, str], ...]]

_logger = logging.getLogger(__name__)


def capped_reasoning(text: str | None) -> str | None:
    """The reasoning text, with its middle cut out when it is over `MAX_REASONING_BYTES`.

    A text at or under the cap comes back unchanged. A longer one keeps its first and its last
    512 KiB, joined by a marker that names the bytes cut and the original size, and one log line
    names the size.

    Worked example: a 2,310,442-byte text keeps bytes 0 to 524,287 (the start of the thinking)
    and its last 524,288 bytes (where the model reaches its conclusion), and the marker between
    them reads "1,261,866 bytes of reasoning cut here: 2,310,442 bytes in total". 1,261,866 is
    the total minus the 1,048,576 bytes kept.

    WHY both ends and not a plain cut: reasoning ends on its conclusion, so a text cut at
    1 MiB would lose the part a reader most wants. WHY a marker: without it a cut text reads as
    complete.
    WHY `errors="ignore"`: a cut can land inside a multi-byte character; the half character is
    dropped (at most 3 bytes per end), so the text stays valid UTF-8. The cut count is exact
    (total minus the bytes really kept); "1 MiB kept" is then up to 6 bytes high.
    """
    if text is None:
        return None
    raw: bytes = text.encode("utf-8")
    size: int = len(raw)
    if size <= MAX_REASONING_BYTES:
        return text
    # INVARIANT: the size only, never the text.
    _logger.warning(
        "chat reasoning cut: %d bytes is over the %d-byte cap", size, MAX_REASONING_BYTES
    )
    start: str = raw[:_KEPT_END_BYTES].decode("utf-8", errors="ignore")
    end: str = raw[-_KEPT_END_BYTES:].decode("utf-8", errors="ignore")
    kept: int = len(start.encode("utf-8")) + len(end.encode("utf-8"))
    return start + _CUT_MARKER.format(cut=size - kept, total=size) + end


class StepReasonings:
    """The Final Step's reasoning of one chat turn: one text at most, for one request identity.

    `target` is the Final Step's identity, or None when the turn has no single Final Step model
    call (then the collector keeps nothing).
    """

    __slots__ = ("_kept", "_reasoning", "_target")

    def __init__(self, target: _Fingerprint | None) -> None:
        self._target = target
        self._reasoning: str | None = None
        self._kept = False

    def add(self, fingerprint: _Fingerprint, reasoning: str | None) -> None:
        """Keep `reasoning` when `fingerprint` is the Final Step's; a later answer replaces it."""
        if self._target is None or fingerprint != self._target:
            return
        # WHY replace, not keep the first: the reply's answer is the step's LAST answer, so the
        # reasoning must be the one written for that answer.
        self._reasoning = capped_reasoning(reasoning)
        self._kept = True

    @property
    def reasoning(self) -> str | None:
        """The Final Step's reasoning (middle cut out if over the cap); None if none or not run."""
        return self._reasoning

    def __len__(self) -> int:
        """How many texts the collector holds: 0 or 1."""
        return 1 if self._kept and self._reasoning is not None else 0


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
    collector.add(fingerprint, reasoning)
