# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against. Only unresolved-import
# reporting is relaxed; every other diagnostic stays on, and with the extra installed
# these imports type-check normally.
"""The importer: turn one inspect eval into an Imported Benchmark's two generated rows.

FEATURE: Imported Benchmarks. Since OME-1460 there is one path, Task replay: the eval's own
task function is called in a clean child, twice, its Cases are sealed with a Case Digest and
its Hub reads pinned to a commit, and the declaration plus the BenchmarkSpec row land as an
in-place edit to prepare.py / benchmarks.py, so ``git diff`` IS the review artifact. Import
time is the trust window, so a human reviews that diff before anything merges.

Stages, in execution order (``main``):

    Stage 1 — replay: :func:`~screamingface_engine_inspect.import_replay.import_by_task_replay`
              runs the import child (Cases, Case Sources, the built Task's scorer facts read
              by this module's readers), seals the declaration, and replays it once more as
              every build will.
    Stage 2 — the card: the one Hugging Face Case Source's dataset card gives a cleared
              licence, else ``TODO`` for the owner (D13). Network, import side only. A
              dataset that looks like a bundle of other datasets (many configs, a card
              listing several source datasets, or a per-row source column) is ``TODO`` with
              a warning, even when the card's licence is cleared (OME-1757).
    Stage 3 — write: the declaration and the BenchmarkSpec row are inserted at their
              files' anchor comments (task_replay_rows.py), using this module's renderers.

Run from ``apps/screamingface-engine``::

    uv run python -m screamingface_engine_inspect.importer \
        inspect_evals.commonsense_qa.commonsense_qa:commonsense_qa --key commonsense_qa \
        --shuffle-seed 20260917

STORY: onboarding is AI-first: an agent runs the command, writes the catalogue prose, and
resolves every TODO(review); the human's whole job is verifying the resulting diff. Nobody
transcribes values or writes wiring code.
"""

from __future__ import annotations

import argparse
import ast
import inspect
import json
import re
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from inspect import BoundArguments, Parameter, Signature
from pathlib import Path
from types import CodeType, FunctionType
from typing import TYPE_CHECKING, Any, Literal, Protocol

from screamingface_engine.benchmarks.nltk_data import (
    NLTK_DATA_DIR,
    NltkDataError,
    download_nltk_data,
)
from screamingface_engine_inspect.function_references import function_reference_problem
from screamingface_engine_inspect.judge_shape import (
    JUDGE_PARAMETERS,
    UNKNOWN_ROLE,
    JudgeShape,
    judge_shape,
)
from screamingface_engine_inspect.local_tasks import INSPECT_EVALS_PREFIX, LOCAL_TASK_PREFIX

# WHY a runtime import is safe here: provenance_facts imports only the stdlib and yaml,
# never this module, so no cycle (OME-1455).
from screamingface_engine_inspect.provenance_facts import read_provenance_facts
from screamingface_engine_inspect.scorer_metrics import MEAN_OVER_ATTEMPTS_REDUCER

if TYPE_CHECKING:
    # WHY type-only: import_replay imports this module, so a runtime import would cycle.
    from screamingface_engine_inspect.import_replay import TaskReplayImport
    from screamingface_engine_inspect.prepare import TaskReplayCasesSpec
    from screamingface_engine_inspect.single_shot import RetrievalPolicyDeclaration

#: Dataset licenses cleared for the public catalogue. A card naming any other is written as
#: TODO with the card's value in the review note, for the owner to decide (D13).
CLEARED_DATASET_LICENSES: frozenset[str] = frozenset(
    {"mit", "apache-2.0", "cc0-1.0", "cc-by-4.0", "cc-by-sa-4.0", "odc-by"}
)


_BENCHMARKS_ANCHOR = "# --- importer: generated BenchmarkSpec rows land above this line ---"


class ImporterError(Exception):
    """The importer refuses to emit. Always says which fact stopped it."""


# ---------------------------------------------------------------------------
# Stage 1 — read the built Task (its scorer facts)
# ---------------------------------------------------------------------------


def _custom_metrics(task: Any) -> tuple[str, ...]:
    """The eval's own ``metrics=`` by registry name — empty when it uses the scorer's."""

    from inspect_ai._util.registry import registry_info

    metrics: Any = getattr(task, "metrics", None)
    if not metrics:
        return ()
    # WHY the fallback: inspect also takes metric GROUPS (a dict of name → metrics),
    # which carry no registry entry; the review flag only needs a readable name.
    listed: list[Any] = list(metrics) if isinstance(metrics, list) else [metrics]
    names: list[str] = []
    for metric in listed:
        try:
            names.append(str(registry_info(metric).name))
        except Exception:  # noqa: BLE001 — any unregistered shape still gets flagged
            names.append(repr(metric))
    return tuple(names)


#: inspect's reducer when a Task declares epochs but names none (``Epochs`` docstring).
_INSPECT_DEFAULT_REDUCER: str = "mean"
#: inspect's averaging reducers: refused by name wherever a Task declares them (the mean over
#: Attempts is read from ``pass_at_1`` alone, spec D16).
_AVERAGING_REDUCERS: frozenset[str] = frozenset({"mean", "median", "mode"})


@dataclass(frozen=True)
class TaskAttempts:
    """What a Task's epochs mean for the Benchmark: how many Attempts, which fold, what is
    left out (``docs/spec/2026-11-09-attempts-mean-fold.md``)."""

    #: Attempts per Case; 1 for a Task with no epochs, or one epoch.
    attempts: int = 1
    #: ``pass_at_1`` when the Case score is the mean over Attempts (the fold and the tally read
    #: it); None under the any-of-N rule, where the row names a reducer only beside an honoured
    #: whole-run metric (OME-1527), and for one Attempt.
    epoch_reducer: str | None = None
    #: Reducers the Task also declares that the row does not reproduce (ZeroBench's ``pass_at_5``
    #: and ``5_of_5_reliability`` beside its ``pass_at_1``), named in the row's comment.
    dropped_reducers: tuple[str, ...] = ()


def task_attempts(task: Any) -> TaskAttempts:
    """How many Attempts each Case gets, and by which rule they fold: the Task's epochs when
    they mean "any of N" or "the mean over N", else 1 or a refusal by name.

    FEATURE: several Attempts per Case (OME-1458). ``epochs=N`` runs every Sample N times and
    folds the N scores with a reducer. Our Benchmark asks each Case N times and marks a Check
    met if any Attempt met it, which is exactly what three inspect reducers compute at N:
    ``max``, ``at_least_1`` and ``pass_at_N``. Worked example: ``Epochs(2, "pass_at_2")`` →
    2; MBPP's ``Epochs(5, ["mean", "pass_at_1", "pass_at_2", "pass_at_5"])`` → refused,
    naming ``mean``.

    FEATURE: the mean over Attempts (2026-11-09 amendment, D15 to D17). inspect's ``pass_at(1)``
    over N epochs is 1 − C(N−c, 1)/C(N, 1) = c/N, the share of epochs at full marks; a Task
    whose FIRST declared reducer is inspect's own ``pass_at(1)`` imports as N Attempts folded by
    the mean, and every other reducer it declares is recorded as not reproduced. Worked example:
    ZeroBench's ``Epochs(5, ["pass_at_1", "pass_at_5", "5_of_5_reliability"])`` → 5 Attempts,
    ``epoch_reducer="pass_at_1"``, dropped ``pass_at_5`` and ``5_of_5_reliability``.

    INVARIANT: under the any-of-N rule every declared reducer must be any-match at N, or the
    Task is refused by name: ``pass_at_k`` with k < N is inspect's unbiased estimator, a
    different number from any-of-N (spec §2.1), and ``mean`` is an average. An any-of-N
    headline beside ``pass_at_1`` is refused naming ``pass_at_1``: inspect publishes both
    numbers and a row carries one fold. ``mean``, ``median`` and ``mode`` are refused wherever
    they appear. One epoch is one Attempt, so ``Epochs(1, "mode")`` (lab_bench) imports as before.

    INVARIANT: the name alone is not the rule. ``at_least(1, value=0.5)`` is logged as
    ``at_least_1`` but counts a half-right answer; any parameter other than ``k`` (a
    ``value`` below full marks, a ``value_to_float``) is refused, naming it. And any eval
    may register its own reducer as ``max`` or ``pass_at``: one whose code is not inspect's
    own ``max`` / ``at_least`` / ``pass_at`` is refused, naming it (at scores [0, 1] a
    first-epoch "max" publishes 0 where our fold publishes 1.0).
    """

    from inspect_ai._util.registry import registry_params
    from inspect_ai.scorer._reducer.registry import reducer_log_names

    from screamingface_engine_inspect.scorer_metrics import (
        any_match_reducers,
        attempts_reducers,
    )

    epochs: int | None = getattr(task, "epochs", None)
    if epochs is None or epochs <= 1:
        return TaskAttempts()
    reducers: list[Any] | None = getattr(task, "epochs_reducer", None)
    names: list[str] = (reducer_log_names(reducers) if reducers else None) or [
        _INSPECT_DEFAULT_REDUCER
    ]
    own_reducers: dict[str, Any] = attempts_reducers(epochs)
    any_match: frozenset[str] = frozenset(any_match_reducers(epochs))
    # WHY the first declared (our convention, not inspect's): inspect publishes one set of
    # metrics per reducer, side by side, with no headline of its own; the tally already replays
    # the first declared one for an honoured whole-run metric (import_replay), so the importer
    # keys on the same one. For ZeroBench that order comes from a set literal (TOP_N = {1, 5}).
    mean_fold: bool = names[0] == MEAN_OVER_ATTEMPTS_REDUCER
    _refuse_unfoldable_reducers(epochs, names, any_match, mean_fold)
    # WHY only the kept names from here: a dropped reducer computes nothing on our side, so
    # its code and parameters are not read; the headline's are.
    kept: list[tuple[str, Any]] = [
        (name, reducer)
        for name, reducer in zip(names, reducers or [], strict=True)
        if not mean_fold or name == MEAN_OVER_ATTEMPTS_REDUCER
    ]
    # WHY: a registry name is a label any eval can claim (registering `max` even overwrites
    # inspect's entry), but every call of inspect's own factory, imported directly, returns
    # a reduce function sharing one code object; a look-alike cannot.
    builtin_code: dict[str, CodeType | None] = {
        name: _reduce_code(reducer) for name, reducer in own_reducers.items()
    }
    impostors: list[str] = [
        name
        for name, reducer in kept
        if (code := _reduce_code(reducer)) is None or code is not builtin_code[name]
    ]
    if impostors:
        raise ImporterError(
            f"the task declares epochs={epochs} with reducer {', '.join(impostors)}: the name "
            f"is a built-in reducer's, but the code is not inspect's own; "
            "its rule cannot be read, so it would publish a different number (OME-1458)"
        )
    # WHY: every kept name is inspect's own from here, so the Task declared its reducers; a
    # tuned threshold behind a known name is a different rule.
    tuned: list[str] = [
        f"{name}({', '.join(f'{key}={value!r}' for key, value in params.items())})"
        for name, reducer in kept
        if (params := _tuned_params(registry_params(reducer)))
    ]
    if tuned:
        raise ImporterError(
            f"the task declares epochs={epochs} with reducer {', '.join(tuned)}: only a reducer "
            f"at full marks imports as {epochs} Attempts per Case; a tuned "
            "threshold would publish a different number (OME-1458)"
        )
    if mean_fold:
        return TaskAttempts(
            attempts=epochs,
            epoch_reducer=MEAN_OVER_ATTEMPTS_REDUCER,
            dropped_reducers=tuple(name for name in names if name != MEAN_OVER_ATTEMPTS_REDUCER),
        )
    return TaskAttempts(attempts=epochs)


def _refuse_unfoldable_reducers(
    epochs: int, names: list[str], any_match: frozenset[str], mean_fold: bool
) -> None:
    """Refuse by name the declared reducers neither fold computes (spec §3, D16): an averaging
    reducer anywhere, ``pass_at_1`` beside an any-of-N headline, and under the any-of-N rule any
    name outside the any-of-N three."""

    averaging: list[str] = [name for name in names if name in _AVERAGING_REDUCERS]
    if averaging:
        raise ImporterError(
            f"the task declares epochs={epochs} with reducer {', '.join(averaging)}: an average "
            f"over epochs imports only as inspect's own pass_at_1 (the mean over {epochs} "
            "Attempts) and any-of-N reducers "
            f"({', '.join(sorted(any_match))}) import as {epochs} Attempts per Case; this one "
            "would publish a different number (OME-1458)"
        )
    if not mean_fold and MEAN_OVER_ATTEMPTS_REDUCER in names:
        raise ImporterError(
            f"the task declares epochs={epochs} with reducer {MEAN_OVER_ATTEMPTS_REDUCER} beside "
            f"the any-of-{epochs} headline {names[0]}: inspect publishes an any-of-{epochs} "
            "number and the mean over Attempts, and a row carries one fold; import it by hand, "
            "naming the one the card publishes (OME-1458)"
        )
    refused: list[str] = [name for name in names if name not in any_match]
    if refused and not mean_fold:
        raise ImporterError(
            f"the task declares epochs={epochs} with reducer {', '.join(refused)}: only "
            f"any-of-{epochs} reducers ({', '.join(sorted(any_match))}) import as "
            f"{epochs} Attempts per Case; this one would publish a different number (OME-1458)"
        )


def _reduce_code(reducer: object) -> CodeType | None:
    """The code a reducer runs: the one fact a borrowed registry name cannot fake."""

    return reducer.__code__ if isinstance(reducer, FunctionType) else None


def _tuned_params(params: dict[str, Any]) -> dict[str, Any]:
    """The reducer parameters that change what "any of N" counts: all but ``k`` and full marks."""

    return {
        key: value
        for key, value in params.items()
        if key != "k" and not (key == "value" and value == 1.0)
    }


@dataclass(frozen=True)
class ScorerFacts:
    """What the Task declares about its scorers, read off the built Task (OME-1268).

    Mental model: the Task lists its examiners; we keep every examiner we can seat in our
    marking room (one that grades without a judge), seat the first of them at the head of
    the table (the Headline Score), and write down by name any examiner we had to turn away.
    """

    scorer: str
    scorer_kwargs: dict[str, Any]
    scorer_name: str
    extra_scorers: tuple[str, ...] = ()
    named_scores: tuple[str, ...] = ()
    dropped_scorers: tuple[str, ...] = ()
    headline_differs: bool = False
    dropped_metrics: tuple[str, ...] = ()
    #: The eval's own whole-run metric the row honours (OME-1527, R1), by dotted reference.
    whole_run_metric: str | None = None
    #: The eval's whole-run metric the row does NOT honour, keeping the mean: a Named
    #: Deviation the row states in a comment.
    mean_instead_of: str | None = None
    #: The model role the headline scorer asks inspect for in its body (simpleqa's
    #: ``get_model(role="grader")``), so the row's judge must fill it (OME-1602, F2).
    judge_role: str | None = None
    #: Headline-scorer arguments that are module-level functions (drop's ``answer_fn=
    #: extract_answer``), each as a dotted ``module:attribute`` reference (OME-1602, F1).
    scorer_function_kwargs: dict[str, str] = field(default_factory=dict)


#: The importing agent's per-Benchmark choice for a headline metric that is not a plain mean.
type WholeRunMetricChoice = Literal["honour", "mean"]


def _scorer_facts(
    task: Any,
    module: Any,
    whole_run_metric: WholeRunMetricChoice | None = None,
    drop_scorers: tuple[str, ...] = (),
) -> ScorerFacts:
    """Every scorer the Task declares, kept or dropped by name (OME-1268).

    Stage 1 — list the declared scorers; none is a refusal.
    Stage 2 — one scorer: resolve it exactly as before (a judged one takes the judged row).
    Stage 3 — several: keep each one that grades without a judge, in inspect_evals' order; a
              judged one cannot be seated (only a single-scorer row pins a judge), so it is
              written to ``dropped_scorers`` by name. None kept is a refusal.
    Stage 4 — the tripwire: the headline scorer's first declared metric must be a plain mean
              (``accuracy`` / ``mean``), or the row would publish the wrong headline, unless
              the importing agent chose for this Benchmark (``whole_run_metric``): honour the
              eval's metric, or keep the mean under a Named Deviation (OME-1527). Any other
              metric on a kept scorer is noted as not reproduced.

    A judge the scorer kwargs do not name (OME-1602, F2) counts as a judge in Stages 2 and 3:
    a role asked in the scorer's body becomes the row's ``judge_role``; a panel of judges,
    or a ``get_model()`` that grades with the model under test, is refused on a single
    scorer and dropped by name beside others (:func:`judge_shape`).

    ``drop_scorers`` are extra scorers the importing agent leaves out by registry name, a
    Named Deviation the owner decided per Benchmark (stereoset's bias score, OME-1602): they
    join ``dropped_scorers`` before Stage 4's checks. The headline scorer, or a name the Task
    does not declare, is refused.
    """

    from screamingface_engine_inspect.scorer_metrics import (
        declared_score_columns,
        extra_metric_names,
        headline_metric_kind,
        headline_metric_name,
    )

    declared: list[Any] = (
        task.scorer if isinstance(task.scorer, list) else [task.scorer] if task.scorer else []
    )
    if not declared:
        raise ImporterError("the task declares no scorer")
    resolved: list[tuple[str, dict[str, Any], str]] = [
        _resolve_scorer(scorer, module) for scorer in declared
    ]
    kept, judge_role = _kept_scorers(resolved)
    kept = _without_dropped_by_name(resolved, kept, drop_scorers)
    if not kept:
        dropped_names: list[str] = [name for _, _, name in resolved]
        raise ImporterError(
            f"the task declares {len(declared)} scorers but no conservable scorer: every one "
            f"grades with a judge ({dropped_names}); add the row by hand"
        )
    headline_ref, headline_kwargs, headline_name = resolved[kept[0]]
    headline_scorer: Any = declared[kept[0]]
    # WHY this also catches a Task-level ``metrics=[...]``: when inspect builds the Task it
    # REPLACES each scorer's whole-run metric list with the Task's (resolve_scorer_metrics);
    # per-Case marking is untouched. So xstest's ``Task(metrics=[refusal_rate()])`` reads
    # here as the scorer's headline (OME-1527).
    honoured: str | None = None
    kept_mean: str | None = None
    if headline_metric_kind(headline_scorer) != "mean":
        metric: str | None = headline_metric_name(headline_scorer)
        if whole_run_metric is None:
            raise ImporterError(
                f"headline metric {metric or '<none>'} of scorer {headline_name} is not a plain "
                "mean; the Benchmark would publish the wrong headline. A Task-level "
                "metrics=[...] is checked here too, because inspect puts it in place of each "
                "scorer's own whole-run metrics. Choose for this Benchmark (OME-1527 (R1)): "
                "--whole-run-metric honour scores the run with the eval's own metric, "
                "--whole-run-metric mean keeps the mean under a Named Deviation"
            )
        honoured, kept_mean = _whole_run_choice(
            task, headline_scorer, metric or "<none>", whole_run_metric
        )
    elif whole_run_metric is not None:
        raise ImporterError(
            f"--whole-run-metric {whole_run_metric} was given, but the headline is already a "
            "plain mean; drop the flag"
        )
    if len(declared) == 1:
        return ScorerFacts(
            scorer=headline_ref,
            scorer_kwargs=headline_kwargs,
            scorer_name=headline_name,
            # WHY the declared columns: a scorer whose Score is a dict declares its metrics per
            # key (GDP.pdf's all_pass, mean_criteria); without Named Scores the row would grade
            # that dict as no number and fail every Case (OME-1875, review finding 2297-N1).
            named_scores=declared_score_columns(headline_scorer),
            dropped_metrics=extra_metric_names(headline_scorer),
            whole_run_metric=honoured,
            mean_instead_of=kept_mean,
            judge_role=judge_role,
            scorer_function_kwargs=_function_arguments(headline_scorer),
        )
    _check_kept_scorers(declared, resolved, kept)
    dropped_metrics: list[str] = []
    for index in kept:
        dropped_metrics.extend(extra_metric_names(declared[index]))
    return ScorerFacts(
        scorer=headline_ref,
        scorer_kwargs=headline_kwargs,
        scorer_name=headline_name,
        extra_scorers=tuple(resolved[index][0] for index in kept[1:]),
        # WHY none for one kept scorer: a lone Named Score tells the grader the scorer returns
        # a dict keyed by it (simpleqa's), so a plain "C" would fail every Case. With the rest
        # dropped, the row grades like a single-scorer row and still names the drop.
        named_scores=(tuple(resolved[index][2] for index in kept) if len(kept) > 1 else ()),
        dropped_scorers=tuple(
            resolved[index][2] for index in range(len(declared)) if index not in kept
        ),
        headline_differs=kept[0] != 0,
        dropped_metrics=tuple(dropped_metrics),
        whole_run_metric=honoured,
        mean_instead_of=kept_mean,
        scorer_function_kwargs=_function_arguments(headline_scorer),
    )


def _kept_scorers(
    resolved: list[tuple[str, dict[str, Any], str]],
) -> tuple[list[int], str | None]:
    """Stages 2 and 3 of :func:`_scorer_facts`: which scorers the row keeps, and the model
    role a single scorer's judge must fill.

    One scorer is always kept; its unseen judge is refused or read as a role. Among several,
    each scorer that grades with a judge, named in its kwargs or not, is left out.
    """

    shapes: list[JudgeShape] = [judge_shape(ref) for ref, _, _ in resolved]
    if len(resolved) == 1:
        return [0], _unseen_judge_role(resolved[0][2], resolved[0][1], shapes[0])
    return [
        index
        for index, (ref, params, _) in enumerate(resolved)
        if not _is_judged_by(ref, params) and not _reaches_an_unseen_judge(params, shapes[index])
    ], None


def _judge_panel(params: Mapping[str, Any]) -> tuple[str, int] | None:
    """The judge parameter that holds a list of judges, and how many: fortress's
    ``grader_models=[...]``; None when no judge parameter holds a list."""

    for name, value in params.items():
        if name in JUDGE_PARAMETERS and isinstance(value, list | tuple):
            return name, len(value)
    return None


def _reaches_an_unseen_judge(params: Mapping[str, Any], shape: JudgeShape) -> bool:
    """True when the scorer reaches a judge its kwargs do not name: a panel, or any of the
    reader's findings, a judge parameter left at its default included.

    WHY the signature rule here too: beside other scorers, a kept scorer becomes an extra
    scorer, built bare at grading time, so a ``judge_model`` default would grade its Named
    Score outside benchmark identity (review finding on the first cut).
    """

    return bool(_judge_panel(params) or shape.reaches_a_judge)


#: The one model role a row binds to its pinned judge (assembly's supported roles, OME-1370).
_GRADER_ROLE: str = "grader"


def _unseen_judge_role(name: str, params: Mapping[str, Any], shape: JudgeShape) -> str | None:
    """A single scorer's judge the kwargs do not name: refused for a panel, the model under
    test, a role the reader cannot name, a scorer it could not read, or any role but one
    ``grader``; the role a judge must fill when the body asks for one, else None (F2).

    WHY refuse a panel: a Benchmark pins one judge into its identity; every other judge in
    the list would be called unmetered. WHY refuse ``get_model()``: it grades with whatever
    model is being evaluated, or grades differently by its name (infinite_bench's math_calc
    drops a number for "gpt" models), so Candidates would not be graded alike. WHY refuse
    an unread scorer: "could not read" is never "judge-free" (sciknoweval picks its judge
    from a lookup table). WHY one ``grader`` role: the row binds one role to its pinned
    judge, and assembly binds only ``grader``; a second role would be left unbound at
    grading, so inspect would hand it the Candidate's own model.
    """

    panel: tuple[str, int] | None = _judge_panel(params)
    if panel is not None:
        raise ImporterError(
            f"scorer {name} grades with a panel of {panel[1]} judges ({panel[0]}); a Benchmark "
            "pins one judge, and the row would call the others unmetered. Add the row by hand "
            "(OME-1602)"
        )
    if shape.model_under_test:
        raise ImporterError(
            f"scorer {name} reads the model under test (get_model() in "
            f"{shape.model_under_test[0]}): it grades with the Candidate's own model or "
            "grades differently by the Candidate's name, so Candidates would not be graded "
            "alike. Add the row by hand (OME-1602)"
        )
    # WHY given by the kwargs (OME-1478): hle asks for the role its own ``grader_role``
    # argument holds, and the kwargs this row is written with fill that argument.
    given: tuple[str, ...] = shape.roles_given(params)
    if UNKNOWN_ROLE in given:
        unread: list[str] = [where for role, where in shape.roles if role == UNKNOWN_ROLE]
        raise ImporterError(
            f"scorer {name} asks for a model role held in a variable (get_model(role=...) in "
            f"{unread[0]}), so no row can name the judge that fills it. Add the row by hand "
            "(OME-1602)"
        )
    if shape.unread:
        raise ImporterError(
            f"scorer {name} could not be read in full ({shape.unread[0]}), so the importer "
            "cannot tell whether it reaches a judge. Add the row by hand (OME-1602)"
        )
    roles: list[str] = list(given)
    if len(roles) > 1 or (roles and roles[0] != _GRADER_ROLE):
        raise ImporterError(
            f"scorer {name} asks for the model role(s) {', '.join(map(repr, roles))}; a row "
            f"binds its pinned judge to the one {_GRADER_ROLE!r} role, so any other role "
            "would grade with the Candidate's own model. Add the row by hand (OME-1602)"
        )
    return roles[0] if roles else None


def _whole_run_choice(
    task: Any, scorer: Any, metric: str, choice: WholeRunMetricChoice
) -> tuple[str | None, str | None]:
    """The row's ``(whole_run_metric, mean_instead_of)`` for the agent's choice on a non-mean
    headline, or a named refusal.

    ``mean`` always imports: the row keeps the mean and says so. ``honour`` names the metric
    for the tally (OME-1527, R1), refused for what the tally cannot replay faithfully: a
    metric the row cannot name, or a Task with its own epoch reducer. The tally reduces each
    Case's Scores the way inspect does before any metric runs: with inspect's default mean
    when the Task names no reducer, or with the Task's own any-of-N reducer when its epochs
    are Attempts (``task_attempts`` above 1, which has proved every reducer it kept is inspect's
    own ``max``, ``at_least_1``, ``pass_at_N`` or ``pass_at_1``). Any other reducer (coconot's
    word map, HLE's ``attempt_preserving_mean``) is refused.
    """

    from inspect_ai.scorer._reducer.registry import reducer_log_names

    from screamingface_engine_inspect.scorer_metrics import headline_metric_reference

    if choice == "mean":
        return None, metric
    reducers: list[Any] | None = getattr(task, "epochs_reducer", None)
    if reducers and task_attempts(task).attempts == 1:
        names: list[str] = reducer_log_names(reducers) or ["<unnamed>"]
        raise ImporterError(
            f"cannot honour {metric}: the task declares its own epoch reducer "
            f"{', '.join(names)}, which the tally does not replay; use --whole-run-metric mean"
        )
    try:
        reference: str = headline_metric_reference(scorer)
    except ValueError as exc:
        raise ImporterError(f"cannot honour {metric}: {exc}; use --whole-run-metric mean") from None
    return reference, None


def _without_dropped_by_name(
    resolved: list[tuple[str, dict[str, Any], str]], kept: list[int], drop_scorers: tuple[str, ...]
) -> list[int]:
    """The kept scorers minus the extra ones the agent drops by name (OME-1602).

    Worked example, stereoset: kept [0, 1] (multiple_choice_scorer, stereoset_scorer) and
    ``drop_scorers=("stereoset_scorer",)`` → [0]. Dropping ``multiple_choice_scorer``, the
    headline, is refused: the Benchmark would grade by something else under the eval's name.
    """

    names: list[str] = [name for _, _, name in resolved]
    kept_names: list[str] = [names[index] for index in kept]
    for name in drop_scorers:
        if name not in names:
            raise ImporterError(f"--drop-scorer {name}: the task declares no scorer {name!r}")
        if name not in kept_names:
            raise ImporterError(
                f"--drop-scorer {name}: it is already left out, because it grades with a judge "
                "a multi-scorer row cannot pin; drop the flag"
            )
        if kept and names[kept[0]] == name:
            raise ImporterError(
                f"--drop-scorer {name}: that is the headline scorer; only an extra scorer can "
                "be left out by name"
            )
    return [index for index in kept if names[index] not in drop_scorers]


def _check_kept_scorers(
    declared: list[Any], resolved: list[tuple[str, dict[str, Any], str]], kept: list[int]
) -> None:
    """Refuse a multi-scorer Task whose kept scorers the row cannot write faithfully.

    WHY here, not at the next benchmarks.py import: the row would be written first and die
    on the registry's own check ("named_scores must be unique"), after the files exist.
    WHY refuse arguments on an extra scorer: it is constructed bare at grading time
    (benchmarks.py keeps kwargs for the headline scorer only), so `match(numeric=True)`
    written as `match()` would pin the wrong configuration into the Revision as faithful —
    "1,889" grades C in inspect_evals and I here. Never truncated, never silent.
    WHY refuse an extra scorer whose whole-run metric is not a mean (OME-1602, F5): a Named
    Score column is the mean of that scorer's per-Case scores, so stereoset's formula would
    be published as a mean under its name. Only the headline's metric was checked before.
    """

    from inspect_ai._util.registry import registry_params

    from screamingface_engine_inspect.scorer_metrics import (
        headline_metric_kind,
        headline_metric_name,
    )

    names: list[str] = [resolved[index][2] for index in kept]
    if len(set(names)) != len(names):
        raise ImporterError(
            f"the task declares two conservable scorers with one registry name ({names}); a "
            "Named Score column needs a name of its own — add the row by hand"
        )
    for index in kept[1:]:
        extra_ref, _, extra_name = resolved[index]
        params: dict[str, Any] = dict(registry_params(declared[index]))
        if params:
            raise ImporterError(
                f"extra scorer {extra_name} ({extra_ref}) is created with arguments {params}, "
                "which the Benchmark row cannot carry for a non-headline scorer; add the row "
                "by hand or drop it by name"
            )
        if headline_metric_kind(declared[index]) != "mean":
            metric: str = headline_metric_name(declared[index]) or "<none>"
            raise ImporterError(
                f"extra scorer {extra_name} scores the whole run with {metric}, not a mean; "
                "its Named Score column would publish a mean under its name. Add the row by "
                "hand (OME-1602)"
            )


def _resolve_scorer(scorer: Any, module: Any) -> tuple[str, dict[str, Any], str]:
    """One scorer as a dotted constructor reference, its literal creation kwargs, and its
    registry name.

    The kwargs are inspect's LOG of the creation arguments. When the import child's recorder
    kept the arguments as passed (:func:`recorded_scorer_arguments`), each logged value must
    be the argument itself, or the scorer is refused by name (OME-1602, F1). Without a
    record (an in-process caller) the log is read as before.
    """

    from inspect_ai._util.registry import registry_info, registry_params

    registry_name: str = registry_info(scorer).name
    package, _, name = registry_name.rpartition("/")
    logged: dict[str, Any] = dict(registry_params(scorer))
    passed: dict[str, Any] | None = getattr(scorer, _PASSED_ARGUMENTS, None)
    if passed is not None:
        _refuse_unwritable_arguments(name, logged, passed)
    # WHY skip a function: inspect logs it as its name, a literal string that would rebuild
    # the scorer with that string; the row names it by reference instead (OME-1602, PR 6).
    functions: set[str] = set(_function_arguments(scorer))
    params: dict[str, Any] = {
        key: value for key, value in logged.items() if _is_literal(value) and key not in functions
    }
    reference: str
    if package == "inspect_ai":
        import inspect_ai.scorer as scorer_module

        if not hasattr(scorer_module, name):
            raise ImporterError(f"scorer {registry_name!r} is not exported by inspect_ai.scorer")
        reference = f"inspect_ai.scorer:{name}"
    elif hasattr(module, name):
        reference = f"{module.__name__}:{name}"
    else:
        home: str | None = _home_in_eval_package(registry_name, name, module)
        if home is None:
            raise ImporterError(
                f"cannot resolve scorer {registry_name!r} to an importable constructor — "
                "add the row by hand with the eval's own scorer reference"
            )
        reference = f"{home}:{name}"
    _refuse_foreign_functions(name, reference, module, scorer)
    return reference, params, name


def _home_in_eval_package(registry_name: str, name: str, module: Any) -> str | None:
    """The module that defines a scorer the Task module does not bind, when it sits inside the
    eval's own package; None otherwise.

    FEATURE (OME-1478): HLE's Task builds ``regex_judge`` from a spec, and the factory lives in
    ``inspect_evals.hle.scorers``, which ``inspect_evals.hle.hle`` never binds by that name.
    WHY the eval's package only: a row names its own eval's code, and assembly reads a scorer
    from its source inside that package; a factory from another eval is refused as before.
    WHY the factory's own module: it is where ``module:name`` imports the same object back,
    which is checked, so the row never names a re-export that could drift.
    """

    import importlib

    from inspect_ai._util.registry import registry_lookup

    factory: Any = registry_lookup("scorer", registry_name)
    home: str | None = getattr(factory, "__module__", None)
    # WHY the module itself when it has a __path__: a Task in a package's __init__ IS the
    # eval's package; its parent would be every eval (``inspect_evals``).
    package: str = (
        module.__name__ if hasattr(module, "__path__") else module.__name__.rpartition(".")[0]
    )
    # WHY a local Task may also reach into inspect_evals (OME-1863): HLE-Diamond is our Task
    # around inspect_evals' hle, graded by hle's ``regex_judge``. Its code is pinned by the
    # inspect-evals version, as for any import. An inspect_evals Task keeps the old rule, so a
    # gsm8k Task still cannot borrow another eval's scorer.
    local_task_reaching_inspect_evals: bool = module.__name__.startswith(LOCAL_TASK_PREFIX) and (
        home or ""
    ).startswith(INSPECT_EVALS_PREFIX)
    if home is None or not package:
        return None
    if not home.startswith(f"{package}.") and not local_task_reaching_inspect_evals:
        return None
    return home if getattr(importlib.import_module(home), name, None) is factory else None


def _refuse_foreign_functions(name: str, reference: str, module: Any, scorer: Any) -> None:
    """Refuse a function argument from outside the eval's own package, here at import, by the
    rule assembly applies to the row (`function_reference_problem`), so no row is written that
    assembly would refuse. Example: ``keyed(answer_fn=textwrap.dedent)`` is refused."""

    for argument, function in _function_arguments(scorer).items():
        problem: str | None = function_reference_problem(
            function, task=module.__name__, scorer=reference
        )
        if problem is not None:
            raise ImporterError(
                f"scorer {name} is created with {argument}={function}, which {problem}. Add "
                "the row by hand (OME-1602)"
            )


#: The attribute the recorder sets on each scorer it sees: the creation arguments as passed.
_PASSED_ARGUMENTS: str = "__screamingface_passed_arguments__"

#: Stands for an argument the record lacks, so it can never equal a logged value.
_NOT_RECORDED: object = object()


@contextmanager
def recorded_scorer_arguments() -> Iterator[None]:
    """While open, every scorer created keeps its arguments exactly as the eval passed them.

    WHY: inspect logs a scorer's creation arguments in a form it can serialise, and the row is
    written from that log. A function becomes its name (drop's ``answer_fn`` is logged as
    ``'extract_answer'``) and an object becomes a dict or its type's name, so the log alone
    cannot tell a real string from a function's name (OME-1602, F1). The record sits on the
    scorer object itself, beside inspect's own registry attributes, with ``**kwargs``
    flattened the way inspect flattens them, so the two compare key by key.

    AIDEV-NOTE: this wraps the private ``inspect_ai.scorer._scorer.registry_tag`` (pinned
    inspect_ai 0.3.263), the call every ``@scorer`` constructor makes once it has built the
    scorer; ``scorer_wrapper`` looks the name up at call time, so rebinding it here is seen.
    Re-verify on any pin bump.
    """

    from inspect_ai.scorer import _scorer as scorer_module

    # WHY getattr: the module re-exports registry_tag by name only, not as public API.
    original: Callable[..., None] = getattr(scorer_module, "registry_tag")

    def recording_tag(
        constructor: Callable[..., Any], tagged: object, info: Any, /, *args: Any, **kwargs: Any
    ) -> None:
        """inspect's registry_tag, then the arguments as passed, kept on the scorer."""

        original(constructor, tagged, info, *args, **kwargs)
        setattr(tagged, _PASSED_ARGUMENTS, _passed_arguments(constructor, args, kwargs))

    setattr(scorer_module, "registry_tag", recording_tag)
    try:
        yield
    finally:
        setattr(scorer_module, "registry_tag", original)


def refuse_unrecorded_scorers(task: Any) -> None:
    """Refuse a scorer of the built Task that the recorder never saw (OME-1602, F1).

    WHY: "not recorded" must never read as "nothing to check". inspect's ``multi_scorer``
    and ``precomputed_scores`` tag themselves with the registry's own ``registry_tag``,
    bound when their module loads, so :func:`recorded_scorer_arguments` never sees them
    and :func:`_resolve_scorer` would write the row from the log alone: ``multi_scorer``'s
    list of scorers is not a literal, so the row would rebuild it with none.

    Called by the import child once the Task is built, after the recorder has closed.
    """

    from inspect_ai._util.registry import registry_info

    declared: list[Any] = (
        task.scorer if isinstance(task.scorer, list) else [task.scorer] if task.scorer else []
    )
    for scorer in declared:
        if getattr(scorer, _PASSED_ARGUMENTS, None) is None:
            name: str = registry_info(scorer).name.rpartition("/")[2]
            raise ImporterError(
                f"scorer {name} was built without passing through inspect's @scorer decorator "
                "(multi_scorer and precomputed_scores build themselves), so the importer could "
                "not see its arguments as passed, and the row might rebuild it differently. Add "
                "the row by hand (OME-1602)"
            )


def _passed_arguments(
    constructor: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]
) -> dict[str, Any]:
    """The arguments bound to the constructor's parameters, ``**kwargs`` flattened by name, as
    inspect's ``extract_named_params`` binds them (without defaults)."""

    signature: Signature = Signature.from_callable(constructor)
    bound: BoundArguments = signature.bind(*args, **kwargs)
    variadic: str | None = next(
        (
            name
            for name, parameter in signature.parameters.items()
            if parameter.kind is Parameter.VAR_KEYWORD
        ),
        None,
    )
    passed: dict[str, Any] = {}
    for name, value in bound.arguments.items():
        if name == variadic and isinstance(value, dict):
            passed.update(value)
        else:
            passed[name] = value
    return passed


def _refuse_unwritable_arguments(
    scorer_name: str, logged: Mapping[str, Any], passed: Mapping[str, Any]
) -> None:
    """Refuse a scorer whose logged argument is not the argument the eval passed (F1).

    An argument is faithful only when the passed value is a plain literal AND equals what
    inspect logged (a tuple equals the list it is logged as). Example: ``keyed(answer_fn=
    extract_answer)`` logs ``answer_fn='extract_answer'``; the passed value is a function,
    not a literal, so it is refused. This also refuses an object the old reader dropped or
    wrote as its logged dict.
    """

    for argument, logged_value in logged.items():
        value: Any = passed.get(argument, _NOT_RECORDED)
        if _is_literal(value) and _as_logged(value) == logged_value:
            continue
        if _function_reference(value) is not None:
            # A module-level function the row can name and grading can import (OME-1602,
            # PR 6): written as a reference beside the literal kwargs, never as its name.
            continue
        raise ImporterError(
            f"scorer {scorer_name} is created with {argument}={logged_value!r}, but that is how "
            f"inspect logs a {type(value).__name__} it cannot write down; the row would "
            "rebuild the scorer with a different value. Add the row by hand (OME-1602)"
        )


def _function_reference(value: Any) -> str | None:
    """A function's dotted ``module:attribute`` reference when importing that name gives back
    this very function, else None.

    Worked example: drop's ``extract_answer`` → ``inspect_evals.drop.drop:extract_answer``. A
    lambda, a function defined inside another (``<locals>`` in its qualified name), a bound
    method, or a name that now points elsewhere gives None, so the scorer stays refused: the
    row could not rebuild the same argument.
    """

    if not inspect.isfunction(value):
        return None
    qualified: str = value.__qualname__
    module: Any = sys.modules.get(value.__module__)
    nameable: bool = (
        "<" not in qualified
        and "." not in qualified
        and module is not None
        and getattr(module, qualified, None) is value
    )
    return f"{value.__module__}:{qualified}" if nameable else None


def _function_arguments(scorer: Any) -> dict[str, str]:
    """The headline scorer's function arguments as references, from the recorder's record;
    empty when the recorder did not see the scorer (an in-process caller)."""

    passed: dict[str, Any] = getattr(scorer, _PASSED_ARGUMENTS, None) or {}
    references: dict[str, str] = {}
    for argument, value in passed.items():
        reference: str | None = _function_reference(value)
        if reference is not None:
            references[argument] = reference
    return references


def _as_logged(value: Any) -> Any:
    """A literal as inspect logs it: tuples become lists, inside containers too."""

    if isinstance(value, dict):
        return {key: _as_logged(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_as_logged(item) for item in value]
    return value


def _solver_list(solvers: Any) -> list[Any]:
    """A Task's solver slot as a fresh list: None, one solver, or a list of them."""

    if solvers is None:
        return []
    return list(solvers) if isinstance(solvers, list) else [solvers]


def _is_literal(value: Any) -> bool:
    """True when the value survives a repr round-trip — safe to write into a row."""

    try:
        return ast.literal_eval(repr(value)) == value
    except (ValueError, SyntaxError):
        return False


# ---------------------------------------------------------------------------
# Stage 2 — the Hub card
# ---------------------------------------------------------------------------


def _hub_dataset_info(dataset: str, revision: str | None) -> Any:
    """The Hub's view of the dataset at ``revision`` (HEAD when None) — its
    resolved commit sha plus the card (license)."""

    from huggingface_hub import HfApi

    return HfApi().dataset_info(dataset, revision=revision)


# ---------------------------------------------------------------------------
# Stage 3 — render and write the rows
# ---------------------------------------------------------------------------


def _function_argument_lines(scorer_function_kwargs: Mapping[str, str]) -> list[str]:
    """The row's function arguments by reference, or nothing when the scorer takes none.

    WHY its own field: a real string argument (a regex) may contain a colon, so a function
    reference must never share scorer_kwargs (OME-1602, PR 6).
    """

    if not scorer_function_kwargs:
        return []
    rendered: str = ", ".join(
        f"{json.dumps(name)}: {json.dumps(reference)}"
        for name, reference in sorted(scorer_function_kwargs.items())
    )
    return [
        "        # Functions the eval passes its scorer, resolved by reference at grading.",
        f"        scorer_function_kwargs={{{rendered}}},",
    ]


def _scorer_lines(
    scorer: str,
    scorer_kwargs: Mapping[str, Any],
    custom_metrics: tuple[str, ...],
    mcq: bool,
    judged: bool,
    *,
    extra_scorers: tuple[str, ...] = (),
    named_scores: tuple[str, ...] = (),
    dropped_scorers: tuple[str, ...] = (),
    headline_differs: bool = False,
    dropped_metrics: tuple[str, ...] = (),
    whole_run_metric: str | None = None,
    mean_instead_of: str | None = None,
    whole_run_headline: str | None = None,
    judge_role: str | None = None,
    scorer_function_kwargs: Mapping[str, str] | None = None,
) -> list[str]:
    """The scorer, metric, judge and check-surface lines of a BenchmarkSpec row.

    Written once here, so every Task-replay row declares its scorer the same way. With
    Named Scores (OME-1268) the row also declares the extra scorers, the score names
    (headline first) and any dropped scorer. A judged row whose scorer asks for a model
    role (``judge_role``, OME-1602) gets a TODO judge that fills that role.
    """

    benchmark_lines: list[str] = [f'        scorer="{scorer}",']
    if scorer_kwargs:
        # WHY json.dumps for str values AND names: repr's single quotes fail the
        # emitted file's ruff-format gate; json escaping is as injection-safe as
        # repr's. Names are registry_params keys — identifiers in practice, but
        # a **kwargs-taking scorer could carry arbitrary inspect_evals strings.
        rendered_kwargs: str = ", ".join(
            f"{json.dumps(name)}: {_python_literal_source(value)}"
            for name, value in sorted(scorer_kwargs.items())
        )
        benchmark_lines.append(f"        scorer_kwargs={{{rendered_kwargs}}},")
    benchmark_lines.extend(_function_argument_lines(scorer_function_kwargs or {}))
    benchmark_lines.extend(
        _named_score_lines(
            extra_scorers, named_scores, dropped_scorers, headline_differs, dropped_metrics
        )
    )
    benchmark_lines.extend(
        _whole_run_metric_lines(whole_run_metric, mean_instead_of, whole_run_headline)
    )
    # WHY the headline metric too: honouring it or keeping the mean is already said above.
    stated: set[str] = {
        *dropped_metrics,
        *(name for name in (mean_instead_of, _metric_of(whole_run_metric)) if name is not None),
    }
    for metric_name in custom_metrics:
        # WHY skip a dropped metric: inspect puts Task-level metrics in place of the scorer's, so
        # _named_score_lines already wrote its "not reproduced" note; a TODO beside it
        # would ask for the same deviation twice (OME-1527).
        if metric_name.rpartition("/")[2] in stated:
            continue
        benchmark_lines.append(
            f"        # TODO(review): the eval reports its own metric {metric_name}, but the"
        )
        benchmark_lines.append(
            "        # benchmark reports the mean per-case score — name that deviation (and how"
        )
        benchmark_lines.append(
            "        # to convert between the two) in the benchmark's description."
        )
    if judged and judge_role is not None:
        benchmark_lines.extend(_role_judge_lines(judge_role))
    elif judged:
        # OME-1240: a judged row must never land silently — the TODO model is
        # refused at assembly by name, so an unreviewed judge cannot ship.
        benchmark_lines.append(
            "        # TODO(review): this scorer grades with an LLM judge. Pin the judge"
        )
        benchmark_lines.append("        # through our gateway: replace the judge-model kwarg with")
        benchmark_lines.append(
            '        # "screamingface/<gateway-model-id>" and declare the SAME id (plus'
        )
        benchmark_lines.append(
            "        # pinned params) here — both join the benchmark's identity."
        )
        benchmark_lines.append("        # If the scorer dispatches on sample metadata, also pass")
        benchmark_lines.append("        # --keep-sample-metadata when importing.")
        benchmark_lines.append('        judge=JudgeSpec(model="TODO"),')
    # Draft Feedback (the Corrective Loop's mid-run check) is never emitted: the field
    # defaults to False on BenchmarkSpec, and turning it on is a per-Benchmark owner decision
    # written by hand with a comment naming it (owner rule 2026-10-07, OME-1513) — never a
    # default, never inferred from the grading family.
    return benchmark_lines


def _role_judge_lines(judge_role: str) -> list[str]:
    """The TODO judge of a row whose scorer asks inspect for a model role (OME-1602, F2).

    WHY TODO: the scorer names no judge; it asks for a role. The TODO model is refused at
    assembly by name until a human pins the judge the role binds to (OME-1240, OME-1370).
    """

    role: str = json.dumps(judge_role)
    return [
        f"        # TODO(review): this scorer asks for the {role} model role instead of",
        "        # naming a judge. Pin the judge through our gateway: replace TODO with the",
        "        # gateway model id the role binds to (plus pinned params) — both join the",
        "        # benchmark's identity.",
        f'        judge=JudgeSpec(model="TODO", model_role={role}),',
    ]


def _named_score_lines(
    extra_scorers: tuple[str, ...],
    named_scores: tuple[str, ...],
    dropped_scorers: tuple[str, ...],
    headline_differs: bool,
    dropped_metrics: tuple[str, ...],
) -> list[str]:
    """The Named Scores declaration of a row (OME-1268): the extra scorers and the score
    names as tuple literals, a dropped scorer as a Named Deviation with its reason, a moved
    headline as a review TODO, and any metric not reproduced as a note."""

    lines: list[str] = []
    if extra_scorers:
        lines.append(f"        extra_scorers={_tuple_literal(extra_scorers)},")
    if named_scores:
        lines.append(f"        named_scores={_tuple_literal(named_scores)},")
    if dropped_scorers:
        lines.append(
            "        # Named Deviation (OME-1268): the Task also declares "
            f"{', '.join(dropped_scorers)}, left out"
        )
        lines.append(
            "        # because it grades with a judge model a multi-scorer row cannot pin,"
        )
        lines.append(
            "        # or because the importing agent dropped it (--drop-scorer). Name the"
        )
        lines.append("        # drop and its effect in the description; the dropped name is part")
        lines.append("        # of the Benchmark Revision.")
        lines.append(f"        dropped_scorers={_tuple_literal(dropped_scorers)},")
    if headline_differs:
        # WHY not only beside Named Scores: with one scorer left after drops the row writes
        # none, and the moved headline still needs a reviewer's eye (OME-1602, PR 5 review).
        headline: str = named_scores[0] if named_scores else "the one scorer kept"
        lines.append(
            f"        # TODO(review): the Headline Score is {headline}, not inspect_evals'"
        )
        lines.append("        # first scorer — confirm the description names which column ranks.")
    for metric_name in dropped_metrics:
        lines.append(f"        # The eval also reports {metric_name}; the Benchmark reports each")
        lines.append(
            "        # scorer's mean per-Case score only, so that metric is not reproduced —"
        )
        lines.append("        # name it in the description.")
    return lines


#: What the importer writes in front of an honoured metric's reference: assembly refuses it,
#: so a reviewer must delete it, and that deletion is the human claim the row needs.
WHOLE_RUN_METRIC_UNREVIEWED: str = "TODO:"


def _whole_run_metric_lines(
    whole_run_metric: str | None, mean_instead_of: str | None, whole_run_headline: str | None
) -> list[str]:
    """The row's whole-run-metric choice (OME-1527): an honoured metric's reference behind a
    review gate (with the key of its dict that is the headline, when the agent named one), or
    the kept mean as a Named Deviation; nothing when there was no choice."""

    if mean_instead_of is not None:
        return [
            f"        # NAMED DEVIATION: the eval scores the whole run with {mean_instead_of};",
            "        # this Benchmark reports the mean per-Case score instead (chosen at import,",
            "        # OME-1527). Name it, and how the two differ, in the description.",
        ]
    if whole_run_metric is None:
        return []
    name: str = _metric_of(whole_run_metric) or whole_run_metric
    # WHY a gate, not a note: inspect metrics declare neither range nor direction, and a
    # Headline Score is higher-is-better up to 1 (xstest's refusal_rate is 0..100, lower is
    # better on xstest_safe). Only a reviewer reading the metric can make that claim.
    return [
        f"        # TODO(review): confirm {name} is higher-is-better up to 1, as a Headline Score",
        f'        # must be; then delete "{WHOLE_RUN_METRIC_UNREVIEWED}" below. If it is not,',
        "        # re-import with --whole-run-metric mean.",
        f'        whole_run_metric="{WHOLE_RUN_METRIC_UNREVIEWED}{whole_run_metric}",',
        *(
            ()
            if whole_run_headline is None
            else (f"        whole_run_headline={json.dumps(whole_run_headline)},",)
        ),
    ]


def _metric_of(reference: str | None) -> str | None:
    """The metric's name from its dotted ``module:constructor`` reference."""

    return None if reference is None else reference.rpartition(":")[2]


def _tuple_literal(items: tuple[str, ...]) -> str:
    """A tuple literal the generated file's format gate accepts: json-quoted strings, the
    one-element trailing comma kept."""

    body: str = ", ".join(json.dumps(item) for item in items)
    return f"({body},)" if len(items) == 1 else f"({body})"


#: Kwarg names evals use to take their judge model — mirrored by the assembly
#: guard's _JUDGE_MODEL_KWARGS in benchmarks.py; the two lists move together.
_JUDGE_MODEL_KWARG_NAMES = frozenset({"model", "grader_model", "judge_model", "scorer_model"})


def _is_judged_by(scorer: str, scorer_kwargs: Mapping[str, Any]) -> bool:
    """A row is judged when its scorer takes a judge — by builtin NAME or by KWARG.

    WHY the kwarg check: a custom eval-module scorer (frontierscience) carries its
    judge under `model` while matching no `model_graded_*` name; a name-only check
    emitted it as a silently-unjudged row (review finding, 2026-09-24). No check
    surface is emitted for a judged row: assembly refuses the pair until the
    check-cost knob (OME-1116), so the generated row stays green-by-construction.
    """

    if scorer.rpartition(":")[2].startswith("model_graded_"):
        return True
    return any(name in _JUDGE_MODEL_KWARG_NAMES for name in scorer_kwargs)


def _grades_with_a_judge(
    scorer: str, scorer_kwargs: Mapping[str, Any], judge_role: str | None
) -> bool:
    """Whether the imported row is written judged: its scorer takes a judge by name or kwarg,
    asks for a model role, or leaves a judge parameter at its default (OME-1602, F2).

    The one home for the rule: the row writer emits the TODO judge on it, and the import
    child keeps each Case's Sample input for that judge on it (OME-1755).
    """

    return (
        _is_judged_by(scorer, scorer_kwargs)
        or judge_role is not None
        or _leaves_a_judge_parameter_unpassed(scorer, scorer_kwargs)
    )


def _leaves_a_judge_parameter_unpassed(scorer: str, scorer_kwargs: Mapping[str, Any]) -> bool:
    """True when the scorer constructor takes a judge parameter the row's kwargs leave at its
    default (niah's ``judge_model``), so the scorer grades with a judge nobody pinned.

    WHY at import: the row is then written judged, with the TODO judge, and fails by name
    the moment it is reviewed, not later in CI's assembly lane (OME-1602, F2).
    """

    return any(name not in scorer_kwargs for name in judge_shape(scorer).parameters)


def _python_literal_source(value: Any) -> str:
    """One scorer kwarg or task-arg value as Python source the emitted file's gates accept.

    WHY recurse instead of json.dumps a container: JSON spells False/None as false/null,
    which ast.parse accepts as NAMES, so the emitted file would parse and then raise
    NameError on import (OME-1273 Review Focus 6). Strings keep json.dumps (double quotes,
    as ruff format writes them); every other scalar keeps repr.

    Example: the task args ``{"shuffle": False, "limit": None}`` render as that same text,
    where json.dumps would write ``{"shuffle": false, "limit": null}``.
    """

    if isinstance(value, dict):
        items: str = ", ".join(
            f"{json.dumps(str(name))}: {_python_literal_source(item)}"
            for name, item in value.items()
        )
        return f"{{{items}}}"
    if isinstance(value, list | tuple):
        # WHY a list for a tuple too: task args cross request.json, which has no tuple.
        return f"[{', '.join(_python_literal_source(item) for item in value)}]"
    return json.dumps(value) if isinstance(value, str) else repr(value)


#: Character sets for text that gets interpolated into GENERATED PYTHON. The Hub
#: controls dataset names and card licenses, so templating them into code is an
#: injection sink (Lane 4): a hostile card could land an executable line in
#: prepare.py. Everything outside these charsets is refused, and the composed files
#: are additionally ast.parse-verified before writing.
_REFERENCE_CHARSET = re.compile(r"^[A-Za-z0-9._:/\- ]*\Z")
_LICENSE_CHARSET = re.compile(r"^[A-Za-z0-9.,+\- ]*\Z")


def _refuse_existing_rows(key: str, texts: Mapping[Path, str]) -> None:
    """Never double a Benchmark: a key already declared in prepare.py or benchmarks.py.

    WHY no constant-stem check any more: it guarded pins.py's ``FOO_BAR_*`` constants, which
    OME-1460 deleted with the Hugging Face path.
    """

    needles: tuple[str, ...] = (f'"{key}": TaskReplayCasesSpec(', f'key="{key}"')
    for path, text in texts.items():
        if any(needle in text for needle in needles):
            raise ImporterError(f"benchmark key {key!r} already exists in {path.name}")


def _with_generated_row(text: str, anchor: str, row_text: str, filename: str) -> str:
    """The whole insertion contract: the generated row lands immediately above the anchor.

    Pure text→text so callers can validate EVERY insertion before writing ANY file.
    """

    lines: list[str] = text.splitlines(keepends=True)
    positions: list[int] = [i for i, line in enumerate(lines) if line.strip() == anchor.strip()]
    if len(positions) != 1:
        raise ImporterError(
            f"{filename}: expected exactly one anchor line {anchor!r}, found {len(positions)} — "
            "the insertion contract is broken; restore the anchor comment"
        )
    lines.insert(positions[0], row_text)
    return "".join(lines)


def _write_verified_python(path: Path, text: str) -> None:
    """The last injection backstop: never write a file that does not parse."""

    try:
        ast.parse(text, filename=path.name)
    except SyntaxError as exc:
        raise ImporterError(
            f"{path.name}: the composed file does not parse ({exc.msg}, line {exc.lineno}) — "
            "refusing to write; the generated row is malformed"
        ) from exc
    path.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


class TaskReplayImporter(Protocol):
    """The seam main() imports through: the two replays, injectable for tests."""

    def __call__(
        self,
        task_ref: str,
        task_args: Mapping[str, Any] | None,
        *,
        excluded_sample_ids: tuple[str, ...] | None,
        has_answer_key: bool,
        shuffle_seed: int | None,
        choice_shuffle_seed: int | None,
        keep_sample_metadata: bool,
        whole_run_metric: WholeRunMetricChoice | None = None,
        empty_answer_key_allowed: bool = False,
        letter_list_key: bool = False,
        drop_scorers: tuple[str, ...] = (),
    ) -> TaskReplayImport:
        """Seal the Cases by two replays, as import_replay.import_by_task_replay does."""
        ...


def main(
    argv: list[str] | None = None,
    *,
    dataset_info: Callable[[str, str | None], Any] | None = None,
    import_by_task_replay: TaskReplayImporter | None = None,
    arxiv_fetch: Callable[[str], str] | None = None,
) -> int:
    """Import one inspect eval as an Imported Benchmark, by Task replay (OME-1460, R10).

    There is one path: the eval's own task function is called in a clean child, twice, and
    its Cases are sealed with a Case Digest; the declaration and the BenchmarkSpec row are
    written for the dev to review. ``dataset_info``, ``import_by_task_replay`` and
    ``arxiv_fetch`` (the paper lookup behind Benchmark Provenance, OME-1455) are injectable
    for tests, so none opens a socket.

    Returns:
        0 when the rows are written; 1 when the import is refused (one ERROR line, no write).
    """

    parser = argparse.ArgumentParser(
        prog="python -m screamingface_engine_inspect.importer",
        description="Generate one Imported Benchmark's rows by replaying an inspect task.",
    )
    parser.add_argument("task_ref", help="dotted task reference, e.g. inspect_evals.mod.mod:task")
    parser.add_argument("--key", required=True, help="the benchmark key (catalogue id suffix)")
    parser.add_argument(
        "--task-arg",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="argument forwarded to the task function (repeatable), e.g. fewshot=0",
    )
    parser.add_argument(
        "--shuffle-seed",
        type=int,
        default=None,
        help="the seed forced onto an hf_dataset row shuffle the eval makes without one; "
        "refused when the eval makes none (D7)",
    )
    parser.add_argument(
        "--choice-shuffle-seed",
        type=int,
        default=None,
        help="the seed forced onto a bare shuffle_choices=True; refused when the eval makes "
        "none (D7)",
    )
    parser.add_argument(
        "--engine-src",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="directory holding prepare.py/benchmarks.py (default: this package)",
    )
    _add_task_replay_arguments(parser)
    args = parser.parse_args(argv)

    try:
        _import_by_task_replay_cli(args, dataset_info, import_by_task_replay, arxiv_fetch)
    except ImporterError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


def _add_task_replay_arguments(parser: argparse.ArgumentParser) -> None:
    """The flags that say what only the importing agent knows."""

    parser.add_argument(
        "--excluded-sample-id",
        action="append",
        default=[],
        metavar="ID",
        help="an inspect_evals Sample id to leave out (repeatable), a Named Deviation whose "
        "reason the row must state, e.g. stages_full:14",
    )
    # WHY exclusive: one says no Sample has an answer key, the other that some do.
    answer_key = parser.add_mutually_exclusive_group()
    answer_key.add_argument(
        "--no-answer-key",
        action="store_true",
        help="the eval's Samples carry no answer key, so an empty one is accepted; the "
        "Benchmark row must then say who grades without it",
    )
    answer_key.add_argument(
        "--empty-answer-key-allowed",
        action="store_true",
        help="some Samples have an empty answer key that is itself the answer, read by the "
        "eval's own scorer (contracteval: no related clause, so the right reply declines); "
        "Samples with a key are checked as usual",
    )
    parser.add_argument(
        "--letter-list-key",
        action="store_true",
        help="multiple-choice Samples key several options by letter, as a list (stereoset) "
        "or one comma-joined string (chembench's A,D); each letter is checked against the "
        "options instead of the key being refused",
    )
    parser.add_argument(
        "--keep-sample-metadata",
        action="store_true",
        help="keep the Sample metadata although the scorer is inspect's own, because a "
        "Judge template reads it (coconot's rubric)",
    )
    parser.add_argument(
        "--drop-scorer",
        action="append",
        default=[],
        metavar="NAME",
        help="an extra scorer to leave out by its registry name (repeatable), a Named "
        "Deviation the row shows, e.g. stereoset_scorer (OME-1602)",
    )
    parser.add_argument(
        "--whole-run-metric",
        choices=("honour", "mean"),
        default=None,
        help="for a Task whose headline metric is not a plain mean: honour scores the run with "
        "the eval's own metric (the row names it, behind a review gate), mean keeps the mean "
        "per-Case score under a Named Deviation (OME-1527)",
    )
    parser.add_argument(
        "--whole-run-headline",
        default=None,
        metavar="KEY",
        help="with --whole-run-metric honour, for a metric that returns several numbers by "
        "name: the one that is the Benchmark's headline score, e.g. f1; the others are "
        "published beside it as run metrics (OME-1527)",
    )
    parser.add_argument(
        "--nltk-resource",
        action="append",
        default=[],
        metavar="NAME",
        help="an nltk resource the Task's scorer reads at grading time (repeatable), e.g. "
        "punkt_tab; downloaded once here to seal its files, then at every image build into "
        "the bundle, because the grading job has no network (OME-1527, R8)",
    )
    parser.add_argument(
        "--retrieval-policy",
        default=None,
        metavar="ID",
        help="the exam lets the Candidate search the web under this named policy, e.g. "
        "draco/reproduction; needs --retrieval-excluded-domain (OME-1527)",
    )
    parser.add_argument(
        "--retrieval-excluded-domain",
        action="append",
        default=[],
        metavar="DOMAIN",
        help="with --retrieval-policy, a bare domain the Candidate must never reach "
        "(repeatable), e.g. arxiv.org",
    )


def _import_by_task_replay_cli(
    args: argparse.Namespace,
    dataset_info: Callable[[str, str | None], Any] | None,
    import_by_task_replay: TaskReplayImporter | None,
    arxiv_fetch: Callable[[str], str] | None = None,
) -> None:
    """The command's one path: two replays, the card license, the two rows (OME-1273/1460).

    Stages: (1) import_by_task_replay seals the Cases (both replays run here; refusals are
    ImporterErrors); (2) the one Hugging Face card, if any, gives a cleared license or TODO
    (D13); (3) the declaration and the BenchmarkSpec row are written; (4) stderr lists each
    Case Source so the importing agent can check them against the eval's loader.
    """

    # WHY lazy: task_replay_rows and import_replay import this module.
    from screamingface_engine_inspect.import_replay import (
        import_by_task_replay as replay_both_times,
    )
    from screamingface_engine_inspect.task_replay_rows import (
        AGGREGATE_DATASET_WARNING,
        CardLicense,
        card_license_of,
        write_task_replay_rows,
    )

    # WHY before the replays: the key names a number of an honoured metric's dict, so without
    # honour it is a contradiction, refused before any child runs.
    if args.whole_run_headline is not None and args.whole_run_metric != "honour":
        raise ImporterError(
            "--whole-run-headline names a number the honoured whole-run metric returns; it "
            "needs --whole-run-metric honour"
        )
    retrieval_policy: RetrievalPolicyDeclaration | None = _retrieval_policy_of(args)
    empty_key_option: dict[str, Any] = (
        {"empty_answer_key_allowed": True} if args.empty_answer_key_allowed else {}
    )
    # WHY only when given, like the empty-key option: a command without these flags passes the
    # import exactly the options it always did (OME-1602).
    letter_option: dict[str, Any] = {"letter_list_key": True} if args.letter_list_key else {}
    drop_option: dict[str, Any] = (
        {"drop_scorers": tuple(args.drop_scorer)} if args.drop_scorer else {}
    )
    imported: TaskReplayImport = (import_by_task_replay or replay_both_times)(
        args.task_ref,
        _parse_task_args(args.task_arg),
        excluded_sample_ids=tuple(args.excluded_sample_id) or None,
        has_answer_key=not args.no_answer_key,
        shuffle_seed=args.shuffle_seed,
        choice_shuffle_seed=args.choice_shuffle_seed,
        keep_sample_metadata=args.keep_sample_metadata,
        # WHY only when given: absence stays absence, so a command without these flags
        # passes the import exactly the options it always did.
        **({} if args.whole_run_metric is None else {"whole_run_metric": args.whole_run_metric}),
        **empty_key_option,
        **letter_option,
        **drop_option,
    )
    imported = _with_nltk_data(imported, args.nltk_resource)
    card: CardLicense = card_license_of(
        imported.case_sources, dataset_info=dataset_info or _hub_dataset_info
    )
    write_task_replay_rows(
        args.key,
        imported,
        engine_src=args.engine_src,
        license=card.value,
        card_license=card.card_says,
        provenance=read_provenance_facts(args.task_ref, fetch=arxiv_fetch),
        whole_run_headline=args.whole_run_headline,
        retrieval_policy=retrieval_policy,
        aggregate_signal=card.aggregate_signal,
    )
    sources: str = "\n".join(f"  {source.as_comment()}" for source in imported.case_sources)
    print(
        f"Task-replay rows for {args.key!r} written into {args.engine_src} — "
        f"{imported.declaration.case_count} Cases, Case Digest "
        f"{imported.declaration.case_digest[:12]}…, license {card.value}. Case Sources:\n"
        f"{sources}\n"
        "Onboarding is AI-first: agent, check each Case Source against the eval's loader, "
        "fill the TODO catalogue prose and resolve every TODO(review), then run the gates — "
        "a human decides the license and reviews the diff before merge.",
        file=sys.stderr,
    )
    if card.aggregate_signal is not None:
        # WHY not a refusal: the shape only hints at a bundle (OME-1757). The import still
        # succeeds; its licence is TODO, which the licence gate refuses until a human who
        # checked each source writes the line.
        print(f"WARNING: {AGGREGATE_DATASET_WARNING} ({card.aggregate_signal}).", file=sys.stderr)


def _with_nltk_data(imported: TaskReplayImport, resources: list[str]) -> TaskReplayImport:
    """Download the named nltk resources once and seal their files onto the declaration,
    as the replays seal the Cases; unchanged when none are named (OME-1527, R8)."""

    if not resources:
        return imported
    names: tuple[str, ...] = tuple(dict.fromkeys(resources))
    with tempfile.TemporaryDirectory(prefix="nltk-data-import-") as scratch:
        try:
            digest: str = download_nltk_data(Path(scratch) / NLTK_DATA_DIR, names)
        except NltkDataError as exc:
            raise ImporterError(str(exc)) from exc
    declaration: TaskReplayCasesSpec = replace(
        imported.declaration, nltk_resources=names, nltk_data_digest=digest
    )
    return replace(imported, declaration=declaration)


def _retrieval_policy_of(args: argparse.Namespace) -> RetrievalPolicyDeclaration | None:
    """The row's retrieval policy from its two flags, refused before any replay runs."""

    if args.retrieval_policy is None:
        if args.retrieval_excluded_domain:
            raise ImporterError("--retrieval-excluded-domain needs --retrieval-policy")
        return None
    # WHY lazy: single_shot pulls in the Engine's benchmark modules, which only this flag needs.
    from screamingface_engine_inspect.single_shot import RetrievalPolicyDeclaration

    try:
        return RetrievalPolicyDeclaration(
            policy_id=args.retrieval_policy,
            excluded_domains=tuple(args.retrieval_excluded_domain),
        )
    except ValueError as exc:
        raise ImporterError(str(exc)) from None


def _parse_task_args(pairs: list[str]) -> dict[str, Any]:
    """``NAME=VALUE`` flags → task kwargs; values parse as literals, else stay strings."""

    parsed: dict[str, Any] = {}
    for pair in pairs:
        name, separator, raw = pair.partition("=")
        if not separator:
            raise ImporterError(f"--task-arg must be NAME=VALUE, got {pair!r}")
        try:
            parsed[name] = ast.literal_eval(raw)
        except (ValueError, SyntaxError):
            parsed[name] = raw
    return parsed


if __name__ == "__main__":  # pragma: no cover — the module IS the command
    # WHY re-import: under `python -m` this file runs as __main__, a second copy of the
    # module whose ImporterError is a different class from the one task_replay_rows and
    # import_replay raise; main's `except` must name the canonical class (OME-1273).
    from screamingface_engine_inspect.importer import main as _canonical_main

    sys.exit(_canonical_main())
