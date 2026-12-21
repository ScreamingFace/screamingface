"""Ports of the deterministic combine framework (OME-1289, E4a).

FEATURE: combine member answers without a synthesizer model, the same way on every replay.

This module is the ONE meeting point of the combine core (``spec``, ``registry``, ``evidence``,
``endpoint``) and the operator plugins (``combine/operators/*``). A plugin imports this module
and the pure standard library plus ``re2``, and may import a sibling plugin's pure functions
(never its ``OPERATORS``); it imports no ``url4`` module and no other engine module (the
url4-import guard treats ``url4.core`` as an engine import). The core never imports a plugin:
``combine/builtins.py`` is the one module that lists them, and the COMBINE_CORE rule in
``.claude/scripts/check_layering.py`` enforces both directions, bans every ``url4`` import under
``combine/``, and bans I/O and nondeterminism modules in plugins.

One combine call runs four stages over the members, always in author order:

1. extract   -- one member text -> a raw value, or a status          (``Extractor``)
2. normalize -- one raw value   -> a comparable value, or a status   (``Normalizer``)
3. reduce    -- every answer    -> one ``Reduction``                  (``ReduceOp``)
4. select    -- the reduction   -> one ``Selection``                  (``SelectOp``)

Before reduce the core resolves the one signal the spec reads (a ``field:`` number from the member
text, each member's ``score:judge`` from the strict judge reply, or an accounting number through an
injected ``AccountingReader``) onto each ``Answer``.

INVARIANT: an operator is a pure function of its arguments. No I/O, no clock, no environment, no
module-level mutable state, and no result that depends on dict or set iteration order. A behavior
change is a new ``@version``, never an edit: golden fixtures pin every registered id.
"""

from __future__ import annotations

import contextlib
import copy
import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import ROUND_HALF_EVEN, Context, Decimal
from types import MappingProxyType
from typing import ClassVar, Literal, Protocol, cast, get_args

Stage = Literal["extract", "normalize", "reduce", "select"]
Reducer = Literal[
    "vote",
    "median",
    "judge",
    "pick",
    "merge",
    "project",
    "rank",
    "concat",
    "filter",
    "mean",
    "similarity_vote",
]
EvidenceKind = Literal["answer", "selection", "projection"]
ReadingStatus = Literal[
    "voted", "empty", "not_numeric", "not_json", "field_missing", "too_large", "no_match"
]
AnswerStatus = Literal["answered", "abstain", "fail"]
MemberStatus = Literal["answered", "fail"]  # I-A3: a member is never "abstain"
# E4b part 5 (P13): gate_not_met = the vote gate took the abstain fallback. E4b part 6 (P12):
# in_band = the gate number was inside the abstain band. Both are scored declines, never a failure
# code (fail_closed is a failure code, so they never share a status).
# E4c (OME-1291, budget BU-5): budget_refused = a Budget refused the branch a Gate wanted and no
# branch that makes no call could answer; a scored decline, never a failure code.
# C10 (Router, Unit 6): no_selection = a Router selected no candidate and had no default. Readers
# accept it before any writer exists; it is appended so every earlier position stays the same.
AbstainReason = Literal[
    "no_votes",
    "cut_not_met",
    "output_missing",
    "gate_not_met",
    "in_band",
    "budget_refused",
    "no_selection",
]
AnswerReason = Literal[
    "empty",
    "not_numeric",
    "not_json",
    "field_missing",
    "too_large",
    "no_match",
    # A quorum panel left the member out: it failed upstream and was optional (OME-1557).
    "missing",
    "no_votes",
    "cut_not_met",
    "output_missing",
    "gate_not_met",
    "in_band",
    "budget_refused",
    "no_selection",
]
ABSTAIN_REASONS: tuple[AbstainReason, ...] = (
    "no_votes",
    "cut_not_met",
    "output_missing",
    "gate_not_met",
    "in_band",
    "budget_refused",
    "no_selection",
)
# INVARIANT (C10): only a Router writes no_selection. NoVotes, the one combine writer that takes a
# reason, keeps every other word, so no Gate, Band, Pick or budget path can raise it.
_NO_VOTES_REASONS: frozenset[AbstainReason] = frozenset(ABSTAIN_REASONS) - {"no_selection"}
# E4b part 5 (gate-record PRD): the words of a vote gate. ``GateCmp`` is the PASS condition: when
# ``observed cmp threshold`` holds, the step keeps the majority (P4).
GateCmp = Literal[">=", ">", "<=", "<"]
GateOtherwise = Literal["abstain", "judge", "writer"]
# E4b part 6 (P10): "band" = the number was inside the abstain band; no comparison was made.
GateBranch = Literal["majority", "fallback", "band"]
SignalOrder = Literal["max", "min"]
# E4b part 2 (ans:Q3, P2): the status of an evidence record. "excluded" exists only in the
# record: the core Answer keeps MemberStatus (I-A3), so no operator ever sees it.
RecordStatus = Literal["answered", "fail", "excluded"]
# Why a rule of the step left an answered member out (erd §6, X1 and X2). "not_selected" (E4b
# map-reduce surface, narrow.md §4.1): a narrow step before the main step did not choose it.
ExcludeReason = Literal["no_signal", "no_weight", "not_selected"]
EXCLUDE_REASONS = cast("tuple[ExcludeReason, ...]", get_args(ExcludeReason))
OpArgs = Mapping[str, object]

STAGES: tuple[Stage, ...] = ("extract", "normalize", "reduce", "select")
MAX_JSON_DEPTH = 64
# The most text the core reads from one member output (extract, field signals, a select output).
MAX_OUTPUT_READ_BYTES = 1024 * 1024
# WHY an explicit context: the decimal module's default context is thread-global and any caller
# may change it. Every operator that does Decimal arithmetic runs inside
# ``localcontext(DECIMAL_CONTEXT)`` (which works on a copy), so a sum or a mean never depends on
# what ran before it. 1000 digits keeps every sum and mean of v1 inputs exact.
DECIMAL_CONTEXT = Context(prec=1000, rounding=ROUND_HALF_EVEN)

_OPERATOR_NAME = re.compile(r"[a-z][a-z0-9_]{0,47}")


# --- declared failures ------------------------------------------------------------------------


class CombineError(Exception):
    """A declared, permanent combine failure; the endpoint raises it as ``ResolutionError``.

    INVARIANT: a message names ids, counts and limits only -- never member text, judge text or
    arg values. Each ``code`` is in ``DECLARED_FAILURE_CODES`` (benchmarks/contract.py).
    """

    code: ClassVar[str]


class SpecInvalid(CombineError):
    """The spec, the context, the params or an operator's args break the contract."""

    code = "combine_spec_invalid"


class SimilarityMismatch(CombineError):
    """The similarity result does not match the voters of the step (OME-2183, contracts C4)."""

    code = "similarity_mismatch"


class OperatorUnknown(CombineError):
    """The spec names an operator id that is not registered."""

    code = "combine_operator_unknown"


class NoVotes(Exception):
    """Internal: a plugin asks the core to abstain. The core catches it (reduce or select only) and
    records result.status="abstain" with this reason; it is never a failure code."""

    def __init__(self, message: str = "", *, reason: AbstainReason = "no_votes") -> None:
        if reason not in _NO_VOTES_REASONS:
            raise ValueError("unknown abstain reason")
        super().__init__(message or reason)
        self.reason: AbstainReason = reason


class QuorumNotMet(CombineError):
    """E4c skip members (SM-11): fewer selected members answered than a numeric quorum asks."""

    code = "quorum_not_met"


class InputTooLarge(CombineError):
    """A size cap was breached (spec, context, member count or output)."""

    code = "combine_input_too_large"


class JudgeReplyInvalid(CombineError):
    """A judge reply is not exactly the declared label or scores format."""

    code = "judge_reply_invalid"


# --- stage values -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StageResult:
    """One extract or normalize result: a value with status "voted", or the reason there is none."""

    value: str | None
    status: ReadingStatus

    def __post_init__(self) -> None:
        if (self.status == "voted") != (self.value is not None):
            raise ValueError("a StageResult carries a value exactly when its status is 'voted'")


def accepted(value: str) -> StageResult:
    """A usable stage value."""
    return StageResult(value, "voted")


def rejected(status: ReadingStatus) -> StageResult:
    """No usable value, and why."""
    return StageResult(None, status)


READING_TO_ANSWER: Mapping[ReadingStatus, tuple[MemberStatus, AnswerReason | None]] = (
    MappingProxyType(
        {
            "voted": ("answered", None),
            "empty": ("fail", "empty"),
            "not_numeric": ("fail", "not_numeric"),
            "not_json": ("fail", "not_json"),
            "field_missing": ("fail", "field_missing"),
            "too_large": ("fail", "too_large"),
            "no_match": ("fail", "no_match"),
        }
    )
)


def answer_status(status: object) -> tuple[MemberStatus, AnswerReason | None]:
    """Total map from a stage status to the member's (status, reason) (AR-D1).

    A status that is not a str, or not a key of ``READING_TO_ANSWER``, is a plugin bug and raises
    ``RuntimeError``; there is never a default.
    """
    if isinstance(status, str) and status in READING_TO_ANSWER:
        return READING_TO_ANSWER[cast("ReadingStatus", status)]
    raise RuntimeError("a combine stage returned an unknown status")


def _empty_signals() -> Mapping[str, float | None]:
    return MappingProxyType({})


@dataclass(frozen=True, slots=True)
class Answer:
    """What the core read for one member: ``raw`` after extract, ``value`` after normalize.

    ``status`` is "answered" or "fail" (I-A3: a member never abstains); ``reason`` is set exactly
    when the member failed. With no extract step (judge, concat) a readable member is "answered"
    with ``raw`` and ``value`` both None. ``signals`` holds only the signal the spec reads.
    """

    member_id: str
    raw: str | None
    value: str | None
    status: MemberStatus
    reason: AnswerReason | None
    signals: Mapping[str, float | None] = field(default_factory=_empty_signals)
    weight: Decimal | None = None

    def __post_init__(self) -> None:
        if self.status not in ("answered", "fail"):
            raise ValueError("an Answer status is 'answered' or 'fail'")
        if (self.reason is None) != (self.status == "answered"):
            raise ValueError("an Answer has a reason exactly when it failed")
        if self.status != "answered" and self.value is not None:
            raise ValueError("a failed Answer has no value")
        for number in self.signals.values():
            if number is not None and (
                isinstance(number, bool)
                or not isinstance(number, float)
                or not math.isfinite(number)
            ):
                raise ValueError("an Answer signal is None or a finite float")


@dataclass(frozen=True, slots=True)
class SimilarityMatrix:
    """The pairwise similarity of the voters, in author order (OME-2183, contracts C4).

    INVARIANT: rows is square, len(rows) == len(members); the endpoint checked it against the
    voters.
    """

    model: str
    dimensions: int | None
    members: tuple[str, ...]
    rows: tuple[tuple[float, ...], ...]

    def value(self, first: str, second: str) -> float:
        return self.rows[self.members.index(first)][self.members.index(second)]


@dataclass(frozen=True, slots=True)
class CombineInput:
    """Everything a reduce or select step may read. ``outputs`` holds every member's original
    text (also members marked too_large); never iterate it for order -- use ``answers``.

    ``input`` is the combine context ``input``, verbatim (E4b CI-I1). The endpoint always sets it;
    ``None`` means a test built the value without a context.
    ``judged`` (narrow.md §3.2): the members a judge reply scores, the ``present`` set of the call
    BEFORE any narrow step, the same for every step. A narrow step makes ``answers`` smaller, but
    the judge saw every answered member, so ``scores@1`` parses the reply over ``judged``. When it
    is not given (empty), it is filled from ``present``: with no narrow step the two are the same.
    ``skipped`` (E4c skip members): the members a skip-Gate did not select. They are "fail" Answers
    with no output, but nobody asked them, so they are not in ``failed`` (OME-2182).
    ``failed_members``: set by the narrow steps to the failed members of the whole call, because the
    live set holds only the members a step kept. A member that failed was not left out by a narrow
    step, so it still counts against the winner (OME-2182). None: read them from ``answers``.
    ``similarity`` is the checked similarity matrix of a similarity_vote step (OME-2183). None for
    every other reducer.
    """

    answers: tuple[Answer, ...]
    outputs: Mapping[str, str]
    signals: Mapping[str, str]
    input: str | None = None
    judged: tuple[str, ...] = ()
    skipped: frozenset[str] = frozenset()
    failed_members: tuple[Answer, ...] | None = None
    similarity: SimilarityMatrix | None = None

    def __post_init__(self) -> None:
        if not self.judged:
            object.__setattr__(self, "judged", self.present)

    @property
    def members(self) -> tuple[str, ...]:
        return tuple(answer.member_id for answer in self.answers)

    @property
    def voters(self) -> tuple[Answer, ...]:
        return tuple(answer for answer in self.answers if answer.status == "answered")

    @property
    def failed(self) -> tuple[Answer, ...]:
        """The members that were asked and gave no usable answer (a timeout, a quorum member that
        did not answer, an unreadable reply), in spec order. A skipped member is not one of them."""
        if self.failed_members is not None:
            return self.failed_members
        return tuple(
            answer
            for answer in self.answers
            if answer.status == "fail" and answer.member_id not in self.skipped
        )

    @property
    def present(self) -> tuple[str, ...]:
        """The members that sent an output, in spec order.

        WHY: a quorum panel (OME-1557) leaves out an optional member that failed upstream. Every
        member is present otherwise, so this equals ``members`` for a context with ``outputs``.
        """
        return tuple(member for member in self.members if member in self.outputs)


@dataclass(frozen=True, slots=True)
class TallyRow:
    value: str
    score: Decimal
    holders: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class JudgeReading:
    raw: str
    returns: Literal["label", "scores"]
    parsed: str | Mapping[str, float]


@dataclass(frozen=True, slots=True)
class FieldReading:
    """One field-level rule applied by a pick or merge reducer.

    ``values`` and ``result`` hold JSON values only (str, int, float, bool, None, list, dict) --
    never Decimal or tuple. The evidence wire model validates them, and a value outside that set
    is a plugin bug raised as ``RuntimeError``.
    """

    field: str
    rule: str
    values: Mapping[str, object]
    result: object


@dataclass(frozen=True, slots=True)
class Reduction:
    """What a reduce step found. Each reducer family fills its own part; the rest stay None.

    tally: vote families, rows sorted by score (high first) then first-holder position.
    statistic: median or mean (the reducer names which).
    scores: member -> score (judge scores, rank, numeric field, signal values, filter pass marks).
    judge: judge reducers. fields: pick and merge. text: a text this step built for select to
    emit (merge JSON, projection JSON, joined text). separator_collision: concat only.
    participants: the members a weighted reduce step used, in author order (None: every voter).
    nearest@1 picks only among them (E4b P9, ans:Q2).
    failed_score: vote families, the score the failed members would add to the tally (1 each for
    mode@1; for weighted_mode@1 the member's usable weight, else the mean weight of the members
    that voted). A failed member is a vote against the winner,
    so the agreement divides by the tally total plus this score (OME-2182). None: zero.
    """

    tally: tuple[TallyRow, ...] | None = None
    statistic: Decimal | None = None
    scores: Mapping[str, Decimal] | None = None
    judge: JudgeReading | None = None
    fields: tuple[FieldReading, ...] | None = None
    text: str | None = None
    separator_collision: bool | None = None
    participants: tuple[str, ...] | None = None
    failed_score: Decimal | None = None


@dataclass(frozen=True, slots=True)
class Selection:
    """What a select step decided.

    ``output`` None: the answer is the ONE chosen member's own text, copied byte for byte by the
    core. ``output`` text: the step built the answer (median value, merge JSON, rank selection,
    joined text), and the evidence says ``built``.
    """

    chosen: tuple[str, ...]
    output: str | None = None
    tie: bool = False
    agreement: float | None = None


# --- the four ports -------------------------------------------------------------------------


class Extractor(Protocol):
    def __call__(self, text: str, args: OpArgs, /) -> StageResult: ...


class Normalizer(Protocol):
    def __call__(self, raw: str, args: OpArgs, /) -> StageResult: ...


class ReduceOp(Protocol):
    def __call__(self, combine_input: CombineInput, args: OpArgs, /) -> Reduction: ...


class SelectOp(Protocol):
    def __call__(
        self, reduction: Reduction, combine_input: CombineInput, args: OpArgs, /
    ) -> Selection: ...


ArgsCheck = Callable[[OpArgs], None]
Operator = Extractor | Normalizer | ReduceOp | SelectOp


def no_args(args: OpArgs) -> None:
    """The ``check_args`` of an operator that takes no args."""
    if args:
        raise SpecInvalid("this operator takes no args")


def _empty_schema() -> Mapping[str, object]:
    return MappingProxyType({})


@dataclass(frozen=True, slots=True)
class OperatorDescriptor:
    """One registered operator: what ``GET /v1/operators`` lists and what the endpoint runs.

    ``args_schema`` is published as-is: ``{}`` for an operator without args, a JSON Schema object
    otherwise. ``check_args`` is what enforces the args, once per call, before any output is read.
    ``signal_read`` (reduce only) tells the core which signal these args read; it is not published.
    ``envelope`` (select only) says the output is the selection envelope, so an abstain of the
    call hands on the empty envelope (E4b fix 2026-10-14); it is not published.
    ``ranks`` and ``cut`` (select only) give the evidence each scored member's rank and the cut of
    the step (E4b part 2, P6, P7); they are not published.
    ``reads_weights`` (reduce only) says the operator counts each member's weight, so a member
    with no usable signal weight is left out and its record says ``excluded`` / ``no_weight``
    (E4b part 2, X1); it is not published.
    """

    name: str
    version: int
    stage: Stage
    summary: str
    run: Operator
    args_schema: Mapping[str, object] = field(default_factory=_empty_schema)
    check_args: ArgsCheck = no_args
    signal_read: Callable[[OpArgs], SignalRead | None] | None = None
    envelope: bool = False
    reads_weights: bool = False
    ranks: Callable[[Reduction, CombineInput, OpArgs], Mapping[str, int]] | None = None
    cut: Callable[[OpArgs], Cut] | None = None

    def __post_init__(self) -> None:
        version_ok = not isinstance(self.version, bool) and 1 <= self.version <= 999_999
        if _OPERATOR_NAME.fullmatch(self.name) is None or not version_ok:
            raise ValueError(f"invalid combine operator {self.name!r} version {self.version!r}")
        if self.stage not in STAGES:
            raise ValueError(f"invalid combine operator stage {self.stage!r}")
        if self.signal_read is not None and self.stage != "reduce":
            raise ValueError("only a reduce operator may declare a signal_read")
        if self.envelope and self.stage != "select":
            raise ValueError("only a select operator may hand on the envelope")
        if self.reads_weights and self.stage != "reduce":
            raise ValueError("only a reduce operator may read the member weights")
        if (self.ranks is not None or self.cut is not None) and self.stage != "select":
            raise ValueError("only a select operator may declare ranks or a cut")

    @property
    def id(self) -> str:
        return f"{self.name}@{self.version}"

    def catalog_entry(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "stage": self.stage,
            "args_schema": copy.deepcopy(dict(self.args_schema)),
            "summary": self.summary,
        }


SourceRead = Callable[[str, OpArgs], float | None]


@dataclass(frozen=True, slots=True)
class SourceDescriptor:
    """A declared signal source that reads one member text (E4b part 3, P7): ``verbalized``.

    ``check_args`` raises ``SpecInvalid`` for args the source refuses (once per call, before any
    output is read). ``read`` is pure and linear in the text, like an extractor, and returns a
    number or None. Not published in ``GET /v1/operators``.
    """

    name: str
    check_args: ArgsCheck
    read: SourceRead


# --- signals ----------------------------------------------------------------------------------
# AIDEV-NOTE: a copy of url4's field-path grammar (dag/semantics/ensemble.py `_PATH`), extended with
# a leading `[N]` segment; it lives in ports so json_field@1 (unit 2) and the core share one walk.
_FIELD_KEY = r"[A-Za-z_][A-Za-z0-9_]*"
_FIELD_INDEX = r"\[(?:0|[1-9][0-9]*)\]"
FIELD_PATH = re.compile(rf"(?:{_FIELD_KEY}|{_FIELD_INDEX})(?:\.{_FIELD_KEY}|{_FIELD_INDEX})*")
_FIELD_STEP = re.compile(rf"\.?({_FIELD_KEY})|\[(0|[1-9][0-9]*)\]")
_FENCE_OPEN = "```json"
_FENCE_CLOSE = "```"


def decode_json_reply(text: str) -> object:
    """The whole trimmed text as JSON, else the last ```json fenced block; ValueError if neither."""
    try:
        return loads_bounded(text.strip())
    except ValueError:
        pass
    opened = text.rfind(_FENCE_OPEN)
    closed = text.find(_FENCE_CLOSE, opened + len(_FENCE_OPEN))
    if opened < 0 or closed < 0:
        raise ValueError("no JSON and no fenced block")
    return loads_bounded(text[opened + len(_FENCE_OPEN) : closed])


def walk_field_path(node: object, path: str) -> tuple[bool, object]:
    """Follow a FIELD_PATH-valid ``path`` through ``node``: (found, value)."""
    for step in _FIELD_STEP.finditer(path):
        key, index = step.group(1), step.group(2)
        if key is not None and isinstance(node, dict) and key in node:
            node = node[key]
        elif index is not None and isinstance(node, list) and int(index) < len(node):
            node = node[int(index)]
        else:
            return False, None
    return True, node


def field_value_text(value: object) -> str:
    """A JSON field value as answer text: a string as it is, ``null`` as ``""``, any other value
    as canonical JSON. ValueError: a number with no canonical form (``1e999`` decodes to inf).

    The one field-text rule of ``json_field@1`` and of a select step's ``output`` field.
    """
    if value is None or isinstance(value, str):
        return value or ""
    return canonical_json(value)


ACCOUNTING_SIGNALS: tuple[str, ...] = ("cost_usd", "latency_ms", "tokens_in", "tokens_out")
FIELD_SIGNAL_PREFIX = "field:"
JUDGE_SIGNAL = "score:judge"  # the SDK's S/_signals.py JUDGE_SIGNAL (STU conformance)
DECLARED_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}")
RESERVED_NAME_PREFIXES: tuple[str, ...] = ("logprob", "entropy", "verbalized", "consistency")
MAX_DECLARED_SIGNALS = 8
# E4b map-reduce surface (narrow.md §2 NR-S1, O10): the most narrow steps of one spec, and so the
# most narrow records of one evidence. The spec and the evidence both read it from here.
MAX_NARROW_STEPS = 4
# E4b part 5: what a gate reads: the agreement, or a declared name of the chosen member or of the
# mean over the members. The name part is DECLARED_NAME; the spec checks the name is declared.
GATE_OBSERVE = re.compile(r"agreement|(chosen|mean):[a-z][a-z0-9_]{0,31}")


def is_signal_key(key: object) -> bool:
    """I-S1: an accounting key, score:judge, or field:<FIELD_PATH>."""
    if not isinstance(key, str):
        return False
    if key in ACCOUNTING_SIGNALS or key == JUDGE_SIGNAL:
        return True
    return key.startswith(FIELD_SIGNAL_PREFIX) and (
        FIELD_PATH.fullmatch(key[len(FIELD_SIGNAL_PREFIX) :]) is not None
    )


def is_signal_name(key: object) -> bool:
    """E4b P1: a declared name: [a-z][a-z0-9_]{0,31}, not an E4a key, no reserved prefix."""

    return (
        isinstance(key, str)
        and DECLARED_NAME.fullmatch(key) is not None
        and key not in ACCOUNTING_SIGNALS
        and not key.startswith(RESERVED_NAME_PREFIXES)
    )


def finite_float(value: object) -> float | None:
    """A finite float from an int, float or Decimal; None for a bool, anything else, a value too
    large for a float, or a non-finite number."""
    number: float | None = None
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        with contextlib.suppress(OverflowError):  # an int too large for a float
            number = float(value)
    return number if number is not None and math.isfinite(number) else None


def field_signal_value(text: str, path: str) -> float | None:
    """decode_json_reply -> walk_field_path; bool -> 1.0/0.0 (before ``finite_float``, which rejects
    bool); int/float -> float when finite;
    anything else, not JSON, or path absent -> None. Never raises (I-S2, SG-D8, SG-D11)."""
    try:
        found, value = walk_field_path(decode_json_reply(text), path)
    except ValueError:
        return None
    if not found:
        return None
    return float(value) if isinstance(value, bool) else finite_float(value)


# --- the selection envelope (E4b selection-input) -------------------------------------------


def selection_envelope(chosen: Sequence[str], combine_input: CombineInput) -> str:
    """The selection JSON: the Fusion's input and the chosen members' original texts, in order.

    ``chosen`` empty gives the empty envelope ``{"input":"...","selected":[]}`` that an abstained
    Rank or Filter hands to the next stage (E4b fix, 2026-10-14).
    WHY ``None`` is left out: a ``CombineInput`` built without a context (a test helper) has no
    input. The endpoint always sets it, so every combine call writes the ``input`` key.
    """
    selected = [{"id": member, "text": combine_input.outputs[member]} for member in chosen]
    envelope: dict[str, object] = {"selected": selected}
    if combine_input.input is not None:
        envelope["input"] = combine_input.input
    return canonical_json(envelope)


# --- select output (E4b pick-output) ---------------------------------------------------------
OUTPUT_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")  # the SDK's S/fields.py _FIELD_NAME


def check_output_arg(args: OpArgs, op_id: str) -> None:
    """The optional ``output`` arg of a select step: absent, or a top-level field name (CS-I3)."""
    if "output" not in args:
        return
    output = args["output"]
    if not isinstance(output, str) or OUTPUT_FIELD.fullmatch(output) is None:
        raise SpecInvalid(f"{op_id} output must be a top-level field name of 1 to 64 characters")


def output_field_text(text: str, name: str) -> str | None:
    """The top-level field ``name`` of one member reply, as answer text; None when it is missing.

    Read with the json_field@1 reader (``decode_json_reply``) after the 1 MiB read cap, and turned
    into text by ``field_value_text``. Over the cap, not JSON, no key, ``null``, a blank text, or a
    value ``field_value_text`` refuses is None.
    """
    value = ""
    if not utf8_exceeds(text, MAX_OUTPUT_READ_BYTES):
        # ValueError: not JSON, or a number with no canonical form (1e999).
        with contextlib.suppress(ValueError):
            _, found = walk_field_path(decode_json_reply(text), name)
            value = field_value_text(found)
    return value if value.strip() else None


def with_output(
    selection: Selection, combine_input: CombineInput, args: OpArgs, op_id: str
) -> Selection:
    """``selection`` with ``output`` set to the chosen member's ``output`` field (E4b, P5).

    No ``output`` arg: ``selection`` unchanged, so the answer stays the member's own text.
    INVARIANT (ans:Q12): only the ONE chosen member is read. A missing field abstains with
    ``output_missing``; the runner-up is never used.
    """
    name = args.get("output")
    if name is None:
        return selection
    value = output_field_text(combine_input.outputs[selection.chosen[0]], str(name))
    if value is None:
        raise NoVotes(
            f"{op_id}: the chosen member has no usable output field", reason="output_missing"
        )
    return replace(selection, output=value)


# --- judge replies ----------------------------------------------------------------------------
MAX_JUDGE_REPLY_BYTES = 64 * 1024
_SCORES_INVALID = "the judge reply is not one JSON object with a finite score for each member"
_JUDGE_REPLY_TOO_LARGE = "the judge reply exceeds 64 KiB"
_JUDGE_FENCE = "```"  # the strict rule; decode_json_reply keeps its own loose _FENCE_CLOSE
_LABEL_INVALID = "the judge reply is not exactly one member id"


def judge_reply(signals: Mapping[str, str], owner: str, *, key: str = "judge") -> str:
    """The context's ``key`` text (``judge`` by default) that ``owner`` reads.

    ``key`` is ``fallback_judge`` for the gate fallback (E4b part 5). SpecInvalid(f"{owner} needs
    the {key} signal") when absent; JudgeReplyInvalid over 64 KiB.
    """
    raw = signals.get(key)
    if raw is None:
        raise SpecInvalid(f"{owner} needs the {key} signal")
    if utf8_exceeds(raw, MAX_JUDGE_REPLY_BYTES):
        raise JudgeReplyInvalid(_JUDGE_REPLY_TOO_LARGE)
    return raw


def parse_label(raw: str, members: Sequence[str]) -> str:
    """The one member id ``raw`` names. Only surrounding whitespace is trimmed (``str.strip``).

    WHY in ports (E4b part 5): the core reads the gate fallback label with it, and the core never
    imports a plugin (part 3 erratum E1). ``operators/judge.py`` re-exports it.
    """
    label = raw.strip()
    if label not in members:
        raise JudgeReplyInvalid(_LABEL_INVALID)
    return label


# --- selector replies (E4c, OME-1291) ---------------------------------------------------------
# What a selector reply parsed to: ok, unrecognized (a token not in the labels), unparsed (no
# token, or a reply over the judge cap). A Keywords selector also writes no_match; DECIDE does.
SelectorParse = Literal["ok", "no_match", "unrecognized", "unparsed"]
MAX_SELECTOR_RAW_CHARS = 64
# Separators between the labels of a multi reply; a single reply reads its first token.
_SELECTOR_TOKENS = re.compile(r"[\s,;]+")
# Characters a model may wrap a label in ("Math.", '"code"', "**web**").
_SELECTOR_TRIM = " \t\r\n.,;:!?\"'`()[]{}<>*"


def selector_tokens(reply: str) -> list[str]:
    """A selector reply's trimmed, non-empty tokens in reply order; none for a reply over the cap.

    WHY public: the Router's llm reply parser (C5) keeps this tokenization and bound exactly.
    """
    if utf8_exceeds(reply, MAX_JUDGE_REPLY_BYTES):
        return []
    tokens = (token.strip(_SELECTOR_TRIM) for token in _SELECTOR_TOKENS.split(reply))
    return [token for token in tokens if token]


def parse_selector_reply(
    reply: str, labels: Sequence[str], *, multi: bool
) -> tuple[list[str], SelectorParse, str | None]:
    """The declared labels a LabelModel reply names, its parse state and its first unknown token.

    FEATURE: E4c selectors SL-5, SL-6, SL-9 - SL-11, SL-22, SL-24. A reply is untrusted text: it
    can only select declared labels (case and wrapping punctuation ignored), in DECLARED order,
    each once. A single selector reads the first token only. ``raw`` is the first token that is
    not a declared label, cut at 64 characters; it is never the whole reply. Never raises.
    """
    tokens = selector_tokens(reply)
    if not tokens:
        return [], "unparsed", None
    named = tokens if multi else tokens[:1]
    declared = frozenset(labels)
    unknown = next((token for token in named if token.lower() not in declared), None)
    wanted = {token.lower() for token in named}
    chosen = [label for label in labels if label in wanted]
    raw = None if unknown is None else unknown[:MAX_SELECTOR_RAW_CHARS]
    return chosen, "ok" if raw is None else "unrecognized", raw


def _unfenced_judge_reply(text: str) -> str:
    """``text`` itself, or the body of it when the WHOLE reply is one fence (no tag or ``json``)."""
    fence = _JUDGE_FENCE
    if not (text.startswith(fence) and text.endswith(fence) and len(text) >= 2 * len(fence)):
        return text
    tag, newline, body = text[len(fence) : -len(fence)].partition("\n")
    if not newline or tag.strip() not in ("", "json"):
        raise JudgeReplyInvalid(_SCORES_INVALID)
    return body


def _judge_score(value: object) -> float:
    """A JSON number (never a bool) as a finite float."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise JudgeReplyInvalid(_SCORES_INVALID)
    try:
        number = float(value)
    except OverflowError as exc:
        raise JudgeReplyInvalid(_SCORES_INVALID) from exc
    if not math.isfinite(number):
        raise JudgeReplyInvalid(_SCORES_INVALID)
    return number


def parse_scores(raw: str, members: Sequence[str]) -> dict[str, float]:
    """One finite score for each member, in author order; the reply's key order is ignored."""
    try:
        decoded = loads_bounded(_unfenced_judge_reply(raw.strip()), unique_keys=True)
    except ValueError as exc:
        raise JudgeReplyInvalid(_SCORES_INVALID) from exc
    if (
        not isinstance(decoded, dict)
        or len(decoded) != len(members)
        or set(decoded) != set(members)
    ):
        raise JudgeReplyInvalid(_SCORES_INVALID)
    return {member: _judge_score(decoded[member]) for member in members}


@dataclass(frozen=True, slots=True)
class SignalRead:
    """The one signal a spec reads, and the order a reducer asked for (None: no order)."""

    key: str
    order: SignalOrder | None = None


@dataclass(frozen=True, slots=True)
class Cut:
    """The cut of a ``top_k@1`` step: keep the first ``k`` scored members in ``order``.

    The ``cut`` hook of a select operator returns it (E4b part 2, unit 3). The endpoint writes it
    as the evidence ``CutRecord``. ``order`` is always filled in: "max" when the args omit it.
    """

    k: int
    order: SignalOrder


# Same shape as ``benchmarks/operation_outputs._Fingerprint``: (call.path, call.params).
CallFingerprint = tuple[str, tuple[tuple[str, str], ...]]
MemberSources = Mapping[str, Mapping[str, CallFingerprint]]


# The reply log-probability keys of the member reader (E4b part 3, C5): the token count, the exact
# sum of the token log-probabilities, and the mean token entropy of a member's one terminal reply.
# Port keys only: never a signal key, never on the wire. The `logprob` and `entropy` prefixes are
# reserved for declared names (P1), so no declared name can be equal to one of them.
REPLY_TOKENS = "logprob_tokens"
REPLY_LOGPROB_SUM = "logprob_sum"
REPLY_ENTROPY_MEAN = "entropy_mean"
REPLY_LOGPROB_KEYS: tuple[str, str, str] = (REPLY_TOKENS, REPLY_LOGPROB_SUM, REPLY_ENTROPY_MEAN)


class AccountingReader(Protocol):
    """A port the adapter implements: member -> key -> number (None: unknown).

    The keys are the accounting signals (``ACCOUNTING_SIGNALS``) and the reply log-probability keys
    (``REPLY_LOGPROB_KEYS``). A reader may omit a key; the core reads a missing key as None.
    """

    def __call__(self, sources: MemberSources, /) -> Mapping[str, Mapping[str, float | None]]: ...


# --- shared pure helpers ----------------------------------------------------------------------


def canonical_json(value: object) -> str:
    """Sorted keys, no spaces, UTF-8 text, no NaN: the JSON form every built combine text takes."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def json_depth(value: object) -> int:
    """The container nesting depth of a decoded JSON value: a scalar is 0, ``[]`` is 1."""
    depth = 0
    level: list[object] = [value]
    while level:
        containers = [node for node in level if isinstance(node, (dict, list))]
        if not containers:
            break
        depth += 1
        level = [
            child
            for node in containers
            for child in (node.values() if isinstance(node, dict) else node)
        ]
    return depth


def _no_constant(name: str) -> object:
    raise ValueError(f"the JSON constant {name} is not allowed")


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    decoded = dict(pairs)
    if len(decoded) != len(pairs):
        raise ValueError("a JSON object repeats a key")
    return decoded


def loads_bounded(
    text: str,
    *,
    max_depth: int = MAX_JSON_DEPTH,
    unique_keys: bool = False,
    parse_float: Callable[[str], object] | None = None,
) -> object:
    """Decode JSON with no NaN/Infinity and at most ``max_depth`` levels; ``ValueError`` otherwise.

    WHY ``parse_float``: the embedding reply cost is read as an exact Decimal (L3); None keeps
    the float default.
    WHY catch RecursionError: the C decoder recurses once per level and raises it near depth
    1000, so a hostile ``[[[[...`` fails fast instead of crashing; the walk catches 65..999.
    """
    try:
        value = json.loads(
            text,
            parse_constant=_no_constant,
            object_pairs_hook=_unique_keys if unique_keys else None,
            parse_float=parse_float,
        )
    except RecursionError as exc:
        raise ValueError("JSON nesting is too deep") from exc
    if json_depth(value) > max_depth:
        raise ValueError("JSON nesting is too deep")
    return value


def canonical_decimal(value: Decimal) -> str:
    """A finite Decimal as plain digits: no exponent, no trailing zeros, ``-0`` -> ``0``."""
    if not value.is_finite():
        raise ValueError("only a finite Decimal has a canonical form")
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def utf8_exceeds(text: str, limit: int) -> bool:
    """Whether ``text`` takes more than ``limit`` bytes as UTF-8, without encoding short text."""
    if len(text) > limit:
        return True
    if len(text) * 4 <= limit:
        return False
    return len(text.encode("utf-8", "surrogatepass")) > limit


__all__ = [
    "QuorumNotMet",
    "MAX_SELECTOR_RAW_CHARS",
    "SelectorParse",
    "parse_selector_reply",
    "selector_tokens",
    "ABSTAIN_REASONS",
    "ACCOUNTING_SIGNALS",
    "DECIMAL_CONTEXT",
    "DECLARED_NAME",
    "EXCLUDE_REASONS",
    "FIELD_PATH",
    "FIELD_SIGNAL_PREFIX",
    "GATE_OBSERVE",
    "JUDGE_SIGNAL",
    "MAX_DECLARED_SIGNALS",
    "MAX_JSON_DEPTH",
    "MAX_JUDGE_REPLY_BYTES",
    "MAX_NARROW_STEPS",
    "MAX_OUTPUT_READ_BYTES",
    "OUTPUT_FIELD",
    "READING_TO_ANSWER",
    "REPLY_ENTROPY_MEAN",
    "REPLY_LOGPROB_KEYS",
    "REPLY_LOGPROB_SUM",
    "REPLY_TOKENS",
    "RESERVED_NAME_PREFIXES",
    "STAGES",
    "AbstainReason",
    "AccountingReader",
    "Answer",
    "AnswerReason",
    "AnswerStatus",
    "ArgsCheck",
    "CallFingerprint",
    "CombineError",
    "CombineInput",
    "Cut",
    "EvidenceKind",
    "ExcludeReason",
    "Extractor",
    "FieldReading",
    "GateBranch",
    "GateCmp",
    "GateOtherwise",
    "InputTooLarge",
    "JudgeReading",
    "JudgeReplyInvalid",
    "MemberSources",
    "MemberStatus",
    "NoVotes",
    "Normalizer",
    "OpArgs",
    "Operator",
    "OperatorDescriptor",
    "OperatorUnknown",
    "ReadingStatus",
    "RecordStatus",
    "ReduceOp",
    "Reducer",
    "Reduction",
    "SelectOp",
    "Selection",
    "SignalOrder",
    "SignalRead",
    "SimilarityMatrix",
    "SimilarityMismatch",
    "SourceDescriptor",
    "SourceRead",
    "SpecInvalid",
    "Stage",
    "StageResult",
    "TallyRow",
    "accepted",
    "answer_status",
    "canonical_decimal",
    "canonical_json",
    "check_output_arg",
    "decode_json_reply",
    "field_signal_value",
    "field_value_text",
    "finite_float",
    "is_signal_key",
    "is_signal_name",
    "json_depth",
    "judge_reply",
    "loads_bounded",
    "no_args",
    "output_field_text",
    "parse_label",
    "parse_scores",
    "rejected",
    "selection_envelope",
    "utf8_exceeds",
    "walk_field_path",
    "with_output",
]
