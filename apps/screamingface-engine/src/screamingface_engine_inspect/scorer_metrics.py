# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against. Only unresolved-import
# reporting is relaxed; every other diagnostic stays on.
"""What inspect's registry says about a scorer: its name, and what kind of headline it
declares — a plain mean, or something else.

FEATURE (OME-1268): a Benchmark's Headline Score is the mean of its headline column over
the graded Cases. A scorer whose FIRST declared metric is not a plain mean (SimpleQA's
``simpleqa_metric``, a formula over the column means) would have its headline published
as ``mean(correct)`` by that reducer — the wrong number. The importer (PR 4 of 5) reads
this and refuses such a Task unless the importing agent chooses, per Benchmark, to honour
the eval's own metric or to keep the mean under a Named Deviation (OME-1527, R1).

Mental model: ask the scorer "what number do you put at the top of your results
column?" — if the answer is "inspect's own average, unmodified", we can reproduce it;
anything else needs a declared formula first.
"""

from __future__ import annotations

from typing import Any, Literal

#: QUALIFIED registry names of the metrics that ARE a plain mean of one column.
#: WHY qualified: an eval may register its own metric named ``accuracy`` (hle's, which
#: converts each value first); only inspect's own, default-constructed, is the mean we
#: reproduce.
_PLAIN_MEANS: frozenset[str] = frozenset({"inspect_ai/accuracy", "inspect_ai/mean"})
#: Declared beside a mean on nearly every scorer; it never changes what the headline is.
_IGNORED: frozenset[str] = frozenset({"inspect_ai/stderr"})
#: What the importer writes for a metric that has no registry name (inspect's grouped
#: form, name → metrics). WHY words, not a sentinel: the note lands in a generated row and
#: must pass the renderer's reference charset; ``<unnamed metric>`` refused the whole import.
_GROUPED_BLOCK: str = "a grouped metric block"

type HeadlineMetricKind = Literal["mean", "other"]


def headline_metric_kind(scorer: Any) -> HeadlineMetricKind:
    """``"mean"`` when the scorer's first declared metric (ignoring ``stderr``) is inspect's
    own ``accuracy`` or ``mean`` with no conversion argument; ``"other"`` for a custom
    metric (even one named ``accuracy``), an ``accuracy(to_float=...)``, a grouped metric
    block, or a scorer that declares no metric at all.

    The headline is the FIRST declared metric, inspect's own rule for a Task with no
    ``headline_metric``. Extra metrics after it (cyberseceval_4's grouped breakdowns)
    do not change the answer: they are the importer's Named Deviation, not a refusal.
    """

    headline: Any | None = _headline_metric(scorer)
    return "mean" if headline is not None and _is_plain_mean(headline) else "other"


def extra_metric_names(scorer: Any) -> tuple[str, ...]:
    """Every declared metric that is neither the headline nor ``stderr`` nor a plain mean,
    by registry name — the breakdowns the Benchmark does not reproduce (cyberseceval_4's
    grouped accuracy and Jaccard). The importer writes them as a Named Deviation note; a
    grouped metric block after the headline, which has no registry name, is written in
    words (``a grouped metric block``)."""

    extras: list[str] = []
    seen_headline: bool = False
    for metric in _declared_metrics(scorer):
        if metric is None:
            extras.append(_GROUPED_BLOCK)
            continue
        if _qualified_name(metric) in _IGNORED:
            continue
        if not seen_headline:
            seen_headline = True
            continue
        if not _is_plain_mean(metric):
            extras.append(_metric_name(metric))
    return tuple(extras)


def declared_score_columns(scorer: Any) -> tuple[str, ...]:
    """The keys of a dict Score, as the scorer declares its metrics per column, in that order;
    empty for a scorer with one metric list.

    Worked example, GDP.pdf's scorer: ``{"all_pass": [mean()], "mean_criteria": [mean()]}``
    gives ``("all_pass", "mean_criteria")``, the headline first, as inspect lists it.
    """
    from inspect_ai.scorer._scorer import scorer_metrics

    try:
        declared: Any = scorer_metrics(scorer)
    except (KeyError, AttributeError):
        return ()
    return tuple(declared) if isinstance(declared, dict) else ()


def headline_metric_name(scorer: Any) -> str | None:
    """The unqualified registry name of the headline metric, for a refusal message;
    ``None`` when the scorer declares none, a grouped block, or an unregistered one."""

    headline: Any | None = _headline_metric(scorer)
    return None if headline is None else _metric_name(headline)


def headline_metric_reference(scorer: Any) -> str:
    """The dotted ``module:constructor`` reference a row writes to honour the scorer's
    headline metric (``inspect_evals.xstest.xstest:refusal_rate``), called with no arguments.

    Raises ``ValueError`` saying why the row cannot name it: a grouped metric block or an
    unregistered metric has no constructor; one built with arguments (bbeh's
    ``grouped(accuracy(), group_key="task")``) is a metric OBJECT the row cannot rebuild from
    a name; one whose module does not export its constructor cannot be imported back; one
    declared ``@metric(scores="unreduced")`` reads each Sample's raw Score, where the tally
    hands it the reduced one.
    """

    from importlib import import_module

    from inspect_ai._util.registry import registry_params

    headline: Any | None = _headline_metric(scorer)
    if headline is None:
        raise ValueError("a grouped metric block or an unregistered metric has no constructor")
    if reads_unreduced_scores(headline):
        raise ValueError("it asks for unreduced Scores, which the tally does not keep")
    name: str = _metric_name(headline)
    params: dict[str, Any] = dict(registry_params(headline))
    if params:
        raise ValueError(f"it is created with arguments {sorted(params)}")
    qualified: str = str(_qualified_name(headline))
    # WHY: inspect's own metrics are defined in private modules and exported here.
    module_name: str = (
        "inspect_ai.scorer" if qualified.startswith("inspect_ai/") else headline.__module__
    )
    if not hasattr(import_module(module_name), name):
        raise ValueError(f"{module_name} does not export its constructor")
    return f"{module_name}:{name}"


def reads_unreduced_scores(metric: Any) -> bool:
    """True for a metric declared ``@metric(scores="unreduced")``: inspect hands it each
    Sample's raw Score ("C"), never the reduced one (1.0) the whole-run tally keeps."""

    from inspect_ai.scorer._metric import metric_scores

    return metric_scores(metric) == "unreduced"


def any_match_reducers(attempts: int) -> dict[str, Any]:
    """inspect's own epoch reducers that mean "met if any of ``attempts`` tries met it", by
    the name inspect logs them under, each freshly built from inspect's own factory.

    The one list both sides share (OME-1458, OME-1527): the importer accepts a Task's epochs
    as Attempts only when every reducer it declares is one of these, and a row honouring a
    whole-run metric names one of them so the tally can rebuild it. At ``attempts=2``:
    ``max``, ``at_least_1`` and ``pass_at_2``.
    """

    from inspect_ai.scorer import at_least, max_score, pass_at

    return {
        "max": max_score(),
        "at_least_1": at_least(1),
        f"pass_at_{attempts}": pass_at(attempts),
    }


#: inspect's name for ``pass_at(1)``: over N > 1 epochs it is c/N, the mean of the epoch marks
#: at full value, so a Task declaring it as its headline publishes the mean over N Attempts
#: (``docs/spec/2026-11-09-attempts-mean-fold.md``). Both the fold and the tally read it.
MEAN_OVER_ATTEMPTS_REDUCER: str = "pass_at_1"


def mean_over_attempts_reducer() -> Any:
    """inspect's own ``pass_at(1)``, freshly built: the reducer the tally replays for a row that
    folds its Attempts by the mean."""

    from inspect_ai.scorer import pass_at

    return pass_at(1)


def attempts_reducers(attempts: int) -> dict[str, Any]:
    """Every epoch reducer a row with ``attempts`` above 1 may name, by inspect's log name: the
    any-of-N three and ``pass_at_1`` (the mean over Attempts), each from inspect's own factory."""

    return {
        **any_match_reducers(attempts),
        MEAN_OVER_ATTEMPTS_REDUCER: mean_over_attempts_reducer(),
    }


#: inspect's name for its ``mean`` reducer (``mean_score``), the default a Task with epochs and
#: no reducer gets: the average of the epoch marks, key by key for a dict Score. A row names it
#: by hand (OME-1875: Surge's GDP.pdf task declares no epochs, so ``inspect eval --epochs 5``
#: reduces with it); the importer still refuses it on a Task that declares it.
MEAN_SCORE_REDUCER: str = "mean"


def row_reducers(attempts: int) -> dict[str, Any]:
    """Every epoch reducer a hand-written row with ``attempts`` above 1 may name: the ones the
    importer admits (:func:`attempts_reducers`) and inspect's ``mean``, each from inspect's own
    factory."""

    from inspect_ai.scorer import mean_score

    return {**attempts_reducers(attempts), MEAN_SCORE_REDUCER: mean_score()}


def score_value_as_float(value: Any) -> float:
    """A Score value read as inspect's default ``value_to_float`` reads it: "C" → 1.0,
    "I" → 0.0, a number as itself — the reading inspect's reducers and metrics share."""

    from inspect_ai.scorer import value_to_float

    return float(value_to_float()(value))


def failed_sample_score(sample_id: int) -> Any:
    """The mark a FAILED Case hands a whole-run metric on a withhold row: a bare 0.0 Score.

    WHY bare (OME-1998): a Case whose Candidate call or grading failed has no Score of its
    own, and the row declared that its metric reads such a Case as 0
    (``whole_run_failed_case_zero``). No metadata, and no abstain mark: failing is a
    different fact from a Candidate that abstained (``zero_sample_score``).
    """

    from inspect_ai.scorer import SampleScore, Score

    return SampleScore(score=Score(value=0.0), sample_id=sample_id)


def zero_sample_score(kept: Any | None, sample_id: int) -> Any:
    """A Case's mark rewritten to 0.0 for a whole-run metric, marked as an abstain: the kept
    one with its value zeroed and its metadata kept, or a bare 0.0 Score when inspect filed
    none.

    WHY keep the metadata: a metric may read it to place the Case (contracteval's F1 files it
    in a cell by ``is_positive``), and only the value is what the abstain rule changes. A dict
    value (ifeval's Named Score columns) has every column zeroed, so its shape stays.

    CONTRACT: the metadata gains ``candidate_abstained: True`` (the lane's abstain mark,
    ``CANDIDATE_ABSTAINED``), on the bare Score too. A metric that reads verdicts from the
    metadata rather than the value (ifeval's instruction verdicts) must honour it and count the
    Case as failing every verdict; the kept verdicts are the judge's view of an empty answer.
    WHY not the bare word ``abstained``: contracteval's metadata already uses it for a reply
    declining ("no related clause"), a different fact.
    """

    from inspect_ai.scorer import SampleScore, Score

    from screamingface_engine.benchmarks.case_records import CANDIDATE_ABSTAINED

    if kept is None:
        return SampleScore(
            score=Score(value=0.0, metadata={CANDIDATE_ABSTAINED: True}), sample_id=sample_id
        )
    value: object = kept.score.value
    zeroed: object = dict.fromkeys(value, 0.0) if isinstance(value, dict) else 0.0
    metadata: dict[str, Any] = {**(kept.score.metadata or {}), CANDIDATE_ABSTAINED: True}
    return kept.model_copy(
        update={"score": kept.score.model_copy(update={"value": zeroed, "metadata": metadata})}
    )


def scorer_registry_name(scorer: Any) -> str:
    """The unqualified registry name of a scorer or its constructor (``f1`` for
    ``inspect_ai.scorer.f1``) — the name a Named Score column carries.

    Raises ``ValueError`` (inspect's own) for an object the registry does not know.
    """

    from inspect_ai._util.registry import registry_unqualified_name

    return str(registry_unqualified_name(scorer))


def _headline_metric(scorer: Any) -> Any | None:
    """The first declared metric that is not ``stderr``; ``None`` when the scorer declares
    none, declares a grouped block, or declares one the registry does not know."""

    for metric in _declared_metrics(scorer):
        if metric is None:
            return None
        if _qualified_name(metric) not in _IGNORED:
            return metric
    return None


def _declared_metrics(scorer: Any) -> list[Any | None]:
    """The scorer's declared metrics in order; ``None`` stands for one with no registry
    identity (a grouped block, an unregistered object).

    A per-column declaration (``{"all_pass": [mean()], "mean_criteria": [mean()]}``, for a
    scorer whose Score is a dict) is read column by column, in declared order, so its first
    column's first metric is the headline. Worked example, GDP.pdf's scorer: ``all_pass``'s
    ``mean()`` is the headline, a plain mean, and ``mean_criteria``'s ``mean()`` is no extra.
    """

    from inspect_ai.scorer._scorer import scorer_metrics

    try:
        declared: Any = scorer_metrics(scorer)
    except (KeyError, AttributeError):
        declared = []
    # WHY column by column (OME-1875): inspect applies each column's metrics to that key of
    # the dict Score and lists the first column first. A row now publishes such a scorer's
    # columns as Named Scores, headline first, and the tally averages the headline column, so
    # a first column whose metric is inspect's plain mean is the same number inspect reports.
    # Before Named Scores the whole dict read as one unnamed block, which no mean reproduces.
    metrics: list[Any] = (
        [metric for column in declared.values() for metric in column]
        if isinstance(declared, dict)
        else list(declared)
    )
    return [None if _qualified_name(metric) is None else metric for metric in metrics]


def _is_plain_mean(metric: Any) -> bool:
    """True for inspect's own ``accuracy`` or ``mean``, default-constructed.

    WHY the parameter check: ``accuracy(to_float=lambda v: 1 - float(v))`` keeps the
    registry name ``inspect_ai/accuracy`` but averages a transformed column — inspect
    would publish 1.0 where our column mean says 0.0. Identity is name AND no arguments.
    """

    from inspect_ai._util.registry import registry_params

    return _qualified_name(metric) in _PLAIN_MEANS and not registry_params(metric)


def _qualified_name(metric: Any) -> str | None:
    """One metric's qualified registry name (``inspect_ai/accuracy``), or ``None`` for a
    grouped block or an unregistered object."""

    from inspect_ai._util.registry import registry_info

    if isinstance(metric, dict):
        return None
    try:
        return str(registry_info(metric).name)
    except Exception:  # noqa: BLE001 — an unregistered metric still has no plain name
        return None


def _metric_name(metric: Any) -> str:
    """One registered metric's unqualified name (``accuracy``), for messages and notes."""

    from inspect_ai._util.registry import registry_unqualified_name

    return str(registry_unqualified_name(metric))
