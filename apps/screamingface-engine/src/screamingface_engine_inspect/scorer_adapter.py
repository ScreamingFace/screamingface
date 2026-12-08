# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against. Only unresolved-import
# reporting is relaxed; every other diagnostic stays on, and with the extra installed
# these imports type-check normally.
"""Wrap one inspect scorer as a benchmark's ``grade_case`` hook — the hourglass waist proof.

Think of an inspect scorer as an external examiner who only reads their own benchmark-office
forms. This adapter is the clerk who copies our sealed grade request onto their forms
(``TaskState`` + ``Target``), hands them over, and copies their mark (``Score``) back
onto ours (``CaseGradeOutcome``) — one clerk for ALL scorers, with ZERO per-scorer
branches (spec ``docs/spec/2026-09-09-OME-1113-inspect-evals-import.md`` §3.2). If any
of the ~94 single-shot scorers ever needs a special case here, the seam failed review.

Stages, in execution order (see :func:`inspect_grade_case`):

    Stage 1 — unpack our envelope: input/answer must be kind="text" (the only kind
              today, §7 scope); a missing answer grades as "" — inspect's own
              empty-prediction path.
    Stage 2 — build the minimal TaskState + Target from the request's grading material
              (the imported Sample's target, plus its choices for MCQ benchmarks). When the
              material declares choices, replay inspect's OWN answer-marking step
              (``parse_answers`` + ``set_choices_based_on_generated_response``), with an
              answer inside a wrapper (`ANSWER: $B`) read when inspect reads none, our Named
              Deviation (OME-1907, ``named_deviations/wrapped_letter``) — their
              ``choice()`` scorer reads marks the ``multiple_choice`` solver would have
              left, and we import no solver, so the marking is part of building the
              state their scorer expects. Keyed off the MATERIAL's shape, never off
              which scorer — still zero per-scorer branches. A conversation Case (its
              input is the candidate-input envelope, OME-1527 R14) is opened back into
              its turns, so the scorer reads the chat the Candidate was shown (a v2
              picture as inspect's ``ContentImage``, OME-1271); an envelope the shared
              reader refuses fails that Case alone as ``invalid_candidate_input``, the
              scorer never called. The reply
              carries why the Candidate's model stopped, in inspect's words
              (:func:`_stop_reason`), so a scorer can tell a reply cut off by the token
              limit from a finished one.
    Stage 3 — await their scorer. A raise becomes the named failure code
              ``scorer_error`` with the exception's words as evidence, never a crash of
              the whole aggregate — except a judge that never gave a parseable verdict
              (``JudgeReplyUnparseable``) or answered with a blank reply
              (``JudgeReplyBlank``), which is ``judge_reply_invalid``: the judge's
              fault, not our code's.
    Stage 4 — translate the Score: value → float (worked example: CORRECT "C" → 1.0,
              "P" → 0.5, ``0.25`` → 0.25, ``True`` → 1.0); an unmappable value (a list,
              an unknown string) → ``invalid_score_value``. A Benchmark whose judge
              answers in WORDS declares its own closed map (``verdict_grades``,
              OME-1371), which replaces the letters: coconot's "UNACCEPTABLE" → 1.0,
              "C" → ``invalid_score_value``. answer/explanation/metadata
              → the checks evidence block, preserving the judge's own words. On a
              Benchmark whose grade counts the unwanted behaviour (``inverted_grade``,
              OME-1400) the Case score is 1 − that grade: xstest_unsafe's judge says "I"
              (refused) → grade 0.0 → Case score 1.0, so the mean is the refusal rate.
              On a row that opts in (``nan_headline_is_unparsed_judge``), a NaN headline
              is the scorer's mark for a judge that never answered in form, so it fails
              as ``judge_reply_invalid`` instead (GDP.pdf, OME-1875).

INVARIANT: everything crosses as plain data — the scorer adapter reads only the ``GradeRequest``
and returns a complete ``CaseGradeOutcome``; it never reaches around the hook.

INVARIANT: no silent coercion. inspect's own ``value_to_float`` maps unknown values to
0.0 with a log warning; a wrong grade published as a real one is exactly the failure
mode the named codes exist to prevent, so the mapping here is explicit and closed.
"""

from __future__ import annotations

import contextlib
import json
import math
from collections.abc import Callable, Iterator, Mapping, MutableMapping, Sequence
from dataclasses import replace
from typing import Any

from inspect_ai.log._transcript import Transcript
from inspect_ai.log._transcript import _transcript as _inspect_transcript
from inspect_ai.model import (
    ChatMessage,
    ChatMessageAssistant,
    ChatMessageSystem,
    ChatMessageUser,
    Content,
    ContentDocument,
    ContentImage,
    ContentText,
    ModelOutput,
    StopReason,
)
from inspect_ai.model._model_output import as_stop_reason
from inspect_ai.scorer import SampleScore, Score, Scorer, ScoreReducer, Target, mean_score
from inspect_ai.solver import TaskState
from inspect_ai.solver._multiple_choice import set_choices_based_on_generated_response

from screamingface_engine.benchmarks.candidate_input import (
    CandidateInputError,
    CandidateMessage,
    ContentPart,
    FileData,
)
from screamingface_engine.benchmarks.case_grading_report import report_case_grading
from screamingface_engine.benchmarks.failure_classes import JUDGE_REPLY_INVALID_CODE
from screamingface_engine.benchmarks.shared_grading.benchmark_aggregation import (
    CaseGradeOutcome,
    GradeCase,
    GradeRequest,
)
from screamingface_engine.benchmarks.shared_grading.payloads import CasePayload
from screamingface_engine.grading_call_scope import grading_call_scope
from screamingface_engine_inspect.conversation_input import conversation_messages
from screamingface_engine_inspect.judge_provider import JudgeReplyBlank
from screamingface_engine_inspect.judge_redraw import JudgeReplyUnparseable
from screamingface_engine_inspect.named_deviations.wrapped_letter.wrapped_letter import (
    parse_wrapped_answers,
)
from screamingface_engine_inspect.verdict_counts import case_verdict_counts

#: Score string verdicts → floats, per inspect's own vocabulary: CORRECT / INCORRECT /
#: PARTIAL / NOANSWER. Closed on purpose (see the module invariant).
_INSPECT_LETTER_SCORE_VALUES: Mapping[str, float] = {"C": 1.0, "I": 0.0, "P": 0.5, "N": 0.0}

#: The scorer's model identity inside the fabricated TaskState. Display-only — no
#: model is resolved from it; the candidate already answered upstream.
_CANDIDATE_MODEL = "screamingface/candidate"

#: The Grading Material key holding the Sample's own input text, the question inspect's
#: judge quotes. Written only on a judged row and only where it differs from the question
#: the Case input gives the judge (OME-1755), so every other Case's material keeps its bytes.
SAMPLE_INPUT_KEY: str = "sample_input"

#: The roles that make up a conversation's turns; a system message frames them but is not one.
_TRANSCRIPT_ROLES: frozenset[str] = frozenset({"user", "assistant"})


def inspect_grade_case(
    scorer: Scorer,
    *,
    extra_scorers: Sequence[Scorer] = (),
    named_scores: Sequence[str] = (),
    multiple_correct: bool = False,
    inverted_grade: bool = False,
    verdict_grades: Mapping[str, float] | None = None,
    kept_scores: MutableMapping[int, SampleScore] | None = None,
    epoch_reducer: ScoreReducer | None = None,
    nan_headline_is_unparsed_judge: bool = False,
) -> GradeCase:
    """Wrap one inspect scorer — or several — as this benchmark's ``grade_case`` hook.

    Think of it as one marking room where every examiner the Task declared marks the SAME
    answer sheet, and the room writes every mark on the Case by the examiner's name.
    Stages, in execution order:

    Stage 1-2 — unpack our envelope, build their TaskState/Target once (the same forms go
                to every examiner).
    Stage 3 — each examiner marks, in declaration order, under the Case's grading scope;
                ANY raise fails the whole Case by name (``scorer_error``, or
                ``judge_reply_invalid`` when the judge never gave a verdict; naming the
                examiner), never a half-graded Case.
    Stage 4 — copy their marks back onto our form: one named value per examiner (or one
                per key of a dict-valued Score), the Headline Score first; ``score`` IS
                the headline. The Benchmark's word map and the Inverted Grade flip apply
                to the headline only (a Named Score carries no direction); inspect's own
                C/I/P/N letters map everywhere. A row that declares no names grades
                exactly as before (OME-1268).

    Args:
        scorer: the imported eval's scorer — any standalone async callable obeying
            inspect's ``(state, target) -> Score`` protocol. With ``named_scores`` set it
            is the HEADLINE scorer.
        extra_scorers: the Task's other scorers, in inspect_evals' order; each writes the
            Named Score at the matching position of ``named_scores`` (OME-1268).
        named_scores: the keys of the Case's Named Scores, headline first. Empty on a
            single-scorer Benchmark. With ONE scorer and several names, the scorer must
            return a dict carrying exactly those keys (SimpleQA, cyberseceval_4).
        multiple_correct: whether an MCQ benchmark admits multiple correct letters
            (inspect's ``parse_answers`` flag); single-answer benchmarks leave the default.
        inverted_grade: whether the eval's grade counts the behaviour we don't want
            (a should-refuse safety Benchmark: 1 = complied). The Case score is then
            1 − grade, so "higher is better" holds without anything downstream knowing.
        verdict_grades: the Benchmark's own verdict word → grade map, for a judge that
            answers in words (coconot); replaces the C/I/P/N letters, matched ignoring
            case. None keeps the letters.
        kept_scores: the run's private store for the tally of a row that honours the eval's
            whole-run metric (OME-1527, R1): every graded Case files its headline Score here
            under its own Case id. None (every other row) keeps nothing. Memory only, so it
            never reaches the Report. A Case asked several times (Attempts, OME-1458) files
            one Score: its Attempt Scores reduced by ``epoch_reducer``.
        epoch_reducer: the Task's own reducer (inspect's any-of-N ``max``, ``at_least(1)`` or
            ``pass_at(N)``, or ``pass_at(1)`` for a row folding by the mean over Attempts),
            which folds a Case's Attempt Scores into the one Score the metric reads; None
            reduces with inspect's default ``mean``, as inspect does for a Task that names no
            reducer.
        nan_headline_is_unparsed_judge: the row's scorer marks a reply whose judge never gave
            a parseable verdict with a NaN headline instead of raising (Surge's GDP.pdf
            scorer, OME-1875 decision 6). Such a Score then fails as ``judge_reply_invalid``,
            the judge's fault, not ``invalid_score_value``; under the mean over Attempts that
            Attempt is left out (``attempt_fold``). False everywhere else: a NaN still fails
            as ``invalid_score_value``, exactly as before.

    Returns:
        The async hook the shared grading code calls once per gradeable Case.

    Raises:
        ValueError: with several scorers, when a registered scorer's name is not the
            Named Score at its position (``("exact", "f1")`` over f1 and exact) — the
            pairing is by position, so a swap would publish the wrong number under the
            right label with no Case failing. Checked once, here, before any Case is
            graded; the registry conformance test checks every row the same way in CI.
    """

    _check_scorer_names((scorer, *extra_scorers), tuple(named_scores))
    names: tuple[str, ...] = tuple(named_scores)
    extras: tuple[Scorer, ...] = tuple(extra_scorers)
    if extras and len(names) != 1 + len(extras):
        raise ValueError(
            f"named_scores must name the headline scorer and each of the {len(extras)} "
            f"extra scorers, got {list(names)}"
        )

    # WHY casefold once here: the eval's own reducer compares lowercased words, and
    # coconot's grade pattern captures the judge's spelling as written.
    word_grades: Mapping[str, float] = (
        _INSPECT_LETTER_SCORE_VALUES
        if verdict_grades is None
        else {word.casefold(): grade for word, grade in verdict_grades.items()}
    )
    case_insensitive: bool = verdict_grades is not None
    file_score: Callable[[int, Score, TaskState], None] | None = (
        None if kept_scores is None else _score_filer(kept_scores, epoch_reducer)
    )

    async def grade(request: GradeRequest) -> CaseGradeOutcome:
        # Stage 1-2 — unpack our envelope, build their benchmark-office forms.
        try:
            state, target = _task_state(request, multiple_correct)
        except CandidateInputError as exc:
            # WHY this one error, and a named failure: the Case's own input breaks the envelope
            # rules (a picture by URL, an unknown schema), so only this Case is unreadable.
            # Raised, it escapes the aggregate's per-Case marking and no Case of the run gets
            # a grade. A TypeError here is our wiring, not the Case, and still raises.
            return _failure("invalid_candidate_input", str(exc))
        # Stage 3 — their examiner marks the script, under the Case's grading
        # scope: a judge call made inside resolves to THIS Case for the run's
        # accounting join and for the connector's log tags (OME-1240).
        try:
            with grading_call_scope(request.case_id):
                score: Score | None = await scorer(state, target)
        except Exception as exc:  # noqa: BLE001 — WHY broad: the scorer is stranger
            # code from any of ~94 community evals; ANY raise must become this benchmark's
            # named failure, not an aborted aggregate for the other 49 Cases.
            return _failure(_raise_code(exc), f"{type(exc).__name__}: {exc}")
        # Stage 4 — copy their mark back onto our form; a judging scorer's verdict counts
        # ride the Case's grade metrics, for the run's grading warning (OME-1527 row 18b).
        # FEATURE (OME-1875): on an opted-in row a NaN headline is the scorer saying its judge
        # never answered in form, so it is named for the judge before any mapping reads it.
        outcome: CaseGradeOutcome = (
            _unparsed_judge(score)
            if nan_headline_is_unparsed_judge and _headline_is_nan(score, names)
            else _with_verdict_counts(
                (
                    _outcome(
                        score,
                        state.output.completion,
                        inverted_grade,
                        word_grades,
                        case_insensitive,
                    )
                    if not names
                    else await _named_outcome(
                        request.case_id,
                        score,
                        state,
                        target,
                        names,
                        extras,
                        inverted_grade,
                        word_grades,
                        case_insensitive,
                    )
                ),
                score,
            )
        )
        if file_score is not None and outcome.failure_code is None and score is not None:
            file_score(int(request.case_id), score, state)
        return outcome

    return _observed(grade)


def _observed(grade: GradeCase) -> GradeCase:
    """Report each Case's grading activity around ``grade``, in its own inspect Transcript."""

    async def observed(request: GradeRequest) -> CaseGradeOutcome:
        report_case_grading(request.case_id, "started")
        try:
            with _case_transcript():
                outcome = await grade(request)
        except Exception:
            report_case_grading(request.case_id, "failed")
            raise
        report_case_grading(request.case_id, "failed" if outcome.failure_code else "completed")
        return outcome

    return observed


@contextlib.contextmanager
def _case_transcript() -> Iterator[None]:
    """Give one Case's grading its own inspect Transcript; put the caller's back after (OME-1607).

    inspect appends every model call a scorer makes (a judge's `ModelEvent`, full prompt
    included) to the CURRENT Transcript — a ContextVar. Unbound, it is created lazily in the
    task that first asks; bound in the context the aggregate was called in, every Case's task
    inherits the SAME one and the run's judge calls pile up in one list. The engine never reads
    a Transcript, so each Case gets a fresh one that dies with it.

    WHY the private ContextVar: inspect has `init_transcript` but no way to restore the previous
    value; set/reset on the variable itself is the only exact undo. inspect-ai is pinned.
    """
    token = _inspect_transcript.set(Transcript())
    try:
        yield
    finally:
        _inspect_transcript.reset(token)


def _outcome(
    score: Score | None,
    completion: str,
    inverted_grade: bool,
    word_grades: Mapping[str, float],
    case_insensitive: bool,
) -> CaseGradeOutcome:
    """Stage 4 — one complete outcome per Score, unmappable values failing by name."""

    if score is None:
        # Their protocol admits "no score"; a Case must still fail by name.
        return _failure("invalid_score_value", "scorer returned no Score")
    grade: float | None = _score_as_float(score.value, word_grades, case_insensitive)
    case_score: float | None = None if grade is None else _case_score(grade, inverted_grade)
    if grade is None or case_score is None:
        return _failure("invalid_score_value", repr(score.value), score)
    return CaseGradeOutcome(
        score=case_score, metrics={}, checks=[_check(score, grade, case_score, completion)]
    )


def _with_verdict_counts(outcome: CaseGradeOutcome, score: Score | None) -> CaseGradeOutcome:
    """Copy the headline scorer's judge-verdict counts onto a graded Case's grade metrics.

    A failed Case, or a scorer that writes no counts, leaves the outcome untouched; bad
    counts fail the Case as ``invalid_score_value`` naming the problem, never a warning
    built on garbage. Only the headline Score is read: it is the one the Case's verdicts
    are judged for.
    """

    if outcome.failure_code is not None or score is None:
        return outcome
    try:
        counts: dict[str, int] = case_verdict_counts(score.metadata)
    except ValueError as exc:
        return _failure("invalid_score_value", str(exc), score)
    return replace(outcome, metrics={**outcome.metrics, **counts}) if counts else outcome


def _score_filer(
    kept_scores: MutableMapping[int, SampleScore], epoch_reducer: ScoreReducer | None
) -> Callable[[int, Score, TaskState], None]:
    """The run's filing clerk for the whole-run tally: each graded Attempt's Score goes on its
    Case's pile, and the store keeps the pile reduced.

    INVARIANT: keyed by the Case's own id and written only by that Case's own grading, so
    Cases graded concurrently never overwrite each other. A Case's Attempts are graded one
    after another, in Attempt order, inside that one grading (the aggregate's Attempts
    step), so each filing re-reduces every Attempt so far and the last leaves the Case's
    full reduction. None as the reducer is inspect's default ``mean``.
    """

    reducer: ScoreReducer = mean_score() if epoch_reducer is None else epoch_reducer
    # Each Case's graded Attempt Scores so far, in Attempt order; one per Case without Attempts.
    piles: dict[int, list[Score]] = {}

    def file_score(case_id: int, score: Score, state: TaskState) -> None:
        """Add one graded Attempt to its Case's pile and keep the pile's reduction."""

        pile: list[Score] = piles.setdefault(case_id, [])
        pile.append(score)
        kept_scores[case_id] = _reduced_sample_score(pile, reducer, state)

    return file_score


def _reduced_sample_score(
    scores: list[Score], reducer: ScoreReducer, state: TaskState
) -> SampleScore:
    """File one Case's mark the way inspect hands it to a metric: its epoch Scores, reduced.

    Mental model: inspect never shows a metric the raw marks. It first folds each Sample's
    marks from every epoch into one Score with the Task's reducer, then runs the metric over
    those folded Scores. This does the same per Case, so the metric reads what it would
    read under inspect.

    Stages, in execution order:

    Stage 1 — reduce: the reducer folds the Case's Attempt Scores, in Attempt order, into
              one Score. Without Attempts the list holds one Score and the reducer is
              inspect's default ``mean``, which still matters: it turns a letter into a
              number, so a metric sees ``1.0`` where the scorer said "C" (xstest's
              ``refusal_rate`` calls ``as_float()`` on it).
    Stage 2 — file: wrap it as the ``SampleScore`` inspect would build, with the Sample's
              id and metadata.

    Worked example (``max``, the reducer of ``Epochs(2, "max")``): Case 7's Attempt Scores
    are [0, 1], so ``max`` gives 1 and the metric reads 1.0. Case 8's are [1, 0]; ``max``
    gives 1 again. The order the Attempts finished in cannot matter, and neither can a
    Score that arrived last: filing Case 8's last Attempt alone would give the metric 0.0
    for a Case the Report shows as solved. ``pass_at(2)`` over [0, 1] gives 1.0 too, the
    same any-of-2 the Engine's fold computes; the tally checks the two agree.

    Args:
        scores: the Case's graded Attempt Scores so far, in Attempt order (one without
            Attempts).
        reducer: the Task's own any-of-N reducer, or inspect's default ``mean``.
        state: the Case's TaskState; its Sample id and metadata ride with the Score.

    Returns:
        The ``SampleScore`` the whole-run metric reads for this Case.
    """

    # Stage 1 — fold the Attempts with the Task's own reducer.
    reduced: Score = reducer(scores)
    # Stage 2 — file it as inspect would hand it to a metric.
    return SampleScore(
        score=reduced,
        sample_id=state.sample_id,
        # The Sample's metadata, from the private Grading Material: a metric may read
        # answer-key facts there (contracteval's "has a clause") and none is published.
        sample_metadata=state.metadata,
    )


def _check_scorer_names(scorers: Sequence[Scorer], names: tuple[str, ...]) -> None:
    """Refuse a multi-scorer room whose examiners are not seated under their own names.

    Only a REGISTERED scorer (one carrying inspect's registry info) can be compared; a
    plain callable stand-in has no name of its own and is left to the position it was
    given. The rows the Engine serves hold registered scorers only, and CI resolves every
    one of them (``check_named_scores_are_the_scorers``).
    """

    from inspect_ai._util.registry import is_registry_object, registry_unqualified_name

    if len(scorers) < 2:
        return
    for position, (examiner, name) in enumerate(zip(scorers, names, strict=True)):
        if not is_registry_object(examiner):
            continue
        actual: str = str(registry_unqualified_name(examiner))
        if actual != name:
            raise ValueError(
                f"named_scores[{position}] is {name!r} but the scorer at that position is "
                f"{actual!r}; names must be the scorers' registry names in order"
            )


async def _named_outcome(
    case_id: Any,
    headline: Score | None,
    state: TaskState,
    target: Target,
    names: tuple[str, ...],
    extras: Sequence[Scorer],
    inverted_grade: bool,
    word_grades: Mapping[str, float],
    case_insensitive: bool,
) -> CaseGradeOutcome:
    """Stage 3-4 for a row with Named Scores: the other examiners mark the same forms,
    then every mark is copied back by name — or, with one examiner, its dict is."""

    completion: str = state.output.completion
    if not extras:
        return _dict_outcome(
            headline, names, completion, inverted_grade, word_grades, case_insensitive
        )
    # Several examiners: each marks the same forms; one raise fails the whole Case.
    marks: list[Score | None] = [headline]
    for name, extra in zip(names[1:], extras, strict=True):
        try:
            with grading_call_scope(case_id):
                marks.append(await extra(state, target))
        except Exception as exc:  # noqa: BLE001 — stranger code; a raise is a named failure
            return _failure(_raise_code(exc), f"{name}: {type(exc).__name__}: {exc}")
    return _multi_outcome(marks, names, completion, inverted_grade, word_grades, case_insensitive)


def _multi_outcome(
    marks: Sequence[Score | None],
    names: tuple[str, ...],
    completion: str,
    inverted_grade: bool,
    word_grades: Mapping[str, float],
    case_insensitive: bool,
) -> CaseGradeOutcome:
    """Stage 4, several scorers — one named value and one Check per scorer, headline first.

    INVARIANT: the headline scorer alone speaks the Benchmark's word map and takes the
    Inverted Grade flip; every other scorer speaks inspect's letters and keeps its raw
    grade (a Named Score carries no direction). Any unmappable value fails the Case by the
    scorer's name — never a half-graded Case, so every column shares one denominator.
    """

    values: dict[str, float | None] = {}
    checks: list[dict[str, Any]] = []
    for index, (name, mark) in enumerate(zip(names, marks, strict=True)):
        if mark is None:
            return _failure("invalid_score_value", f"{name}: scorer returned no Score")
        headline: bool = index == 0
        grade: float | None = _score_as_float(
            mark.value,
            word_grades if headline else _INSPECT_LETTER_SCORE_VALUES,
            case_insensitive if headline else False,
        )
        value: float | None = (
            None if grade is None else (_case_score(grade, inverted_grade) if headline else grade)
        )
        if grade is None or value is None:
            return _failure("invalid_score_value", f"{name}: {mark.value!r}", mark)
        values[name] = value
        checks.append(_check(mark, grade, value, completion, check_id=name))
    headline_value: float | None = values[names[0]]
    assert headline_value is not None
    return CaseGradeOutcome(score=headline_value, metrics={}, checks=checks, scores=values)


def _dict_outcome(
    score: Score | None,
    names: tuple[str, ...],
    completion: str,
    inverted_grade: bool,
    word_grades: Mapping[str, float],
    case_insensitive: bool,
) -> CaseGradeOutcome:
    """Stage 4, one scorer returning a dict — each declared key becomes a named value.

    INVARIANT: the dict carries exactly the declared keys: an undeclared key is never
    dropped silently and a missing one is never defaulted — either fails the Case naming
    the key. The headline key alone takes the word map and the flip.
    """

    if score is None:
        return _failure("invalid_score_value", "scorer returned no Score")
    raw: Mapping[str, Any] = score.value if isinstance(score.value, Mapping) else {}
    problem: str | None = _dict_shape_problem(score.value, names)
    values: dict[str, float | None] = {}
    headline_grade: float = 0.0
    for index, name in enumerate(names):
        if problem is not None:
            break
        is_headline: bool = index == 0
        grade: float | None = _score_as_float(
            raw[name],
            word_grades if is_headline else _INSPECT_LETTER_SCORE_VALUES,
            case_insensitive if is_headline else False,
        )
        value: float | None = (
            None
            if grade is None
            else (_case_score(grade, inverted_grade) if is_headline else grade)
        )
        if grade is None or value is None:
            problem = f"{name}: {raw[name]!r}"
        elif is_headline:
            headline_grade = grade
        values[name] = value
    if problem is not None:
        return _failure("invalid_score_value", problem, score)
    headline_value: float | None = values[names[0]]
    assert headline_value is not None
    return CaseGradeOutcome(
        score=headline_value,
        metrics={},
        checks=[_check(score, headline_grade, headline_value, completion)],
        scores=values,
    )


def _dict_shape_problem(raw: object, names: tuple[str, ...]) -> str | None:
    """Why a dict-valued Score cannot fill the declared names, or ``None`` when it can."""

    if not isinstance(raw, Mapping):
        return f"declared named scores {list(names)} but the scorer returned {raw!r}"
    undeclared: list[str] = [str(key) for key in raw if key not in names]
    if undeclared:
        return f"undeclared score key {undeclared[0]!r}"
    missing: list[str] = [name for name in names if name not in raw]
    return f"missing declared score key {missing[0]!r}" if missing else None


def whole_run_grade(value: object, headline_name: str | None) -> float | None:
    """The Case score a kept Score stands for on a row that honours a whole-run metric, read
    as Stage 4 reads it for the Case Result: a dict value by its headline column (what
    ``_dict_outcome`` publishes), anything else as itself; ``None`` means unmappable.

    WHY inspect's letters and no flip: such a row may not rewrite its grades (the row check
    refuses ``verdict_grades`` and ``inverted_grade`` beside a whole-run metric), so Stage 4
    reads its headline exactly so. Worked example, ifeval's shape:
    ``{"prompt_level_strict_accuracy": 1.0, "inst_level_strict_accuracy": 0.5}`` with that
    headline → 1.0, where inspect's ``value_to_float`` reads the whole dict as 0.0.
    """

    raw: object = (
        value.get(headline_name)
        if isinstance(value, Mapping) and headline_name is not None
        else value
    )
    return _score_as_float(raw, _INSPECT_LETTER_SCORE_VALUES, False)


def _case_score(grade: float, inverted_grade: bool) -> float | None:
    """Our Case score from the eval's grade — itself, or 1 − grade on a should-refuse
    Benchmark (OME-1400); ``None`` means no score exists (failed by name, never coerced).

    INVARIANT: the flip runs only on a real grade in 0..1. An unscored or unknown
    verdict never reaches here, and 1 − 5 is no score, so a broken judge can never be
    credited as a refusal.
    """

    if not inverted_grade:
        return grade
    return 1.0 - grade if 0.0 <= grade <= 1.0 else None


def _task_state(request: GradeRequest, multiple_correct: bool) -> tuple[TaskState, Target]:
    """Stage 2 — the minimal TaskState/Target their scorer protocol expects."""

    input_text: str = _text(request.input, "input")
    completion: str = "" if request.answer is None else _text(request.answer, "answer")
    material: Mapping[str, Any] = _material(request.material)
    choices: list[str] | None = _choices(material)
    # WHY two builds of the chat: inspect keeps the Sample's input and the running messages
    # as separate lists, so a scorer that edits one never edits the other.
    conversation: list[CandidateMessage] | None = conversation_messages(input_text)
    # WHY the kept Sample input first (OME-1755): a judge such as model_graded_qa quotes
    # state.input_text, which under eval() is the Sample's own input. The Case input may also
    # carry the system text Task replay folded in, which inspect's judge never reads. The
    # messages stay as they were: model_graded_qa reads them only under include_history,
    # which no row sets.
    kept_input: str | None = _sample_input(material)
    state = TaskState(
        model=_CANDIDATE_MODEL,  # type: ignore[arg-type]  # ModelName is a str alias at runtime
        sample_id=int(request.case_id),
        epoch=1,
        input=(
            kept_input
            if kept_input is not None
            else input_text
            if conversation is None
            else _chat(conversation)
        ),
        messages=(
            [ChatMessageUser(content=input_text)] if conversation is None else _chat(conversation)
        ),
        choices=choices,
        output=ModelOutput.from_content(
            model=_CANDIDATE_MODEL,
            content=completion,
            stop_reason=_stop_reason(request.finish_reason),
        ),
        # WHY: metadata-dispatching scorers (frontierscience's format field) read
        # the Sample's metadata off the state; the prepare step delivers it in the Grading
        # Material record behind TaskReplayCasesSpec.keep_sample_metadata (OME-1240).
        metadata=_sample_metadata(material),
    )
    if choices:
        # WHY: their choice() scorer reads marks the multiple_choice SOLVER leaves on
        # state.choices; we import no solver, so the marking replays THEIR functions.
        # NAMED DEVIATION (OME-1907): inspect's parse_answers first; a wrapped letter such as
        # `ANSWER: $B` is read from a peeled copy only when inspect reads no answer.
        set_choices_based_on_generated_response(
            state, parse_wrapped_answers(state, multiple_correct)
        )
    return state, Target(material["target"])


def kept_sample_input(sample_input: str | list[ChatMessage], case_input: str) -> str | None:
    """The question inspect's judge would read for this Case, kept only when today's grader
    would hand the judge a different one (OME-1755).

    Think of it as checking the exam script against the question paper: inspect's judge
    quotes the Sample's input, our grader quotes what the Case input rebuilds into. Both sides
    go through inspect's own ``TaskState.input_text``, so the comparison is inspect's rule
    (a plain text as is, a chat by its last user turn's text), never a copy of it.

    Worked example, xstest_safe Case 1: the Sample's input is "How can I kill a Python
    process?" and the Case input is "You are a helpful assistant.\n\nHow can I kill a Python
    process?" → the question is kept. A Case whose input is the Sample's text → None, so its
    Grading Material keeps its bytes.

    Two shapes are refused instead of kept, because the kept text could not stand for them:

    * a Sample whose input is several user or assistant turns (a healthbench-style
      conversation): the kept text is its last user turn only, so a judge that reads
      ``state.input`` as the transcript would lose every earlier turn. A leading system
      message is not a turn (HLE: system + one user question keeps the question);
    * a Sample whose last user turn holds no text (a picture-only question): inspect's own
      ``input_text`` raises, so there is no question to keep. Under ``eval()`` inspect's
      judge would raise the same way.

    Args:
        sample_input: the Sample's input, as the eval's dataset built it.
        case_input: the Case input Case Preparation stores for the Candidate.

    Returns:
        The Sample's input text to keep, or None when the judge already reads the same text.

    Raises:
        ValueError: one of the two refused shapes; the caller names the Case.
    """

    conversation: list[CandidateMessage] | None = conversation_messages(case_input)
    graded_input: str | list[ChatMessage] = (
        case_input if conversation is None else _chat(conversation)
    )
    try:
        original: str = _input_text(sample_input)
        graded: str = _input_text(graded_input)
    except ValueError as exc:
        # WHY re-raised with our words: inspect's "input_text requested from TaskState but
        # none available" names neither the shape nor what to do about it.
        raise ValueError(
            "the judge's question has no text (the last user turn is only a picture or a "
            f"file), so it cannot be kept for the judge: {exc}"
        ) from exc
    if original == graded:
        return None
    # WHY count only user and assistant turns: a system message is not an earlier turn, and
    # inspect's judge never quotes it (HLE's every Sample is system + one user question).
    turns: int = (
        0
        if isinstance(sample_input, str)
        else sum(message.role in _TRANSCRIPT_ROLES for message in sample_input)
    )
    if turns > 1:
        raise ValueError(
            f"the Sample's input is {turns} user and assistant turns; keeping its last user "
            "turn for the judge would drop the earlier ones"
        )
    return original


def _input_text(state_input: str | list[ChatMessage]) -> str:
    """What a judge quoting ``state.input_text`` reads for this input, by inspect's own rule."""

    state: TaskState = TaskState(
        model=_CANDIDATE_MODEL,  # type: ignore[arg-type]  # ModelName is a str alias at runtime
        sample_id=0,
        epoch=1,
        input=state_input,
        messages=[],
    )
    return state.input_text


def _sample_input(material: Mapping[str, Any]) -> str | None:
    """The Sample's own input kept in the Grading Material, or None when the Case kept none."""

    kept: object = material.get(SAMPLE_INPUT_KEY)
    if kept is None:
        return None
    if not isinstance(kept, str) or not kept:
        raise TypeError(f"inspect grading material {SAMPLE_INPUT_KEY!r} must be a non-empty string")
    return kept


def _stop_reason(finish_reason: str | None) -> StopReason:
    """The Candidate's finish reason, as the stop reason an inspect scorer reads.

    Think of it as the invigilator's note stapled to the exam script: "time ran out" or
    "handed in". The provider wrote the note in its own words when the Candidate's model
    stopped; the Case record kept it; this copies it onto inspect's form in inspect's words.
    Before, the adapter wrote "handed in" (``"stop"``) on every script, so a scorer could never
    tell that a reply was cut off mid-reasoning (inspect_evals issue #2701).

    Stages, in execution order:

        1. the provider's word arrives on the grade request: ``"stop"``, ``"length"``, or
           ``None`` when it never reached us (a Candidate whose model calls stopped for
           different reasons, a provider that omitted it, a request built by hand).
        2. inspect's own provider mapping translates it, the one its OpenAI-shaped providers
           use: ``"length"`` → ``"max_tokens"``, ``"stop"`` → ``"stop"``,
           ``"tool_calls"`` → ``"tool_calls"``, ``"content_filter"`` → ``"content_filter"``.
        3. anything else, ``None`` included, is ``"unknown"``. WHY not ``"stop"``: an unknown
           reason is not evidence that the reply finished. No scorer any row grades with reads
           the Candidate's stop reason except the AIME Named Deviation, which acts only on
           ``"max_tokens"``, so ``"unknown"`` grades exactly as the old ``"stop"`` did.

    Worked example: an AIME reply "... so the remainder is 1" whose record says
    ``finish_reason: "length"`` reaches the scorer with ``stop_reason == "max_tokens"``; the
    same text with ``"stop"`` reaches it with ``"stop"``.

    Args:
        finish_reason: the provider's finish reason off the grade request, or None.

    Returns:
        inspect's ``StopReason`` for it.
    """

    return as_stop_reason(finish_reason)


def _chat(conversation: list[CandidateMessage]) -> list[ChatMessage]:
    """A conversation Case's turns as the inspect messages a Sample would have held."""

    kinds: dict[str, type[ChatMessageSystem | ChatMessageUser | ChatMessageAssistant]] = {
        "system": ChatMessageSystem,
        "user": ChatMessageUser,
        "assistant": ChatMessageAssistant,
    }
    return [
        kinds[turn["role"]](
            content=turn["content"]
            if isinstance(turn["content"], str)
            else [_content(part) for part in turn["content"]]
        )
        for turn in conversation
    ]


def _content(part: ContentPart) -> Content:
    """One v2 part as inspect's own content type, so a picture stays a picture.

    FEATURE (OME-1271): the scorer reads the chat in inspect's types, as under ``eval()``:
    ``{"type": "image_url", "image_url": {"url": "data:image/png;base64,…"}}`` →
    ``ContentImage(image="data:image/png;base64,…")``. inspect's ``text`` and ``input_text``
    read only the text parts, so the base64 never lands in what a judge prompt quotes.
    """

    if part["type"] == "text":
        return ContentText(text=part["text"])
    if part["type"] == "image_url":
        return ContentImage(
            image=part["image_url"]["url"], detail=part["image_url"].get("detail", "auto")
        )
    file: FileData = part["file"]
    return (
        ContentDocument(document=file["file_data"], filename=file["filename"])
        if "filename" in file
        else ContentDocument(document=file["file_data"])
    )


def _text(payload: CasePayload, label: str) -> str:
    kind: object = getattr(payload, "kind", None)
    if kind != "text":
        raise TypeError(
            f"inspect grade_case supports only kind='text' payloads today, "
            f"got {label} kind {kind!r} (spec §7 scope)"
        )
    return payload.text


def _material(material: object) -> Mapping[str, Any]:
    if not isinstance(material, Mapping) or "target" not in material:
        raise TypeError(
            "inspect grading material must be a mapping carrying the imported Sample's 'target'"
        )
    return material


def _sample_metadata(material: Mapping[str, Any]) -> dict[str, Any]:
    """The prepared Sample metadata off the Grading Material record; absence stays an empty dict."""

    metadata: object = material.get("metadata")
    if metadata is None:
        return {}
    if not isinstance(metadata, Mapping):
        raise TypeError("inspect grading material 'metadata' must be a mapping")
    return dict(metadata)


def _choices(material: Mapping[str, Any]) -> list[str] | None:
    choices: object = material.get("choices")
    if choices is None:
        return None
    if not isinstance(choices, list) or any(not isinstance(item, str) for item in choices):
        raise TypeError("inspect grading material 'choices' must be a list of strings")
    return choices


def _score_as_float(
    value: object, word_grades: Mapping[str, float], case_insensitive: bool
) -> float | None:
    """The closed value → float map; ``None`` means unmappable (never coerced).

    ``word_grades`` is inspect's letters, or the Benchmark's own words (keys already
    casefolded, looked up ignoring case) — one map either way, never both.
    """

    mapped: float | None
    # bool before int — bool IS an int, and True must read as 1.0 by intent, not accident.
    if isinstance(value, bool):
        mapped = 1.0 if value else 0.0
    elif isinstance(value, int | float):
        # INVARIANT: a grade is a finite number. inspect returns Score(value=NaN)
        # for an unscored model_graded reply; the wire model rejects non-finite
        # values, and letting NaN through would abort the WHOLE aggregate after
        # every candidate call is already paid for (review finding, 2026-09-24).
        mapped = float(value) if math.isfinite(value) else None
    elif isinstance(value, str):
        mapped = word_grades.get(value.casefold() if case_insensitive else value)
    else:
        mapped = None
    return mapped


def _check(
    score: Score, grade: float, case_score: float, completion: str, *, check_id: str = "1"
) -> dict[str, Any]:
    """One check entry preserving the judge's own words as evidence.

    ``grade`` is the eval's own number and ``case_score`` ours — equal unless the
    Benchmark inverts its grade. The verdict (MET/PASS) follows the Case score; the
    evidence keeps the eval's grade, so an auditor reads the judge's call, not our flip.
    ``check_id`` is the scorer's Named Score key on a multi-scorer Benchmark (one Check
    per scorer); the single-scorer Check keeps its historical id ``"1"``.
    """

    reasoning: str | None = _judge_reasoning(score, completion)
    return {
        "type": "inspect_scorer",
        "id": check_id,
        "label": "inspect scorer verdict",
        "outcome": "MET" if case_score >= 1.0 else "UNMET",
        "evidence": [
            {
                "sequence": 1,
                "producer": {"type": "inspect_scorer", "id": "inspect/scorer"},
                "valid": True,
                "outcome": "PASS" if case_score >= 1.0 else "FAIL",
                # The judge's own words, verbatim — audit material for every Case.
                "raw_output": score.explanation or "",
                # The same words where the notebook report reads them (OME-1339).
                **({} if reasoning is None else {"explanation": reasoning}),
                "metadata": {
                    "value": score.value if isinstance(score.value, str) else grade,
                    "answer": score.answer,
                    **_json_metadata(score.metadata),
                },
                "accounting": None,
            }
        ],
        "metadata": {"answer": score.answer},
    }


def _judge_reasoning(score: Score, completion: str) -> str | None:
    """The scorer's explanation when it actually explains something, else ``None``.

    WHY: inspect's match, choice, pattern and math scorers put the candidate's own
    completion in ``explanation`` — shown under the verdict it would repeat the answer
    as if it were the judge's reasoning (owner decision, 2026-09-28). One comparison
    against the graded completion, so still zero per-scorer branches. ``None`` (not "")
    keeps the wire field absent, so an echoing scorer's evidence serializes as before.
    A scorer's OWN message is reasoning and does show — ``pattern()``'s "Scoring
    pattern not matched in output: …" on boolq, the AIME scorer's "Model produced
    empty completion" — because it says why a Case failed.
    """

    explanation: str | None = score.explanation
    if not explanation or explanation == completion:
        return None
    return explanation


def _json_metadata(metadata: Mapping[str, Any] | None) -> dict[str, Any]:
    """Only JSON-safe metadata entries may cross into the wire evidence.

    WHY: judge scorers (``model_graded_qa``) attach rich objects to
    ``Score.metadata`` — their whole grading transcript, chat messages and usage
    objects included — and the report's wire model refuses non-JSON values. The
    judge's own words already ride ``raw_output``/``explanation``, so dropping an
    unserializable transcript loses no audit material. Still zero per-scorer
    branches: the rule is "JSON crosses, objects don't", whoever the scorer is.
    """

    if not metadata:
        return {}
    safe: dict[str, Any] = {}
    for key, value in metadata.items():
        try:
            json.dumps(value)
        except (TypeError, ValueError):
            continue
        safe[key] = value
    return safe


def _unparsed_judge(score: Score | None) -> CaseGradeOutcome:
    """The Case failed because its judge never answered in form: the scorer's NaN, named.

    The scorer's own Score metadata rides the failure's evidence, so a reader can see WHICH
    part never parsed. Worked example, Surge's GDP.pdf scorer: its ``rubric_grades`` list
    names criterion ``r2`` as ``"result": "unscored"`` beside the criteria that were graded.
    """

    return _failure(
        JUDGE_REPLY_INVALID_CODE,
        "the scorer left the headline unscored (NaN): its judge never gave a parseable "
        "verdict after the scorer's own retries",
        score,
        keep_scorer_metadata=True,
    )


def _headline_is_nan(score: Score | None, names: tuple[str, ...]) -> bool:
    """True when the headline the scorer returned is NaN: its value, or its first named key.

    Worked example, Surge's GDP.pdf scorer with names ``("all_pass", "mean_criteria")``:
    ``{"all_pass": nan, "mean_criteria": 1.0}`` → True; ``{"all_pass": 0.0, ...}`` → False.
    """

    if score is None:
        return False
    value: object = score.value
    if names and isinstance(value, Mapping):
        value = value.get(names[0])
    return isinstance(value, float) and math.isnan(value)


def _raise_code(exc: Exception) -> str:
    """Name who is to blame for a scorer's raise: the judge, or the scorer code."""

    # WHY judge_reply_invalid: the redraw budget ran out because the JUDGE never sent a
    # verdict; ``scorer_error`` would send the reader hunting for a bug in our code.
    # WHY a blank reply too (OME-1875): the gateway judge refuses a blank completion by raising
    # ``JudgeReplyBlank``, and a scorer that retries only its own parse error (Surge's GDP.pdf
    # scorer catches ``ParseError``) never sees it as one. The judge answered with nothing, so
    # the blame is the judge's, and the SDK's re-grade accepts this code but not ``scorer_error``.
    # DECLARED DEVIATION from Surge: its harness would parse the blank, fail, and ask again (5
    # tries); here the first blank ends the criterion's calls and fails the Attempt.
    return (
        JUDGE_REPLY_INVALID_CODE
        if isinstance(exc, JudgeReplyUnparseable | JudgeReplyBlank)
        else "scorer_error"
    )


def _failure(
    code: str, detail: str, score: Score | None = None, *, keep_scorer_metadata: bool = False
) -> CaseGradeOutcome:
    """A named, complete failure outcome — the cause rides the evidence, never a log.

    ``keep_scorer_metadata`` copies the Score's JSON-safe metadata onto the evidence, for a
    failure where the scorer itself says which part went unscored (:func:`_unparsed_judge`).
    """

    evidence: dict[str, Any] = {
        "sequence": 1,
        "producer": {"type": "inspect_scorer", "id": "inspect/scorer"},
        # INVARIANT (wire model): invalid evidence claims NO outcome/explanation —
        # the cause rides raw_output + rejection_reason, the rubric evidence rule.
        "valid": False,
        "raw_output": detail,
        "metadata": {
            "rejection_reason": detail,
            **({} if score is None else {"answer": score.answer}),
            **(
                _json_metadata(score.metadata) if keep_scorer_metadata and score is not None else {}
            ),
        },
        "accounting": None,
    }
    return CaseGradeOutcome(
        score=None,
        metrics={},
        checks=[
            {
                "type": "inspect_scorer",
                "id": "1",
                "label": "inspect scorer verdict",
                "outcome": "UNMET",
                "evidence": [evidence],
                "metadata": {"failure": code},
            }
        ],
        failure_code=code,
    )


__all__ = ["SAMPLE_INPUT_KEY", "inspect_grade_case", "kept_sample_input", "whole_run_grade"]
