"""Immutable public values returned by Scoreboard leaderboard discovery."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from screamingface._immutable_json import freeze_mapping
from screamingface._report_primitives import _cost, capture_status_value
from screamingface.discovery import BenchmarkProvenance
from screamingface.url4 import Url4


@dataclass(frozen=True, slots=True)
class LeaderboardInfo:
    """One benchmark registered with the public Scoreboard."""

    id: str
    display_name: str
    description: str | None
    dataset_url: str | None
    created_at: datetime
    # FEATURE: the Benchmark Provenance block and saturation verdict (OME-1494), as the
    # Scoreboard's own copy serves them. None = a Scoreboard that predates them or a Benchmark
    # that declared nothing; the verdict is an open-set word, None when the board holds none.
    # WHY last: the dataclass is public, so a new field never shifts a positional argument.
    provenance: BenchmarkProvenance | None = None
    saturation: str | None = None

    def __post_init__(self) -> None:
        if self.provenance is not None and not isinstance(self.provenance, BenchmarkProvenance):
            raise TypeError("Leaderboard provenance must be a BenchmarkProvenance")
        object.__setattr__(
            self, "saturation", _optional_text(self.saturation, "Leaderboard saturation")
        )
        object.__setattr__(self, "id", _text(self.id, "Leaderboard id"))
        object.__setattr__(
            self,
            "display_name",
            _text(self.display_name, "Leaderboard display_name"),
        )
        for name in ("description", "dataset_url"):
            object.__setattr__(
                self, name, _optional_text(getattr(self, name), f"Leaderboard {name}")
            )
        _aware_datetime(self.created_at, "Leaderboard created_at")


@dataclass(frozen=True, slots=True)
class LeaderboardEntry:
    """One best-per-spec ranked result on a Leaderboard."""

    rank: int
    spec_id: str
    score: float
    total_questions: int
    ran_with_providers: tuple[str, ...]
    submitted_at: datetime
    submitted_by: str | None
    verified_by_screamingface: bool
    url4: Url4
    # Public Scoreboard JSON strips domains; these are immutable display identifiers.
    authors: tuple[str, ...] | None = None
    run_cost_usd: Decimal | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "run_cost_usd", _cost(self.run_cost_usd, "Leaderboard run_cost_usd")
        )
        _positive_int(self.rank, "Leaderboard rank")
        object.__setattr__(self, "spec_id", _text(self.spec_id, "Leaderboard spec_id"))
        _score(self.score, "Leaderboard score")
        _positive_int(self.total_questions, "Leaderboard total_questions")
        object.__setattr__(
            self,
            "ran_with_providers",
            _names(self.ran_with_providers, "Leaderboard ran_with_providers"),
        )
        _aware_datetime(self.submitted_at, "Leaderboard submitted_at")
        object.__setattr__(
            self,
            "submitted_by",
            _optional_text(self.submitted_by, "Leaderboard submitted_by"),
        )
        if not isinstance(self.verified_by_screamingface, bool):
            raise TypeError("Leaderboard verified_by_screamingface must be a boolean")
        object.__setattr__(
            self,
            "url4",
            Url4(_text(self.url4, "Leaderboard url4")),
        )
        if self.authors is not None:
            object.__setattr__(
                self,
                "authors",
                _authors(self.authors, "Leaderboard authors"),
            )


@dataclass(frozen=True, slots=True)
class LeaderboardRankingNotice:
    """Why a successfully published score will not enter the current ranking."""

    code: Literal["benchmark_revision_mismatch"]
    submitted_benchmark_revision: str | None
    registered_benchmark_revision: str

    def __post_init__(self) -> None:
        if self.code != "benchmark_revision_mismatch":
            raise ValueError("Leaderboard ranking notice has an unsupported code")
        object.__setattr__(
            self,
            "submitted_benchmark_revision",
            _optional_text(
                self.submitted_benchmark_revision,
                "Leaderboard ranking notice submitted_benchmark_revision",
            ),
        )
        object.__setattr__(
            self,
            "registered_benchmark_revision",
            _text(
                self.registered_benchmark_revision,
                "Leaderboard ranking notice registered_benchmark_revision",
            ),
        )


@dataclass(frozen=True, slots=True)
class LeaderboardScore:
    """One persisted candidate score returned by the public Scoreboard."""

    id: UUID
    version: int
    benchmark_id: str
    spec_id: str
    url4: Url4
    submitted_by: str | None
    submitted_at: datetime
    score: float
    total_questions: int
    # WHY optional: only binary-graded benchmarks ever had a correctness count —
    # DRACO/HealthBench submissions carry None (OME-866).
    correct_questions: int | None
    ran_with_providers: tuple[str, ...]
    ran_at_local: datetime | None
    client_name: str | None
    client_version: str | None
    client_platform: str | None
    verified_by_screamingface: bool
    metadata: Mapping[str, object] | None
    scoreboard_url: str | None = None
    # Public Scoreboard JSON strips domains; full author emails never enter this read model.
    authors: tuple[str, ...] | None = None
    ranking_notice: LeaderboardRankingNotice | None = None
    # FEATURE: OME-1307 — absent on a board that predates the field; decoded as None.
    paper_url: str | None = None
    metadata_updated_at: datetime | None = None
    # FEATURE: OME-1613 S9 / OME-1596 — open metadata about the credited authors (keyed as the
    # board publishes them: the local part on a public read) and about the paper. None when absent.
    authors_metadata: Mapping[str, Mapping[str, object]] | None = None
    paper_metadata: Mapping[str, object] | None = None
    # FEATURE: OME-1307 — the frozen copy of the run and its reproductions. An older board leaves
    # them absent: None, and a count of 0. A null `capture_status` means "unknown".
    pinned_cache: str | None = None
    capture_status: Literal["complete", "partial"] | None = None
    # FEATURE (Q29): the digest of the run's graded cases: 64 lower-case hex, with `capture_status`.
    case_digest: str | None = None
    answer_seed: int | None = None
    reproduction_count: int = 0
    last_reproduced_at: datetime | None = None
    # The revision of the benchmark the score ran on, which a reproduction must match.
    benchmark_revision: str | None = None
    # FEATURE (OME-1909): on a re-graded entry, the score it was re-graded from; None on an
    # ordinary entry, and on a board that predates the field.
    regraded_from: UUID | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.id, UUID):
            raise TypeError("Leaderboard score id must be a UUID")
        if self.regraded_from is not None and not isinstance(self.regraded_from, UUID):
            raise TypeError("Leaderboard score regraded_from must be a UUID or None")
        _positive_int(self.version, "Leaderboard score version")
        object.__setattr__(
            self, "benchmark_id", _text(self.benchmark_id, "Leaderboard score benchmark_id")
        )
        _validate_score_spec_id(self.spec_id)
        object.__setattr__(
            self,
            "url4",
            Url4(_text(self.url4, "Leaderboard score url4")),
        )
        optional_fields = (
            "submitted_by",
            "client_name",
            "client_version",
            "client_platform",
            "scoreboard_url",
            "paper_url",
            "benchmark_revision",
        )
        for name in optional_fields:
            object.__setattr__(
                self,
                name,
                _optional_text(getattr(self, name), f"Leaderboard score {name}"),
            )
        _aware_datetime(self.submitted_at, "Leaderboard score submitted_at")
        _score(self.score, "Leaderboard score score")
        _positive_int(self.total_questions, "Leaderboard score total_questions")
        _optional_correct_questions(self.correct_questions, self.total_questions)
        object.__setattr__(
            self,
            "ran_with_providers",
            _names(self.ran_with_providers, "Leaderboard score ran_with_providers"),
        )
        _optional_aware_datetime(self.ran_at_local, "Leaderboard score ran_at_local")
        _optional_aware_datetime(self.metadata_updated_at, "Leaderboard score metadata_updated_at")
        _reproduction_fields(self)
        if not isinstance(self.verified_by_screamingface, bool):
            raise TypeError("Leaderboard score verified_by_screamingface must be a boolean")
        if self.metadata is not None:
            object.__setattr__(
                self,
                "metadata",
                freeze_mapping(self.metadata, "Leaderboard score metadata"),
            )
        _credit_metadata_fields(self)
        if self.authors is not None:
            object.__setattr__(
                self,
                "authors",
                _authors(self.authors, "Leaderboard score authors"),
            )
        object.__setattr__(
            self,
            "ranking_notice",
            _optional_ranking_notice(self.ranking_notice),
        )

    def __repr__(self) -> str:
        # WHY custom: the dataclass auto-repr printed the ENTIRE compiled url4
        # expression (thousands of characters) the moment submit() returned into a
        # notebook cell. The repr is a glanceable summary — the expression stays a
        # field away on .url4, same trade Leaderboard.__repr__ already makes.
        return (
            f"LeaderboardScore({self.benchmark_id!r}, spec_id={self.spec_id!r}, "
            f"score={self.score}, submitted_at={self.submitted_at.isoformat()}, "
            f"id={str(self.id)!r})"
        )

    def _repr_html_(self) -> str:
        from screamingface._ui.score_view import leaderboard_score_html

        return leaderboard_score_html(self)


@dataclass(frozen=True, slots=True)
class ScoreMetadataEvent:
    """One edit-log row for a score's authors or paper link (OME-1307)."""

    id: UUID
    edited_by: str
    edited_at: datetime
    source: Literal["patch", "resubmit"]
    old_authors: tuple[str, ...] | None
    new_authors: tuple[str, ...] | None
    old_paper_url: str | None
    new_paper_url: str | None

    def __post_init__(self) -> None:
        if not isinstance(self.id, UUID):
            raise TypeError("Score metadata event id must be a UUID")
        object.__setattr__(
            self, "edited_by", _text(self.edited_by, "Score metadata event edited_by")
        )
        _aware_datetime(self.edited_at, "Score metadata event edited_at")
        if self.source not in ("patch", "resubmit"):
            raise ValueError("Score metadata event source must be 'patch' or 'resubmit'")
        for name in ("old_authors", "new_authors"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, _authors(value, f"Score metadata event {name}"))
        for name in ("old_paper_url", "new_paper_url"):
            object.__setattr__(
                self,
                name,
                _optional_text(getattr(self, name), f"Score metadata event {name}"),
            )


@dataclass(frozen=True, slots=True)
class LeaderboardBaseline:
    """One imported single-Model baseline shown alongside community entries."""

    id: UUID
    benchmark_id: str
    model_name: str
    score: float
    source: str
    source_url: str | None
    imported_at: datetime
    metadata: Mapping[str, object] | None

    def __post_init__(self) -> None:
        if not isinstance(self.id, UUID):
            raise TypeError("Leaderboard baseline id must be a UUID")
        for name in ("benchmark_id", "model_name", "source"):
            object.__setattr__(
                self,
                name,
                _text(getattr(self, name), f"Leaderboard baseline {name}"),
            )
        _score(self.score, "Leaderboard baseline score")
        if self.source_url is not None:
            selected = _text(self.source_url, "Leaderboard baseline source_url")
            parts = urlsplit(selected)
            if parts.scheme not in {"http", "https"} or not parts.netloc:
                raise ValueError("Leaderboard baseline source_url must be HTTP(S)")
            object.__setattr__(self, "source_url", selected)
        _aware_datetime(self.imported_at, "Leaderboard baseline imported_at")
        if self.metadata is not None:
            object.__setattr__(
                self,
                "metadata",
                freeze_mapping(self.metadata, "Leaderboard baseline metadata"),
            )


@dataclass(frozen=True, slots=True)
class Leaderboard:
    """One benchmark's ranked entries and imported baselines."""

    benchmark: LeaderboardInfo
    entries: tuple[LeaderboardEntry, ...]
    baselines: tuple[LeaderboardBaseline, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.benchmark, LeaderboardInfo):
            raise TypeError("Leaderboard benchmark must be LeaderboardInfo")
        entries = _instances(self.entries, LeaderboardEntry, "Leaderboard entries")
        baselines = _instances(self.baselines, LeaderboardBaseline, "Leaderboard baselines")
        if tuple(entry.rank for entry in entries) != tuple(range(1, len(entries) + 1)):
            raise ValueError("Leaderboard entry ranks must be consecutive from 1")
        if any(baseline.benchmark_id != self.benchmark.id for baseline in baselines):
            raise ValueError("Leaderboard baseline benchmark_id must match its Leaderboard")
        object.__setattr__(self, "entries", entries)
        object.__setattr__(self, "baselines", baselines)

    def __repr__(self) -> str:
        return (
            f"Leaderboard({self.benchmark.id!r}, entries={len(self.entries)}, "
            f"baselines={len(self.baselines)})"
        )

    def _repr_html_(self) -> str:
        from screamingface._ui.leaderboard_view import leaderboard_html

        return leaderboard_html(self)


def _validate_score_spec_id(value: object) -> None:
    # Scoreboard compares the published label verbatim when accepting a regrade.
    if not isinstance(value, str):
        raise TypeError("Leaderboard score spec_id must be a string")
    if not value:
        raise ValueError("Leaderboard score spec_id must be non-empty")


def _text(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string")
    if not value.strip():
        raise ValueError(f"{label} must be non-empty")
    return value.strip()


def _optional_text(value: object, label: str) -> str | None:
    return None if value is None else _text(value, label)


def _positive_int(value: object, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{label} must be a positive integer")


def _nonnegative_int(value: object, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label} must be a non-negative integer")


def _optional_correct_questions(correct: int | None, total: int) -> None:
    if correct is None:
        return
    _nonnegative_int(correct, "Leaderboard score correct_questions")
    if correct > total:
        raise ValueError("Leaderboard score correct_questions cannot exceed total_questions")


def _score(value: object, label: str) -> None:
    # INVARIANT (OME-866): benchmark-native — any finite number, higher is better
    # within a benchmark. There is no universal 0..1 range (DRACO is fractional,
    # HealthBench worst-30 is negative); finiteness is the only universal bound.
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number")


def _aware_datetime(value: object, label: str) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{label} must be timezone-aware")


def _optional_aware_datetime(value: object, label: str) -> None:
    if value is not None:
        _aware_datetime(value, label)


def _credit_metadata_fields(score: LeaderboardScore) -> None:
    """Freeze the OME-1613 S9 metadata objects, so a read score cannot be changed in place."""
    for name in ("authors_metadata", "paper_metadata"):
        value = getattr(score, name)
        if value is not None:
            object.__setattr__(score, name, freeze_mapping(value, f"Leaderboard score {name}"))


def _reproduction_fields(score: LeaderboardScore) -> None:
    """Validate the OME-1307 frozen copy fields; the text ones go through the loop above.

    INVARIANT: a copy id is normalised as the board does (`str(UUID(value))`) and an invalid one is
    refused here, so `reproduce` never sends a malformed `X-Replay-Frozen-Copy` header.
    """
    object.__setattr__(score, "pinned_cache", _pinned_cache(score.pinned_cache))
    _optional_aware_datetime(score.last_reproduced_at, "Leaderboard score last_reproduced_at")
    capture_status_value(score.capture_status)
    _case_digest(score.case_digest, score.capture_status)
    if score.answer_seed is not None and (
        isinstance(score.answer_seed, bool) or not isinstance(score.answer_seed, int)
    ):
        raise TypeError("Leaderboard score answer_seed must be an integer or None")
    _nonnegative_int(score.reproduction_count, "Leaderboard score reproduction_count")


def _case_digest(value: object, capture_status: object) -> None:
    """A case digest is 64 lower-case hex, and it never travels without a capture status."""
    if value is None:
        return
    if not isinstance(value, str):
        raise TypeError("Leaderboard score case_digest must be a string or None")
    if re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("Leaderboard score case_digest must be 64 lower-case hex characters")
    if capture_status is None:
        raise ValueError("Leaderboard score case_digest requires capture_status")


def _pinned_cache(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("Leaderboard score pinned_cache must be a string or None")
    try:
        return str(UUID(value))
    except ValueError:
        raise ValueError("Leaderboard score pinned_cache must be a UUID") from None


def _names(values: object, label: str) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise TypeError(f"{label} must be a sequence")
    selected = tuple(_text(value, label) for value in values)
    if len(set(selected)) != len(selected):
        raise ValueError(f"{label} must not contain duplicates")
    return selected


def _authors(values: object, label: str) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise TypeError(f"{label} must be a sequence")
    selected = tuple(values)
    if not selected:
        raise ValueError(f"{label} must not be empty")
    if any(not isinstance(value, str) for value in selected):
        raise TypeError(f"{label} values must be strings")
    if any(not value.strip() for value in selected):
        raise ValueError(f"{label} values must be non-blank")
    # INVARIANT (OME-1053): authorship is an ordered credit line. Unlike provider names,
    # duplicates and surrounding whitespace are preserved because the client must not rewrite the
    # Scoreboard's public value. The ten-address bound belongs only to the submission write seam.
    return selected


def _optional_ranking_notice(value: object) -> LeaderboardRankingNotice | None:
    if value is None:
        return None
    if not isinstance(value, LeaderboardRankingNotice):
        raise TypeError(
            "Leaderboard score ranking_notice must be a LeaderboardRankingNotice or None"
        )
    return value


def _instances[T](values: object, kind: type[T], label: str) -> tuple[T, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise TypeError(f"{label} must be a sequence")
    selected = tuple(values)
    if any(not isinstance(value, kind) for value in selected):
        raise TypeError(f"{label} contain an invalid value")
    return selected


__all__ = [
    "Leaderboard",
    "LeaderboardBaseline",
    "LeaderboardEntry",
    "LeaderboardInfo",
    "LeaderboardRankingNotice",
    "LeaderboardScore",
    "ScoreMetadataEvent",
]
