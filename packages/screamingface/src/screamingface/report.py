"""Immutable public Report values."""

from __future__ import annotations

import math
import warnings
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from os import PathLike
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal, cast, overload
from uuid import UUID

if TYPE_CHECKING:
    from screamingface._reproduction import Reproduction

from screamingface._case_views import case_trace
from screamingface._client_provenance import client_version as _client_version
from screamingface._evaluation.case_selection import selection_fingerprint, selection_of
from screamingface._evaluation.model import _canonical_url4
from screamingface._immutable_json import freeze_json, freeze_mapping, thaw_mapping
from screamingface._named_values import _NamedValues
from screamingface._operation_projection import _operation_dict, _require_operation_references
from screamingface._report_primitives import (
    CaseId,
    Failure,
    Usage,
    _case_id,
    _cost,
    _duration,
    _nonblank,
    _usage,
    capture_status_value,
)
from screamingface.accounting import AccountingBreakdown, accounting_breakdown
from screamingface.case_result import (
    CaseGrade,
    CaseResult,
    Check,
    Evidence,
    EvidenceProducer,
    _bind_operation_graph,
    named_scores,
)
from screamingface.combine_evidence import (
    CombineCut,
    CombineEvidence,
    CombineGate,
    CombineNarrow,
    CombineSampleCount,
    CombineSimilarity,
)
from screamingface.discovery import BenchmarkInfo
from screamingface.operation import OperationInfo, _operation_dag
from screamingface.operation_accounting import OperationAccounting, OperationCache
from screamingface.report_trace import TRACE_SCHEMA, TraceEntry
from screamingface.url4 import Url4

# PD33: ``source`` is a member kind and never the kind of a whole Candidate (spec A17), so a
# CandidateResult holds only the Candidate kinds.
type _CandidateResultKind = Literal[
    "model", "fusion", "pipeline", "corrective_loop", "self_corrective", "gate", "router"
]
type RecipeKind = _CandidateResultKind | Literal["source"]
# FEATURE: OME-1252 / OME-1251 D4 — whether this run's reported cost can be believed as a
# number. A RUN-level vocabulary, deliberately not the gateway's per-call `DirectCostStatus`:
# a run is many calls, and no member of that one can say "forty priced, three not".
#
#   complete     every component priced — `usage.cost_usd` is exact
#   partial      not derivable, but provider-authored cache savings were observed, so a real
#                lower bound exists even though the total does not
#   unavailable  not derivable, and no such evidence
type RunCostStatus = Literal["complete", "partial", "unavailable"]


@dataclass(frozen=True, slots=True, init=False)
class MemberResult:
    """Compact outcome for one direct member of a fanout block.

    Usage is derived only from retained accounting uniquely attributed to this member's
    operation ID in every Case; unsupported ownership remains ``None``.
    An empty Usage or Failure collection means attribution was available and
    observed no activity or failures; it must not stand in for unavailable attribution.
    """

    operation_id: str
    name: str
    kind: RecipeKind
    models: tuple[str, ...]
    failures: tuple[Failure, ...] | None
    duration_ms: int | None
    usage: Usage | None

    def __init__(
        self,
        *,
        operation_id: str,
        name: str,
        kind: RecipeKind,
        models: Sequence[str],
        failures: Sequence[Failure] | None,
        duration_ms: int | None,
        usage: Usage | None,
    ) -> None:
        object.__setattr__(
            self,
            "operation_id",
            _nonblank(operation_id, "Member operation_id"),
        )
        object.__setattr__(self, "name", _nonblank(name, "Member name"))
        object.__setattr__(self, "kind", _kind(kind, "Member"))
        object.__setattr__(self, "models", _member_models(models, self.kind))
        object.__setattr__(
            self,
            "failures",
            None if failures is None else _failures(failures, "Member"),
        )
        object.__setattr__(self, "duration_ms", _duration(duration_ms, "Member"))
        object.__setattr__(self, "usage", None if usage is None else _usage(usage, "Member"))

    def to_dict(self) -> dict[str, object]:
        return {
            "operation_id": self.operation_id,
            "name": self.name,
            "kind": self.kind,
            "models": list(self.models),
            "failures": (
                None if self.failures is None else [failure.to_dict() for failure in self.failures]
            ),
            "duration_ms": self.duration_ms,
            "usage": None if self.usage is None else self.usage.to_dict(),
        }


class _CaseResults(Sequence[CaseResult]):
    """Ordered Case Results with explicit identity lookup.

    Integer ``[]`` access remains ordinary sequence position. Domain identity is
    intentionally spelled ``by_id(...)`` so an integer Case ID can never be
    mistaken for an index.
    """

    __slots__ = ("_by_id", "_items")

    def __init__(self, values: Sequence[CaseResult]) -> None:
        if isinstance(values, str | bytes) or not isinstance(values, Sequence):
            raise TypeError("Candidate cases must be an ordered sequence")
        from screamingface._results.cases import DiskCases

        if isinstance(values, DiskCases):
            if not values:
                raise ValueError("a Candidate Result requires at least one Case Result")
            self._items = values
            self._by_id = None
            return
        items = tuple(values)
        if any(not isinstance(value, CaseResult) for value in items):
            raise TypeError("Candidate cases must contain sf.CaseResult values")
        if not items:
            raise ValueError("a Candidate Result requires at least one Case Result")
        by_id: dict[CaseId, CaseResult] = {}
        for item in items:
            if item.case_id in by_id:
                raise ValueError(f"duplicate Candidate Case Result id {item.case_id!r}")
            by_id[item.case_id] = item
        self._items = items
        self._by_id = MappingProxyType(by_id)

    @overload
    def __getitem__(self, index: int) -> CaseResult: ...

    @overload
    def __getitem__(self, index: slice) -> tuple[CaseResult, ...]: ...

    def __getitem__(self, index: int | slice) -> CaseResult | tuple[CaseResult, ...]:
        return self._items[index]

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self) -> Iterator[CaseResult]:
        return iter(self._items)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Sequence):
            return len(self) == len(other) and all(a == b for a, b in zip(self, other))
        return NotImplemented

    def __repr__(self) -> str:
        return repr(self._items)

    def _identities(self) -> Iterator[CaseId]:
        from screamingface._results.cases import DiskCases

        if isinstance(self._items, DiskCases):
            yield from self._items.identities()
        else:
            yield from (case.case_id for case in self._items)

    @property
    def _disk_path(self) -> Path | None:
        from screamingface._results.cases import DiskCases

        return self._items.path if isinstance(self._items, DiskCases) else None

    def _gradeable_count(self) -> int:
        from screamingface._results.cases import DiskCases

        if isinstance(self._items, DiskCases) and self._items.gradeable is not None:
            return self._items.gradeable
        return sum(case.grade is not None and case.grade.score is not None for case in self._items)

    def _failures(self) -> Iterator[Failure]:
        from screamingface._results.cases import DiskCases

        if isinstance(self._items, DiskCases):
            yield from self._items.failures()
        else:
            for case in self._items:
                yield from case.failures

    def by_id(self, case_id: CaseId) -> CaseResult:
        """Return the Case with this domain ID without treating integers as positions."""

        selected = _case_id(case_id)
        from screamingface._results.cases import DiskCases

        if isinstance(self._items, DiskCases):
            return self._items.by_id(selected)
        assert self._by_id is not None
        try:
            return self._by_id[selected]
        except KeyError:
            raise KeyError(f"unknown Case id {selected!r}") from None


def _answer_seed(value: object) -> int | None:
    """Validate the declared sitting: any integer or None; bool is not a sitting."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("Candidate answer_seed must be an integer or None")
    return value


def _capture(
    pinned_cache: object, capture_status: object
) -> tuple[str | None, Literal["complete", "partial"] | None]:
    """Validate the frozen copy pair; stricter than the Scoreboard on the spelling of the id.

    INVARIANT: a copy id is a canonical (lower-case, hyphenated) UUID string, and a copy id never
    travels without its status. The board refuses the pair without a status. It also accepts other
    spellings of a UUID and normalises them; the Client refuses those instead, so the id it stores
    and sends is exactly the id the Engine stated.
    """
    if pinned_cache is not None and (
        not isinstance(pinned_cache, str) or not _is_canonical_uuid(pinned_cache)
    ):
        raise ValueError("Candidate pinned_cache must be a UUID string or None")
    status = capture_status_value(capture_status)
    if pinned_cache is not None and status is None:
        raise ValueError("Candidate pinned_cache requires capture_status")
    return pinned_cache, status


def _partial_reasons(value: Sequence[str]) -> tuple[str, ...]:
    """The partial reason names of one capture, sorted and without repeats.

    INVARIANT: each reason is a non-empty string. A value of another type is a TypeError.
    """
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TypeError("Candidate capture_partial_reasons must be a sequence of strings")
    if not all(isinstance(reason, str) for reason in value):
        raise TypeError("Candidate capture_partial_reasons must name each reason as a string")
    if not all(value):
        raise ValueError("Candidate capture_partial_reasons must not name an empty reason")
    return tuple(sorted(set(value)))


def _require_reproduction(value: object) -> None:
    from screamingface._reproduction import Reproduction

    if value is not None and not isinstance(value, Reproduction):
        raise TypeError("Candidate reproduction must be a sf.Reproduction or None")


def _is_canonical_uuid(value: str) -> bool:
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


_RUN_ID_DEPRECATED = (
    "CandidateResult.run_id is deprecated and will be removed; use attempt_id, the same value. "
    "Report.run_id now names the evaluation's Run."
)


def _attempt_id(attempt_id: str | None, run_id: str | None) -> str:
    """The Candidate's attempt id, from ``attempt_id`` or the deprecated ``run_id=``."""
    if run_id is not None:
        # WHY stacklevel 3: the warning names the constructor's caller, so an SDK module that
        # still passes `run_id=` fails its tests (`error::DeprecationWarning:screamingface`).
        warnings.warn(_RUN_ID_DEPRECATED, DeprecationWarning, stacklevel=3)
        # WHY it wins over `attempt_id`: code that copies every field and then sets `run_id=`
        # (the only way to name the attempt before this release) keeps meaning what it meant.
        attempt_id = run_id
    if attempt_id is None:
        raise TypeError("CandidateResult needs attempt_id")
    return _nonblank(attempt_id, "Candidate attempt_id")


def _router_definition_values(
    values: Sequence[Mapping[str, object]],
) -> tuple[Mapping[str, object], ...]:
    if not values:
        return ()
    from screamingface._evaluation.router_definitions import check_router_definitions

    checked = check_router_definitions(
        [thaw_mapping(row) for row in values], "Candidate router_definitions"
    )
    return tuple(
        cast(Mapping[str, object], freeze_json(row, "Candidate router_definitions"))
        for row in checked
    )


@dataclass(frozen=True, slots=True, init=False)
class CandidateResult:
    """One independently executed Candidate outcome; a higher score is always better."""

    benchmark: BenchmarkInfo
    # FEATURE (OME-1785, spec D10): this Candidate's attempt on the Engine (its topic). It was
    # `run_id`; that name is the evaluation's Run now (`Report.run_id`).
    attempt_id: str
    trace_id: str | None
    answer_seed: int | None
    client_version: str | None
    started_at: datetime
    completed_at: datetime
    name: str
    kind: _CandidateResultKind
    url4: Url4
    models: tuple[str, ...]
    operations: tuple[OperationInfo, ...]
    score: float | None
    coverage: float
    cases: _CaseResults
    members: tuple[MemberResult, ...]
    failures: tuple[Failure, ...]
    router_definitions: tuple[Mapping[str, object], ...]
    usage: Usage
    # INVARIANT: a fact ABOUT `usage.cost_usd`, not a second opinion on it. `complete` asserts
    # the amount is exact; the other two assert it is absent. The Scoreboard refuses the
    # mismatched pair, so the Client must not produce one.
    run_cost_status: RunCostStatus
    # FEATURE (OME-1326, OME-1251 D5): what the provider reported this run's cache hits avoided.
    # Kept apart from `usage.cost_usd`, never added to it: the board sums the two at the point of
    # use. Only the REPORTED sum; `archive_matched` money is never carried here (D3).
    #
    # None means nothing priceable was observed, which is not zero.
    cache_saved_cost_usd: Decimal | None
    # FEATURE (OME-1441, spec 2026-09-30-cached-run-not-complete): how many gateway round trips
    # the response cache served. Local facts stay true (`usage`, `run_cost_status`); the
    # submission reads this to refuse publishing a cached run's spend as its complete cost.
    cache_hits: int
    # FEATURE (OME-1463, D7 on OME-1251, reverses D3): what the hits served from archive-matched
    # entries would have cost. Real measured money from a paired call of the same model and kind.
    # Kept apart from the spend AND the reported saving, never added to either: the board sums all
    # three at the point of use (OME-1382). None means none observed, which is not zero.
    cache_saved_cost_archive_usd: Decimal | None
    # FEATURE (OME-1463): the Engine run summary's count of hits with no price at all; None when no
    # summary arrived. Only 0 lets a cached run be published as `complete`.
    cache_unpriced_hits: int | None
    # FEATURE (OME-1307): the frozen copy this run captured (`capture=True`) and whether it holds
    # every call of the run. None is "not captured" or "unknown" (an older Engine), never `partial`.
    pinned_cache: str | None
    capture_status: Literal["complete", "partial"] | None
    # FEATURE (Q23, design §7): the partial reasons the run counted, sorted; `("local",)` for a
    # local capture. Empty when complete, not captured or unknown. Only the submitter sees them:
    # the board does not store them.
    capture_partial_reasons: tuple[str, ...]
    # FEATURE (OME-1613): the verdict of a replay from a pinned cache against the published
    # score; None for every other run, and for a replay with no published score (S4). Not
    # exported: it judges the run, it is not part of the run's data.
    reproduction: Reproduction | None
    _metric_items: tuple[tuple[str, object], ...] = field(repr=False)
    # FEATURE (OME-1268): the Benchmark's Named Scores for this Candidate, each the mean of
    # its column over the Cases the Benchmark's failure policy counts (OME-1642), headline
    # first; `score` IS the headline. Empty on a single-scorer Benchmark. Shown in the report;
    # never submitted, never ranked.
    _scores: Mapping[str, float | None] = field(repr=False)

    def __init__(
        self,
        *,
        benchmark: BenchmarkInfo,
        attempt_id: str | None = None,
        started_at: datetime,
        completed_at: datetime,
        name: str,
        kind: RecipeKind,
        url4: str,
        models: Sequence[str],
        operations: Sequence[OperationInfo],
        score: float | None,
        coverage: float,
        metrics: Mapping[str, object],
        cases: Sequence[CaseResult],
        members: Sequence[MemberResult],
        failures: Sequence[Failure],
        usage: Usage,
        router_definitions: Sequence[Mapping[str, object]] = (),
        run_cost_status: RunCostStatus | None = None,
        cache_saved_cost_usd: Decimal | str | None = None,
        trace_id: str | None = None,
        answer_seed: int | None = None,
        client_version: str | None = None,
        cache_hits: int = 0,
        cache_saved_cost_archive_usd: Decimal | str | None = None,
        cache_unpriced_hits: int | None = None,
        scores: Mapping[str, float | None] | None = None,
        pinned_cache: str | None = None,
        capture_status: Literal["complete", "partial"] | None = None,
        capture_partial_reasons: Sequence[str] = (),
        reproduction: Reproduction | None = None,
        run_id: str | None = None,
    ) -> None:
        if not isinstance(benchmark, BenchmarkInfo):
            raise TypeError("Candidate benchmark must be a sf.BenchmarkInfo")
        selected_attempt = _attempt_id(attempt_id, run_id)
        _require_reproduction(reproduction)
        _check_cache_counts(cache_hits, cache_unpriced_hits)
        selected_copy, selected_capture = _capture(pinned_cache, capture_status)
        selected_score = _optional_number(score, "Candidate score")
        selected_coverage = _coverage(coverage)
        metric_items = _metrics(metrics)
        if selected_score is None and metric_items:
            raise ValueError("a failed or unscored Candidate cannot contain metrics")
        selected_scores = named_scores(scores, "Candidate")
        # INVARIANT: like metrics — an unscored Candidate carries no Named Scores, so an
        # infrastructure failure never becomes a plausible number in any column.
        if selected_score is None and selected_scores:
            raise ValueError("a failed or unscored Candidate cannot contain scores")
        selected_kind, selected_models, selected_members, selected_failures = _candidate_shape(
            kind,
            models,
            members,
            failures,
        )
        selected_operations = _operation_dag(operations)
        selected_cases = _CaseResults(cases)
        _validate_candidate_outcome(
            selected_score,
            selected_coverage,
            metric_items,
            selected_cases,
        )
        _require_operation_references(
            selected_operations,
            selected_members,
            selected_failures,
        )
        start, end = _time_range(
            started_at,
            completed_at,
            label="Candidate",
        )
        selected_saving = _cost(cache_saved_cost_usd, "Candidate cache_saved_cost_usd")
        selected_archive = _cost(
            cache_saved_cost_archive_usd, "Candidate cache_saved_cost_archive_usd"
        )
        # INVARIANT (OME-1463, D7): either saving is cache evidence. Passed as ONE piece of
        # evidence for the status, never as a sum: it only decides `partial` vs `unavailable`.
        # The board refuses `unavailable` beside either saving, so the Client must too.
        selected_status = _run_cost_status(
            run_cost_status,
            usage,
            selected_saving if selected_saving is not None else selected_archive,
        )
        values = {
            "benchmark": benchmark,
            "attempt_id": selected_attempt,
            # WHY nullable and unvalidated (OME-1121): this is the id the CLIENT minted,
            # carried across the report boundary verbatim. A Report decoded from a stored
            # url4 replay has no live run behind it, and inventing a value would produce an
            # id that joins to nothing. Empty is normalized to None so callers have one
            # falsy case to test rather than two.
            "trace_id": trace_id or None,
            # FEATURE (OME-1193): the sitting this run declared (OME-1038). Serialized —
            # unlike trace_id — because the report is the artifact a researcher cites:
            # a variance study's N samples must each name their seed or the raw data is
            # unlabeled. None = unseeded, and the key still appears (null) per the
            # report's stable-key convention.
            "answer_seed": _answer_seed(answer_seed),
            "client_version": _client_version(client_version),
            "started_at": start,
            "completed_at": end,
            "name": _nonblank(name, "Candidate name"),
            "kind": selected_kind,
            "url4": Url4(_canonical_url4(url4, "Candidate")),
            "models": selected_models,
            "operations": selected_operations,
            "score": selected_score,
            "coverage": selected_coverage,
            "cases": selected_cases,
            "members": selected_members,
            "failures": selected_failures,
            "router_definitions": _router_definition_values(router_definitions),
            "usage": _usage(usage, "Candidate"),
            "run_cost_status": selected_status,
            "cache_saved_cost_usd": selected_saving,
            "cache_hits": cache_hits,
            "cache_saved_cost_archive_usd": selected_archive,
            "cache_unpriced_hits": cache_unpriced_hits,
            "pinned_cache": selected_copy,
            "capture_status": selected_capture,
            "capture_partial_reasons": _partial_reasons(capture_partial_reasons),
            "reproduction": reproduction,
            "_metric_items": metric_items,
            "_scores": selected_scores,
        }
        for attribute, value in values.items():
            object.__setattr__(self, attribute, value)
        # INVARIANT: last, after every validation. The binding is write-once, so a Candidate that
        # fails must leave its Cases unbound for the next one.
        _bind_graphs(selected_cases, selected_operations)

    @property
    def accounting(self) -> AccountingBreakdown:
        """Derived operation, stage, model, member and Case accounting views."""
        return accounting_breakdown(self)

    @property
    def abstained_count(self) -> int:
        """How many Cases the combine step abstained on (derived; not in ``to_dict``)."""

        return sum(case.abstained for case in self.cases)

    @property
    def selected_cases(self) -> tuple[int, ...] | None:
        """The Case ids a `cases=` run graded, ascending; None for a full or `limit=` run.

        FEATURE (OME-1739): derived from the roll call, so a run rebuilt from its result body (a
        replay, a saved report) names its selection too, and still can't be submitted.
        """

        return selection_of([case.case_id for case in self.cases])

    @property
    def metrics(self) -> Mapping[str, object]:
        return MappingProxyType(dict(self._metric_items))

    @property
    def scores(self) -> Mapping[str, float | None]:
        """The Benchmark's Named Scores, headline first; empty on a single-scorer Benchmark."""
        return self._scores

    @property
    def duration_ms(self) -> int:
        return round((self.completed_at - self.started_at).total_seconds() * 1000)

    def _operation_graph(self) -> dict[str, OperationInfo]:
        """This Candidate's operations by id: the graph its traces and Combine views read."""
        return {operation.id: operation for operation in self.operations}

    @property
    def run_id(self) -> str:
        """Deprecated: use ``attempt_id``, the same value. ``Report.run_id`` names the Run."""
        warnings.warn(_RUN_ID_DEPRECATED, DeprecationWarning, stacklevel=2)
        return self.attempt_id

    def to_dict(self) -> dict[str, object]:
        return self._export_fields(cases=list(self._export_cases()))

    def _export_cases(self) -> Iterator[dict[str, object]]:
        """Each Case as report.v1 exports it: ``case.to_dict()``, then ``trace`` (E4b part 4).

        WHY not in ``CaseResult.to_dict``: that dict mirrors the Engine wire, and the strict
        decoder refuses an unknown key (P2). WHY the Candidate graph: the same rule as
        ``trace_dict``. WHY ``case.operations`` only: Attempt operations are not traced (P15).
        """

        graph = self._operation_graph()
        for case in self.cases:
            selected = case.to_dict()
            # INVARIANT (P1): the key appears only with combine evidence, so every other Case
            # exports byte-identically, and it is the last key (after ``abstained``).
            if case.operations is not None and any(
                operation.combine is not None for operation in case.operations
            ):
                selected["trace"] = _case_entries(case, graph)
            yield selected

    def _export_fields(self, *, cases: object) -> dict[str, object]:
        value: dict[str, object] = {
            # INVARIANT: the two case_count values in a serialized Report mean different
            # things, and both are load-bearing. This candidate block carries the COMPLETE
            # Benchmark size; the Report root (see Report.to_dict) carries the SELECTED
            # Evaluation size. Their difference is what makes an exported limited run
            # recognisably partial on reload, which the submission advisory depends on.
            "benchmark": self.benchmark._result_dict(self.benchmark.case_count),
            # WHY the old key: saved and exported reports keep their shape (spec D10).
            "run_id": self.attempt_id,
            "answer_seed": self.answer_seed,
            "client_version": self.client_version,
            "started_at": _timestamp_text(self.started_at),
            "completed_at": _timestamp_text(self.completed_at),
            "name": self.name,
            "kind": self.kind,
            "url4": self.url4,
            "models": list(self.models),
            "operations": [_operation_dict(operation) for operation in self.operations],
            "score": self.score,
            "coverage": self.coverage,
            "metrics": thaw_mapping(dict(self._metric_items)),
            # Always emitted (`{}` when absent): the report's stable-key convention, so a
            # reader never has to guess whether a Benchmark had one scorer or several.
            "scores": dict(self._scores),
            "cases": cases,
            "members": [member.to_dict() for member in self.members],
            "failures": [failure.to_dict() for failure in self.failures],
            "duration_ms": self.duration_ms,
            "usage": self.usage.to_dict(),
            # INVARIANT (OME-1252): the status travels with the export or the export LOSES it.
            # `partial` and `unavailable` both carry a null cost, so a reader reconstructing the
            # status from the amount alone cannot tell them apart and collapses both to
            # `unavailable` — destroying the one piece of evidence that says a real lower bound
            # was known. Always emitted, never conditional: an absent key and a null value would
            # then mean different things to a consumer, and nothing records which.
            # Found in review of PR #1017 (keelancj, 2026-09-23).
            "run_cost_status": self.run_cost_status,
            # INVARIANT (OME-1326): emitted, never conditional, for the same reason as the status.
            # A cost field left out of the export is lost to any reader rebuilding the result.
            "cache_saved_cost_usd": (
                None if self.cache_saved_cost_usd is None else str(self.cache_saved_cost_usd)
            ),
            # Always emitted: a reader of the export must be able to tell a cached run's spend
            # from a real cost.
            "cache_hits": self.cache_hits,
            # OME-1463: always emitted, like the reported saving, so an export keeps both.
            "cache_saved_cost_archive_usd": (
                None
                if self.cache_saved_cost_archive_usd is None
                else str(self.cache_saved_cost_archive_usd)
            ),
            "cache_unpriced_hits": self.cache_unpriced_hits,
            # OME-1307: always emitted (null = not captured or unknown), like the cache fields.
            # OME-1613: the wire and the export keep the `frozen_copy_id` key (spec Q12).
            "frozen_copy_id": self.pinned_cache,
            "capture_status": self.capture_status,
            "capture_partial_reasons": list(self.capture_partial_reasons),
        }
        if self.router_definitions:
            value["router_definitions"] = [thaw_mapping(row) for row in self.router_definitions]
        return value


class _CandidateResults(_NamedValues[CandidateResult]):
    """Private collection behind Report.candidates."""

    def __init__(self, values: Sequence[CandidateResult]) -> None:
        super().__init__(
            values,
            empty_message="a Report requires at least one Candidate",
            item_type=CandidateResult,
            type_message="Report candidates must be sf.CandidateResult values",
            duplicate_label="Candidate",
        )


@dataclass(frozen=True, slots=True, init=False)
class Report:
    """One ordered collection of independently executed Candidate Results."""

    benchmark: BenchmarkInfo
    case_count: int
    candidates: _CandidateResults
    # FEATURE (OME-1785): the Engine's Run this evaluation was recorded as, e.g. `"run_3f…"`
    # (`sf.runs.get(report.run_id)`); None when the Engine did not record it (spec D7).
    run_id: str | None

    def __init__(
        self,
        *,
        benchmark: BenchmarkInfo,
        case_count: int,
        candidates: Sequence[CandidateResult],
        run_id: str | None = None,
    ) -> None:
        if not isinstance(benchmark, BenchmarkInfo):
            raise TypeError("Report benchmark must be a sf.BenchmarkInfo")
        benchmark._result_dict(case_count)
        selected_candidates = _CandidateResults(candidates)
        for candidate in selected_candidates:
            if candidate.benchmark != benchmark:
                raise ValueError("every Candidate Result must belong to the Report Benchmark")
            if len(candidate.cases) != case_count:
                raise ValueError(
                    "every Candidate Result must contain the Report's selected Case count"
                )
        values = {
            "benchmark": benchmark,
            "case_count": case_count,
            "candidates": selected_candidates,
            "run_id": run_id,
        }
        for attribute, value in values.items():
            object.__setattr__(self, attribute, value)

    @property
    def selected_cases(self) -> tuple[int, ...] | None:
        """The Case ids a `cases=` run scored, ascending; None for a full or `limit=` run."""

        # INVARIANT: every Candidate graded the same Cases (the runner refuses a Report whose roll
        # call differs from the request), so the first Candidate speaks for the Report.
        return self.candidates[0].selected_cases

    @property
    def selection_fingerprint(self) -> str | None:
        """`sha256:` of the sorted selected ids (e.g. of `3,17,42`), for a paper to cite."""

        selected: tuple[int, ...] | None = self.selected_cases
        return None if selected is None else selection_fingerprint(selected)

    @property
    def started_at(self) -> datetime:
        return min(candidate.started_at for candidate in self.candidates)

    @property
    def completed_at(self) -> datetime:
        return max(candidate.completed_at for candidate in self.candidates)

    @property
    def duration_ms(self) -> int:
        return round((self.completed_at - self.started_at).total_seconds() * 1000)

    @property
    def usage(self) -> Usage:
        return _combined_usage(tuple(candidate.usage for candidate in self.candidates))

    @property
    def failures(self) -> tuple[Failure, ...]:
        return tuple(
            failure for candidate in self.candidates for failure in _candidate_failures(candidate)
        )

    @property
    def ok(self) -> bool:
        return all(
            candidate.score is not None and next(_candidate_failures(candidate), None) is None
            for candidate in self.candidates
        )

    def to_dict(self) -> dict[str, object]:
        return self._export_fields(
            candidates=[candidate.to_dict() for candidate in self.candidates]
        )

    def _export_fields(self, *, candidates: object) -> dict[str, object]:
        return {
            "schema": "screamingface.report.v1",
            "started_at": _timestamp_text(self.started_at),
            "completed_at": _timestamp_text(self.completed_at),
            "benchmark": self.benchmark._result_dict(self.case_count),
            "candidates": candidates,
            "usage": self.usage.to_dict(),
        }

    def to_json(self) -> str:
        from screamingface._report_export import iter_report_json

        # WHY: returning a string still allocates its bytes; avoid also holding every
        # candidate's case dictionaries at once. File export remains bounded.
        return "".join(iter_report_json(self))

    def trace_dict(self) -> dict[str, object]:
        """The per-Case traces as ``screamingface.report-trace.v1``.

        Derived; the export also holds each Case's entries as its ``trace`` key (E4b part 4).
        """

        return {
            "schema": TRACE_SCHEMA,
            "candidates": [_candidate_trace(candidate) for candidate in self.candidates],
        }

    def export(
        self,
        path: str | PathLike[str] = "report.json",
        *,
        format: Literal["json", "inspect"] = "json",
        candidate: str | None = None,
    ) -> Path:
        """Write the Report as a file artifact and return its selected path.

        Two dialects, one door:

        - ``format="json"`` (the default) writes the complete report.v1 JSON
          document — byte-identical behavior to the original single-format
          export, default name ``report.json``.
        - ``format="inspect"`` writes ONE Candidate's run as an inspect ``.eval``
          log (FEATURE OME-1117): a one-way, provenance-labeled copy their
          ``inspect view`` opens. The untouched default name becomes
          ``report.eval`` (an inspect log is never a ``.json`` file); a
          multi-Candidate Report must name the Candidate to export, because an
          inspect log is one task × one model by their own convention. Needs
          the ``inspect`` extra (``pip install "screamingface[inspect]"``).
          Note: the log includes your recipe expression (url4), run id, seed,
          and per-case texts — share the file as deliberately as the report.

        Parent directories are created as needed. An existing file is replaced so
        repeated notebook runs deterministically leave one current artifact.

        Args:
            path: destination file; the ``report.json`` default adapts to
                ``report.eval`` under ``format="inspect"``.
            format: ``"json"`` for the whole-report document, ``"inspect"``
                for one Candidate's ``.eval`` log.
            candidate: which Candidate an inspect log describes; refused for
                JSON, whose document is always whole-report.

        Returns:
            The selected path, now holding the exported artifact.
        """

        if format == "inspect":
            # WHY the lazy import: the .eval mechanics (and the optional
            # inspect_ai dependency behind them) stay quarantined in
            # screamingface._inspect_log — an extra-less install only pays
            # when it asks for this format.
            from screamingface import _inspect_log

            # WHY the name swap: the signature keeps the historical
            # 'report.json' default, but an inspect log is never a .json file —
            # the DEFAULT name follows the format; any other .json path still
            # fails the writer's .eval suffix rule.
            return _inspect_log.write_inspect_log(
                self,
                Path("report.eval") if str(path) == "report.json" else Path(path),
                candidate=candidate,
            )
        if format != "json":
            raise ValueError("Report export format must be 'json' or 'inspect'")
        if candidate is not None:
            # WHY refused: the JSON document is whole-report; a selector here
            # would silently drop Candidates rather than select one log.
            raise ValueError("candidate= applies only to format='inspect'")
        selected = Path(path)
        if selected.suffix.lower() != ".json":
            raise ValueError("Report export path must be a .json file")
        selected.parent.mkdir(parents=True, exist_ok=True)
        from screamingface._report_export import write_report

        write_report(self, selected)
        return selected

    def __repr__(self) -> str:
        candidates = ", ".join(repr(candidate.name) for candidate in self.candidates)
        return f"Report(benchmark={self.benchmark.id!r}, candidates=[{candidates}], ok={self.ok})"

    def _ipython_display_(self) -> None:
        from screamingface._results.lifecycle import report_operation

        with report_operation(self, "rendering"):
            self._display_notebook()

    def _display_notebook(self) -> None:
        from IPython.display import HTML, display

        try:
            from screamingface._ui.report_browser import ReportBrowser

            browser = ReportBrowser(self)
        except ImportError:
            display(HTML(self._repr_html_()))
            return
        display(browser.widget)

    def _repr_html_(self) -> str:
        from screamingface._ui.report_view import report_html

        return report_html(self)


_RECIPE_KINDS: dict[str, RecipeKind] = {
    "model": "model",
    "fusion": "fusion",
    "pipeline": "pipeline",
    "corrective_loop": "corrective_loop",
    "self_corrective": "self_corrective",
    "gate": "gate",
    "router": "router",
    "source": "source",
}


def _kind(value: object, label: str) -> RecipeKind:
    if isinstance(value, str) and value in _RECIPE_KINDS:
        return _RECIPE_KINDS[value]
    raise ValueError(
        f"{label} kind must be 'model', 'fusion', 'pipeline', 'corrective_loop', "
        "'self_corrective', 'gate', 'router' or 'source'"
    )


def _member_models(values: Sequence[str], kind: RecipeKind) -> tuple[str, ...]:
    # PD39: a source member calls no model (spec D11: the route records no cost), so it has no
    # model route; each other kind keeps the rule of _models.
    if kind != "source":
        return _models(values, "Member")
    if isinstance(values, str | bytes) or not isinstance(values, Sequence):
        raise TypeError("Member models must be an ordered sequence")
    if values:
        raise ValueError("a source Member has no model routes")
    return ()


def _models(values: Sequence[str], label: str) -> tuple[str, ...]:
    if isinstance(values, str | bytes) or not isinstance(values, Sequence):
        raise TypeError(f"{label} models must be an ordered sequence")
    selected = tuple(_nonblank(value, f"{label} model route") for value in values)
    if not selected:
        raise ValueError(f"{label} models must not be empty")
    if len(selected) != len(set(selected)):
        raise ValueError(f"{label} models must be unique")
    return selected


def _candidate_failures(candidate: CandidateResult) -> Iterator[Failure]:
    # INVARIANT: the summary and raw disclosure traverse all failure sources in one order.
    yield from candidate.failures
    for member in candidate.members:
        if member.failures is not None:
            yield from member.failures
    yield from candidate.cases._failures()


def _failures(values: Sequence[Failure], label: str) -> tuple[Failure, ...]:
    selected = tuple(values)
    if any(not isinstance(value, Failure) for value in selected):
        raise TypeError(f"{label} failures must be sf.Failure values")
    return selected


def _members(values: Sequence[MemberResult]) -> tuple[MemberResult, ...]:
    selected = tuple(values)
    if any(not isinstance(value, MemberResult) for value in selected):
        raise TypeError("Candidate members must be sf.MemberResult values")
    # WHY: display names are cosmetic and may collide (the same model reached via two
    # providers); identity is the operation_id. INVARIANT: fail-before-spend — this
    # constructor runs after the paid evaluation, so it must never reject a shape the
    # authoring constructors accepted. Collisions are disambiguated at render instead.
    operation_ids = [value.operation_id for value in selected]
    if len(operation_ids) != len(set(operation_ids)):
        raise ValueError("Candidate member operation IDs must be unique")
    return selected


def _candidate_shape(
    kind: object,
    models: Sequence[str],
    members: Sequence[MemberResult],
    failures: Sequence[Failure],
) -> tuple[
    _CandidateResultKind,
    tuple[str, ...],
    tuple[MemberResult, ...],
    tuple[Failure, ...],
]:
    selected_kind = _candidate_result_kind(kind)
    selected_models = _models(models, "Candidate")
    selected_members = _members(members)
    selected_failures = _failures(failures, "Candidate")
    _validate_candidate_structure(selected_kind, selected_models, selected_members)
    _validate_candidate_failures(selected_failures)
    return selected_kind, selected_models, selected_members, selected_failures


def _candidate_result_kind(value: object) -> _CandidateResultKind:
    selected = _kind(value, "Candidate")
    if selected == "source":
        # PD33 and spec A17: a source gives documents, not an answer.
        raise ValueError(
            "a sf.DataSource is never a Candidate: a recipe must end with a model step or a block"
        )
    return selected


def _validate_candidate_structure(
    kind: _CandidateResultKind,
    models: Sequence[str],
    members: Sequence[MemberResult],
) -> None:
    _STRUCTURE_RULES[kind](models, members)


def _validate_model_candidate(models: Sequence[str], members: Sequence[MemberResult]) -> None:
    if len(models) != 1:
        raise ValueError("a Model Candidate must contain exactly one model route")
    if members:
        raise ValueError("a Model Candidate cannot contain members")


def _validate_fusion_candidate(models: Sequence[str], members: Sequence[MemberResult]) -> None:
    if not members:
        raise ValueError("a fanout block Candidate requires at least one direct member")


def _validate_pipeline_candidate(models: Sequence[str], members: Sequence[MemberResult]) -> None:
    if members:
        raise ValueError("a Pipeline Candidate cannot contain direct fanout members")


def _validate_corrective_loop_candidate(
    models: Sequence[str], members: Sequence[MemberResult]
) -> None:
    if len(members) < 2:
        raise ValueError("a CorrectiveLoop Candidate requires at least two members")


def _validate_self_corrective_candidate(
    models: Sequence[str], members: Sequence[MemberResult]
) -> None:
    if members:
        raise ValueError("a SelfCorrective Candidate cannot contain members")


def _validate_gate_candidate(models: Sequence[str], members: Sequence[MemberResult]) -> None:
    if members:
        raise ValueError("a Gate Candidate cannot contain direct fanout members")


def _validate_router_candidate(models: Sequence[str], members: Sequence[MemberResult]) -> None:
    # C15: a root Router, like a Gate, is one block whose calls are its own, not fanout members.
    if members:
        raise ValueError("a Router Candidate cannot contain direct fanout members")


_STRUCTURE_RULES: dict[
    _CandidateResultKind, Callable[[Sequence[str], Sequence[MemberResult]], None]
] = {
    "model": _validate_model_candidate,
    "fusion": _validate_fusion_candidate,
    "pipeline": _validate_pipeline_candidate,
    "corrective_loop": _validate_corrective_loop_candidate,
    "self_corrective": _validate_self_corrective_candidate,
    "gate": _validate_gate_candidate,
    "router": _validate_router_candidate,
}


def _validate_candidate_failures(failures: Sequence[Failure]) -> None:
    if any(failure.case_id is not None for failure in failures):
        raise ValueError("a Candidate Failure cannot claim a Case id")


def _time_range(start: object, end: object, *, label: str) -> tuple[datetime, datetime]:
    selected_start = _timestamp(start, f"{label} started_at")
    selected_end = _timestamp(end, f"{label} completed_at")
    if selected_end < selected_start:
        raise ValueError(f"{label} completed_at cannot precede started_at")
    return selected_start, selected_end


def _combined_usage(values: tuple[Usage, ...]) -> Usage:
    """Sum fields only when every Candidate Run reported that field."""

    def total(name: str) -> int | None:
        observed = tuple(getattr(value, name) for value in values)
        if any(value is None for value in observed):
            return None
        return sum(value for value in observed if value is not None)

    costs = tuple(value.cost_usd for value in values)
    cost = (
        None
        if any(value is None for value in costs)
        else sum((value for value in costs if value is not None), Decimal())
    )
    return Usage(
        input_tokens=total("input_tokens"),
        output_tokens=total("output_tokens"),
        cache_read_tokens=total("cache_read_tokens"),
        cache_creation_tokens=total("cache_creation_tokens"),
        reasoning_tokens=total("reasoning_tokens"),
        cost_usd=cost,
    )


def _run_cost_status(
    value: object,
    usage: Usage,
    saved: Decimal | None = None,
) -> RunCostStatus:
    """Narrow the status, and refuse one that contradicts the amount beside it.

    INVARIANT: `complete` if and only if an amount is present. The Scoreboard enforces the same
    pairing and rejects the mismatch, so producing one here only moves a 422 from submit time to
    the field. `complete` asserts an exact cost; asserting it without one is incoherent, and an
    amount beside a status saying the cost is unknowable is the same incoherence reversed.

    WHY absent INFERS rather than defaulting to a member: the status is a fact ABOUT the amount,
    so a caller who supplied only an amount has already said everything needed. A literal default
    would have to be wrong for one of the two cases — and `"complete"` was, for every unpriced
    fixture in the suite. `partial` is inferred only from a saving: that is the cache evidence
    the amount alone cannot carry. The board derives the same status for the same pair.

    INVARIANT (OME-1326): `unavailable` never carries a saving, zero included. The board refuses
    that pair. The reverse is allowed: `partial` with no saving is what pre-OME-1326 reports hold.
    """
    if value is None:
        if usage.cost_usd is not None:
            return "complete"
        return "partial" if saved is not None else "unavailable"
    if value not in ("complete", "partial", "unavailable"):
        raise ValueError(
            "Candidate run_cost_status must be 'complete', 'partial', or 'unavailable'"
        )
    priced = value == "complete"
    if priced and usage.cost_usd is None:
        raise ValueError("a Candidate with run_cost_status 'complete' must carry a cost")
    if not priced and usage.cost_usd is not None:
        raise ValueError(f"a Candidate with a cost cannot have run_cost_status {value!r}")
    if value == "unavailable" and saved is not None:
        raise ValueError(
            "a Candidate with a cache saving cannot have run_cost_status 'unavailable'"
        )
    return cast("RunCostStatus", value)


def _optional_number(value: object, label: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"{label} must be a finite number or None")
    selected = float(value)
    if not math.isfinite(selected):
        raise ValueError(f"{label} must be a finite number or None")
    return selected


def _case_entries(case: CaseResult, graph: Mapping[str, OperationInfo]) -> list[dict[str, object]]:
    """One Case's report-trace.v1 entries: the one builder of trace_dict and the export (P20)."""

    return [entry.to_dict() for entry in case_trace(case, graph)]


def _candidate_trace(candidate: CandidateResult) -> dict[str, object]:
    # WHY the graph is passed explicitly: it is always the Candidate's own, whatever a shared
    # Case happens to be bound to.
    graph = candidate._operation_graph()
    return {
        "candidate": candidate.name,
        "cases": [
            {
                "case_id": case.case_id,
                "entries": _case_entries(case, graph),
            }
            for case in candidate.cases
        ],
    }


def _check_cache_counts(cache_hits: object, cache_unpriced_hits: object) -> None:
    """A Candidate's cache-hit counts: non-negative integers (unpriced hits may be None)."""

    if isinstance(cache_hits, bool) or not isinstance(cache_hits, int) or cache_hits < 0:
        raise ValueError("Candidate cache_hits must be a non-negative integer")
    if cache_unpriced_hits is not None and (
        isinstance(cache_unpriced_hits, bool)
        or not isinstance(cache_unpriced_hits, int)
        or cache_unpriced_hits < 0
    ):
        raise ValueError("Candidate cache_unpriced_hits must be a non-negative integer or None")


def _bind_graphs(cases: Sequence[CaseResult], operations: Sequence[OperationInfo]) -> None:
    """Bind this Candidate's operation graph to each of its Cases, in place (never a copy)."""

    from screamingface._results.cases import DiskCases

    items = cases._items if isinstance(cases, _CaseResults) else cases
    # WHY: a saved report's Cases decode only when read (OME-1570); walking them here would
    # decode every Case, so the disk sequence binds each Case as it decodes it.
    if isinstance(items, DiskCases):
        items.bind_operations(operations)
        return
    for case in items:
        _bind_operation_graph(case, operations)


def _coverage(value: object) -> float:
    selected = _optional_number(value, "Candidate coverage")
    if selected is None:
        raise TypeError("Candidate coverage must be a finite number")
    if not 0.0 <= selected <= 1.0:
        raise ValueError("Candidate coverage must be between 0 and 1")
    return selected


def _validate_candidate_outcome(
    score: float | None,
    coverage: float,
    metrics: tuple[tuple[str, object], ...],
    cases: Sequence[CaseResult],
) -> None:
    """Independently enforce the Engine's Candidate Result wire invariants."""

    gradeable = (
        cases._gradeable_count()
        if isinstance(cases, _CaseResults)
        else sum(case.grade is not None and case.grade.score is not None for case in cases)
    )
    expected_coverage = round(gradeable / len(cases), 4)
    if coverage != expected_coverage:
        raise ValueError(
            "Candidate coverage must equal numeric Case grades / selected Cases "
            f"({expected_coverage})"
        )
    if score is None:
        if gradeable:
            raise ValueError("an unscored Candidate cannot contain a numeric Case grade")
        if metrics:
            raise ValueError("a failed or unscored Candidate cannot contain metrics")
        return
    if not gradeable:
        raise ValueError("a scored Candidate requires at least one numeric Case grade")


def _metrics(values: Mapping[str, object]) -> tuple[tuple[str, object], ...]:
    if not isinstance(values, Mapping):
        raise TypeError("Candidate metrics must be a mapping")
    selected: dict[str, object] = {}
    for name, value in values.items():
        normalized_name = _nonblank(name, "Candidate metric name")
        if normalized_name == "coverage":
            raise ValueError("Candidate metrics cannot contain top-level field 'coverage'")
        if normalized_name in selected:
            raise ValueError(f"Candidate metric name {normalized_name!r} is duplicated")
        selected[normalized_name] = value
    frozen = freeze_mapping(selected, "Candidate metrics")
    return tuple(frozen.items())


def _timestamp(value: object, label: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError(f"{label} must be a timezone-aware datetime")
    return value


def _timestamp_text(value: datetime) -> str:
    text = value.isoformat()
    return text[:-6] + "Z" if text.endswith("+00:00") else text


__all__ = [
    "CaseGrade",
    "CaseResult",
    "CandidateResult",
    "Check",
    "CombineCut",
    "CombineEvidence",
    "CombineGate",
    "CombineNarrow",
    "CombineSampleCount",
    "CombineSimilarity",
    "Evidence",
    "EvidenceProducer",
    "Failure",
    "MemberResult",
    "OperationAccounting",
    "OperationCache",
    "OperationInfo",
    "Report",
    "TraceEntry",
    "Usage",
]
