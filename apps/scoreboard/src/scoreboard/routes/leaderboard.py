from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Self, cast
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_serializer, model_validator
from tortoise import BaseDBAsyncClient

from scoreboard.classification.candidate_kind import CandidateKindVerdict
from scoreboard.classification.openness import EntryVerdict, is_hybrid_entry
from scoreboard.routes.dependencies import (
    PRIVATE_CACHE_HEADERS,
    ReadIdentity,
    turned_private,
)
from scoreboard.scores.baseline_store import BaselineStore
from scoreboard.scores.comparison_profiles import PROFILES
from scoreboard.scores.frontier import (
    FrontierReplay,
    classify_members,
    compute_frontier_openness,
    frontier_member_ids,
    replay_frontier,
)
from scoreboard.scores.models import Benchmark
from scoreboard.scores.pareto import compute_pareto_frontier_ids
from scoreboard.scores.reproduction_cost import reproduction_cost
from scoreboard.scores.revisions import find_revision
from scoreboard.scores.schemas import (
    Authors,
    BaselineSchema,
    BenchmarkSchema,
    FrontierResponse,
    LeaderboardEntry,
    RunCostUsd,
    ScoreSchema,
    SpecHistoryRow,
    SubmittedBy,
    _publish_authors_metadata,
)
from scoreboard.scores.store import ScoreStore, benchmark_to_schema

MAX_LEADERBOARD_TOP = 200
MAX_HISTORY_LIMIT = 100

# INVARIANT (OME-894): ONE detail for every history miss on a private board. Another
# participant's spec and a spec that never existed must be indistinguishable — a differing status
# or body would let a caller enumerate specs, which are guessable model names.
HISTORY_NOT_FOUND_DETAIL = "History not found"


router = APIRouter(prefix="/v1")


class BenchmarksResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    benchmarks: list[BenchmarkSchema]


class RankedLeaderboardEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rank: int
    spec_id: str
    # WHY: the board ranks best-per-spec PER REVISION (OME-775), so one spec can legitimately
    # appear twice. Without this field a client cannot tell why the two are not competing.
    benchmark_revision: str | None
    score: float
    total_questions: int
    # Mirrors `LeaderboardStoreEntry.graded_questions`, excluded when absent for the same reason.
    # WHY a default here: `_ranked_entry` splats the entry's dump, which omits an absent count.
    graded_questions: int | None = Field(default=None, exclude_if=lambda value: value is None)
    ran_with_providers: list[str]
    submitted_at: datetime
    submitted_by: SubmittedBy
    variant_note: str | None = Field(default=None, exclude_if=lambda value: value is None)
    authors: Authors = None
    # FEATURE: OME-2015 — mirrors `LeaderboardEntry.authors_metadata` (see the AIDEV-NOTE below:
    # the two DTOs must stay in step). Masked the same way, by the published author name.
    authors_metadata: dict[str, dict[str, Any]] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    verified_by_screamingface: bool
    url4_expression: str
    # AIDEV-NOTE: this class mirrors LeaderboardEntry field-for-field plus `rank`,
    # and `_ranked_entry` splats one into the other. Because both set
    # extra="forbid", a field added to LeaderboardEntry and not here raises at
    # runtime rather than at import — a 500 on the read path, not a type error.
    # Keep the two in step.
    #
    # RunCostUsd, not a bare Decimal | None: the shared type carries the
    # fixed-6dp JSON serializer, so the wire form cannot drift between the DTOs
    # (spec 2.4).
    run_cost_usd: RunCostUsd

    # FEATURE: OME-923 part B — this row is on the Pareto frontier: no other row on the
    # board is both at least as good and at least as cheap, and strictly better on one.
    #
    # WHY here and not on LeaderboardEntry: it is COMPUTED per request, like `rank`, not
    # stored. That placement is also what keeps OME-894 D5 true without a special case —
    # a private board returns `entries: []` and puts the caller's own rows in
    # `my_submissions`, which are plain LeaderboardEntry, so this aggregate over everyone
    # else's costs can never reach a participant.
    #
    # INVARIANT: False when the row has no cost. Absent cost means "not reported", never
    # zero, so an unpriced row neither qualifies nor dominates (OME-770 D8).
    on_pareto_frontier: bool

    # FEATURE: OME-1282 — whether this entry is open: every model it declares has downloadable
    # weights (OME-1179 D1, Q1). With `on_pareto_frontier` it answers "which entries win the open
    # frontier" (B1): a row carrying both.
    #
    # INVARIANT: computed by `classify_members`, the function the "N% open" card counts with, so a
    # row cannot read open while the card counted it closed. `unidentified` means the entry
    # declared no models, which is not the same claim as closed.
    #
    # WHY: openness remains a classification, separate from the optional public fusion
    # declaration added by OME-1903. Neither field verifies execution.
    #
    # AIDEV-NOTE: this is NOT a verification claim. It says what the entry declares, not that
    # anyone re-ran it (OME-1146, OME-1319); the portal renders it without success green.
    openness: EntryVerdict
    # OME-1918: display detail only; hybrids remain closed for frontier statistics.
    # Omit false so non-hybrid rows retain their existing response shape.
    is_hybrid: bool = Field(default=False, exclude_if=lambda value: not value)

    # FEATURE: OME-1852 — single model vs. fusion, for the public Pareto chart's circle/square
    # marker. Computed by `classify_candidate_kind` from the row's free-form
    # `metadata.candidate_kind` (the Client's own declaration), per request and bounded by the
    # page exactly like `openness` above — never stored on `LeaderboardEntry`, so private
    # `my_submissions` and the staff export are untouched.
    #
    # INVARIANT: "unknown" is a real, always-present verdict, never omitted — mirroring
    # `openness`'s "unidentified". A missing or unrecognised declaration must read as Unknown on
    # the wire, not merely in the portal's own fallback, so an older or non-portal client cannot
    # mistake an absent field for "model".
    candidate_kind: CandidateKindVerdict
    # FEATURE: OME-1903 — public fusion lineups from this exact ranked score's declaration.
    # WHY separate from LeaderboardEntry: private submissions and exports keep their contract.
    declared_models: list[str] | None = Field(default=None, exclude_if=lambda value: value is None)

    # FEATURE: OME-1596 — the pinned cache (frozen copy) a researcher replays this row from, with
    # `sf.evaluate(pinned_cache=...)`. The portal's Reproduce button copies exactly that.
    #
    # INVARIANT: set only when the row's `capture_status` is `complete` (a `partial` copy cannot
    # answer every call of a replay); null otherwise. Computed per request in the same snapshot as
    # the rows, like `on_pareto_frontier`, and absent from `LeaderboardEntry`, so private
    # `my_submissions` and the staff export never carry it.
    #
    # WHY excluded when null rather than served as `null`: a row with nothing to replay then reads
    # exactly as it did before the field existed (the public board's row shape is pinned), and a
    # client reads "absent" and "null" the same way: no Reproduce.
    pinned_cache: str | None = Field(default=None, exclude_if=lambda value: value is None)

    @field_serializer("authors_metadata", when_used="json")
    def publish_authors_metadata(
        self, value: dict[str, dict[str, Any]] | None
    ) -> dict[str, dict[str, Any]] | None:
        if value is None:
            return None
        credit_line = (
            self.authors
            if self.authors is not None
            else ([] if self.submitted_by is None else [self.submitted_by])
        )
        return _publish_authors_metadata(value, credit_line)


class LeaderboardResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    benchmark: BenchmarkSchema
    entries: list[RankedLeaderboardEntry]
    # FEATURE: OME-894 — the caller's own submissions on a private board.
    # WHY a separate key rather than a nulled `rank` inside `entries`: on a private board there IS
    # no ranking, so `entries` being empty is the truthful answer, and a participant's own rows are
    # a different concept that never had a rank to suppress. Keeping them here leaves the
    # `entries` contract untouched — no nullable rank, no SDK or portal change, and an older
    # client sees an empty leaderboard rather than raising.
    # Typed as LeaderboardEntry, which is RankedLeaderboardEntry minus `rank` — the shape already
    # existed, so no fourth mirrored DTO is introduced.
    my_submissions: list[LeaderboardEntry]
    # WHY this is not redundant with `benchmark.visibility` (OME-894): visibility says what the
    # BOARD is; this says whether THIS listing was filtered to the caller. Without it an empty
    # list is indistinguishable from "nobody has submitted", which is the difference between
    # hidden-by-design and silently broken.
    scoped_to_caller: bool
    # FEATURE: OME-322 — imported single-model "line to beat" baselines (LMArena /
    # Artificial Analysis), surfaced alongside community entries. Empty until a
    # baseline is imported via `python -m scoreboard.import_baselines`.
    baselines: list[BaselineSchema]

    @model_validator(mode="after")
    def align_baseline_eligibility_with_response_scope(self) -> Self:
        # WHY: the community snapshot can observe a revision change after the earlier
        # baseline read. Never serve an old approval beside a new board revision.
        profile = PROFILES.get(self.benchmark.id)
        scope_matches = profile is not None and (
            self.benchmark.revision,
            self.benchmark.case_count,
        ) == (profile.revision, profile.case_count)
        for row in self.baselines:
            row.ranking_eligible = (
                row.ranking_eligible and scope_matches and row.benchmark_id == self.benchmark.id
            )
        return self


class HistorySubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    # WHY: a spec's history can span benchmark revisions, and two entries measured against
    # different revisions are not comparable to each other (OME-775).
    benchmark_revision: str | None
    score: float
    total_questions: int
    correct_questions: int | None
    submitted_at: datetime
    submitted_by: SubmittedBy
    variant_note: str | None = Field(default=None, exclude_if=lambda value: value is None)
    authors: Authors = None
    # FEATURE: OME-2015 — mirrors `SpecHistoryRow.authors_metadata` / `LeaderboardEntry`'s field.
    authors_metadata: dict[str, dict[str, Any]] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    verified_by_screamingface: bool
    run_cost_usd: RunCostUsd

    @field_serializer("authors_metadata", when_used="json")
    def publish_authors_metadata(
        self, value: dict[str, dict[str, Any]] | None
    ) -> dict[str, dict[str, Any]] | None:
        if value is None:
            return None
        credit_line = (
            self.authors
            if self.authors is not None
            else ([] if self.submitted_by is None else [self.submitted_by])
        )
        return _publish_authors_metadata(value, credit_line)


class HistoryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spec_id: str
    benchmark_id: str
    submissions: list[HistorySubmission]


# OME-1708: `?revision=` on the board and the frontier. Absent means the registered revision, so
# every existing caller gets exactly what it got before.
RevisionParam = Annotated[
    str | None,
    Query(
        min_length=1,
        max_length=64,
        description="Revision to show; defaults to the benchmark's current revision.",
    ),
]

REVISION_NOT_FOUND_DETAIL = "Revision not found for this benchmark"


async def _selected_scope(
    registered: tuple[str | None, int | None],
    benchmark_id: str,
    requested: str | None,
    connection: BaseDBAsyncClient,
) -> tuple[str | None, int | None, bool]:
    """The revision and Case count a read is scoped to: the registered pair, or the requested one.

    INVARIANT (OME-1708): a past revision is ranked against ITS OWN recorded Case count, never the
    current one, so the completeness rule (OME-1056) holds within whichever revision is shown.
    WHY the registered pair is returned untouched when requested equals it: the default read must
    stay byte-identical to the pre-OME-1708 response.
    """
    if requested is None or requested == registered[0]:
        return *registered, registered[0] is not None
    if registered[0] is None:
        # D12: stale/client-provided revision rows cannot enable a frontier on an unpinned board.
        raise HTTPException(status_code=404, detail=REVISION_NOT_FOUND_DETAIL)
    found = await find_revision(benchmark_id, requested, connection=connection)
    if found is None:
        raise HTTPException(status_code=404, detail=REVISION_NOT_FOUND_DETAIL)
    return found


def _score_store(request: Request) -> ScoreStore:
    return cast(ScoreStore, request.app.state.score_store)


def _baseline_store(request: Request) -> BaselineStore:
    return cast(BaselineStore, request.app.state.baseline_store)


FRONTIER_NOT_AVAILABLE_DETAIL = "Frontier is not available for a private benchmark"


async def _get_benchmark_or_404(
    benchmark_id: str, *, connection: BaseDBAsyncClient | None = None
) -> BenchmarkSchema:
    benchmark = await Benchmark.get_or_none(id=benchmark_id, using_db=connection)
    if benchmark is None:
        raise HTTPException(status_code=404, detail="Benchmark not found")

    # INVARIANT: use the store's single mapper, never a second hand-written projection here.
    # This function used to carry its own copy; adding `focus` (OME-874) broke that copy while
    # the store's stayed correct, which is the OME-852 shape exactly.
    return benchmark_to_schema(benchmark)


def _ranked_entry(
    rank: int,
    entry: LeaderboardEntry,
    *,
    on_pareto_frontier: bool,
    openness: EntryVerdict,
    candidate_kind: CandidateKindVerdict,
    is_hybrid: bool = False,
    pinned_cache: str | None = None,
    models: tuple[str, ...] | None = None,
) -> RankedLeaderboardEntry:
    return RankedLeaderboardEntry(
        rank=rank,
        on_pareto_frontier=on_pareto_frontier,
        openness=openness,
        candidate_kind=candidate_kind,
        # INVARIANT: distinct declared routes, in order; one route can still be a fusion.
        declared_models=(list(dict.fromkeys(models)) or None)
        if candidate_kind == "fusion" and models
        else None,
        is_hybrid=is_hybrid,
        pinned_cache=pinned_cache,
        **entry.model_dump(),
    )


def _history_submission(score: SpecHistoryRow | ScoreSchema) -> HistorySubmission:
    return HistorySubmission(
        id=score.id,
        benchmark_revision=score.benchmark_revision,
        score=score.score,
        total_questions=score.total_questions,
        correct_questions=score.correct_questions,
        submitted_at=score.submitted_at,
        submitted_by=score.submitted_by,
        variant_note=score.variant_note,
        authors=score.authors,
        authors_metadata=score.authors_metadata,
        verified_by_screamingface=score.verified_by_screamingface,
        run_cost_usd=reproduction_cost(
            score.run_cost_usd,
            score.run_cost_status,
            score.cache_saved_cost_usd,
            score.cache_saved_cost_archive_usd,
        ),
    )


@router.get("/benchmarks", response_model=BenchmarksResponse, tags=["benchmarks"])
async def list_benchmarks(request: Request) -> BenchmarksResponse:
    """List EVERY registered benchmark, private ones included. Public, no auth.

    WHY private boards are listed here: a challenge participant has to discover the board before
    they can submit to it, and `sf.leaderboards` reads this endpoint. Listing exposes benchmark
    METADATA, never participant results — the catalogue entry carries a name and nothing else.

    INVARIANT (OME-894): a private board has no ranking at all, so `get_leaderboard` returns
    `entries: []` to EVERYONE, the submitter included. An authenticated participant receives only
    their own rows, unranked, in `my_submissions`. Do not paraphrase this as "rankings are
    refused to anyone but the submitter": that reads as though a participant sees a ranking, and
    would justify populating `entries` or adding a rank to `my_submissions` for them. Neither has
    a rank to show.

    AIDEV-NOTE (OME-1147): the portal index does NOT render everything this returns. It drops
    private boards client-side in `portal/leaderboard-logic.js::listedBenchmarks`. That is a
    cosmetic catalogue rule, not an access rule; do not "fix" the apparent inconsistency by
    filtering here, or challenge participants lose the ability to find their board.
    """
    benchmarks = await _score_store(request).list_benchmarks()
    return BenchmarksResponse(benchmarks=benchmarks)


async def _private_leaderboard(
    request: Request,
    response: Response,
    benchmark: BenchmarkSchema,
    identity: str | None,
    baselines: list[BaselineSchema],
) -> LeaderboardResponse:
    """The response a private board gives, whoever is asking."""
    response.headers.update(PRIVATE_CACHE_HEADERS)
    # INVARIANT: this function OWNS the claim that the board is private, so it states that in the
    # DTO as well as in `scoped_to_caller`. The re-decision path reaches here with a benchmark read
    # BEFORE the flip, and passing it through unchanged produced a body that contradicted itself —
    # `scoped_to_caller: true` beside `visibility: "public"` — so a client acting on the field D4
    # added for exactly that purpose would render a private board as public.
    #
    # Asserted here rather than at the call site so the two callers cannot drift: the initial
    # decision already read `private`, where this is a no-op (review of PR #719).
    benchmark = benchmark.model_copy(update={"visibility": "private"})
    # INVARIANT: `entries` is the public RANKING, and a private board has none — so it is empty for
    # everyone, including a participant. Their own rows are a different concept and go to
    # `my_submissions`, which is why nothing here has a rank to suppress.
    #
    # Sourced from list_owned_entries and NOT from leaderboard(): the ranking query collapses to
    # best-per-spec and is bounded by `top`, so it would silently drop a participant's earlier
    # submission to the same spec — the invisible-submission failure this ticket exists to avoid,
    # one level down (found in review).
    mine = (
        []
        if identity is None
        else await _score_store(request).list_owned_entries(
            benchmark_id=benchmark.id, owner=identity
        )
    )
    return LeaderboardResponse(
        benchmark=benchmark,
        entries=[],
        my_submissions=mine,
        baselines=baselines,
        scoped_to_caller=True,
    )


@router.get("/leaderboard/{benchmark_id}", response_model=LeaderboardResponse, tags=["leaderboard"])
async def get_leaderboard(
    benchmark_id: str,
    request: Request,
    response: Response,
    identity: ReadIdentity,
    top: Annotated[
        int,
        Query(
            ge=1,
            description="Maximum entries to return. Values above 200 are clamped.",
        ),
    ] = 50,
    revision: RevisionParam = None,
) -> LeaderboardResponse:
    """Return the best-per-spec leaderboard for a registered benchmark.

    The response shape is stable for portal clients. Unknown benchmarks return 404,
    and requests above the public maximum are silently clamped to 200 entries.
    """
    benchmark = await _get_benchmark_or_404(benchmark_id)
    is_private = benchmark.visibility == "private"
    # Baselines stay visible on a private board: imported LMArena / Artificial Analysis
    # single-model numbers are public third-party data, not participant submissions, and a
    # participant needs the line to beat.
    baselines = await _baseline_store(request).list_baselines(benchmark_id)

    if is_private:
        return await _private_leaderboard(request, response, benchmark, identity, baselines)

    # INVARIANT: every await that touches participant data happens BEFORE the
    # `turned_private` re-check below. An earlier revision of this route fetched the frontier
    # in a SECOND query placed after the guard; a flip landing during that query published the
    # whole private board — reproduced, two participants' rows leaked (self-review, 2026-08-30).
    # `turned_private` must stay the last await before the response, which its own docstring
    # states: "the decision is re-checked against fresh state before anything unscoped leaves."
    #
    # INVARIANT: the frontier is computed over the WHOLE board, never over the truncated page.
    # `leaderboard()` orders by score alone and then applies `top`, so a row past the cutoff
    # can tie the boundary score at a lower cost and dominate a visible row — the mark would
    # then depend on `top`, which is not a property a claim about money may have (review of
    # PR #778). The complete-board read is a minimal projection; the page itself remains
    # bounded so client-controlled recipes and display metadata are never materialised en masse.
    store = _score_store(request)
    # The page and the frontier it is marked against come from ONE snapshot, so a submission
    # landing between the two reads cannot mark a row against a board it is not on.
    async with store.read_snapshot() as snapshot:
        # INVARIANT (review round 3): the revision and case count are re-read INSIDE the
        # snapshot. The pre-snapshot read decides visibility only; filtering with it let a
        # re-registration in between serve new-revision rows under the old revision's filter.
        # OME-1708: a requested past revision is scoped to its own Case count, from this snapshot.
        benchmark = await _get_benchmark_or_404(benchmark_id, connection=snapshot)
        revision, case_count, pinned = await _selected_scope(
            (benchmark.revision, benchmark.case_count), benchmark_id, revision, snapshot
        )
        # The same read decides `pinned` and builds the query's revision filter, so the gate and
        # the filter can never disagree within one request.
        rows = await store.leaderboard(
            benchmark_id=benchmark_id,
            top_n=min(top, MAX_LEADERBOARD_TOP),
            registered_revision=revision,
            registered_case_count=case_count,
            connection=snapshot,
        )
        frontier_inputs = (
            await store.leaderboard_pareto_inputs(
                benchmark_id,
                registered_revision=revision,
                registered_case_count=case_count,
                connection=snapshot,
            )
            if pinned
            else []
        )
        # The page's open/closed verdicts, bounded by the page (at most MAX_LEADERBOARD_TOP rows)
        # and read from the same snapshot as the rows they describe.
        members = await store.frontier_member_models(
            [row.source_id for row in rows], connection=snapshot
        )
        # OME-1596: the page's pinned caches, bounded by the page and read in the same snapshot.
        pinned_caches = await store.pinned_caches_for_score_ids(
            [row.source_id for row in rows], connection=snapshot
        )
        # OME-1852: the page's composition verdicts, bounded by the page and read in the same
        # snapshot as the rows they describe.
        candidate_kinds = await store.candidate_kinds_for_score_ids(
            [row.source_id for row in rows], connection=snapshot
        )
    # The response describes the revision its rows were filtered by.
    if benchmark.overview is not None and revision != benchmark.revision:
        # The overview and its fallback paragraph describe the registered grader.
        # Neither is a historical record of how this cohort was scored.
        benchmark = benchmark.model_copy(update={"overview": None, "description": None})
    benchmark = benchmark.model_copy(update={"revision": revision, "case_count": case_count})
    if await turned_private(benchmark_id):
        # The board went private while the ranking query ran. Answer it correctly rather than
        # erroring — a read can, where a write cannot.
        return await _private_leaderboard(request, response, benchmark, identity, baselines)

    # INVARIANT (D12, owner 2026-08-31): fail closed on a board with no REGISTERED revision.
    # `benchmark_revision` is free-form client input (`_resolve_benchmark_revision`), and the
    # ranking query filters on revision ONLY when the benchmark declares one. Without that
    # filter a submitter can send a unique revision, land in a cohort of one, and be marked
    # "best score for cost" unconditionally. A board that cannot say which revision it is about
    # makes no best-value claim at all.
    #
    # WHY here and not inside compute_pareto_frontier: that function is pure over rows and
    # cannot see the benchmark. The route already holds `benchmark.revision`, so the gate costs
    # nothing here and leaves the function honest for any caller with legitimately mixed
    # revisions.
    frontier_ids = compute_pareto_frontier_ids(frontier_inputs) if pinned else frozenset()
    # WHY `classify_members`: the card's own classifier, which logs the page's unknown routes as
    # ONE warning. `classify_entry` alone is silent.
    verdicts = classify_members(members)
    hybrid_ids = {
        source_id
        for source_id, member in members.items()
        if is_hybrid_entry(member.models, member.openness_override)
    }

    return LeaderboardResponse(
        benchmark=benchmark,
        entries=[
            _ranked_entry(
                index,
                row,
                # The display and frontier projections are separate bounded/narrow reads. An
                # exact stored-row identity prevents a concurrent replacement for this spec
                # from transferring its mark onto the older row rendered here.
                on_pareto_frontier=row.source_id in frontier_ids,
                # A row the verdict read did not return (deleted between the reads) is
                # unidentified, never guessed, exactly as the card treats it.
                openness=verdicts.get(row.source_id, ("unidentified", ()))[0],
                is_hybrid=row.source_id in hybrid_ids,
                pinned_cache=pinned_caches.get(row.source_id),
                models=members[row.source_id].models if row.source_id in members else None,
                # Same "deleted between the reads" fallback as `openness` above: absent reads as
                # unknown, never guessed into either shape.
                candidate_kind=candidate_kinds.get(row.source_id, "unknown"),
            )
            for index, row in enumerate(rows, start=1)
        ],
        my_submissions=[],
        baselines=baselines,
        scoped_to_caller=False,
    )


# WHY: ASGI decodes %2F before path matching. A query parameter accepts slash
# names without overlapping the separate external-results/{id}/history route.
@router.get(
    "/leaderboard/{benchmark_id}/history",
    response_model=HistoryResponse,
    tags=["leaderboard"],
)
@router.get(
    "/leaderboard/{benchmark_id}/{spec_id}/history",
    response_model=HistoryResponse,
    tags=["leaderboard"],
)
async def get_spec_history(
    benchmark_id: str,
    spec_id: str,
    request: Request,
    response: Response,
    identity: ReadIdentity,
    limit: Annotated[
        int,
        Query(
            ge=1,
            description="Maximum submissions to return. Values above 100 are clamped.",
        ),
    ] = 20,
) -> HistoryResponse:
    """Return newest-first submissions for a spec under a registered benchmark.

    The response shape is stable for portal clients. Unknown benchmarks return 404,
    while unknown specs under known benchmarks return an empty submissions list.
    Requests above the public maximum are silently clamped to 100 submissions.
    """
    benchmark = await _get_benchmark_or_404(benchmark_id)
    is_private = benchmark.visibility == "private"
    if is_private:
        response.headers.update(PRIVATE_CACHE_HEADERS)
    if is_private and identity is None:
        raise HTTPException(
            status_code=404, detail=HISTORY_NOT_FOUND_DETAIL, headers=PRIVATE_CACHE_HEADERS
        )

    submissions = await _score_store(request).list_for_spec(
        benchmark_id=benchmark_id,
        spec_id=spec_id,
        limit=min(limit, MAX_HISTORY_LIMIT),
        owner=identity if is_private else None,
    )
    if is_private and not submissions:
        # INVARIANT: 404, not 403, and the SAME 404 a nonexistent spec gets. A 403 would confirm
        # the spec exists; a 200-with-empty-list (what a PUBLIC board returns for an unknown spec)
        # would make "someone else's" distinguishable from "no such spec". Either one lets a
        # caller enumerate other participants' spec ids, which are guessable model names.
        raise HTTPException(
            status_code=404, detail=HISTORY_NOT_FOUND_DETAIL, headers=PRIVATE_CACHE_HEADERS
        )

    if not is_private and await turned_private(benchmark_id):
        # These rows were fetched unscoped. The board is private now, so they are not ours to
        # return — and the private branch answers exactly this with a 404.
        raise HTTPException(
            status_code=404, detail=HISTORY_NOT_FOUND_DETAIL, headers=PRIVATE_CACHE_HEADERS
        )

    return HistoryResponse(
        spec_id=spec_id,
        benchmark_id=benchmark_id,
        submissions=[_history_submission(score) for score in submissions],
    )


@router.get(
    "/leaderboard/{benchmark_id}/frontier",
    response_model=FrontierResponse,
    tags=["leaderboard"],
)
async def get_frontier(
    benchmark_id: str, request: Request, revision: RevisionParam = None
) -> FrontierResponse:
    """How much of `benchmark_id`'s cost/score Pareto frontier is open (OME-1145).

    Of the entries the ranked table marks as best score for the money, how many declare only
    models with downloadable weights (OME-1179 D1, Q1), plus that share over time. Unknown
    benchmarks return 404; private boards return 404 (OME-894).

    INVARIANT (D-L): the SAME frontier as `get_leaderboard`'s marks, from the same store reads
    and the same D12 `pinned` gate, so the card cannot contradict the table on the same page.
    """
    benchmark = await _get_benchmark_or_404(benchmark_id)
    if benchmark.visibility == "private":
        # An aggregate over every participant by definition. It publishes the frontier and when
        # it changed, which is most of what a private challenge hides — so it is unavailable to
        # participants too, not merely scoped.
        raise HTTPException(
            status_code=404,
            detail=FRONTIER_NOT_AVAILABLE_DETAIL,
            headers=PRIVATE_CACHE_HEADERS,
        )
    store = _score_store(request)
    current = []
    replay = FrontierReplay(())
    members = {}
    # One snapshot for every read (review round 1): the summary and the trend must describe the
    # same board, and the models must belong to the rows that were read.
    async with store.read_snapshot() as snapshot:
        # INVARIANT (review round 3): the revision and case count come from this snapshot too, so
        # the filter and the rows it filters never straddle a re-registration.
        registered = await store.benchmark_scope(benchmark_id, connection=snapshot)
        revision, case_count, pinned = await _selected_scope(
            registered, benchmark_id, revision, snapshot
        )
        # INVARIANT (D12): a board with no registered revision makes no frontier claim, here or in
        # the table. The same read decides the gate and builds the revision filter.
        if pinned and revision is not None:
            current = await store.leaderboard_pareto_inputs(
                benchmark_id,
                registered_revision=revision,
                registered_case_count=case_count,
                connection=snapshot,
            )
            history = await store.frontier_history_inputs(
                benchmark_id,
                registered_revision=revision,
                registered_case_count=case_count,
                connection=snapshot,
            )
            # Built once and shared by the member ids and the trend (review round 1).
            replay = replay_frontier(history)
            members = await store.frontier_member_models(
                sorted(frontier_member_ids(current, replay, pinned=pinned)),
                connection=snapshot,
            )
    # INVARIANT (OME-894): every read of participant data happens BEFORE this re-check, and it is
    # the last await before the response.
    if await turned_private(benchmark_id):
        raise HTTPException(
            status_code=404,
            detail=FRONTIER_NOT_AVAILABLE_DETAIL,
            headers=PRIVATE_CACHE_HEADERS,
        )
    result = compute_frontier_openness(current, replay, members, pinned=pinned)
    return FrontierResponse(benchmark_id=benchmark_id, **result.model_dump())
