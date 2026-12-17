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
   steps the recipe runs. A lone UTF-16 surrogate (valid in JSON, not in UTF-8) becomes "?"
   (`clean_reasoning`), so a bad character never fails the reply.
3. When MORE than one call with the Final Step's identity finishes in the turn, the collector
   keeps nothing. WHY: the identity is only a route and its params, so a second call on the same
   route (a source that is not a numbered binding, a nested call, a second answer) cannot be
   told apart from the Final Step's; the reply says null rather than pair the answer with
   another call's reasoning.
4. After the turn builds its result, `fit_reasoning_to_result_limit` makes ONE cut: the text
   keeps at most `MAX_REASONING_BYTES` (its first and last parts around a marker naming the
   bytes cut), and less when answer and reasoning together would be over
   `CHAT_RESULT_MAX_BYTES`. When no byte of the text fits, the reasoning is dropped. The answer
   is never cut.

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

from screamingface_engine.chat import result as chat_result
from screamingface_engine.chat.result import ChatResult, encode_chat_result
from screamingface_engine.chat.wire import canonical_json
from screamingface_engine.operation_calls import current_call_fingerprint

__all__ = [
    "MAX_REASONING_BYTES",
    "StepReasonings",
    "capped_reasoning",
    "clean_reasoning",
    "current_step_reasonings",
    "fit_reasoning_to_result_limit",
    "record_step_reasoning",
    "step_reasoning_scope",
]

MAX_REASONING_BYTES = 1024 * 1024
"""The largest reasoning text (UTF-8 bytes) one step may return: 1 MiB.

WHY: the whole chat result record is capped at 8 MiB, and an unbounded reasoning field would
let one verbose model step fail the reply it was only meant to annotate.
"""

_CUT_MARKER = (
    "\n\n[… {cut:,} bytes of reasoning cut here: {total:,} bytes in total, {kept:,} bytes kept"
    " …]\n\n"
)
"""The marker between the kept ends. Every count is UTF-8 bytes of the ORIGINAL text."""


type _Fingerprint = tuple[str, tuple[tuple[str, str], ...]]

_logger = logging.getLogger(__name__)


def clean_reasoning(text: str | None) -> str | None:
    """The reasoning with every lone UTF-16 surrogate replaced by "?", so it encodes as UTF-8.

    WHY: JSON allows a lone surrogate ("\\ud800") that UTF-8 cannot encode; a strict encode
    would raise and fail the whole reply.
    """
    return None if text is None else text.encode("utf-8", errors="replace").decode("utf-8")


def capped_reasoning(text: str, *, json_room: int | None = None) -> str | None:
    """The reasoning as a reply may carry it: whole when it fits, else its middle cut out.

    It fits when it is at most `MAX_REASONING_BYTES` of UTF-8 and, when `json_room` is given,
    its JSON string (quotes and escapes included) takes at most `json_room` bytes. A text that
    does not fit keeps the most of its first and last bytes that does, around a marker; None when
    not one byte of it fits.

    Worked example: a 2,310,442-byte text with no room limit keeps bytes 0 to 524,287 (the start
    of the thinking) and its last 524,288 bytes (where the model reaches its conclusion); the
    marker reads "1,261,866 bytes of reasoning cut here: 2,310,442 bytes in total, 1,048,576
    bytes kept". With `json_room` 85, a 999-byte text keeps nothing: the marker alone is longer,
    so the result is None.

    WHY both ends and not a plain cut: reasoning ends on its conclusion, so a text cut at 1 MiB
    would lose the part a reader most wants. WHY a marker: without it a cut text reads as
    complete. WHY a binary search under a room: JSON escapes make the string longer than its
    text (a newline is 1 byte of text, 2 in JSON), so "bytes over" does not say how much to cut;
    the JSON size grows with the bytes kept, so the largest fitting cut is found in about 20
    tries.
    """
    raw: bytes = text.encode("utf-8")
    total: int = len(raw)
    if total <= MAX_REASONING_BYTES and (json_room is None or _json_size(text) <= json_room):
        return text
    capped, _ = _cut_middle(raw, MAX_REASONING_BYTES)
    # WHY try the 1 MiB cut first: it is the usual case (a long text, a short answer), and it
    # spares the search. With no room limit the text is over the cap here, so it is the answer.
    if json_room is None or (total > MAX_REASONING_BYTES and _json_size(capped) <= json_room):
        return capped
    return _largest_fitting_cut(raw, json_room)


def _largest_fitting_cut(raw: bytes, json_room: int) -> str | None:
    """The cut keeping the most of `raw` (at most 1 MiB) whose JSON string fits `json_room`.

    None when no cut that keeps at least one byte fits. The JSON size grows with the bytes kept,
    so a binary search over the budget finds it in about 20 tries.
    """
    best: str | None = None
    low: int = 1
    high: int = min(len(raw), MAX_REASONING_BYTES)
    while low <= high:
        budget: int = (low + high) // 2
        cut, kept = _cut_middle(raw, budget)
        if kept > 0 and _json_size(cut) <= json_room:
            best = cut
            low = budget + 1
        else:
            high = budget - 1
    return best


def _cut_middle(raw: bytes, budget: int) -> tuple[str, int]:
    """Keep up to `budget` bytes of `raw`, its first half and its last, around the marker.

    Returns the text and the bytes of `raw` really kept. A half character at either cut is
    dropped (at most 3 bytes per end), so the text stays valid UTF-8 and "kept" is exact.
    WHY the odd byte goes to the end: the end holds the conclusion.
    """
    total: int = len(raw)
    head_bytes: int = budget // 2
    tail_bytes: int = budget - head_bytes
    start: str = raw[:head_bytes].decode("utf-8", errors="ignore")
    end: str = raw[total - tail_bytes :].decode("utf-8", errors="ignore") if tail_bytes else ""
    kept: int = len(start.encode("utf-8")) + len(end.encode("utf-8"))
    return start + _CUT_MARKER.format(cut=total - kept, total=total, kept=kept) + end, kept


def fit_reasoning_to_result_limit(result: ChatResult) -> ChatResult:
    """The result, with its reasoning cut ONCE to the 1 MiB cap and to the room the answer leaves.

    The App refuses a result over `CHAT_RESULT_MAX_BYTES` (8 MiB) with `502 result_too_large`
    when it reads it back. The answer must reach the caller, so only the reasoning gives way.

    Stages, in execution order:

    1. A result with no reasoning comes back unchanged.
    2. The record's size splits in two: the **fixed part** (everything but the reasoning's JSON
       string) and the reasoning's JSON string. The room for the reasoning is the limit minus
       the fixed part.
    3. `capped_reasoning` returns the text whole when it is at most 1 MiB and fits the room,
       else one middle cut that fits both, counted against the original text, or None when no
       byte fits. The answer is never cut; an answer that is itself over the limit is refused as
       before, and reasoning never causes it.

    Worked example: a 7,864,320-byte (7.5 MiB) answer with 1,048,576 bytes (1 MiB) of plain
    reasoning would be about 524,000 bytes over the 8,388,608 limit. The room left for the
    reasoning is about 524,000 bytes, so it keeps about 262,000 bytes of each end around the
    marker, and the record lands at or just under 8 MiB.

    WHY one cut here and none at collection: a second cut of an already cut text would report
    the cut text's length as the original total.
    WHY the limit is read at call time, not bound as a default argument: a test lowers it to
    drive a whole chat turn over it without building an 8 MiB answer.
    """
    text: str | None = result.reasoning
    if text is None:
        return result
    limit: int = chat_result.CHAT_RESULT_MAX_BYTES
    size: int = len(encode_chat_result(result))
    total: int = len(text.encode("utf-8"))
    # INVARIANT: the sizes only, never the text.
    if total > MAX_REASONING_BYTES:
        _logger.warning(
            "chat reasoning cut: %d bytes is over the %d-byte cap", total, MAX_REASONING_BYTES
        )
    if size > limit:
        _logger.warning(
            "chat reasoning shortened: the result is %d bytes over the %d-byte limit",
            size - limit,
            limit,
        )
    room: int = limit - (size - _json_size(text))
    fitted: str | None = capped_reasoning(text, json_room=room)
    if fitted == text:
        return result
    return result.model_copy(update={"reasoning": fitted})


def _json_size(text: str) -> int:
    """The bytes `text` takes as a JSON string in a chat record (quotes included)."""
    return len(canonical_json(text))


class StepReasonings:
    """The Final Step's reasoning of one chat turn: one text at most, for one request identity.

    `target` is the Final Step's identity, or None when the turn has no single Final Step model
    call (then the collector keeps nothing). The text is kept whole (lone surrogates cleaned);
    the reply's one cut happens later, in `fit_reasoning_to_result_limit`.
    """

    __slots__ = ("_calls", "_reasoning", "_target")

    def __init__(self, target: _Fingerprint | None) -> None:
        self._target = target
        self._reasoning: str | None = None
        self._calls = 0

    def add(self, fingerprint: _Fingerprint, reasoning: str | None) -> None:
        """Count a finished call with `fingerprint`; keep its reasoning only if it is the first.

        Worked example (the review's recipe): `model_1` and a source named `other` both call
        `/prov/a`. Only `model_1` is a binding, so the target is `("/prov/a", ())`, yet both calls
        land here: 2 calls → no reasoning, rather than `other`'s next to `model_1`'s answer.
        """
        if self._target is None or fingerprint != self._target:
            return
        self._calls += 1
        self._reasoning = clean_reasoning(reasoning) if self._calls == 1 else None

    @property
    def reasoning(self) -> str | None:
        """The Final Step's reasoning; None when there is none, or when more than one call had
        the Final Step's identity (then nothing proves which one the answer came from)."""
        return self._reasoning if self._calls == 1 else None

    def __len__(self) -> int:
        """How many texts the collector holds: 0 or 1."""
        return 0 if self.reasoning is None else 1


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
