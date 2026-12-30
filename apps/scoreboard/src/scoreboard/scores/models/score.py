from __future__ import annotations

import uuid

from tortoise import fields

from .base import BaseScoreboardModel


class BaseScore(BaseScoreboardModel):
    class Meta:
        abstract = True

    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    version = fields.IntField(default=1)
    spec_id = fields.CharField(max_length=255, db_index=True)
    url4_expression = fields.TextField()
    submitted_by = fields.CharField(max_length=255, null=True)
    # FEATURE: OME-1051 — credit is separate from ownership. NULL means the client did not
    # specify authors, so read DTOs derive [submitted_by] for backwards compatibility; an
    # explicit JSON list is the exact credit line and is never auto-expanded.
    authors = fields.JSONField(null=True)
    # FEATURE: OME-1181 — the candidate's DECLARED model routes, e.g.
    # ["openrouter/deepseek/deepseek-v4-pro", "openrouter/qwen/qwen3.6-plus"].
    #
    # WHY this exists when `ran_with_providers` already does: the Client truncates each route
    # to its first path segment, so a fusion of deepseek, kimi and qwen arrives as
    # ["openrouter"] and classifies closed. The provider says who carried the request; this
    # says what ran (OME-1145).
    #
    # WHY nullable and not backfilled: every existing row predates the Client that sends these
    # (OME-1180), and the routes cannot be recovered from `ran_with_providers` — the truncation
    # is lossy. NULL means "not declared", and such a row is excluded from the openness
    # statistic's numerator AND denominator rather than counted as closed.
    #
    # AIDEV-NOTE: declared, not observed. These are the routes the recipe composes
    # (`CandidateResult.models`), not the provider responses the run actually selected. A
    # fallback model that never fired still appears here, which is correct for a statistic
    # about what a system is made of.
    models = fields.JSONField(null=True)
    submitted_at = fields.DatetimeField(auto_now_add=True)
    # FEATURE: OME-1145 — when a same-owner replay last filled a field the frontier reads (cost,
    # models, providers). The open-share trend places a row at the LATER of this and
    # `submitted_at`, so a Sep 5 enrichment is never replayed onto Sep 1's point.
    #
    # INVARIANT: NULL means "never enriched since this column existed", and the row enters the
    # trend at `submitted_at`. Deliberately not backfilled: no earlier enrichment time survives.
    # Only `_apply_replay_updates` writes it; authors and metadata do not move it.
    enriched_at = fields.DatetimeField(null=True)
    # FEATURE: OME-1728 — owner withdrawal and the run's variant note.
    withdrawn_at = fields.DatetimeField(null=True)
    variant_note = fields.CharField(max_length=160, null=True)
    # FEATURE: OME-1307 — a link to the paper behind this result, stored exactly as sent.
    #
    # INVARIANT: display-only, like `authors`. It is not in `_content_hash` and not in
    # `_ENRICHING_FIELDS`, so a change never splits dedup and never dates the frontier.
    # NULL means "no paper". The scoreboard does not check that the link is real.
    paper_url = fields.TextField(null=True)
    # FEATURE: OME-1596 — open metadata about the authors and the paper, edited like `authors`.
    # `authors_metadata` is keyed by an author's email as it appears in `authors`:
    # {"ana@uni.edu": {"full_name": "Ana Silva", "institution": "MIT"}}. `paper_metadata` holds
    # every paper key EXCEPT `url`, which lives in `paper_url` above (one column, one validator,
    # one edit-log pair); a read puts it back into the object.
    #
    # INVARIANT: display-only, like `authors` and `paper_url`: not in `_content_hash`, not in
    # `_ENRICHING_FIELDS`. NULL means "never sent", which a read excludes, so the private export's
    # bytes do not change for a row without metadata. Stored with full email keys; the public
    # serializer masks them (`scores/schemas.py`).
    authors_metadata = fields.JSONField(null=True)
    paper_metadata = fields.JSONField(null=True)
    # FEATURE: OME-1307 — when `authors` or `paper_url` last changed after creation (a PATCH or a
    # same-owner resubmit). NULL means "never edited". Only a change sets it; a request that
    # changes nothing leaves it alone.
    metadata_updated_at = fields.DatetimeField(null=True)
    # FEATURE: OME-1307 — which frozen copy holds this run, and whether it holds every call of it.
    # The copy id (a UUID string, lower-case canonical form) names the AI Gateway frozen copy the
    # run was captured into; no request or response is stored here.
    #
    # INVARIANT: `frozen_copy_id` is set only when `capture_status` is set (the request validator),
    # and the two are FILL-ONLY and move TOGETHER on a same-owner resubmit: they describe ONE
    # execution.
    # NULL `capture_status` means "unknown" (a row that predates the field), never "partial". A
    # row may hold a status and no copy id (a run that failed to open its copy).
    # None of the three is in `_content_hash` or `_ENRICHING_FIELDS`.
    frozen_copy_id = fields.CharField(max_length=36, null=True)
    capture_status = fields.CharField(max_length=16, null=True)
    # INVARIANT: a replay must send the same seed or its requests differ. `0` is a real seed, so
    # "unfilled" is NULL, never falsy.
    answer_seed = fields.IntField(null=True)
    # FEATURE: OME-1307 / Q29 — the SDK's case digest: sha256 hex (64 lower-case characters) over
    # the graded cases of the run. The board stores it and compares it on a reproduction; it never
    # computes it.
    #
    # INVARIANT: set only when `capture_status` is set (the request validator), and FILL-ONLY with
    # the copy id and the status on a same-owner resubmit: it describes the same execution.
    # AIDEV-NOTE: absent from `_content_hash` and `_ENRICHING_FIELDS`, like the copy id.
    case_digest = fields.CharField(max_length=64, null=True)
    score = fields.FloatField()  # the exact primary score the Engine Benchmark produced
    total_questions = fields.IntField()
    correct_questions = fields.IntField(null=True)
    # FEATURE: how many of `total_questions` Cases got a grade; the rest failed (the Candidate
    # call errored or timed out, or the judge gave no readable verdict).
    #
    # INVARIANT: NULL is "not reported", never 0 and never `total_questions`. Stored by the first
    # submission of a row only.
    # AIDEV-NOTE: absent from `_content_hash` and `_REPLAY_FIELDS`, like `correct_questions`.
    graded_questions = fields.IntField(null=True)
    ran_with_providers = fields.JSONField()
    ran_at_local = fields.DatetimeField(null=True)
    client_name = fields.CharField(max_length=128, null=True)
    client_version = fields.CharField(max_length=64, null=True)
    client_platform = fields.CharField(max_length=32, null=True)
    # WHY True: a TEMPORARY placeholder, not a verification claim.
    #
    # Nothing re-runs submissions yet (OME-414 is unstarted and unstaffed), so with
    # default=False every row on the board read "unverified" permanently. Nothing
    # attests execution provenance either: the SDK takes independent engine_url and
    # scoreboard_url, and the chart ships authMode: disabled, so a submission is an
    # unattested client payload. This field therefore asserts nothing today.
    #
    # INVARIANT: the public portal must not claim more than this. index.html and
    # benchmark.html say the top row is the best *submitted* result and never call any row
    # verified or reproduced. They previously said "Verified means OpenMined independently
    # reproduced the run", which this default would have turned into a false claim on every
    # row. Change the default and that copy together, or the board lies.
    #
    # AIDEV-NOTE (OME-874): the mockup's note claimed the board filters to reproduced rows by
    # default and offered a toggle for the rest. Both describe machinery that does not exist —
    # the query never filters on this field — so the two sentences were removed and the third
    # kept with one word changed ("verified" -> "submitted"). The copy and the pool filter are
    # one change, not two: restore that wording only alongside OME-771.
    verified_by_screamingface = fields.BooleanField(default=True)
    # INVARIANT: the Engine benchmark revision this score was produced against. The
    # leaderboard partitions ranking on (spec_id, benchmark_revision) so results measured
    # against different dataset/protocol revisions never rank against each other (OME-775).
    # WHY nullable + indexed: OME-322's imported LMArena baselines never ran at any revision
    # and every row predating this change has none, so no backfill is possible; indexed
    # because it is a ranking partition key.
    # AIDEV-NOTE: the Client sends this inside the free-form `metadata` dict today; the store
    # promotes it via _resolve_benchmark_revision. Read that before changing the wire shape.
    benchmark_revision = fields.CharField(max_length=64, null=True, db_index=True)
    metadata = fields.JSONField(null=True)
    # WHY Decimal and not Float: this is money. Binary floating point cannot
    # represent it exactly, and a leaderboard that publishes a dollar figure
    # should not accumulate representation error in it. `score` above stays a
    # FloatField deliberately — a benchmark score is not currency.
    #
    # WHY these bounds: both ends of the real range have to fit. A cache-served
    # smoke run costs fractions of a cent (0.000123 is representable here), and a
    # full DRACO rerun was quoted at $3-4k, so 6 decimal places under 12 digits
    # covers 0.000001 through 999,999.999999.
    #
    # INVARIANT: NULL means "no cost was reported", which is NOT the same as 0.
    # A fully cache-served run genuinely costing nothing is a legitimate 0 (see
    # OME-767's zero-cost goal). OME-770's Pareto frontier would rank an
    # unknown-cost row as the cheapest entry if these two were ever conflated, so
    # readers and renderers must keep them distinct.
    #
    # AIDEV-NOTE: deliberately NOT part of content_hash. That hash is recipe
    # identity; cost is a property of one execution of a recipe, and two runs of
    # the same recipe can cost different amounts while still being the same
    # submission for dedup purposes (OME-391). The accepted consequence is that a
    # recipe already submitted without a cost cannot later gain one — the
    # resubmission dedups to the existing row.
    run_cost_usd = fields.DecimalField(max_digits=12, decimal_places=6, null=True)
    # FEATURE: OME-822 / OME-1251 D1 — why `run_cost_usd` is absent, when it is.
    #
    # INVARIANT: STORED, not derived at submit time. `ranking_notice` is built in
    # `_submission_response` via `model_copy` and never persisted; a revision mismatch survives
    # that because it is recomputable on read, by comparing the stored revision against the
    # registered one. Unpriced-ness is NOT recomputable — once the amount is null, nothing
    # distinguishes "the client said it could not be priced" from "this row predates the field".
    # That distinction is what keeps the Pareto frontier honest, so it lives in a column.
    #
    # NULL means the row predates OME-822 (an imported baseline, or an older submission), which
    # is a different fact from the stored value "unavailable".
    run_cost_status = fields.CharField(max_length=16, null=True)
    # FEATURE: OME-1325 / OME-1251 D5 — what this run's cache hits would have cost.
    #
    # WHY it is stored beside the spend rather than folded into it: `run_cost_usd` is what the
    # run SPENT, and a cache hit costs nothing upstream, so a cached run spends ~0 while costing
    # real money to reproduce. The reproduction cost is `run_cost_usd + cache_saved_cost_usd`,
    # DERIVED at the point of use and never stored pre-summed. Summing on the way in would
    # destroy the submitter's real bill and leave a figure that cannot be recomputed when the
    # gateway's pricing coverage improves (OME-1287).
    #
    # INVARIANT: this is the PROVIDER-AUTHORED total only. The `archive_matched` total is its own
    # column below: url4 keeps the two provenances apart, and so does the board.
    #
    # INVARIANT: NULL means "not reported", which is NOT the same as 0 — the same rule
    # `run_cost_usd` carries above. A run that genuinely saved nothing is a legitimate 0.
    #
    # Ranked on since OME-1382: `scores/reproduction_cost.py` adds it to the spend for a
    # `complete` row.
    cache_saved_cost_usd = fields.DecimalField(max_digits=12, decimal_places=6, null=True)
    # FEATURE: OME-1382 / OME-1251 D7 (owner, 2026-10-02, reverses D3) — what this run's cache hits
    # would have cost, priced from the ARCHIVE: a measured amount from another call of the same
    # model and kind, rather than one the provider authored for this call.
    #
    # WHY a column of its own rather than folded into `cache_saved_cost_usd`: D7 publishes it as
    # part of the cost, but the owner kept room to label it later (for example "of which
    # estimated"). That needs the provenance on the row; a merged total would lose it for good.
    #
    # INVARIANT: NULL means "no archive-priced hit reported", NOT 0, as for the reported saving.
    cache_saved_cost_archive_usd = fields.DecimalField(max_digits=12, decimal_places=6, null=True)
    # FEATURE: OME-1442 — unpublished old-SDK claims. Never project these into ScoreSchema:
    # private exports authorize purges by their existing bytes; claims are operator-only.
    claimed_run_cost_usd = fields.DecimalField(max_digits=12, decimal_places=6, null=True)
    claimed_cache_saved_cost_usd = fields.DecimalField(max_digits=12, decimal_places=6, null=True)
    claimed_cache_saved_cost_archive_usd = fields.DecimalField(
        max_digits=12, decimal_places=6, null=True
    )
    # INVARIANT: sha256 hex over the submission's recipe identity (benchmark, spec,
    # url4 expression, result numbers, provider order) — NOT submitted_by or client
    # metadata. Unique so the DB itself rejects a duplicate recipe, independent of
    # any client-supplied Idempotency-Key (OME-391 / C28). Nullable so this column
    # can be added to a table with pre-existing rows without a backfill migration —
    # multiple NULLs don't violate a unique constraint, and every row created from
    # here on always gets one (the store always computes it on submit).
    content_hash = fields.CharField(max_length=64, unique=True, null=True)
    # FEATURE: OME-1728 — a withdrawal moves `content_hash` here, so the recipe identity is free
    # for another submitter while the owner's retry can still be refused. Set only on withdrawn
    # rows. WHY not recompute it: the hash reads the wire providers, the row stores derived ones.
    released_content_hash = fields.CharField(max_length=64, null=True, db_index=True)
    # FEATURE: OME-323 — manual open/closed correction, operator-only (never set via
    # the public submission API). `null` defers to the classification registry
    # (scoreboard.classification.openness); an explicit "open"/"closed" wins outright
    # over whatever the registry would have said, without a code deploy.
    openness_override = fields.CharField(max_length=8, null=True)


class Score(BaseScore):
    class Meta:
        table = "scores"
        # INVARIANT (OME-1596): one frozen copy names at most one score, so the pinned cache lookup
        # answers with exactly one row and two concurrent claims cannot both win. NULL may repeat.
        # WHY `unique_together` and not `unique=True` on the field: the migration then adds an
        # index (SQLite) or a constraint (PostgreSQL). Altering the field instead makes Tortoise
        # REBUILD `scores` on SQLite, which drops it under the tables whose foreign keys point here.
        # INVARIANT (OME-1909): one source score has at most one re-grade PER REVISION. The second
        # request for the same source at the same revision trips this index; the route maps the
        # clash to 409 `already_regraded` instead of pre-reading, so two concurrent re-grades
        # cannot both win. NULL may repeat.
        # WHY the revision in the key: a re-grade row has no pinned cache of its own, so after the
        # next grading change only the ROOT source can be replayed again; it must be re-gradable
        # once under each later revision, or every re-graded entry is stranded.
        # WHY a constraint and not `unique=True`: the same SQLite rebuild hazard as above.
        unique_together = (("frozen_copy_id",), ("regraded_from", "benchmark_revision"))
        indexes = (
            ("benchmark_id", "score"),
            ("benchmark_id", "spec_id", "submitted_at"),
        )

    benchmark = fields.ForeignKeyField(
        "models.Benchmark",
        related_name="scores",
        on_delete=fields.OnDelete.RESTRICT,
    )
    # FEATURE: OME-1909 — a re-grade moves an old entry onto a Benchmark's bumped revision by
    # replaying its pinned cache. The new row names the score it was re-graded from; the source
    # row itself is never changed, it simply stops ranking once the board's revision moves on.
    #
    # WHY SET_NULL and not RESTRICT or CASCADE: deleting a source (the delete CLI, a purge) must
    # not be blocked by its re-grade, and must not silently take the re-graded entry with it. The
    # re-grade keeps standing as an entry of its own; only the link is lost.
    # WHY `related_name=False`: nothing reads the reverse side, and it would add an attribute to
    # every score.
    regraded_from = fields.ForeignKeyField(
        "models.Score",
        related_name=False,
        null=True,
        on_delete=fields.OnDelete.SET_NULL,
    )
    # FEATURE: OME-1909 — the verified identity of the team member who re-graded the row. Credit
    # (`submitted_by`, `authors`) stays the source's; this records who did the work.
    # INVARIANT: an email, so it is on NO read schema; it is stored for the board's own audit.
    regraded_by = fields.CharField(max_length=255, null=True)
