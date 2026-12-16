"""Shared definitions and authoring helpers for Engine-owned Benchmarks."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from screamingface_engine.benchmarks.case_ids import CaseIdSource
from screamingface_engine.benchmarks.case_request import CONTEXT_FORMAT
from screamingface_engine.benchmarks.contract import CANDIDATE_BINDING, CANDIDATE_ROUTE
from screamingface_engine.benchmarks.overview import BenchmarkOverview
from screamingface_engine.benchmarks.provenance import (
    FrontierScore,
    HumanBaseline,
    NotPublished,
    provenance_metadata,
    validate_provenance,
)
from screamingface_engine.benchmarks.selection import CaseSelection
from screamingface_engine.retrieval_policy import normalize_excluded_domains
from url4 import Node, RelExpr, build, expr, render, src, struct, text
from url4.peer.server import Url4Node

CANDIDATE_REF = f"${CANDIDATE_BINDING}"
#: The wire key of a Benchmark's Attempts per Case (OME-1458) on its catalogue entry and
#: resource — the SDK's ATTEMPTS_KEY, letter for letter.
ATTEMPTS_KEY = "attempts"

type BenchmarkInstaller = Callable[[Url4Node, Path], None]
type DraftFeedbackCost = Literal["free", "paid"]
# What a Case that never got a valid grade (model call errored, judge died, rubric asset
# missing) does to the published score. Picture a benchmark of 157 questions where 33 answer
# sheets got lost in the mail:
#   "withhold"         — the lost sheets count against the candidate: score = earned / all
#                        157, each lost sheet a 0. Coverage still reads "graded 124 of 157"
#                        (OME-1642), so the outage stays visible beside the score; an infra
#                        outage makes the model look WORSE.
#   "coverage_declare" — the lost sheets are excluded and the report says so: score =
#                        earned / the 124 actually graded, published next to a visible
#                        "scored 124 of 157" coverage figure. An outage makes the score
#                        less COMPLETE, not lower; each excluded Case keeps a named
#                        failure code.
# Neither is wrong — but the two produce different numbers from identical model behavior,
# which is why the choice must be declared per benchmark, never defaulted (OME-1039).
type FailurePolicy = Literal["withhold", "coverage_declare"]
# How the Candidate is exercised.
#   "single_shot" — one prompt in, one reply out, graded. No follow-up turns, no tool
#                   environment.
#   "multi_turn"  — the BENCHMARK invokes the Candidate more than once per Case, feeding an earlier
#                   reply into a later prompt. Declared because it changes both the cost shape
#                   (N invocations per Case) and what a Fusion entrant is actually being asked
#                   to do: the exchange wraps the whole ensemble, not each member (OME-1126).
# Agentic/tool-environment interactions arrive later as further declared values.
type InteractionType = Literal["single_shot", "multi_turn"]
# How hard the benchmark is — the catalogue's easy→hard axis (OME-1257). Hand-assigned by the
# benchmark's author/importer and reviewed in the PR that lands it; NOT measured from score
# distributions (a measured tier would be a separate, later mechanism).
#   "easy" — largely saturated material (grade-school sets, binary choices):
#                    frontier models pass ~90%+, so the benchmark gives quick, cheap signal.
#   "medium" — real headroom without expert stakes: broad knowledge benchmarks,
#                    instruction following, specialized extraction.
#   "hard"     — expert-written material today's best models visibly fail (clinical
#                    safety, deep research, real professional work) — where a
#                    fusion-beats-solo result carries the most weight.
type DifficultyTier = Literal["easy", "medium", "hard"]
# Where a benchmark's definition was authored (OME-1112).
#   "screamingface"  — written in this repo, the Engine's own catalogue.
#   "inspect_evals"  — imported from the inspect_evals catalogue (parent epic OME-1111).
#   "external"       — written by a contributor outside the team and merged into this repo;
#                      the row names them in `contributors` (the "External" shelf of
#                      inspect_evals' own catalogue is the model).
# Declared once at registration so downstream surfaces (SDK grouping, scoreboard) read
# provenance as a fact instead of guessing it from naming conventions.
type BenchmarkOrigin = Literal["screamingface", "inspect_evals", "external"]

_FAILURE_POLICIES: tuple[FailurePolicy, ...] = ("withhold", "coverage_declare")
_INTERACTION_TYPES: tuple[InteractionType, ...] = ("single_shot", "multi_turn")
# INVARIANT: ordered easy→hard — the SDK renders catalogue sections in exactly this
# order, and its copy of the tuple is pinned to this one (test_difficulty_conformance).
_DIFFICULTY_TIERS: tuple[DifficultyTier, ...] = ("easy", "medium", "hard")
#: The wire key of the refusal-rate mark (OME-1400) — on the Benchmark resource, the
#: catalogue entry and (as `CandidateResult`'s field name) the run result.
#: INVARIANT: spelled exactly as the SDK's copy in `_catalogue_vocabulary.py`; pinned
#: by test_catalogue_vocabulary_conformance on BOTH sides.
INVERTED_GRADE_KEY: str = "inverted_grade"
#: The wire key of a Benchmark's Named Scores (OME-1268) — on a Case Grade and (as
#: `CandidateResult`'s field name) the run result. Absent unless the Benchmark declares
#: several scorers. INVARIANT: spelled exactly as the SDK's copy in
#: `_catalogue_vocabulary.py`; pinned by test_named_scores_contract on the Engine side
#: (the SDK decodes the key by this spelling before any Engine emits it).
SCORES_KEY: str = "scores"
_BENCHMARK_ORIGINS: tuple[BenchmarkOrigin, ...] = ("screamingface", "inspect_evals", "external")

_BENCHMARK_ID = re.compile(r"[a-z0-9][a-z0-9._-]*")
# INVARIANT: the same operator-id grammar as combine/spec.py `_OP_ID`.
_OPERATOR_ID = re.compile(r"[a-z][a-z0-9_]{0,47}@[1-9][0-9]{0,5}")
_PINNED_GRADER = re.compile(r"[^\s@]+@[0-9][0-9A-Za-z.+-]*")
# WHY only http(s): the dataset link is rendered as a clickable target on a public web page, so a
# scheme a browser will not follow (or a bare host that resolves relative to the benchmark) is a
# broken link published under the Engine's name.
_WEB_URL = re.compile(r"https?://\S+")
# WHY the Engine enforces the leaderboard's column widths: this definition is the ONE place a
# benchmark's text is written (OME-904), which means an author here never runs the benchmark's
# validation. Without a cap, over-long text passes every Engine test and is only discovered at
# the next deploy, where the benchmark can do no better than skip that benchmark and keep its old
# text. Fail where the text is written instead.
_DISPLAY_LIMITS = {"title": 255, "revision": 64, "focus": 120}
# WHY: every id the leaderboard publishes is 16 lowercase hex characters (the hand-set
# `published_revision` of every catalogue row), and a previous revision is copied by hand from
# the board, so a malformed one is a copying mistake (OME-2001).
_PUBLISHED_REVISION_ID = re.compile(r"[0-9a-f]{16}")
# WHY 120, the `focus` cap: the owner asked for "very short" notes (2026-12-02), one line that
# fits under the leaderboard's revision dropdown. A hard limit, refused at construction.
REVISION_NOTE_LIMIT: int = 120


def _no_routes(_node: Url4Node, _assets_root: Path) -> None:
    """Default installer for a protocol that needs no private routes or assets."""


@dataclass(frozen=True, slots=True)
class DraftFeedbackOffer:
    """One benchmark's advertised mid-run checking capability (OME-796).

    A loop recipe compiled client-side writes `check_route` into its check
    steps (never a hardcoded path) and budgets by `expected_check_cost`. An
    ABSENT surface means the benchmark cannot check mid-run — the client's
    preflight refuses a loop recipe before any money moves, and for MCQ-style
    benchmarks that refusal is correct behavior, not a gap (pass/fail feedback
    over a handful of options is an elimination attack).
    """

    check_route: str
    feedback_intent: str
    expected_check_cost: DraftFeedbackCost

    def __post_init__(self) -> None:
        if not isinstance(self.check_route, str) or not self.check_route.startswith("/"):
            raise ValueError("DraftFeedbackOffer check_route must be an absolute route path")
        if not isinstance(self.feedback_intent, str) or not self.feedback_intent.strip():
            raise ValueError("DraftFeedbackOffer feedback_intent must be non-empty text")
        if self.expected_check_cost not in {"free", "paid"}:
            raise ValueError("DraftFeedbackOffer expected_check_cost must be 'free' or 'paid'")

    def as_block(self) -> dict[str, str]:
        return {
            "check_route": self.check_route,
            "feedback_intent": self.feedback_intent,
            "expected_check_cost": self.expected_check_cost,
        }


@dataclass(frozen=True, slots=True)
class BenchmarkDeclaration:
    """The declared grading contract a Benchmark registers — public, typed, no defaults.

    Think of it as the rules printed on the benchmark's cover sheet: before anyone sits the
    benchmark, a reader can see how a failed paper counts. Three axes today:

    ``failure_policy`` — what a Case that never got a valid grade does to the published
    score. ``withhold``: the case counts 0 and every selected case stays in the denominator.
    ``coverage_declare``: the case is excluded from the score and the report's coverage
    figure drops, so a reader sees "scored 124 of 157". Under both policies coverage stays
    "graded / selected" (OME-1642).

    ``interaction`` — how the Candidate is exercised. ``single_shot`` and ``multi_turn``
    today; any other value is refused by name before any paid request.

    ``difficulty`` — how hard the benchmark is, the catalogue's easy→hard axis (OME-1257).
    A hand-assigned tier from the closed set above, so the listing can group benchmarks
    into a map a newcomer reads without knowing each benchmark by name.

    INVARIANT: every field is REQUIRED with no defaults. A defaulted policy is a policy
    nobody can see from the manifest, and a policy nobody can see is a policy nobody can
    approve (OME-1039); a defaulted difficulty is a tier nobody assigned (OME-1257).
    AIDEV-NOTE: this record is THE extension point for later declared axes — a
    ``multi_turn`` interaction, or an ``environment`` declaration (image digest + setup +
    verifier) lands as a new field/value HERE, never as a shared-grading change. Do not add those
    fields before a benchmark needs them (YAGNI).
    """

    failure_policy: FailurePolicy
    interaction: InteractionType
    difficulty: DifficultyTier
    # FEATURE (OME-1458): how many Attempts each Case gets; a Check is met if any Attempt met
    # it (ARC-AGI-2 gives two per test grid). WHY the one default in a no-defaults record: 1
    # means "no Attempts rule", which is every Benchmark authored before this field, and it is
    # published only above 1, so no catalogue entry or resource moves. A Benchmark that
    # declares N > 1 states it here, where a reader of the cover sheet sees it.
    attempts: int = 1

    def __post_init__(self) -> None:
        if self.failure_policy not in _FAILURE_POLICIES:
            raise ValueError(
                f"BenchmarkDeclaration failure_policy must be one of {_FAILURE_POLICIES!r}, "
                f"got {self.failure_policy!r}"
            )
        if self.interaction not in _INTERACTION_TYPES:
            raise ValueError(
                f"BenchmarkDeclaration interaction must be one of {_INTERACTION_TYPES!r}, "
                f"got {self.interaction!r}"
            )
        if self.difficulty not in _DIFFICULTY_TIERS:
            raise ValueError(
                f"BenchmarkDeclaration difficulty must be one of {_DIFFICULTY_TIERS!r}, "
                f"got {self.difficulty!r}"
            )
        if isinstance(self.attempts, bool) or not isinstance(self.attempts, int):
            raise ValueError(
                f"BenchmarkDeclaration attempts must be an integer, got {self.attempts!r}"
            )
        if self.attempts < 1:
            raise ValueError(
                f"BenchmarkDeclaration attempts must be at least 1, got {self.attempts}"
            )

    def as_block(self) -> dict[str, str | int]:
        block: dict[str, str | int] = {
            "failure_policy": self.failure_policy,
            "interaction": self.interaction,
            "difficulty": self.difficulty,
        }
        # INVARIANT (OME-1458): published only above 1, so every existing catalogue entry
        # and Benchmark resource stays byte-identical.
        if self.attempts > 1:
            block[ATTEMPTS_KEY] = self.attempts
        return block


@dataclass(frozen=True, slots=True)
class AnswerRule:
    """How the benchmark's grader reads an answer, as pinned combine operator ids (OME-1289).

    FEATURE: `sf.Vote(extract="benchmark")` groups answers the way the grade does (erd section 7).
    v1 rules take no operator args; `as_block` writes `"args": {}`. Never part of `revision`.
    """

    extract: str
    normalize: str | None
    grader: str  # "<dotted scorer>@<pinned version>"

    def __post_init__(self) -> None:
        # WHY the messages name the field and never the value: a rule is authored in code, and
        # a refusal that echoed a bad grader string would only repeat what the author typed.
        if not isinstance(self.extract, str) or _OPERATOR_ID.fullmatch(self.extract) is None:
            raise ValueError("AnswerRule extract must be a combine operator id")
        if self.normalize is not None and (
            not isinstance(self.normalize, str) or _OPERATOR_ID.fullmatch(self.normalize) is None
        ):
            raise ValueError("AnswerRule normalize must be a combine operator id when declared")
        if not isinstance(self.grader, str) or _PINNED_GRADER.fullmatch(self.grader) is None:
            raise ValueError("AnswerRule grader must be '<scorer>@<pinned version>'")

    def as_block(self) -> dict[str, object]:
        return {
            "extract": {"op": self.extract, "args": {}},
            "normalize": None if self.normalize is None else {"op": self.normalize, "args": {}},
            "grader": self.grader,
        }


@dataclass(frozen=True, slots=True)
class Benchmark:
    """Immutable metadata plus one complete URL4 protocol builder.

    ``build`` is pure: it specializes the protocol to an exact Case selection (the first N, or
    explicit Case ids, OME-1739) and returns a structured URL4 node. ``install`` owns any
    private routes and validates immutable assets against the explicitly injected root before
    a run can spend money.
    """

    id: str
    title: str
    description: str
    revision: str
    case_count: int
    build: Callable[[int | CaseSelection], Node]
    # INVARIANT: `declaration` is required with NO default — a benchmark that never
    # declared its failure policy fails registration before any paid request (OME-1039).
    declaration: BenchmarkDeclaration
    install: BenchmarkInstaller = _no_routes
    # FEATURE: dataset ids to Case ids (OME-1821) — the lookup port behind
    # `POST /v1/benchmarks/{id}/case-ids`, set by the plugin like `install`. None (MedXpertQA,
    # a hand-built Benchmark) answers 409 by name.
    # INVARIANT: never on the wire and never in `revision`: `catalog_entry()` and `resource()`
    # do not read it, so every catalogue entry stays byte-identical and no Score moves.
    case_ids: CaseIdSource | None = None
    check_surface: DraftFeedbackOffer | None = None
    # FEATURE: benchmark descriptions on the leaderboard (OME-904). `title`, `description`,
    # `focus` and `dataset_url` are the four fields the public Leaderboard displays, and this
    # definition is their ONLY authoring site — the Scoreboard seeds them from the catalogue rather
    # than from hand-copied deployment configuration.
    # INVARIANT: neither field enters `revision`, which is computed from dataset and protocol
    # constants alone. Editing editorial text must never make a recorded submission look
    # incomparable.
    focus: str | None = None
    dataset_url: str | None = None
    # FEATURE: benchmark provenance in the public catalogue (OME-1112).
    # WHY a default, unlike `declaration`: OME-1039's no-defaults rule guards
    # score-changing declarations; provenance defaulting to "screamingface" states a
    # true fact for every benchmark authored in this repo, and the import lane must pass
    # origin="inspect_evals" explicitly at registration.
    origin: BenchmarkOrigin = "screamingface"
    # FEATURE: safety Benchmarks where refusing is the right answer (OME-1400). True when
    # every Case score is ALREADY 1 − the eval's grade (a should-refuse Benchmark, scored by
    # refusal rate). A mark for researchers, never an instruction: no consumer flips again.
    # INVARIANT: published only when true, so every other Benchmark's catalogue entry and
    # resource stay byte-identical.
    inverted_grade: bool = False
    # FEATURE: Unlisted Benchmark (OME-1714) — off the catalogue index, still served by id.
    # Like an unlisted video: `GET /v1/benchmarks` skips it, so the SDK listing and the
    # Scoreboard seed never see it; `GET /v1/benchmarks/{id}` and a run by id keep working.
    # INVARIANT: never on the wire and never in `revision` — the mark is a listing decision,
    # not catalogue data, so every listed entry stays byte-identical and no Score moves.
    # WHY declared here in code, not in deployment configuration: a fresh deploy cannot expose
    # the row by forgetting a setting. Product's request names the rows (OME-1714).
    unlisted: bool = False
    # FEATURE: Benchmark Provenance, Human Baseline, Frontier Score (OME-1455). The facts on
    # the exam's cover sheet: who wrote it, who brought it here, where the original code and
    # data live, may you use it, how humans and the best published model scored, and which
    # SDK notebook runs it. Shapes and rules live in `benchmarks/provenance.py`.
    # WHY defaults, unlike `declaration`: OME-1039's no-defaults rule guards score-changing
    # declarations; these change nothing about scoring. Presence is enforced by the
    # conformance test over every registered Benchmark, not by the type, so the Benchmarks
    # registered before the values landed keep registering (grandfather allowlist, spec §1).
    # INVARIANT: none of these enters `revision` (the OME-904 rule above).
    paper_url: str | NotPublished | None = None
    authors: str | None = None
    citation: str | NotPublished | None = None
    inspect_contributors: tuple[str, ...] | None = None
    contributors: tuple[str, ...] | None = None
    homepage_url: str | None = None
    harness_url: str | None = None
    license: str | NotPublished | None = None
    license_note: str | None = None
    content_warning: str | None = None
    human_baseline: HumanBaseline | NotPublished | None = None
    frontier_score: FrontierScore | NotPublished | None = None
    notebook: str | None = None
    # FEATURE: how this benchmark's grader reads an answer (OME-1289). Published in the catalog
    # so a combine vote can group answers the way the grade does.
    # INVARIANT: like `focus`, it never enters `revision`; set only for a benchmark whose grader
    # the combine operators copy exactly.
    answer_rule: AnswerRule | None = None
    # FEATURE: the old published revisions a score may be re-graded from (OME-1909). Served so
    # the SDK can tell which of a researcher's old entries are eligible for a re-grade.
    # INVARIANT: like `description`, never enters `revision` — it lists history, it changes
    # nothing a score depends on. WHY a default: only imported rows declare it.
    regradable_from: tuple[str, ...] = ()
    # FEATURE: revision notes (OME-2001). `previous_revisions` is every earlier id of this
    # Benchmark exactly as the live leaderboard lists it, in no meaningful order, and
    # `revision_notes` pairs an id with one short line saying what changed in it, e.g.
    # ("4efebd6cc74c2dca", "Wrapped answer letters such as ANSWER: $B$ now read as B. …").
    # INVARIANT: a note's id is the current `revision` or one of `previous_revisions`, refused
    # here otherwise, so a note can never attach to an id this Benchmark never published.
    # INVARIANT: a Benchmark with a previous revision notes its current one (owner decision,
    # 2026-12-02), refused here, so a Benchmark built outside the catalogue is held too.
    # `tests/unit/inspect/test_previous_revisions_match_board.py` pins `previous_revisions` to
    # a snapshot of the board.
    # INVARIANT: like `description`, neither enters `revision`: they are history and prose about
    # the id. WHY pairs, not a dict: a frozen Benchmark holds immutable values, the
    # `regradable_from` precedent; the catalogue serves them as an object keyed by id.
    # WHY not checked against `regradable_from`: an unlisted Benchmark (WMDP) declares
    # re-gradable ids the board never listed (owner decision, 2026-12-02).
    previous_revisions: tuple[str, ...] = ()
    revision_notes: tuple[tuple[str, str], ...] = ()
    # FEATURE: Benchmark Overview (OME-2159). The description's facts as separate values: one
    # summary sentence, a few labelled facts and titled sections, so the leaderboard page can
    # show a reader the part they came for. Shapes and limits live in `benchmarks/overview.py`.
    # INVARIANT: like `description`, never enters `revision`, and `description` itself is not
    # changed by declaring one. WHY a default: only the Benchmarks whose text has been split
    # declare it; every other one is served exactly as before.
    overview: BenchmarkOverview | None = None

    def __post_init__(self) -> None:
        for name in ("title", "description", "revision"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Benchmark {name} must be non-empty text")
        self._validate_display_metadata()
        validate_provenance(self)
        if self.overview is not None and not isinstance(self.overview, BenchmarkOverview):
            raise ValueError("Benchmark overview must be a BenchmarkOverview")
        if not isinstance(self.id, str) or _BENCHMARK_ID.fullmatch(self.id) is None:
            raise ValueError("Benchmark id must be one lowercase identifier")
        if (
            isinstance(self.case_count, bool)
            or not isinstance(self.case_count, int)
            or self.case_count < 1
        ):
            raise ValueError("Benchmark case_count must be a positive integer")
        if not isinstance(self.declaration, BenchmarkDeclaration):
            raise TypeError("Benchmark declaration must be a BenchmarkDeclaration")
        if self.origin not in _BENCHMARK_ORIGINS:
            raise ValueError(
                f"Benchmark origin must be one of {_BENCHMARK_ORIGINS!r}, got {self.origin!r}"
            )
        self._validate_answer_rule()
        self._validate_revision_history()

    def _validate_revision_history(self) -> None:
        """Refuse a previous-revision list or a note this Benchmark could not truthfully publish.

        Stage 1 checks each previous id: 16 lowercase hex characters, listed once, never the
        current id. Stage 2 checks each note: its id is the current id or a previous one, one
        note per id, and the text is one clean line of at most `REVISION_NOTE_LIMIT`
        characters. Stage 3 checks that a Benchmark with a previous id notes its current one.
        E.g. with revision "4efebd6cc74c2dca" and previous ("145edec84bfc2324",), a note on
        "145edec84bfc2325" (one character off) is refused, and so is no note on
        "4efebd6cc74c2dca".
        """

        # Stage 1 — previous ids, copied by hand from the board.
        previous: set[str] = self._checked_previous_revisions()
        # Stage 2 — notes, each on a real revision of this Benchmark.
        known: set[str] = previous | {self.revision}
        noted: set[str] = set()
        for revision, note in self.revision_notes:
            if revision not in known:
                raise ValueError(
                    f"Benchmark {self.id}: a revision note names {revision!r}, which is not one "
                    "of its revisions (the current revision or a previous one)"
                )
            if revision in noted:
                raise ValueError(f"Benchmark {self.id}: revision {revision} has more than one note")
            noted.add(revision)
            self._check_revision_note(revision, note)
        # Stage 3 — a moved Benchmark says why it moved: a reader who sees a previous id in the
        # leaderboard's dropdown must be able to read what changed in the current one.
        if previous and self.revision not in noted:
            raise ValueError(
                f"Benchmark {self.id}: it lists previous revisions, so its current revision "
                f"{self.revision} needs a revision note saying what changed"
            )

    def _checked_previous_revisions(self) -> set[str]:
        """Return the previous ids as a set once each is well formed, unique and not current."""

        seen: set[str] = set()
        for previous in self.previous_revisions:
            if not isinstance(previous, str) or not _PUBLISHED_REVISION_ID.fullmatch(previous):
                raise ValueError(
                    f"Benchmark {self.id}: previous revision {previous!r} must be 16 lowercase "
                    "hex characters, as the leaderboard lists it"
                )
            if previous == self.revision:
                raise ValueError(
                    f"Benchmark {self.id}: previous revision {previous} is the current revision"
                )
            if previous in seen:
                raise ValueError(
                    f"Benchmark {self.id}: previous revision {previous} is listed more than once"
                )
            seen.add(previous)
        return seen

    def _check_revision_note(self, revision: str, note: object) -> None:
        """Refuse a note that is not one clean line of at most `REVISION_NOTE_LIMIT` characters."""

        # WHY `isprintable` and no outer whitespace: it refuses a line break or a tab, so the
        # note is one line exactly as written.
        if not isinstance(note, str) or not note or note != note.strip() or not note.isprintable():
            raise ValueError(
                f"Benchmark {self.id}: the note on {revision} must be one line of plain text"
            )
        if len(note) > REVISION_NOTE_LIMIT:
            raise ValueError(
                f"Benchmark {self.id}: the note on {revision} must be at most "
                f"{REVISION_NOTE_LIMIT} characters, got {len(note)}"
            )

    def _validate_answer_rule(self) -> None:
        if self.answer_rule is not None and not isinstance(self.answer_rule, AnswerRule):
            raise TypeError("Benchmark answer_rule must be an AnswerRule")

    def _validate_display_metadata(self) -> None:
        """Refuse text the leaderboard could not show (OME-904)."""

        if self.focus is not None and (not isinstance(self.focus, str) or not self.focus.strip()):
            raise ValueError("Benchmark focus must be non-empty text when declared")
        if self.dataset_url is not None and not _WEB_URL.fullmatch(self.dataset_url):
            raise ValueError("Benchmark dataset_url must be an absolute http(s) URL when declared")
        for name, limit in _DISPLAY_LIMITS.items():
            value = getattr(self, name)
            if isinstance(value, str) and len(value) > limit:
                raise ValueError(
                    f"Benchmark {name} must be at most {limit} characters "
                    "so the leaderboard can store it"
                )

    def catalog_entry(self) -> dict[str, object]:
        """Return metadata sufficient for one-request Benchmark discovery."""

        return {
            "object": "benchmark",
            **self._metadata(),
            "href": f"/v1/benchmarks/{self.id}",
        }

    def _metadata(self) -> dict[str, object]:
        metadata: dict[str, object] = {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "revision": self.revision,
            "case_count": self.case_count,
            # WHY unconditionally: provenance is part of the public contract — every
            # entry carries it, so no downstream reader needs an absent-key branch.
            "origin": self.origin,
            # WHY unconditionally: the declared policy is part of the benchmark's public
            # contract — reviewers approve it by reading the manifest, never engine source.
            **self.declaration.as_block(),
            # WHY unconditionally: like `saturation`, an empty list says "no old revision
            # qualifies", so no reader needs an absent-key branch (OME-1909).
            "regradable_from": list(self.regradable_from),
            # WHY unconditionally, like `regradable_from`: an empty object says "no notes", so
            # no reader needs an absent-key branch (OME-2001).
            "revision_notes": dict(self.revision_notes),
        }
        if self.focus is not None:
            metadata["focus"] = self.focus
        if self.dataset_url is not None:
            metadata["dataset_url"] = self.dataset_url
        if self.check_surface is not None:
            metadata["check_surface"] = self.check_surface.as_block()
        if self.inverted_grade:
            metadata[INVERTED_GRADE_KEY] = True
        # Present-only like `focus`; `saturation` is the one key always emitted (OME-1455).
        metadata.update(provenance_metadata(self))
        if self.answer_rule is not None:
            metadata["answer_rule"] = self.answer_rule.as_block()
        # Present-only like `focus`: a Benchmark with no overview keeps its entry byte-identical,
        # and the leaderboard page falls back to the plain description (OME-2159).
        if self.overview is not None:
            metadata["overview"] = self.overview.as_block()
        return metadata

    def protocol(self, selected_case_count: int | CaseSelection) -> Node:
        """Build and type-check one exact selection without rendering it prematurely.

        ``selected_case_count`` is a count N (Cases 1 to N) or an explicit
        :class:`CaseSelection` (OME-1739); ``build`` always receives a ``CaseSelection``,
        whose ``str()`` is the count for 1..N, so a count-only builder renders as before.
        """

        if isinstance(selected_case_count, CaseSelection):
            selection: CaseSelection = selected_case_count.require_within(self.case_count)
        elif (
            isinstance(selected_case_count, bool)
            or not isinstance(selected_case_count, int)
            or selected_case_count < 1
            or selected_case_count > self.case_count
        ):
            raise ValueError(
                f"Benchmark limit must be between 1 and {self.case_count}, "
                f"got {selected_case_count!r}"
            )
        else:
            selection = CaseSelection.first(selected_case_count)
        protocol = self.build(selection)
        if not isinstance(protocol, Node):
            raise TypeError("Benchmark build must return a URL4 Node")
        return protocol

    def resource(
        self, limit: int | None = None, *, cases: CaseSelection | None = None
    ) -> dict[str, object]:
        """Build one flat, independently executable public resource.

        ``cases`` (OME-1739) selects explicit Case ids instead of a ``limit``; the resource
        then echoes them as ``selected_case_ids``, so the SDK can refuse an Engine that ran a
        different set. INVARIANT: a ``limit`` resource carries no such key and is unchanged.
        """

        if limit is not None and cases is not None:
            raise ValueError("select Cases by limit or by Case ids, not both")
        selected: int | CaseSelection = (
            cases if cases is not None else self.case_count if limit is None else limit
        )
        protocol = self.protocol(selected)
        resource: dict[str, object] = {
            "schema": "screamingface.benchmark.v1",
            **self._metadata(),
            "selected_case_count": selected if isinstance(selected, int) else selected.count,
            "candidate_binding": CANDIDATE_BINDING,
            "url4": render(protocol),
        }
        if cases is not None:
            resource["selected_case_ids"] = list(cases.case_ids)
        return resource


def candidate_call(
    input: str | Mapping[str, object],
    *,
    binding: str = CANDIDATE_REF,
    case_id: str | None = None,
    case_index: str | None = None,
    case_count: str | None = None,
    web_search: bool,
    web_search_exclude: Sequence[str] = (),
) -> RelExpr:
    """The bare Candidate Invocation call, for use as a DIRECT slot of an enclosing group.

    WHY this exists beside `candidate()`: url4 sibling references resolve only within one
    group — a reference inside `candidate()`'s wrapper cannot see the wrapper's siblings
    and ships VERBATIM (OME-1126: the MedXpertQA commit's `$reasoning` reached the model
    as the literal string, leaving the prompt without the turn-1 essay). An input that
    must read a sibling binding uses this form inside the group that binds it.

    With case_id, input is a text template or a structured mapping; supply mappings
    directly rather than pre-rendering them. The handler removes the metadata envelope
    before evaluation, preserving the resolved input and keeping Case IDs out of prompts.
    """

    if not isinstance(input, str | Mapping) or not input:
        raise ValueError("Candidate Invocation input must be non-empty URL4 context")
    if not isinstance(binding, str) or not binding.startswith("$"):
        raise ValueError("Candidate binding must be a URL4 structural reference")
    if not isinstance(web_search, bool):
        raise TypeError("web_search must be a boolean")
    excluded = normalize_excluded_domains(web_search_exclude)
    if not web_search and excluded:
        raise ValueError("web_search_exclude requires web_search=true")

    params: list[tuple[str, str]] = [("web_search", "true" if web_search else "false")]
    if excluded:
        params.append(("web_search_exclude", ":".join(excluded)))
    if case_id is None and (case_index is not None or case_count is not None):
        raise ValueError("Case numbering requires Case identity")
    context = render(struct(input)) if isinstance(input, Mapping) else input
    if case_id is not None:
        context = _candidate_context(input, case_id, case_index, case_count)
        params.append(("context_format", CONTEXT_FORMAT))
    return RelExpr(
        path=CANDIDATE_ROUTE,
        context=context,
        intent=text(binding),
        params=tuple(params),
    )


def _candidate_context(
    input: str | Mapping[str, object],
    case_id: str,
    case_index: str | None,
    case_count: str | None,
) -> str:
    if not isinstance(case_id, str) or not case_id:
        raise ValueError("Case identity must be non-empty URL4 text")
    envelope: dict[str, object] = {"input": input, "case_id": case_id}
    if case_index is not None or case_count is not None:
        if not case_index or not case_count:
            raise ValueError("Case position and count must be supplied together")
        envelope.update(case_index=case_index, case_count=case_count)
    return render(struct(envelope))


def candidate(
    input: str | Mapping[str, object],
    *,
    binding: str = CANDIDATE_REF,
    case_id: str | None = None,
    case_index: str | None = None,
    case_count: str | None = None,
    web_search: bool,
    web_search_exclude: Sequence[str] = (),
) -> Node:
    """Invoke a structurally linked Candidate under explicit Benchmark retrieval policy."""

    call = candidate_call(
        input,
        binding=binding,
        case_id=case_id,
        case_index=case_index,
        case_count=case_count,
        web_search=web_search,
        web_search_exclude=web_search_exclude,
    )
    # A parameterized relative call needs an expression boundary to round-trip canonically.
    return expr(
        src(call, name="candidate_invocation", weight=0.0),
        intent=text("$candidate_invocation"),
    )


def link_candidate(candidate_expression: Node | str, protocol: Node | str) -> str:
    """Bind one Candidate expression to a fetched Benchmark protocol, ready to execute.

    This is the executable half of the resource contract `candidate_binding` names: the Candidate
    is carried as an inert text source under that name, which is what makes the protocol's
    `$candidate` resolve. It weighs 0.0 because it contributes no content of its own — the
    protocol decides where and how often the Candidate is invoked.
    """

    return render(
        expr(
            src(
                text(_as_text(candidate_expression)),
                name=CANDIDATE_BINDING,
                weight=0.0,
            ),
            protocol if isinstance(protocol, Node) else build(protocol),
            intent=text(""),
        )
    )


def _as_text(value: Node | str) -> str:
    return value if isinstance(value, str) else render(value)


__all__ = [
    "CANDIDATE_REF",
    "Benchmark",
    "BenchmarkDeclaration",
    "BenchmarkInstaller",
    "DraftFeedbackOffer",
    "DifficultyTier",
    "FailurePolicy",
    "InteractionType",
    "candidate",
    "candidate_call",
    "link_candidate",
]
