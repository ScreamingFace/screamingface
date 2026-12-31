from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, NamedTuple, cast
from uuid import UUID

from pypika_tortoise.analytics import RowNumber
from pypika_tortoise.enums import Order
from pypika_tortoise.functions import Count as SQLCount
from pypika_tortoise.queries import Query, QueryBuilder
from pypika_tortoise.terms import ValueWrapper
from tortoise import BaseDBAsyncClient, Tortoise
from tortoise.exceptions import FieldError, IntegrityError
from tortoise.expressions import Q
from tortoise.functions import Count, Max
from tortoise.query_api import execute_pypika
from tortoise.queryset import QuerySet
from tortoise.transactions import in_transaction

from scoreboard.classification.candidate_kind import CandidateKindVerdict, classify_candidate_kind
from scoreboard.classification.openness import Openness
from scoreboard.db import DEFAULT_CONNECTION

from .cost_claims import (
    CLAIM_FIELDS,
    MONEY_FIELDS,
    claim_rows,
    regrade_cost,
    replay_cost,
    stored_client_version,
    submission_cost,
)
from .credit_metadata import (
    MetadataProblem,
    keep_matching_authors,
    paper_metadata_problems,
    split_paper_metadata,
    unmatched_author_keys,
)
from .frontier import FrontierMember, HistoryRow
from .models import (
    Benchmark,
    FrontierState,
    IdempotencyKey,
    Score,
    ScoreMetadataEvent,
    ScoreReproduction,
)
from .pareto import ParetoEntry
from .reproduction_cost import reproduction_cost
from .revisions import record_revision
from .schemas import (
    COST_CEILING,
    COST_QUANTUM,
    SATURATION_VERDICTS,
    BenchmarkSchema,
    CaptureStatus,
    LeaderboardEntry,
    LeaderboardStoreEntry,
    OverviewSchema,
    ProvenanceSchema,
    ReproductionSchema,
    ReproductionSubmission,
    RunCostStatus,
    ScoreMetadataEventSchema,
    ScoreSchema,
    ScoreSubmission,
    SpecHistoryRow,
    StaffScoreExport,
    Visibility,
)

# INVARIANT: columns the raw leaderboard projection must convert itself. The
# projection bypasses the ORM, so nothing else will do it.
_RAW_ROW_FIELDS = (
    "ran_with_providers",
    "authors",
    # FEATURE: OME-2015 — another JSONField read through the raw pypika projection; needs the
    # same to_python_value decode as `authors` (the driver otherwise hands back a JSON string).
    "authors_metadata",
    "run_cost_usd",
    "cache_saved_cost_usd",
    "cache_saved_cost_archive_usd",
    "prior_cost",
    "prior_had_models",
)
# Columns whose DTO type admits None, so an unreadable value can degrade in place.
# Anything not listed here forces the row to be dropped instead — see _to_python_rows.
_NULLABLE_RAW_FIELDS = frozenset(
    {
        "authors",
        "authors_metadata",
        "run_cost_usd",
        "cache_saved_cost_usd",
        "cache_saved_cost_archive_usd",
        "prior_cost",
        "prior_had_models",
    }
)
# The two savings `reproduction_cost` adds to a `complete` spend (OME-1382, D7).
_SAVING_RAW_FIELDS = frozenset({"cache_saved_cost_usd", "cache_saved_cost_archive_usd"})


class _UnreadableSaving:
    """Marks a saving that is stored but cannot be decoded (OME-1487).

    WHY a sentinel and not None: for a saving, None means "no saving" and adds nothing, so an
    unreadable one degraded to None served a `complete` row at its bare spend. The marker keeps
    "present but unreadable" structurally apart from "absent" until `_serve_reproduction_cost`.
    """


_UNREADABLE_SAVING = _UnreadableSaving()

logger = logging.getLogger(__name__)

IDEMPOTENCY_TTL = timedelta(hours=24)

# INVARIANT: the id set handed to `models_for_score_ids` is as large as the board, because the
# Pareto frontier is neither small nor bounded — every best-per-spec point can be non-dominated
# and spec ids are client-controlled. A single `WHERE id IN (...)` would eventually exceed the
# driver's bind-parameter limit (SQLite's default is 999), at a board size no test reproduces.
_MODELS_READ_CHUNK = 500


async def _chunked_values(
    score_ids: Sequence[str], *fields: str, connection: BaseDBAsyncClient | None = None
) -> list[dict[str, Any]]:
    """`Score.values(*fields)` for ``score_ids``, read in bounded chunks (see the note above)."""
    rows: list[dict[str, Any]] = []
    for start in range(0, len(score_ids), _MODELS_READ_CHUNK):
        chunk = list(score_ids[start : start + _MODELS_READ_CHUNK])
        rows.extend(await Score.filter(id__in=chunk).using_db(connection).values(*fields))
    return rows


def _serve_reproduction_cost(row: dict[str, Any]) -> Decimal | None:
    """Replace a raw row's stored spend with what reproducing it costs, in place (OME-1382).

    Pops the three columns only the rule reads, so the row still matches its read DTO, which has no
    status or saving field. Returns the served cost for callers that build the DTO themselves.
    """
    status = cast("RunCostStatus | None", row.pop("run_cost_status"))
    saving = row.pop("cache_saved_cost_usd")
    archive_saving = row.pop("cache_saved_cost_archive_usd")
    # INVARIANT (OME-1487): a saving that is stored but unreadable makes the cost unknown, so the
    # row leaves the frontier like any other unpriced row. It must never read as "no saving".
    if saving is _UNREADABLE_SAVING or archive_saving is _UNREADABLE_SAVING:
        served: Decimal | None = None
    else:
        served = reproduction_cost(
            cast("Decimal | None", row["run_cost_usd"]),
            status,
            cast("Decimal | None", saving),
            cast("Decimal | None", archive_saving),
        )
    row["run_cost_usd"] = served
    return served


class _Unset:
    """Distinguish an omitted update field from an explicit database NULL."""


_UNSET = _Unset()


def benchmark_to_schema(model: Benchmark) -> BenchmarkSchema:
    """The ONE Benchmark -> DTO mapping.

    WHY public: `routes/leaderboard.py` used to carry a second hand-written copy of this
    projection. Adding `focus` (OME-874) broke that copy and not this one — the same
    semantic-conflict shape that took main red in OME-852. One mapper, one place to update.
    """
    return BenchmarkSchema(
        id=model.id,
        display_name=model.display_name,
        description=model.description,
        focus=model.focus,
        dataset_url=model.dataset_url,
        revision=model.revision,
        case_count=model.case_count,
        # OME-1455: key by key, never whole-block — a stored key this build cannot read costs
        # that key, not the row, and this mapper runs over every row of the listing.
        provenance=(
            ProvenanceSchema.from_stored(model.provenance)
            if isinstance(model.provenance, dict)
            else None
        ),
        saturation=model.saturation,
        # OME-2159: part by part, like `provenance` — a stored part this build cannot read
        # costs that part (or the block), never the row.
        overview=(
            OverviewSchema.from_stored(model.overview) if isinstance(model.overview, dict) else None
        ),
        # A pre-migration row can carry NULL; it was world-readable before the column existed,
        # so it reads as public. The column stays nullable so 0008 need not rebuild the table.
        visibility=cast(Visibility, model.visibility or "public"),
        created_at=model.created_at,
    )


def _score_to_schema(model: Score) -> ScoreSchema:
    return ScoreSchema(
        id=model.id,
        version=model.version,
        benchmark_id=cast(str, getattr(model, "benchmark_id")),
        benchmark_revision=model.benchmark_revision,
        spec_id=model.spec_id,
        url4_expression=model.url4_expression,
        submitted_by=model.submitted_by,
        authors=_resolved_authors(model.authors, model.submitted_by),
        variant_note=model.variant_note,
        paper_url=model.paper_url,
        metadata_updated_at=model.metadata_updated_at,
        authors_metadata=model.authors_metadata,
        paper_metadata=model.paper_metadata,
        # INVARIANT: no fallback, unlike `authors` above. A NULL here means the routes were
        # never declared, and deriving them from `ran_with_providers` is impossible — the
        # Client's truncation is lossy. Inventing a value would turn "we do not know" into a
        # confident claim about what a submission is made of.
        models=model.models,
        submitted_at=model.submitted_at,
        score=model.score,
        total_questions=model.total_questions,
        correct_questions=model.correct_questions,
        graded_questions=model.graded_questions,
        ran_with_providers=model.ran_with_providers,
        ran_at_local=model.ran_at_local,
        client_name=model.client_name,
        client_version=model.client_version,
        client_platform=model.client_platform,
        verified_by_screamingface=model.verified_by_screamingface,
        metadata=model.metadata,
        # WHY: tortoise-orm >=1.1.8 types CharField as `str | None`, which no longer
        # satisfies the schema's `Openness | None`. The DB column is a bare CharField, so
        # the narrowing is ours to assert; Pydantic still rejects a junk value on
        # construction, which is what actually enforces the invariant at runtime.
        openness_override=cast(Openness | None, model.openness_override),
        run_cost_usd=model.run_cost_usd,
        # Same CharField narrowing as `openness_override` above. Null means the row predates
        # OME-822, which is a different fact from the stored value "unavailable".
        run_cost_status=cast("RunCostStatus | None", model.run_cost_status),
        # INVARIANT (OME-1325): every public cost field is projected. This is the ONLY path
        # from a row to a receipt, a list, or the private export — the first version omitted
        # this field, so it was stored and never left the database, and a purge-certifying
        # export would have omitted data the purge deletes (review of PR #1055, P1).
        # OME-1442: private claim columns are intentionally excluded, including from exports.
        cache_saved_cost_usd=model.cache_saved_cost_usd,
        cache_saved_cost_archive_usd=model.cache_saved_cost_archive_usd,
        # FEATURE: OME-1307 — same CharField narrowing as `run_cost_status`. Null `capture_status`
        # means "unknown" (a row that predates the field), not `partial`.
        frozen_copy_id=model.frozen_copy_id,
        capture_status=cast("CaptureStatus | None", model.capture_status),
        answer_seed=model.answer_seed,
        case_digest=model.case_digest,
        # FEATURE: OME-1909 — the re-grade link. `regraded_by` stays off every DTO (an email).
        regraded_from=cast("UUID | None", getattr(model, "regraded_from_id")),
    )


def _staff_export_score(model: Score) -> StaffScoreExport:
    return StaffScoreExport(**dict(_score_to_schema(model)), withdrawn_at=model.withdrawn_at)


def _metadata_revision(metadata: object) -> str | None:
    candidate = metadata.get("benchmark_revision") if isinstance(metadata, dict) else None
    return candidate if isinstance(candidate, str) and candidate else None


def _resolve_benchmark_revision(submission: ScoreSubmission) -> str | None:
    # WHY: the deployed Client sends the Engine benchmark revision nested in the free-form
    # `metadata` dict, not as a typed field (packages/screamingface/.../leaderboards.py).
    # Reading only the typed field would silently drop it for every client in the field;
    # rejecting the metadata copy would 422 every live submission. So the typed field wins
    # when usable and metadata is the fallback (OME-775 D5).
    # INVARIANT: this reads metadata, it never mutates or strips it — the payload is stored
    # exactly as sent.
    return submission.benchmark_revision or _metadata_revision(submission.metadata)


def _derived_providers(submission: ScoreSubmission) -> list[str]:
    """The providers to STORE, preferring the ones the declared routes imply.

    `ran_with_providers` and `models` describe the same thing at different resolutions, and the
    Client already computes the former from the latter. Recomputing it here means a submission
    cannot assert a provider its own routes contradict, and the board never publishes a
    Backends column its stored routes disagree with.

    INVARIANT: this is the STORED value only. `_content_hash` keeps reading
    `submission.ran_with_providers`, the wire value — see the note there. Correcting what is
    stored is fine; rewriting recipe identity underneath existing rows is not.

    WHY not reject a contradiction instead: a 422 would be the louder choice, but it turns a
    field the board can compute for itself into a way for a client to fail. Nothing is lost by
    correcting it, because the wire value survives in the hash.

    No routes means nothing to derive from — the Client's truncation is lossy, so there is no
    way back from ["openrouter"] to the models it stood for.
    """
    if not submission.models:
        return submission.ran_with_providers
    return _providers_from_routes(submission.models)


def _providers_from_routes(models: Sequence[str]) -> list[str]:
    # Order is part of what happened rather than incidental serialization (OME-391), so first
    # appearance wins and repeats collapse — the same rule the Client's own `_providers` uses.
    return list(dict.fromkeys(route.split("/", 1)[0] for route in models))


# INVARIANT: every column `_replay_updates` can return, and nothing else. `_apply_replay_updates`
# reads these off the locked row to report what the row HOLDS after a replay, so a field that can
# be written but is missing here would be answered from a pre-lock read instead.
_REPLAY_FIELDS: tuple[str, ...] = (
    *CLAIM_FIELDS,
    "authors",
    "paper_url",
    "authors_metadata",
    "paper_metadata",
    "metadata",
    "models",
    "ran_with_providers",
    "run_cost_usd",
    "run_cost_status",
    "cache_saved_cost_usd",
    "cache_saved_cost_archive_usd",
    "frozen_copy_id",
    "capture_status",
    "answer_seed",
    "case_digest",
)

_COST_FIELDS = ("run_cost_status", *MONEY_FIELDS)


# FEATURE: OME-1307 — the two display-only fields a submitter may correct after the fact, and the
# two the edit log records. A change to either, from a PATCH or from a same-owner resubmit, dates
# the row (`metadata_updated_at`) and writes one `ScoreMetadataEvent`.
# OME-1596 adds the two metadata objects: display-only like the others, and logged the same way.
_METADATA_FIELDS: tuple[str, ...] = (
    "authors",
    "paper_url",
    "authors_metadata",
    "paper_metadata",
    "variant_note",
)


class CreditMetadataInvalid(Exception):
    """The proposed credit metadata fails validation against the locked row."""

    def __init__(self, problems: list[MetadataProblem]) -> None:
        super().__init__("invalid credit metadata")
        self.problems = problems


class AuthorsMetadataMismatch(CreditMetadataInvalid):
    """`authors_metadata` names someone who is not in the credit line the row would hold.

    FEATURE: OME-1596 (spec section 3, matching). Raised under the row lock, so the check and the
    write see the same `authors`. The routes answer it as a 422 with one entry per key.
    """


def _paper_metadata_updates(value: Mapping[str, object] | None) -> dict[str, object]:
    """The stored columns for a SENT `paper_metadata`: the object without `url`, and the link.

    INVARIANT (owner, 2026-10-15): the object is replaced whole, so `null` clears the object AND
    the link, an object without `url` clears the link, and a url alone stores `{}`.
    """
    if value is None:
        return {"paper_metadata": None, "paper_url": None}
    stored, url = split_paper_metadata(value)
    return {"paper_metadata": stored, "paper_url": url}


def _settle_authors_metadata(updates: dict[str, object], locked: Score) -> None:
    """Match a sent `authors_metadata`, or prune the stored one, against the row's new authors.

    Called with the LOCKED row (or, on insert, a row not yet written), so the credit line it reads
    is the one the write produces: `authors` after this update, or `[submitted_by]` when that is
    null (owner, 2026-10-15).

    INVARIANT: a sent object must match whole (else `AuthorsMetadataMismatch`, nothing written); an
    unsent one loses the entries of authors this update removes, in the same edit (spec section 2).
    """
    credit_line = _resolved_authors(
        cast("list[str] | None", updates.get("authors", locked.authors)), locked.submitted_by
    )
    if "authors_metadata" in updates:
        sent = cast("dict[str, object] | None", updates["authors_metadata"])
        problems = [] if sent is None else unmatched_author_keys(sent, credit_line)
        if problems:
            raise AuthorsMetadataMismatch(problems)
        return
    if "authors" in updates and locked.authors_metadata is not None:
        kept = keep_matching_authors(locked.authors_metadata, credit_line)
        if kept != locked.authors_metadata:
            updates["authors_metadata"] = kept


def _validate_proposed_paper_metadata(updates: Mapping[str, object], locked: Score) -> None:
    """Validate the final read object, including its separately stored URL (OME-1596).

    INVARIANT: a URL-only edit must not turn 20 stored keys into an unwritable 21-key object,
    or bypass the byte limit. Read the existing metadata under the same lock as the write;
    never mutate or trim it to make the URL fit. Legacy rows without an object stay absent.
    """
    if not {"paper_metadata", "paper_url"}.intersection(updates):
        return
    metadata = cast(
        "dict[str, object] | None", updates.get("paper_metadata", locked.paper_metadata)
    )
    if metadata is None:
        return
    paper = dict(metadata)
    url = updates.get("paper_url", locked.paper_url)
    if url is not None:
        paper["url"] = url
    problems = paper_metadata_problems(paper)
    if problems:
        raise CreditMetadataInvalid(problems)


def _metadata_number(value: object) -> Decimal | None:
    """A JSON number as an exact Decimal, or None for anything else (a boolean included)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    # WHY repr for a float: PostgreSQL JSONB keeps the number's digits, not its binary value, and
    # hands `1e23` back as the int 10**23. Decimal(repr(x)) is the number as written, so the two
    # compare equal; Decimal(x) would expand the binary float and differ (review round 2).
    return Decimal(value) if isinstance(value, int) else Decimal(repr(value))


def _metadata_equal(left: object, right: object) -> bool:
    """Compare validated metadata without conflating JSON booleans and numbers."""
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            _metadata_equal(value, right[key]) for key, value in left.items()
        )
    # WHY: True == 1 in Python; JSON booleans are distinct, but 1 and 1.0 remain equal.
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    numbers = (_metadata_number(left), _metadata_number(right))
    return (
        numbers[0] == numbers[1]
        if numbers[0] is not None and numbers[1] is not None
        else left == right
    )


def _metadata_changes(locked: Score, proposed: Mapping[str, object]) -> dict[str, object]:
    """The part of ``proposed`` that differs from what the LOCKED row holds.

    INVARIANT: compared against the locked row, never an earlier read, so "no change" is decided on
    the value the write would replace. A request whose values already match writes no event and
    leaves `metadata_updated_at` alone, which is what makes a retry after a lost response a no-op.
    """
    return {
        field: proposed[field]
        for field in _METADATA_FIELDS
        if field in proposed and not _metadata_equal(proposed[field], getattr(locked, field))
    }


def _frontier_since(score: Score) -> datetime:
    return max(score.submitted_at, score.enriched_at or score.submitted_at)


async def record_prior_frontier_state(
    connection: BaseDBAsyncClient, locked: Score, updates: dict[str, object], *, now: datetime
) -> None:
    """Save the prior state and date the new inputs together under the score lock."""
    if "models" not in updates and not updates.keys() & _COST_FIELDS:
        return
    before = {field: getattr(locked, field) for field in _COST_FIELDS}
    after = {field: updates.get(field, value) for field, value in before.items()}
    cost = _serve_reproduction_cost(before)
    if "models" not in updates and _serve_reproduction_cost(after) == cost:
        return
    valid_from = _frontier_since(locked)
    await FrontierState.create(
        using_db=connection,
        score_id=locked.id,
        valid_from=valid_from,
        cost=cost,
        had_models=bool(locked.models),
    )
    # WHY: a slower replica clock must not sort the new state before its predecessor.
    updates["enriched_at"] = max(now, valid_from)


async def _create_regrade_with_history(
    connection: BaseDBAsyncClient, source: Score, kwargs: dict[str, object]
) -> Score:
    values = kwargs | regrade_cost(source)
    # WHY: prior states refer to this row's routes. A replay may omit them even when
    # the source already has them. Keep the recipe hash computed from the wire providers.
    if values["models"] is None and source.models:
        values["models"] = source.models
        values["ran_with_providers"] = _providers_from_routes(source.models)
    # WHY: a legacy source may first acquire model routes in the re-grade itself.
    first_models = bool(values.get("models")) and not source.models
    if first_models:
        values["enriched_at"] = max(datetime.now(UTC), _frontier_since(source))
    row = await Score.create(using_db=connection, **values)

    # WHY: copy the raw values without ORM coercion and preserve insertion order for
    # snapshots that share an effective time. Deleting the source must leave them intact.
    states = FrontierState.get_table()
    copy_states = (
        Query.into(states)
        .columns("score_id", "valid_from", "cost", "had_models")
        .from_(states)
        .select(ValueWrapper(str(row.id)), states.valid_from, states.cost, states.had_models)
        .where(states.score_id == str(source.id))
        .orderby(states.id)
    )
    await execute_pypika(copy_states, using_db=connection)
    if first_models:
        await FrontierState.create(
            using_db=connection,
            score_id=row.id,
            valid_from=_frontier_since(source),
            cost=_serve_reproduction_cost(values.copy()),
            had_models=False,
        )
    return row


async def _log_metadata_event(
    connection: Any,
    locked: Score,
    changes: Mapping[str, object],
    *,
    source: Literal["patch", "resubmit"],
    edited_by: str,
    edited_at: datetime,
) -> None:
    """Insert the one event for a change, in the caller's transaction and against its locked row.

    A field the request did not change carries equal old and new values. The old values are read
    off ``locked``, so call this BEFORE the new ones are copied onto it.

    INVARIANT: ``edited_at`` is the SAME instant the row's `metadata_updated_at` was set to, so the
    newest event and the row's own stamp never disagree.
    """
    await ScoreMetadataEvent.create(
        using_db=connection,
        score=locked,
        edited_by=edited_by,
        edited_at=edited_at,
        source=source,
        old_authors=locked.authors,
        new_authors=changes.get("authors", locked.authors),
        old_variant_note=locked.variant_note,
        new_variant_note=changes.get("variant_note", locked.variant_note),
        old_paper_url=locked.paper_url,
        new_paper_url=changes.get("paper_url", locked.paper_url),
        old_authors_metadata=locked.authors_metadata,
        new_authors_metadata=changes.get("authors_metadata", locked.authors_metadata),
        old_paper_metadata=locked.paper_metadata,
        new_paper_metadata=changes.get("paper_metadata", locked.paper_metadata),
    )


def _frozen_copy_fills(submission: ScoreSubmission, existing: Score) -> dict[str, object]:
    """The frozen-copy fields a same-owner replay may FILL on ``existing``, and nothing else.

    FEATURE: OME-1307 — the frozen copy of the run, for a row stored before the SDK sent it.

    INVARIANT: FILL ONLY, never replace, for the reason `models` and the cost fields record. A
    published `complete` is a claim others replay against, and a replay of the same recipe must
    not be able to turn it into `partial` or point it at another frozen copy (C12).

    INVARIANT: the copy id, the status and the case digest move TOGETHER or not at all, gated on the
    STATUS. They describe ONE execution: a row that already holds a status (even `partial`, with no
    copy id) is not given a copy id or a digest from a different run. `answer_seed` is a separate
    fact and fills alone. The sentinel is NULL, not falsy: `0` is a real seed.

    WHY a function of its own: `_replay_updates` is at the repo's complexity and branch limits, and
    this rule is the one part of it that has nothing to do with the others.
    """
    fills: dict[str, object] = {}
    if submission.capture_status is not None and existing.capture_status is None:
        fills["capture_status"] = submission.capture_status
        fills["frozen_copy_id"] = submission.frozen_copy_id
        fills["case_digest"] = submission.case_digest
    if submission.answer_seed is not None and existing.answer_seed is None:
        fills["answer_seed"] = submission.answer_seed
    return fills


def _credit_metadata_replay(submission: ScoreSubmission) -> dict[str, object]:
    """FEATURE: OME-1596 — a resubmit REPLACES each metadata object it sends, like `authors`.

    `None` is "not given" here (an older SDK never sends them), so nothing is cleared by omission.
    Matching and pruning against the credit line happen later, under the row lock.
    """
    updates: dict[str, object] = {}
    if submission.authors_metadata is not None:
        updates["authors_metadata"] = submission.authors_metadata
    if submission.paper_metadata is not None:
        updates.update(_paper_metadata_updates(submission.paper_metadata))
    return updates


def _replayed_provenance(submission: ScoreSubmission) -> dict[str, object]:
    # INVARIANT (OME-1728): the variant note is owner-written. A replay never writes it, whatever
    # candidate kind the new metadata declares, so a replay never needs verified sign-in for it.
    if submission.metadata is None:
        return {}
    return {"metadata": submission.metadata}


def _replay_updates(submission: ScoreSubmission, existing: Score) -> dict[str, object]:
    """The ONLY fields a replay of an existing recipe may correct on the stored row.

    FEATURE: OME-1054 — recipe identity deliberately excludes mutable provenance, so a
    corrected credit line or metadata object updates the deduped row rather than pretending
    success while discarding the correction.

    INVARIANT: this is an allowlist, and its caller has already established that the replay
    comes from the ORIGINAL submitter of the same recipe on the same benchmark. Nothing outside
    this function may be written on the replay path, and nothing here may be written without
    that guard — a public content hash is global across submitters, so anyone who copied a
    team's candidate could otherwise rewrite that team's row.

    INVARIANT: `None` means "not specified", so an older client replaying cannot erase newer
    provenance. Empty containers stay meaningful explicit replacements where the wire contract
    permits them (`metadata` may be `{}`; `authors=[]` and `models=[]` are rejected at
    validation).
    """
    updates: dict[str, object] = {}
    if submission.authors is not None:
        updates["authors"] = submission.authors
    # FEATURE: OME-1307 — REPLACE when given, like `authors`; `None` is "not given", so an older SDK
    # replaying without it cannot erase the stored link.
    if submission.paper_url is not None:
        updates["paper_url"] = submission.paper_url
    updates.update(_credit_metadata_replay(submission))
    updates.update(_replayed_provenance(submission))
    # FEATURE: OME-1181 — how a row submitted before OME-1180 ever becomes classifiable.
    # Without this a submitter who re-runs is deduplicated to their old row and the routes are
    # discarded, leaving the board a permanent population the openness statistic cannot read.
    #
    # INVARIANT: FILL ONLY, never replace. `_content_hash` excludes `models`, so two
    # submissions differing only in their routes share one identity — an earlier version
    # updated unconditionally, which let a replay swap what an entry is made of, and so flip
    # its published openness, without changing its identity or its url4 expression (review of
    # PR #922). A conflicting populated value is retained, not overwritten: enrichment fills a
    # gap, it does not arbitrate between two claims.
    #
    # WHY this is not merely defence against a hostile client: the same-owner guard already
    # limits it to the original submitter. It is defence against the field becoming a way to
    # rewrite a published verdict at all, by anyone, including by accident.
    if submission.models is not None and existing.models is None:
        updates["models"] = submission.models
        # The stored providers are derived from the routes (`_derived_providers`), so a replay
        # that fills one must fill the other or the two drift apart on this path alone.
        updates["ran_with_providers"] = _derived_providers(submission)
    # INVARIANT: costs move as one snapshot; only an unpublished old-SDK claim may be
    # replaced by a corrected complete cost. Published amounts remain fill-only (OME-1442).
    updates.update(replay_cost(submission, existing))
    # FEATURE: OME-1307 — the frozen copy of the run, fill-only (see the helper's invariants).
    updates.update(_frozen_copy_fills(submission, existing))
    return updates


def _resolved_authors(authors: list[str] | None, submitted_by: str | None) -> list[str] | None:
    """The backwards-compatible author credit shown for one stored submission."""
    if authors is not None:
        return authors
    return [submitted_by] if submitted_by is not None else None


def _resolve_raw_row_authors(row: dict[str, Any]) -> None:
    """Apply legacy author fallback only when a raw projection selected the field."""
    if "authors" in row:
        row["authors"] = _resolved_authors(row.get("authors"), row.get("submitted_by"))


def _submission_to_kwargs(submission: ScoreSubmission, content_hash: str) -> dict[str, object]:
    return {
        "benchmark_id": submission.benchmark_id,
        "benchmark_revision": _resolve_benchmark_revision(submission),
        "version": submission.version,
        "spec_id": submission.spec_id,
        "url4_expression": submission.url4_expression,
        "submitted_by": submission.submitted_by,
        "authors": submission.authors,
        # Deliberately absent from _content_hash: display-only, like `authors`.
        "paper_url": submission.paper_url,
        # FEATURE: OME-1596 — display-only too. A sent `paper_metadata` carries the link as `url`;
        # the two spellings were checked equal, so the split below only moves it to `paper_url`.
        "authors_metadata": submission.authors_metadata,
        **(
            {}
            if submission.paper_metadata is None
            else _paper_metadata_updates(submission.paper_metadata)
        ),
        "models": submission.models,
        "score": submission.score,
        "total_questions": submission.total_questions,
        "correct_questions": submission.correct_questions,
        # Deliberately absent from _content_hash, like `correct_questions`: how many Cases one
        # execution managed to grade is not what the recipe is.
        "graded_questions": submission.graded_questions,
        # INVARIANT: derived from `models` when present, so the two stored fields cannot
        # contradict each other. `_content_hash` below still reads the WIRE value.
        "ran_with_providers": _derived_providers(submission),
        "ran_at_local": submission.ran_at_local,
        "client_name": submission.client.name if submission.client else None,
        "client_version": stored_client_version(submission),
        "client_platform": submission.client.platform if submission.client else None,
        "metadata": submission.metadata,
        # Cost is execution metadata, not recipe identity. Old-SDK complete claims are
        # stored privately while the public snapshot becomes partial (OME-1442).
        **submission_cost(submission),
        # FEATURE: OME-1307 — the frozen copy of the run. Deliberately absent from _content_hash:
        # it describes one execution of a recipe, like the cost fields above.
        "frozen_copy_id": submission.frozen_copy_id,
        "capture_status": submission.capture_status,
        "answer_seed": submission.answer_seed,
        # FEATURE: OME-1307 / Q29 — the case digest. Absent from _content_hash, like the copy id.
        "case_digest": submission.case_digest,
        "content_hash": content_hash,
    }


def _content_hash(submission: ScoreSubmission, *, per_submitter: bool = False) -> str:
    # WHY: identity is the recipe (what was run + its result), not who ran it or
    # when — submitted_by/client_*/ran_at_local/metadata are deliberately excluded.
    # Provider order is kept as submitted (not sorted) since it's part of what
    # actually happened, not incidental serialization (OME-391 / C28). `version` is
    # also excluded — currently a no-op since ScoreSubmission.version is pinned to
    # Literal[1], but revisit this if a future schema version is ever accepted, since
    # two payloads differing only in version would otherwise dedupe together.
    # OME-866: the submitted score is hashed EXACTLY as sent. The Engine benchmark is
    # the sole scoring authority and the route no longer tolerates approximate values,
    # so two payloads reporting different floats are genuinely different results.
    # correct_questions is deliberately absent — it is an optional binary-era detail,
    # not identity, and its presence or absence must not split dedup.
    # OME-775: the benchmark revision IS identity, unlike the rest of `metadata` it may arrive
    # in — a different dataset/protocol revision is a different thing measured, not incidental
    # provenance. It reads the RESOLVED value, not the wire position, so a client migrating
    # from the metadata form to the typed form does not duplicate its whole history.
    # AIDEV-NOTE: stored content_hash values predating this were computed WITHOUT the revision
    # and were deliberately not backfilled (D3). The bounded consequence: resubmitting a recipe
    # that predates this change creates a second row instead of deduping. Accepted over the
    # alternative, which silently discarded a second revision's result entirely.
    identity = {
        "benchmark_id": submission.benchmark_id,
        "benchmark_revision": _resolve_benchmark_revision(submission),
        "spec_id": submission.spec_id,
        "url4_expression": submission.url4_expression,
        "score": submission.score,
        "total_questions": submission.total_questions,
        # INVARIANT: the WIRE value, deliberately NOT `_derived_providers(submission)`.
        # OME-1181: the stored column is corrected from `models`, but identity must stay what
        # the submitter actually sent. Hashing the derived value would recompute identity for
        # every row whose client-sent providers differ from its routes — including every row
        # predating OME-1180 — so each would stop deduplicating to its stored twin and create a
        # duplicate instead.
        "ran_with_providers": submission.ran_with_providers,
    }
    if per_submitter:
        # FEATURE: OME-894 — on a PRIVATE board the submitter is part of identity. Excluding it
        # collapses two participants who ran the same recipe into one row, so the second sees
        # nothing of their own while the response hands them the first participant's url4,
        # metadata and id. Per-person idempotency still holds, because the same submitter
        # resubmitting produces the same hash.
        # INVARIANT: public boards are NOT affected. OME-391's identity-is-the-recipe rule stays
        # exactly as it was there — splitting it would let anyone resubmit an existing public
        # recipe under their own name and duplicate the board.
        # A visibility change can give an active recipe a second row under the other hash.
        # Before inserting, submit checks the owner's previous hash for a withdrawal.
        identity["submitted_by"] = submission.submitted_by
        # AIDEV-NOTE: defaults to False so this stays the OME-391 recipe hash for every existing
        # caller. `submit()` is the one production call site and resolves the flag from the
        # benchmark itself, so a new call site cannot silently opt a private board back into
        # cross-participant collapse by forgetting an argument — it would have to route around
        # submit() entirely.
    return _recipe_digest(identity)


def _recipe_digest(identity: Mapping[str, object]) -> str:
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _has_legacy_digest(row: Score, submission: ScoreSubmission, revision: str | None) -> bool:
    # A withdrawal moves the hash aside (OME-1728); only a row that never had one is pre-hash.
    digest = row.content_hash if row.content_hash is not None else row.released_content_hash
    if digest is None:
        return True
    if row.correct_questions is None:
        # WHY: a hashed row without a correct count (the SDK never sends one) has no binary-era
        # digest to recompute; its own hash is checked by `_check_historical_withdrawals`.
        return False

    # Binary-era writers hashed the canonical ratio even when they stored a rounded accuracy.
    # The correct count belonged to the old row and is optional on today's retry.
    identity: dict[str, object] = {
        "benchmark_id": submission.benchmark_id,
        "spec_id": submission.spec_id,
        "url4_expression": submission.url4_expression,
        "total_questions": submission.total_questions,
        "correct_questions": row.correct_questions,
        "accuracy": cast(int, row.correct_questions) / submission.total_questions,
        "ran_with_providers": submission.ran_with_providers,
    }
    pre_revision_hash = _recipe_digest(identity)
    identity["benchmark_revision"] = revision
    return digest in (pre_revision_hash, _recipe_digest(identity))


def _snapshot_cost(raw: object) -> Decimal | None:
    if raw is None:
        return None
    # WHY: SQLite stores decimals as text. DecimalField rounds on read, which could
    # turn an invalid sub-microdollar amount into a free frontier entry.
    if not isinstance(raw, (str, Decimal)):
        raise ValueError("invalid snapshot cost type")
    cost = Decimal(raw)
    if (
        not cost.is_finite()
        or not 0 <= cost <= len(MONEY_FIELDS) * COST_CEILING
        or cost != cost.quantize(COST_QUANTUM)
    ):
        raise ValueError("invalid snapshot cost")
    return cost


def _decode_raw_column(name: str, raw: object) -> object:
    """One raw column as its Python value; raises on a value the column cannot hold.

    INVARIANT (OME-1487, PR #1259 review round 1): "NaN" decodes cleanly to Decimal("NaN"), and
    ranking it raises. A non-finite amount is unreadable money, so it raises here and takes the
    same degrade path in `_to_python_rows` as a value that failed to decode.
    """
    if name == "prior_cost":
        return _snapshot_cost(raw)
    if name == "prior_had_models":
        # A left join without a snapshot yields NULL. SQLite stores bools as integers.
        if raw is not None and not (isinstance(raw, int) and raw in (0, 1)):
            raise ValueError("invalid snapshot model flag")
        return raw == 1
    value = Score._meta.fields_map[name].to_python_value(raw)
    if isinstance(value, Decimal) and not value.is_finite():
        raise InvalidOperation(f"non-finite stored amount {value}")
    return value


def _to_python_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert raw projection rows to Python types, column by column.

    WHY: `_build_leaderboard_query` is raw pypika, so it returns whatever the
    driver hands back — on SQLite a DECIMAL column comes out as TEXT. Only
    `ran_with_providers` used to be converted; `run_cost_usd` reached
    LeaderboardEntry as a string and validated purely because Pydantic coerces
    str -> Decimal in lax mode.

    INVARIANT: rows are fully typed BEFORE validation, because spec 2.5 requires
    the cheapest-run stat to be computed in Python over Decimal — SQLite compares
    this column as TEXT, so `ORDER BY run_cost_usd` there ranks $1000 below $3.50.
    Anything reading these rows ahead of the DTO must not get a string.
    """
    kept: list[dict[str, Any]] = []
    for row in rows:
        drop = False
        for name in _RAW_ROW_FIELDS:
            if name not in row:
                continue
            try:
                # to_python_value maps None -> None for a nullable field, keeping
                # the absent-is-not-zero distinction (D5) intact.
                row[name] = _decode_raw_column(name, row[name])
            except (InvalidOperation, ValueError, FieldError) as exc:
                # INVARIANT: one corrupt row must never fail the whole read path.
                # DecimalField.to_python_value quantizes, and quantize RAISES on a
                # value outside DECIMAL(12, 6) — which surfaced as HTTP 500 for
                # EVERY entry on the board, not just the bad one. On SQLite the
                # column is VARCHAR(40) with no database-level guard, so raw SQL
                # can produce this; the ORM path and Postgres both reject it on
                # write. FieldError is in the tuple because JSONField raises it and
                # it is NOT a ValueError (found in review) — so corrupt JSON in
                # ran_with_providers used to 500 the board despite this guard.
                #
                # Logged at warning, never silently swallowed: a corrupt row is a
                # real problem and has to stay visible. Specific exceptions only.
                if name in _NULLABLE_RAW_FIELDS:
                    # Degrade to "unknown", a state the schema already models.
                    logger.warning(
                        "Unreadable %s on spec_id=%s (%r); serving it as null. The "
                        "stored value is outside the column's type and can only have "
                        "been written by raw SQL.",
                        name,
                        row.get("spec_id"),
                        row[name],
                        exc_info=exc,
                    )
                    # AIDEV-NOTE: a saving gets the marker, not None; see _UnreadableSaving.
                    # Every caller of this function must pass the row through
                    # `_serve_reproduction_cost`, which is what consumes the marker.
                    row[name] = _UNREADABLE_SAVING if name in _SAVING_RAW_FIELDS else None
                else:
                    # INVARIANT: a non-nullable column cannot degrade. LeaderboardEntry
                    # types ran_with_providers as list[str], so None would fail
                    # validation and re-raise the 500 this guard exists to prevent. The
                    # only options are dropping the row or serving nothing, and one
                    # unreadable row must not cost every other row on the board.
                    #
                    # This DOES silently change what the board shows — a corrupt row
                    # disappears rather than appearing broken — which is why it is
                    # logged at WARNING with the spec_id, so the omission is traceable.
                    logger.warning(
                        "Unreadable %s on spec_id=%s (%r); DROPPING the row from this "
                        "response because the column is not nullable. The board will "
                        "be short one entry until the stored value is repaired.",
                        name,
                        row.get("spec_id"),
                        row[name],
                        exc_info=exc,
                    )
                    drop = True
                    break
        if not drop:
            # NULL is not an empty credit line. It means a legacy/unspecified submission and
            # therefore reads exactly as the old UI did: the submitter is its sole author.
            _resolve_raw_row_authors(row)
            kept.append(row)
    return kept


# INVARIANT: the single definition of the server-owned namespaces. Migration `0009` clears exactly
# these of client-written rows, so a third prefix added here must not be forgotten there —
# `test_no_generated_storage_token_is_a_fixed_point_of_the_public_path` and
# `test_migration_0009_clears_both_reserved_namespaces` are what turn that omission red.
RESERVED_KEY_PREFIXES = ("sfp-", "sfu-")

# INVARIANT (OME-894): stamped on every mapping THIS code writes. A reserved-namespace mapping is
# honoured only when it carries this, because `main` stores client keys verbatim and an old replica
# serving through a rollout can bind a predictable `sfp-` token to a row an attacker chose. Nothing
# a client sends can set this column; an old pod's INSERT omits it and it reads back NULL.
KEY_SCHEME = "v2"


def _scoped_idempotency_key(
    idempotency_key: str | None, submitted_by: str | None, *, per_submitter: bool
) -> str | None:
    """Return a bounded, domain-separated storage token for a client idempotency key.

    INVARIANT: the stored value must survive `IdempotencyKey.key`, a VARCHAR(255) column, on
    PostgreSQL. An earlier version joined submitter and key with a literal NUL, which SQLite
    accepts and PostgreSQL rejects outright — `invalid byte sequence for encoding "UTF8": 0x00`,
    verified against postgres:16 — so every private submission carrying an Idempotency-Key would
    have failed only in production. Concatenation could also exceed 255 characters.

    Hashing solves both: separators survive only inside the digest input, never in the stored
    value, and the result is fixed-length printable ASCII. Public keys remain verbatim unless a
    caller tries to occupy the reserved `sfp-` private namespace. Such keys are escaped to a
    bounded `sfu-` token; otherwise a caller could submit the predictable private token as its raw
    public key and the key-first lookup would return the linked private score. This preserves the
    established global public-key representation while making private storage unreachable from
    client-controlled public values.

    AIDEV-NOTE: the value is opaque by design. Nothing reads it back to recover the submitter —
    `get_by_idempotency_key` has no production caller — so it is a lookup token, not a record.
    """
    if idempotency_key is None:
        return None
    if per_submitter:
        namespace = f"private\x00{submitted_by or ''}"
        prefix = "sfp-"
    elif idempotency_key.startswith(RESERVED_KEY_PREFIXES):
        # INVARIANT: BOTH server-owned prefixes are reserved, not just the private one. Escaping
        # only `sfp-` left the escaped form itself client-suppliable: a caller could send the
        # generated `sfu-<digest>` as an ordinary raw key, the `else` below stored it verbatim, and
        # two distinct client keys addressed ONE mapping — so the second POST replayed the first
        # caller's score. Any value that could collide now begins `sfu-` and is escaped in turn,
        # which makes the fixed point unreachable (review of PR #719).
        namespace = "public"
        prefix = "sfu-"
    else:
        return idempotency_key
    digest = hashlib.sha256(f"{namespace}\x00{idempotency_key}".encode()).hexdigest()
    return f"{prefix}{digest}"


class PrivateBoardRequiresIdentity(Exception):
    """A private board was asked to take a write whose submitter is not verified.

    INVARIANT (OME-894): raised from `submit()` at the SAME read of `visibility` that decides
    per-submitter semantics, so the refusal and the persistence cannot disagree. The route used to
    take this decision from its own earlier read; a board flipped public -> private in between —
    which the seed job does on every deploy — passed the guard and then persisted an unverified
    claim under private-board rules (review of PR #719). A third read would not have closed it;
    only reading once does.
    """

    detail = (
        "submissions to a private benchmark require a verified identity; this "
        "deployment runs with authentication disabled"
    )


class VariantNoteRequiresIdentity(Exception):
    """Only a verified owner may set or clear a variant note (PATCH)."""

    detail = "Editing a variant note requires verified sign-in."


def _owned_by_caller(score: Score, submitted_by: str | None, benchmark_id: str | None) -> bool:
    """Whether a retry key may lead to `score`: the caller's own score on the request's board.

    FEATURE: OME-1728 — a key that leads anywhere else is ignored, so a reused key can neither
    hand one participant another's score nor answer 410 for a score the caller never withdrew.
    """
    return (
        benchmark_id is not None
        and score.submitted_by == submitted_by
        and cast(str, getattr(score, "benchmark_id")) == benchmark_id
    )


async def _key_identity(binding: IdempotencyKey) -> Score | None:
    # WHY: a key can outlive a withdrawal. Decoding the retained evidence or cost could
    # fail on a legacy row before we know whether the key belongs to this caller.
    return await (
        Score.filter(id=getattr(binding, "score_id"))
        .only("id", "benchmark_id", "submitted_by", "content_hash", "withdrawn_at")
        .first()
    )


async def _load_key_target(identity: Score, own: bool) -> Score | None:
    """Load a readable key target only while active. A withdrawal can race the identity read."""
    if own:
        _require_active_score(identity)
    rows = Score.filter(id=identity.id)
    target = await rows.filter(withdrawn_at__isnull=True).first()
    if target is None and own:
        _require_active_score(await rows.only("withdrawn_at").first())
    return target


def _mapping_is_ours(stored_key: str, linked: IdempotencyKey) -> bool:
    """Whether a mapping in a RESERVED namespace was written by this code.

    INVARIANT (OME-894): `sfp-` and `sfu-` are server-owned, but `main` stores client keys verbatim,
    so an old replica serving through a rollout can bind a predictable `sfp-` token to a row an
    attacker chose. With a forged `submitted_by` on a PUBLIC target row, the ownership branch then
    honoured it for the verified owner it named — returning the attacker's score, with the
    attacker's metadata, in place of the victim's own private submission. Reproduced in review of
    PR #719.

    The earlier argument that a poisoned row could only ever cause a wrong replay of a PUBLIC score
    was wrong: the row is public, but the REQUEST is private, and that is what made it reachable.
    Provenance belongs here, at the lookup, where every other privacy decision in this work lives.

    Keys outside the reserved namespaces are untouched — those are ordinary client retry tokens and
    their semantics are not this ticket's to change.
    """
    if not stored_key.startswith(RESERVED_KEY_PREFIXES):
        return True
    return linked.scheme == KEY_SCHEME


class ReproductionRunIdConflict(Exception):
    """A `run_id` that another identity already recorded for the same score."""


class SourceAlreadyRegraded(Exception):
    """The source already has its re-grade at this revision (OME-1909); 409 `already_regraded`.

    WHY its own type: the unique index on (`regraded_from_id`, `benchmark_revision`) raises
    `IntegrityError`, which subclasses `OperationalError` and would be answered 503
    store-unavailable.
    ``existing_score_id`` is the re-grade that won, so a retried request can find the row it made.
    """

    def __init__(self, existing_score_id: UUID) -> None:
        super().__init__(f"already re-graded as {existing_score_id}")
        self.existing_score_id = existing_score_id


class RegradeNotCurrent(Exception):
    """The re-grade is not at the board's registered revision, or is at the source's own (OME-1909).

    Either way the stored row could never replace the source on the ranked board: a revision the
    board does not run never ranks, and the source's own revision would duplicate the source.
    Answered 409 `not_current_revision`.
    """


class RegradeResultOnBoard(Exception):
    """The re-grade's exact result is already on the board at that revision (OME-1909).

    The recipe-identity index (`content_hash`, OME-391) refuses a second copy of one result, for
    example when the submitter already re-ran the recipe at the new revision. Answered 409
    `already_on_board`, never the 503 the raw `IntegrityError` would map to.
    """


class BenchmarkVisibilityChanged(Exception):
    """A benchmark's visibility changed while a submission to it was in flight.

    INVARIANT (OME-894): visibility decides BOTH the identity rule and the dedup hashing, and a
    request reads it once. A flip landing between that read and the write leaves the whole request
    running on stale rules — so it is refused rather than completed. The caller may retry, and the
    retry sees one consistent view.

    Reading once narrowed the window that two reads opened; it did not close it. This is what
    closes it, together with the row lock the insert takes (review of PR #719).
    """


class FrozenCopyClaimed(Exception):
    """The submission names a frozen copy that another score already names.

    FEATURE: OME-1596 (spec section 5) — one copy, one score, so the pinned cache lookup answers
    with one row. The unique index on `scores.frozen_copy_id` is the guarantee; this exception is
    the clear refusal, raised by a pre-check and, when a concurrent claim wins between the check
    and the write, by mapping the index violation. Answered 422 `frozen_copy_claimed`.

    WHY its own type: `IntegrityError` subclasses `OperationalError`, which the route answers 503
    store-unavailable, and nothing is unavailable here (the reason `ConcurrentScoreUpdate` exists).
    """


async def _copy_held_elsewhere(
    frozen_copy_id: str | None,
    other_than: Any,
    connection: Any,
    same_recipe: str | None = None,
) -> bool:
    """Whether a score other than ``other_than`` names ``frozen_copy_id``.

    ``same_recipe`` (a content hash) also leaves out a holder that IS this submission's recipe.
    INVARIANT (OME-1596): such a holder is the row this submission deduplicates onto (a retry
    racing its own first send), and the insert's content-hash clash routes it to the dedup path,
    which answers 200 with that row. Refusing it here answered 422 to a client's own retry (found
    end to end: six parallel identical posts gave one 201 and five 422 on PostgreSQL 17). A holder
    with a NULL content hash is never "the same recipe", so it still counts.
    """
    if frozen_copy_id is None:
        return False
    holders = Score.filter(frozen_copy_id=frozen_copy_id)
    if connection is not None:
        holders = holders.using_db(connection)
    if other_than is not None:
        holders = holders.exclude(id=other_than)
    if same_recipe is not None:
        holders = holders.filter(Q(content_hash__isnull=True) | ~Q(content_hash=same_recipe))
    return await holders.exists()


class ScoreWithdrawn(Exception):
    """A retained, withdrawn score prevents this write."""


def _require_active_score(score: Score | None) -> None:
    if score is not None and score.withdrawn_at is not None:
        raise ScoreWithdrawn


def _active_replay_row(locked: Score | None) -> Score:
    if locked is None:
        raise ConcurrentScoreUpdate("deduplicated score changed while updating metadata")
    _require_active_score(locked)
    return locked


class ConcurrentScoreUpdate(Exception):
    """A deduplicated row changed identity while its provenance was being corrected.

    INVARIANT (OME-1054): the update is filtered on the row's immutable identity — id, benchmark,
    content hash and submitter — so `rowcount != 1` means the row is no longer the one the request
    resolved. Refusing beats returning an in-memory correction the database never accepted.

    WHY its own type rather than `IntegrityError`: that subclasses `OperationalError`, which the
    route maps to **503 store-unavailable**. A lost race is not the store being down, and telling a
    client to come back later when the honest answer is "retry, someone else moved this row" sends
    them to the wrong remedy. Mapped to 409, for the same reason `BenchmarkVisibilityChanged` is.
    """


class SubmitOutcome(NamedTuple):
    score: ScoreSchema
    created: bool


def _build_leaderboard_query(
    benchmark_id: str,
    top_n: int | None,
    registered_revision: str | None,
    # WHY no default: a coverage guard that can be forgotten is a guard that reopens the hole one
    # call site over. `registered_revision` beside it is required for the same reason, and the
    # store already states this rule for `_content_hash(per_submitter=...)`. `None` still means
    # "this board has no registered count", which is a real state — it just has to be said.
    registered_case_count: int | None,
) -> QueryBuilder:
    scores = Score.get_table()
    # INVARIANT: every entry the board ranks was measured against the revision the benchmark is
    # REGISTERED at. The board presents a single ordered ranking, so admitting a second revision
    # would assert that two incomparable numbers can be compared — a stale-revision score could
    # hold rank 1 on a board registered elsewhere (OME-775).
    #
    # WHY partitioning alone was not enough: the window below stops one revision displacing
    # another in the best-per-spec collapse, but the outer query still orders every surviving
    # row into ONE score ranking. Both are needed — the partition keeps each revision's best
    # intact, the filter decides which revision the board is actually about.
    #
    # AIDEV-NOTE: a benchmark with NO registered revision filters nothing — the retained legacy
    # demo entries (hle/livetruth) have no Engine revision, and filtering would empty their
    # boards. Once a benchmark DOES declare one, a row that cannot be asserted comparable to it
    # (including a NULL row predating this column) does not rank.
    row_number = (
        RowNumber()
        .over(scores.spec_id, scores.benchmark_revision)
        .orderby(scores.score, order=Order.desc)
        .orderby(scores.submitted_at, order=Order.desc)
        .as_("rn")
    )
    ranked = (
        Query.from_(scores)
        .select(
            scores.id,
            scores.spec_id,
            scores.benchmark_revision,
            scores.score,
            scores.total_questions,
            scores.graded_questions,
            scores.ran_with_providers,
            scores.submitted_at,
            scores.submitted_by,
            scores.authors,
            scores.authors_metadata,
            scores.variant_note,
            scores.verified_by_screamingface,
            scores.url4_expression,
            scores.run_cost_usd,
            scores.run_cost_status,
            scores.cache_saved_cost_usd,
            scores.cache_saved_cost_archive_usd,
            row_number,
        )
        .where(scores.withdrawn_at.isnull())
        .where(scores.benchmark_id == benchmark_id)
    )
    if registered_revision is not None:
        ranked = ranked.where(scores.benchmark_revision == registered_revision)
    # INVARIANT (OME-1056): a run covering fewer cases than the benchmark defines is not
    # comparable with a complete one, and is ADVANTAGED rather than merely different — fewer
    # cases makes a perfect score easier, so a one-case run scoring 1.0 outranked a 541-case run
    # scoring 0.85. A board declaring no count filters nothing, mirroring the revision rule
    # directly above, so legacy and non-Engine boards are untouched.
    #
    # WHY `>=` and not `==`: the predicate asks "did this cover the canonical set", so a run
    # reporting more cases than registered is anomalous but not a SUBSET, and excluding it would
    # hide a complete run because the board's count went stale.
    #
    # AIDEV-NOTE: this belongs in the INNER query, beside the revision filter and NOT after the
    # window. SQL evaluates WHERE before window functions, so an excluded row never receives a
    # row_number — which is the point. Applied outside, a spec whose PARTIAL run scored higher
    # than its own full run would give the partial row `rn = 1`, and the outer `rn = 1` filter
    # would then drop that spec's complete run entirely: the invisible-submission failure this
    # change exists to prevent, reintroduced one level up.
    if registered_case_count is not None:
        ranked = ranked.where(scores.total_questions >= registered_case_count)
    ranked = ranked.as_("ranked")

    query = (
        Query.from_(ranked)
        .select(
            ranked.id,
            ranked.spec_id,
            ranked.benchmark_revision,
            ranked.score,
            ranked.total_questions,
            ranked.graded_questions,
            ranked.ran_with_providers,
            ranked.submitted_at,
            ranked.submitted_by,
            ranked.authors,
            ranked.authors_metadata,
            ranked.variant_note,
            ranked.verified_by_screamingface,
            ranked.url4_expression,
            ranked.run_cost_usd,
            ranked.run_cost_status,
            ranked.cache_saved_cost_usd,
            ranked.cache_saved_cost_archive_usd,
        )
        .where(ranked.rn == 1)
        .orderby(ranked.score, order=Order.desc)
        # INVARIANT: on a tie, first to get there ranks higher (owner, 2026-09-01). Without a
        # secondary key the order among tied rows was whatever the backend returned —
        # alphabetical by spec_id on SQLite, insertion order on Postgres — so `rank` was not
        # stable across environments and which tied row fell outside `top` moved with it.
        #
        # WHY ascending here while the rn window above uses submitted_at DESC: they answer
        # different questions. The window picks WHICH submission represents a spec, and the
        # newest wins. This orders SPECS against each other, where the earlier claim to a score
        # ranks first.
        .orderby(ranked.submitted_at, order=Order.asc)
    )
    # WHY optional: the Pareto frontier must be computed over the WHOLE ranked board. This
    # ordering is by score alone, so truncating first can hide a row that ties the boundary
    # score at a lower cost and dominates a visible one (OME-923, review of PR #778).
    return query if top_n is None else query.limit(top_n)


def _build_pareto_inputs_query(
    benchmark_id: str,
    registered_revision: str | None,
    registered_case_count: int | None,
) -> QueryBuilder:
    """Return every best-per-spec frontier input without loading display payloads."""
    scores = Score.get_table()
    row_number = (
        RowNumber()
        .over(scores.spec_id, scores.benchmark_revision)
        .orderby(scores.score, order=Order.desc)
        .orderby(scores.submitted_at, order=Order.desc)
        .as_("rn")
    )
    ranked = (
        Query.from_(scores)
        .select(
            scores.id,
            scores.spec_id,
            scores.benchmark_revision,
            scores.score,
            scores.run_cost_usd,
            scores.run_cost_status,
            scores.cache_saved_cost_usd,
            scores.cache_saved_cost_archive_usd,
            row_number,
        )
        .where(scores.withdrawn_at.isnull())
        .where(scores.benchmark_id == benchmark_id)
    )
    if registered_revision is not None:
        ranked = ranked.where(scores.benchmark_revision == registered_revision)
    if registered_case_count is not None:
        ranked = ranked.where(scores.total_questions >= registered_case_count)
    ranked = ranked.as_("ranked")
    return (
        Query.from_(ranked)
        .select(
            ranked.id,
            ranked.spec_id,
            ranked.benchmark_revision,
            ranked.score,
            ranked.run_cost_usd,
            ranked.run_cost_status,
            ranked.cache_saved_cost_usd,
            ranked.cache_saved_cost_archive_usd,
        )
        .where(ranked.rn == 1)
    )


def _build_history_inputs_query(
    benchmark_id: str,
    registered_revision: str,
    registered_case_count: int | None,
) -> QueryBuilder:
    """Every comparable submission's ranking fields, oldest first, for the frontier replay.

    WHY raw pypika and not `Score.values()` (OME-1487): the ORM decodes every column itself and
    RAISES on an undecodable money value, which 500'd the frontier card for the whole board. Raw
    rows go through `_to_python_rows`, which degrades one bad row instead, like the other reads.
    """
    scores = Score.get_table()
    states = FrontierState.get_table()
    query = (
        Query.from_(scores)
        .left_join(states)
        .on(states.score_id == scores.id)
        .select(
            states.valid_from.as_("prior_since"),
            states.cost.as_("prior_cost"),
            states.had_models.as_("prior_had_models"),
            scores.id,
            scores.spec_id,
            scores.score,
            scores.run_cost_usd,
            scores.run_cost_status,
            scores.cache_saved_cost_usd,
            scores.cache_saved_cost_archive_usd,
            scores.submitted_at,
            scores.enriched_at,
        )
        .where(scores.withdrawn_at.isnull())
        .where(scores.benchmark_id == benchmark_id)
        .where(scores.benchmark_revision == registered_revision)
    )
    if registered_case_count is not None:
        query = query.where(scores.total_questions >= registered_case_count)
    return query.orderby(scores.submitted_at).orderby(scores.id).orderby(states.id)


def _patch_proposal(changes: Mapping[str, object]) -> dict[str, object]:
    """A PATCH body as the columns it writes: `paper_metadata` splits into itself and `paper_url`.

    The route has already checked that a `paper_url` sent beside it is the same link.
    """
    proposed = {name: value for name, value in changes.items() if name != "paper_metadata"}
    if "paper_metadata" in changes:
        sent = cast("Mapping[str, object] | None", changes["paper_metadata"])
        proposed.update(_paper_metadata_updates(sent))
    return proposed


# The columns `list_for_spec` reads: `SpecHistoryRow`'s fields, `authors` resolved on the way out.
_HISTORY_COLUMNS: tuple[str, ...] = (
    "id",
    "spec_id",
    "benchmark_revision",
    "score",
    "total_questions",
    "correct_questions",
    "submitted_at",
    "submitted_by",
    "authors",
    "authors_metadata",
    "variant_note",
    "verified_by_screamingface",
    "run_cost_usd",
    "run_cost_status",
    "cache_saved_cost_usd",
    "cache_saved_cost_archive_usd",
)


_OWNED_COLUMNS: tuple[str, ...] = (
    "spec_id",
    "benchmark_revision",
    "score",
    "total_questions",
    "ran_with_providers",
    "submitted_at",
    "submitted_by",
    "authors",
    "authors_metadata",
    "variant_note",
    "verified_by_screamingface",
    "url4_expression",
    "run_cost_usd",
    "run_cost_status",
    "cache_saved_cost_usd",
    "cache_saved_cost_archive_usd",
)


async def _served_submission_rows(
    benchmark_id: str,
    columns: Sequence[str],
    *,
    owner: str | None = None,
    spec_id: str | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    # WHY (OME-1517): ORM model/values reads decode money before we can degrade a
    # malformed amount. Read only the served columns, then use the ranking decoder.
    scores = Score.get_table()
    query = Query.from_(scores).select(*(scores[name] for name in columns))
    query = query.where(scores.withdrawn_at.isnull()).where(scores.benchmark_id == benchmark_id)
    if owner is not None:
        query = query.where(scores.submitted_by == owner)
    if spec_id is not None:
        query = query.where(scores.spec_id == spec_id)
    query = query.orderby(scores.submitted_at, order=Order.desc)
    if limit is not None:
        query = query.limit(limit)
    result = await execute_pypika(query, using_db=Tortoise.get_connection(DEFAULT_CONNECTION))
    rows = _to_python_rows(result.rows)
    for row in rows:
        # WHY: preserve ORM interpretation of other fields too, especially legacy naive
        # timestamps (UTC), while money has already taken the safe decode path.
        row.update(
            {
                name: _decode_raw_column(name, row[name])
                for name in columns
                if name not in _RAW_ROW_FIELDS
            }
        )
    return rows


def _served_history_row(row: dict[str, Any]) -> SpecHistoryRow:
    # INVARIANT: an unreadable saving cannot become an absent saving and expose
    # only the spend. Keep valid stored parts; the history route still sums them.
    if _serve_reproduction_cost(row.copy()) is None:
        row["run_cost_usd"] = None
    for field in _SAVING_RAW_FIELDS:
        if row[field] is _UNREADABLE_SAVING:
            row[field] = None
    return SpecHistoryRow(**row)


class ScoreStore:
    async def register_benchmark(
        self,
        benchmark_id: str,
        display_name: str,
        description: str | None = None,
        dataset_url: str | None = None,
        revision: str | None = None,
        focus: str | None = None,
        visibility: Visibility | None = None,
        case_count: int | None | _Unset = _UNSET,
        provenance: dict[str, object] | None | _Unset = _UNSET,
        saturation: str | None | _Unset = _UNSET,
        overview: dict[str, object] | None | _Unset = _UNSET,
    ) -> BenchmarkSchema:
        defaults: dict[str, object] = {
            "display_name": display_name,
            "description": description,
            "dataset_url": dataset_url,
            "revision": revision,
            "focus": focus,
        }
        if not isinstance(case_count, _Unset):
            # WHY a sentinel, unlike `visibility` below: direct callers may omit `case_count` to
            # leave an existing value alone, but an authoritative Engine seed passes explicit
            # None when its catalogue has no usable count. That must CLEAR a stale value; keeping
            # the old count beside a newly seeded revision would compare runs against a scope the
            # Engine no longer claims. A plain None default cannot express both states (OME-1056).
            defaults["case_count"] = case_count
        # OME-1455: the same sentinel as `case_count`, for the same reason — the Engine seed
        # passes explicit None to CLEAR a block the Engine no longer publishes.
        if not isinstance(provenance, _Unset):
            defaults["provenance"] = provenance
        if not isinstance(saturation, _Unset):
            # WHY refuse here while the catalogue reader nulls: that reader faces another
            # service's data; this is a code boundary, and a direct caller passing "Saturated"
            # is a bug to surface, not a value to serve — the page groups on this column.
            if saturation is not None and saturation not in SATURATION_VERDICTS:
                raise ValueError(
                    f"saturation must be one of {SATURATION_VERDICTS}, got {saturation!r}"
                )
            defaults["saturation"] = saturation
        # OME-2159: the same sentinel as `provenance`, for the same reason — the Engine seed
        # passes explicit None to CLEAR a Benchmark Overview the Engine no longer publishes.
        if not isinstance(overview, _Unset):
            defaults["overview"] = overview
        if visibility is not None:
            # WHY conditional (OME-894): seeding runs on every deploy, and an omitted visibility
            # must mean "leave it alone" rather than "reset to public" — otherwise a routine
            # deploy silently un-privates a running challenge. Stated explicitly, it still writes,
            # so a mis-seeded private board can be flipped back.
            defaults["visibility"] = visibility
        benchmark, _ = await Benchmark.update_or_create(defaults=defaults, id=benchmark_id)
        if revision is not None:
            await record_revision(
                benchmark_id,
                revision,
                None if isinstance(case_count, _Unset) else case_count,
            )
        return benchmark_to_schema(benchmark)

    async def has_registered_revision(self) -> bool:
        """Has any benchmark row ever been registered with an Engine revision?

        INVARIANT: only a benchmark the Engine publishes carries a revision — the retained
        legacy demo entries have none — so a False answer means no successful Engine seed has
        ever run against this database (OME-904).
        """

        return await Benchmark.filter(revision__isnull=False).exists()

    async def set_visibility(self, benchmark_id: str, visibility: Visibility) -> bool:
        """Set an EXISTING benchmark's visibility, touching nothing else. False if absent.

        FEATURE: OME-894 — visibility is deployment-owned, so applying it must not depend on the
        Engine catalogue answering. `register_benchmark` needs a display name and would create the
        row; this updates one column of a row that already exists and never creates one, so
        benchmark existence and text stay Engine-owned (OME-904).
        """
        updated = await Benchmark.filter(id=benchmark_id).update(visibility=visibility)
        return bool(updated)

    async def list_benchmarks(self) -> list[BenchmarkSchema]:
        rows = await Benchmark.all().order_by("id")
        return [benchmark_to_schema(benchmark) for benchmark in rows]

    async def _resolve_existing(
        self,
        idempotency_key: str | None,
        content_hash: str,
    ) -> Score | None:
        # A key returns only the target's identity. `_resolve_owned` checks the board and
        # caller before loading an active score. A content lookup never needs a released row.
        # Shared by the pre-insert check and the post-IntegrityError race handler —
        # idempotency_key (a fast path keyed to one client's retry) takes priority
        # when present; content_hash is the unconditional backstop (OME-391 / C28).
        now_ts = datetime.now(UTC)
        if idempotency_key is not None:
            linked = await IdempotencyKey.get_or_none(
                key=idempotency_key,
                expires_at__gt=now_ts,
            )
            if linked is not None and _mapping_is_ours(idempotency_key, linked):
                target = await _key_identity(linked)
                if target is not None:
                    return target

        return await Score.get_or_none(content_hash=content_hash)

    async def _resolve_owned(
        self,
        idempotency_key: str | None,
        content_hash: str,
        *,
        per_submitter: bool,
        submitted_by: str | None,
        identity_verified: bool,
        resolved: Score | None = None,
        benchmark_id: str | None = None,
    ) -> tuple[Score | None, Score | None]:
        # INVARIANT (OME-894): a KEY-resolved row is returned only when this caller may READ it.
        # `_scoped_idempotency_key` reserves the server-owned namespaces going forward, and `0009`
        # clears
        # what was already there, but neither can vouch for the ROLLOUT WINDOW: the migrate Job is
        # a `pre-upgrade` hook, so it completes before the new pods roll, and old replicas keep
        # storing client keys verbatim until they terminate. A row written in that window outlives
        # the migration. Checking ownership here makes the isolation hold whatever the table
        # contains, which the prefix alone cannot (review of PR #719).
        #
        # WHY a wrapper rather than parameters on `_resolve_existing`: that method is the shared
        # primitive for the pre-insert check and the IntegrityError handler, and its signature is
        # pinned by a prior test. The ownership rule belongs to the private-board caller anyway,
        # not to key resolution in general.
        existing = resolved or await self._resolve_existing(idempotency_key, content_hash)
        if existing is None:
            return None, None
        # INVARIANT: PRIVACY IS DECIDED FIRST, and a private target is refused outright — the
        # caller's claimed ownership never enters into it. An earlier version short-circuited on
        # `existing.submitted_by == submitted_by` before this test, and under `auth_mode=disabled`
        # the body's `submitted_by` is trusted, so naming the victim was enough to be handed their
        # private row through a stale public mapping (review of PR #719).
        #
        # The genuine owner loses only the KEY fast path: the per-submitter content hash below can
        # match nobody but them, so their retry still replays. That is a far smaller price than
        # trusting an unverified string, and it needs no verified-identity plumbing down here.
        #
        # The privacy read comes FIRST and decides which rule applies.
        own = _owned_by_caller(existing, submitted_by, benchmark_id)
        if await self._links_to_a_private_board(existing):
            # A private target is honoured ONLY for its verified owner. An earlier revision refused
            # every private target outright, because `submitted_by` is forgeable under
            # `auth_mode=disabled` and comparing it meant nothing — but that broke `same key
            # replays the original` on every private board, which is the contract a key exists to
            # provide and the content hash cannot (it only catches an IDENTICAL retry).
            #
            # `identity_verified` is what makes the comparison sound: an unverified caller never
            # reaches it, so claiming the victim's address buys nothing. Note a private-board
            # request always arrives verified — `submit()` refuses it otherwise — so this gate
            # bites only on a PUBLIC request whose key points at a private row (review of #719).
            honour = identity_verified and submitted_by is not None and own
        else:
            # A public target is honoured as the caller's own score, or as the content match
            # itself (the ordinary public replay). A key leading to anyone else's score is not
            # (OME-1728); `_caller_key` normally drops such a key first, this covers a race.
            honour = own or (not per_submitter and existing.content_hash == content_hash)
        if honour:
            if idempotency_key is not None:
                existing = await _load_key_target(existing, own)
            return existing, None
        # AIDEV-NOTE: passing None for the key deliberately re-runs the SAME method down its
        # content-hash branch — the only other way in. On a private board that hash carries the
        # submitter, so it can match nobody but the caller; on a public one it is the ordinary
        # recipe hash and matching a public row is correct. Either way it skips the re-bind, which
        # must not move a mapping pointing at a row this caller could not read.
        #
        # Returning the refused row alongside the fallback is what lets `submit()` reclaim THIS
        # key's slot without clobbering a mapping some concurrent request bound in the meantime.
        # INVARIANT: the fallback passes the SAME privacy gate as the key path above. It used to
        # return whatever the content hash found, ungated — so a stale public hash matching a
        # now-private row handed that row over, url4 and metadata included. The key path was gated
        # and the fallback beside it was not (review of PR #719).
        fallback = await self._resolve_existing(None, content_hash)
        # INVARIANT: private keys are scoped to a submitter across boards. Only a different
        # submitter can poison that slot. A concurrent binding on another board stays valid.
        reclaim = per_submitter and existing.submitted_by != submitted_by
        return await self._readable_by(
            fallback, submitted_by=submitted_by, identity_verified=identity_verified
        ), existing if reclaim else None

    async def _readable_by(
        self,
        score: Score | None,
        *,
        submitted_by: str | None,
        identity_verified: bool,
    ) -> Score | None:
        """`score`, or None when this caller may not read it.

        One definition of "may read", so a second return path cannot quietly skip it. A public row
        is readable by anyone; a private one only by its verified owner.
        """
        if score is None or not await self._links_to_a_private_board(score):
            return score
        if identity_verified and submitted_by is not None and score.submitted_by == submitted_by:
            return score
        return None

    async def _check_historical_withdrawals(
        self, connection: Any, submission: ScoreSubmission, previous_hash: str, content_hash: str
    ) -> None:
        # FEATURE: OME-1728 — a withdrawal moved the run's hash to `released_content_hash`, which
        # freed it for other submitters. Both identities are checked, so a board flip since the
        # withdrawal cannot hide it.
        # A board flip changes recipe identity. Inspect only the credited submitter's rows.
        # INVARIANT: lock even an active match, on either board's hash. A withdrawal in flight
        # moves that hash to `released_content_hash` in the same statement, and PostgreSQL
        # re-checks this whole condition after the lock wait, so the moved row still matches.
        # The current hash matters too: a duplicate retry whose lookup ran before the first
        # submission committed reaches this point while the owner withdraws that row.
        hashes = (content_hash, previous_hash)
        matches = await (
            Score.filter(
                Q(content_hash__in=hashes) | Q(released_content_hash__in=hashes),
                submitted_by=submission.submitted_by,
            )
            .using_db(connection)
            .select_for_update(no_key=True)
            .only("withdrawn_at")
        )
        for match in matches:
            _require_active_score(match)
        await self._check_legacy_withdrawals(connection, submission)

    async def _check_legacy_withdrawals(self, connection: Any, submission: ScoreSubmission) -> None:
        revision = _resolve_benchmark_revision(submission)
        # PostgreSQL indexes (benchmark_id, spec_id, submitted_at) and SQLite (benchmark_id,
        # score). The other recipe fields narrow the candidates before any row lock. NULL
        # revision may carry legacy metadata.
        candidates = await (
            Score.filter(
                Q(content_hash__isnull=True) | Q(correct_questions__not_isnull=True),
                Q(benchmark_revision__isnull=True) | Q(benchmark_revision=revision),
                benchmark_id=submission.benchmark_id,
                spec_id=submission.spec_id,
                submitted_by=submission.submitted_by,
                url4_expression=submission.url4_expression,
                score=submission.score,
                total_questions=submission.total_questions,
            )
            .using_db(connection)
            .only("id", "content_hash", "released_content_hash", "correct_questions")
        )
        for candidate in candidates:
            if not _has_legacy_digest(candidate, submission, revision):
                continue
            rows = Score.filter(id=candidate.id).using_db(connection)
            # Lock before checking withdrawal, even for an active pre-hash row. Read only the
            # timestamp here: malformed SQLite JSON on an active row cannot block insertion.
            retained = await rows.select_for_update(no_key=True).only("withdrawn_at").first()
            if retained is None or retained.withdrawn_at is None:
                continue
            try:
                matches = await self._matches_legacy_fields(rows, submission, revision)
            except FieldError as exc:
                # WHY: unreadable SQLite JSON cannot rule out a retry of this owner's
                # withdrawn run. All other identity checks have already passed.
                raise ScoreWithdrawn from exc
            if matches:
                raise ScoreWithdrawn

    async def _matches_legacy_fields(
        self, rows: QuerySet[Score], submission: ScoreSubmission, revision: str | None
    ) -> bool:
        row = await rows.only("benchmark_revision", "ran_with_providers").get()
        if row.ran_with_providers != submission.ran_with_providers:
            return False
        stored_revision = row.benchmark_revision
        if not stored_revision:
            # Only pre-revision rows need the optional revision from historical JSON. For
            # those rows corrupt metadata must fail closed if the provider list also matches.
            stored_revision = _metadata_revision((await rows.only("metadata").get()).metadata)
        return stored_revision == revision

    async def _insert_new_score(
        self,
        connection: Any,
        *,
        submission: ScoreSubmission,
        content_hash: str,
        previous_hash: str | None,
        stored_key: str | None,
        refused: Score | None,
        now_ts: datetime,
        expires_at: datetime,
    ) -> Score:
        """Write the row and bind its idempotency key, inside the caller's transaction."""
        if previous_hash is not None:
            await self._check_historical_withdrawals(
                connection, submission, previous_hash, content_hash
            )
        if stored_key is not None:
            # Clear only what this request is entitled to clear: an EXPIRED mapping, or the exact
            # row `_resolve_owned` observed and refused.
            #
            # WHY not simply `filter(key=stored_key).delete()`: two requests sharing a key but
            # carrying different recipes both clear the precheck, and an unconditional delete lets
            # the second remove the mapping the first just bound — both insert, both report
            # `created`, and the key ends up on the last writer, breaking same-key-replays-original.
            # Narrowing to the observed row leaves a concurrent rebind standing, so this insert
            # trips the unique constraint and replays it through the caller's handler, which is the
            # correct outcome (review of PR #719).
            #
            # WHY expiry is still cleared unconditionally: an expired mapping is nobody's, and
            # leaving it would deny the write for the rest of its TTL.
            reclaimable = Q(expires_at__lte=now_ts)
            if refused is not None:
                reclaimable = reclaimable | Q(score_id=refused.pk)
            if stored_key.startswith(RESERVED_KEY_PREFIXES):
                # A reserved-namespace row without our scheme is a legacy or old-replica mapping.
                # The lookup refuses to honour it — and it must also be RECLAIMABLE, or it silently
                # denies this caller their own write for the rest of its TTL. That is the same
                # denial the narrowed reclaim was written to avoid, reintroduced one layer up by
                # the provenance gate; caught by two of this PR's own tests (review of PR #719).
                #
                # The slot is the caller's by construction: `sfp-` is derived from their verified
                # identity, `sfu-` from their own key. Reclaiming it takes nothing from anyone else.
                reclaimable = reclaimable | Q(scheme__isnull=True) | ~Q(scheme=KEY_SCHEME)
            await IdempotencyKey.filter(reclaimable, key=stored_key).using_db(connection).delete()

        await self._precheck_copy_claim(
            connection, submission.frozen_copy_id, other_than=None, same_recipe=content_hash
        )
        # FEATURE: OME-1596 — every `authors_metadata` key must be credited on the row being
        # written. Checked before the insert, inside its transaction, so a refusal writes nothing.
        if submission.authors_metadata is not None:
            credit_line = _resolved_authors(submission.authors, submission.submitted_by)
            problems = unmatched_author_keys(submission.authors_metadata, credit_line)
            if problems:
                raise AuthorsMetadataMismatch(problems)
        score = await Score.create(
            using_db=connection, **_submission_to_kwargs(submission, content_hash)
        )

        if stored_key is not None:
            await self._bind_new_key(connection, stored_key, score, submission, expires_at)
        return score

    async def _bind_new_key(
        self,
        connection: Any,
        stored_key: str,
        score: Score,
        submission: ScoreSubmission,
        expires_at: datetime,
    ) -> None:
        """Bind `stored_key` to the new score, unless a concurrent request bound it first.

        FEATURE: OME-1728 — a key someone else won stays theirs, and this insert keeps no key.
        A key the caller's own score won raises the unique clash, so `submit` replays that score.
        """
        new_binding = IdempotencyKey(
            key=stored_key, score=score, expires_at=expires_at, scheme=KEY_SCHEME
        )
        await IdempotencyKey.bulk_create([new_binding], using_db=connection, ignore_conflicts=True)
        binding = await IdempotencyKey.filter(key=stored_key).using_db(connection).first()
        if binding is None or getattr(binding, "score_id") == score.id:
            return
        bound = await _key_identity(binding)
        if bound is not None and _owned_by_caller(
            bound, submission.submitted_by, submission.benchmark_id
        ):
            raise IntegrityError("retry key bound to the caller's own score meanwhile")

    async def _caller_key(
        self, stored_key: str | None, submission: ScoreSubmission, *, per_submitter: bool
    ) -> str | None:
        """`stored_key`, or None when it leads to a score that is not the caller's own here.

        FEATURE: OME-1728 — an ignored key matches the request by its content, as if it carried
        none, and stays bound to its first score. A foreign row in the caller's private slot is a
        poisoned mapping rather than a shared key, so it is kept for `_resolve_owned` to refuse
        and reclaim, as before.
        """
        if stored_key is None:
            return None
        binding = await IdempotencyKey.get_or_none(key=stored_key, expires_at__gt=datetime.now(UTC))
        if binding is None or not _mapping_is_ours(stored_key, binding):
            return stored_key
        bound = await _key_identity(binding)
        keep = (
            bound is None
            or _owned_by_caller(bound, submission.submitted_by, submission.benchmark_id)
            or (per_submitter and bound.submitted_by != submission.submitted_by)
        )
        return stored_key if keep else None

    async def _confirm_replayable_with_key(
        self,
        existing: Score,
        submission: ScoreSubmission,
        *,
        content_hash: str,
        replay_key: str | None,
        per_submitter: bool,
        identity_verified: bool,
    ) -> Score | None:
        """Settle a racing retry key before editing or acknowledging a content match."""
        claim_key = replay_key is not None and existing.content_hash == content_hash
        transaction = (
            in_transaction(connection_name=DEFAULT_CONNECTION) if claim_key else nullcontext()
        )
        async with transaction as connection:
            if claim_key and replay_key is not None:
                await self._revalidate_visibility(
                    submission.benchmark_id, per_submitter, connection=connection, lock=True
                )
                winner = await self._reserve_replay_key(
                    replay_key, existing, connection, submission
                )
                # Reuse the normal owner/scope check even when a different board won a global
                # key. A missing/deleted or unreadable winner takes the usual content fallback.
                matched, _ = await self._resolve_owned(
                    replay_key,
                    content_hash,
                    per_submitter=per_submitter,
                    submitted_by=submission.submitted_by,
                    identity_verified=identity_verified,
                    resolved=winner,
                    benchmark_id=submission.benchmark_id,
                )
                if matched is None:
                    return None
                if winner is None:
                    # The candidate disappeared before we could reserve its key. A fallback
                    # found a replacement. Retry before acknowledging or editing it unbound.
                    raise ConcurrentScoreUpdate("the matched submission was replaced")
                existing = matched
            confirmed = await self._confirm_replayable(
                existing,
                submission,
                content_hash=content_hash,
                per_submitter=per_submitter,
                identity_verified=identity_verified,
            )
            return confirmed

    async def _confirm_replayable(
        self,
        existing: Score,
        submission: ScoreSubmission,
        *,
        content_hash: str,
        per_submitter: bool,
        identity_verified: bool,
    ) -> Score | None:
        """Re-check both boards before a replay leaves: the request's, and the ROW's.

        Returns None when the matched row was deleted while the replay waited on it: nothing
        stored matches any more, and the caller treats the submission as new.

        INVARIANT: these are not the same benchmark. A global public key resolves by key alone, so
        it can return a row belonging to a DIFFERENT board — and revalidating only
        `submission.benchmark_id` then passed a row whose own board had just turned private.
        Reproduced: key resolves a victim row on board B, request targets board A, B flips, A is
        unchanged, and B's row goes out with its metadata (review of PR #719).

        The privacy gate in `_resolve_owned` does read the row's board, but it runs BEFORE the
        flip. This is the same gate re-applied after the final visibility decision.
        """
        await self._revalidate_visibility(submission.benchmark_id, per_submitter)
        readable = await self._readable_by(
            existing,
            submitted_by=submission.submitted_by,
            identity_verified=identity_verified,
        )
        if readable is None:
            raise BenchmarkVisibilityChanged(cast(str, getattr(existing, "benchmark_id")))

        # INVARIANT: a public content hash is global across submitters. Requiring the SAME stored
        # hash, benchmark and submitter prevents someone who copied another team's candidate (or
        # merely reused its idempotency key) from rewriting that team's credit. In production the
        # submitter is mesh-verified; disabled mode explicitly trusts this field for development.
        #
        # This guard is the ONLY thing standing between a replay and `_replay_updates`' field
        # allowlist — read that function before widening either.
        same_candidate_owner = (
            existing.content_hash == content_hash
            and cast(str, getattr(existing, "benchmark_id")) == submission.benchmark_id
            and submission.submitted_by is not None
            and existing.submitted_by == submission.submitted_by
        )
        # A CHEAP PRE-CHECK ONLY. It decides whether this replay is worth a transaction; it does
        # NOT decide what gets written. `existing` was read before the lock, so every value it
        # carries may be stale by the time the write lands — see the recompute below.
        if not (_replay_updates(submission, existing) if same_candidate_owner else {}):
            # INVARIANT (review of PR #1079, round 3): a replay that writes nothing still waits
            # for an in-flight delete of its row. Answering from the unlocked read told the
            # submitter "already stored" while `delete_scores` was committing that row's removal
            # (reproduced on PostgreSQL). If the row is gone once the wait ends, `submit` stores
            # the submission as new instead, so what the submitter is told is true.
            if not await self._replayed_row_survives(existing.id, submission.submitted_by):
                return None
            # INVARIANT (review of PR #1079, round 4): the wait can be long, and it locks only
            # the Score row, so the board may turn private while it waits. The decision that
            # releases the stored row is therefore taken again AFTER the wait, on fresh state:
            # the request's board and the row's own board, as above. Reproduced on PostgreSQL:
            # without this a replay returned the full score, url4 included, under stale rules.
            await self._revalidate_visibility(submission.benchmark_id, per_submitter)
            readable = await self._readable_by(
                existing,
                submitted_by=submission.submitted_by,
                identity_verified=identity_verified,
            )
            if readable is None:
                raise BenchmarkVisibilityChanged(cast(str, getattr(existing, "benchmark_id")))
            return readable

        try:
            async with in_transaction(connection_name=DEFAULT_CONNECTION) as connection:
                # This is now a write path. Take the same benchmark lock as insertion so a
                # visibility flip cannot turn a public, unverified replay into a private-row
                # mutation mid-write.
                await self._revalidate_visibility(
                    submission.benchmark_id,
                    per_submitter,
                    connection=connection,
                    lock=True,
                )
                settled = await self._apply_replay_updates(
                    submission,
                    connection,
                    score_id=existing.id,
                    content_hash=content_hash,
                )
        except IntegrityError:
            # The only unique rule a replay's fills can break is one copy, one score (OME-1596):
            # a concurrent claim won after the pre-check. Anything else stays the error it was.
            await self._refuse_claimed_copy(submission.frozen_copy_id, other_than=existing.id)
            raise

        for name, value in settled.items():
            setattr(readable, name, value)
        return readable

    async def _replayed_row_survives(self, score_id: Any, caller: str | None) -> bool:
        """Wait out any in-flight delete of ``score_id``, then say whether the row still exists.

        A short transaction takes `FOR NO KEY UPDATE` on the row: it conflicts with the
        `FOR UPDATE` a delete holds, so it blocks until that delete commits or rolls back, and
        costs nothing when no delete is running. A replay reserving a key already has an outer
        transaction, which keeps this lock until the key and its replay commit together.

        INVARIANT: a MODEL projection (`.only("id").first()`), never `exists()` or `values()`,
        which build a fresh query and silently drop the lock (the trap the benchmark-lock query's
        docstring records).

        INVARIANT (OME-1728): a row someone else withdrew while this request waited is gone for
        the caller, who then stores its own score. Only the owner's own retry answers 410.
        """
        async with in_transaction(connection_name=DEFAULT_CONNECTION) as connection:
            row = await (
                Score.filter(id=score_id)
                .using_db(connection)
                .select_for_update(no_key=True)
                .only("id", "withdrawn_at", "submitted_by")
                .first()
            )
        if row is not None and row.withdrawn_at is not None and row.submitted_by != caller:
            return False
        _require_active_score(row)
        return row is not None

    async def _apply_replay_updates(
        self,
        submission: ScoreSubmission,
        connection: Any,
        *,
        score_id: Any,
        content_hash: str,
    ) -> dict[str, object]:
        """Decide and write the replay's corrections against the LOCKED row. Returns what it holds.

        INVARIANT: the fill-only rule of `_replay_updates` is a check-then-act, so it is only
        sound against a row this transaction holds a lock on. The first version decided from a
        `Score` loaded before the transaction and then wrote with a filter on identity columns
        alone — `id`, `benchmark_id`, `content_hash`, `submitted_by`, none of which change when
        `models` is filled. Two same-owner replays could therefore both observe a null and both
        pass the filter, so the second silently replaced the first and flipped the entry's
        published openness (review of PR #922, round 2).

        WHY the recompute rather than a `models IS NULL` predicate on the update: the three
        correctable fields share one statement and one `updated != 1` refusal, so a predicate
        that fails for a concurrently-filled `models` would also reject a legitimate `authors`
        or `metadata` correction riding the same request.

        WHY it returns the settled values: the caller's response must report what the row HOLDS.
        After a concurrent fill this request writes nothing, and echoing back its own rejected
        claim would tell the client its routes were stored when another replay's were.
        """
        locked = await self.replay_row_query(
            score_id=score_id,
            benchmark_id=submission.benchmark_id,
            content_hash=content_hash,
            submitted_by=submission.submitted_by,
            connection=connection,
        ).first()
        locked = _active_replay_row(locked)
        updates = _replay_updates(submission, locked)
        _settle_authors_metadata(updates, locked)
        _validate_proposed_paper_metadata(updates, locked)
        if updates.get("frozen_copy_id") is not None:
            await self._precheck_copy_claim(
                connection, cast(str, updates["frozen_copy_id"]), other_than=locked.id
            )
        # FEATURE: OME-1307 — authors and paper link are replaced when given, so a resubmit that
        # really changes one is an edit: it dates the row and writes one `resubmit` event, in this
        # same locked transaction. `enriched_at` is a separate stamp and is not touched by them.
        metadata_changes = _metadata_changes(locked, updates)
        stamp: dict[str, datetime] = {}
        if updates:
            now = datetime.now(UTC)
            await record_prior_frontier_state(connection, locked, updates, now=now)
            if metadata_changes:
                stamp["metadata_updated_at"] = now
            updated = await (
                Score.filter(id=locked.id).using_db(connection).update(**updates, **stamp)
            )
            if updated != 1:
                raise ConcurrentScoreUpdate("deduplicated score changed while updating metadata")
            if metadata_changes:
                await _log_metadata_event(
                    connection,
                    locked,
                    metadata_changes,
                    source="resubmit",
                    edited_by=cast(str, locked.submitted_by),
                    edited_at=now,
                )

        settled: dict[str, object] = {
            field: updates.get(field, getattr(locked, field)) for field in _REPLAY_FIELDS
        }
        # A PATCH may have changed the note while this replay waited. Report it without
        # adding it to the fields a replay can write.
        settled["variant_note"] = locked.variant_note
        settled["metadata_updated_at"] = stamp.get(
            "metadata_updated_at", locked.metadata_updated_at
        )
        return settled

    def replay_row_query(
        self,
        *,
        score_id: Any,
        benchmark_id: str,
        content_hash: str,
        submitted_by: str | None,
        connection: Any = None,
    ) -> QuerySet[Score]:
        """The locking re-read `_apply_replay_updates` runs, exposed so a test can render its SQL.

        INVARIANT: a MODEL projection, and `select_for_update()` applied last. `values()` and
        `values_list()` build a fresh query without copying the lock state, so projecting drops
        `FOR UPDATE` silently — no error, no lock, and a claim in the docstring that nothing
        checks. SQLite implements no row lock at all, so the only way to hold this claim is to
        render the query on the asyncpg dialect: `test_the_replay_row_read_really_locks_the_row`.

        The filter re-proves the full identity under the lock. A withdrawal moves the hash
        while the replay waits. Match that released hash only on a withdrawn row so
        `_active_replay_row` can refuse it with 410 before any edit.
        """
        rows = Score.filter(
            Q(content_hash=content_hash)
            | Q(withdrawn_at__isnull=False, released_content_hash=content_hash),
            id=score_id,
            benchmark_id=benchmark_id,
            submitted_by=submitted_by,
        )
        if connection is not None:
            rows = rows.using_db(connection)
        return rows.select_for_update()

    def metadata_row_query(self, score_id: Any, *, connection: Any = None) -> QuerySet[Score]:
        """The locking re-read `patch_metadata` runs, exposed so a test can render its SQL.

        INVARIANT: a MODEL projection, and `select_for_update()` applied last, for the reason
        `replay_row_query` records: `values()` and `values_list()` drop the lock silently, and
        SQLite implements no row lock, so only the rendered SQL proves it.
        """
        rows = Score.filter(id=score_id)
        if connection is not None:
            rows = rows.using_db(connection)
        return rows.select_for_update()

    async def patch_metadata(
        self,
        score_id: UUID,
        *,
        edited_by: str,
        changes: Mapping[str, object],
        benchmark_id: str,
        expect_private: bool,
    ) -> ScoreSchema | None:
        """Apply a submitter's edit of the credit fields, and return the score as it now is.

        Returns None when the score no longer exists. The CALLER has already established that
        ``edited_by`` owns the row; ownership never changes, so it is not re-proved under the lock.

        INVARIANT: one transaction, against the LOCKED row. The no-change decision and the event's
        old values both come from that read, so two parallel edits apply in some order and the log
        chains without a gap. A request that changes nothing writes nothing, and leaves
        `metadata_updated_at` alone.

        INVARIANT: only the credit fields (`authors`, `paper_url`, and since OME-1596
        `authors_metadata` and `paper_metadata`) can be written here, and none of them touches
        `enriched_at`, the ranking inputs or `content_hash`: all are display-only.

        INVARIANT: the board is re-checked INSIDE the transaction, first and under its lock, the way
        the resubmit path does. The route decided who may edit from a read taken before this
        transaction, and a flip to private in between would otherwise let a caller that was never
        verified mutate a private row. ``expect_private`` is what that decision assumed; a mismatch
        refuses with `BenchmarkVisibilityChanged` and the caller retries on a consistent view.
        The board is locked BEFORE the score row, the same order the resubmit path takes.
        """
        async with in_transaction(connection_name=DEFAULT_CONNECTION) as connection:
            await self._revalidate_visibility(
                benchmark_id, expect_private, connection=connection, lock=True
            )
            locked = await self.metadata_row_query(score_id, connection=connection).first()
            if locked is None or locked.withdrawn_at is not None:
                return None
            proposed = _patch_proposal(changes)
            _settle_authors_metadata(proposed, locked)
            _validate_proposed_paper_metadata(proposed, locked)
            applied = _metadata_changes(locked, proposed)
            if applied:
                stamp = datetime.now(UTC)
                await (
                    Score.filter(id=locked.id)
                    .using_db(connection)
                    .update(**applied, metadata_updated_at=stamp)
                )
                await _log_metadata_event(
                    connection,
                    locked,
                    applied,
                    source="patch",
                    edited_by=edited_by,
                    edited_at=stamp,
                )
                for name, value in {**applied, "metadata_updated_at": stamp}.items():
                    setattr(locked, name, value)
        # Field names only: the values are author emails.
        logger.info(
            "score metadata patch score_id=%s fields=%s status=%s",
            score_id,
            ",".join(applied) or "-",
            "changed" if applied else "unchanged",
        )
        return _score_to_schema(locked)

    async def metadata_events(self, score_id: UUID) -> list[ScoreMetadataEventSchema]:
        """A score's edit log, newest first. Empty for a score that was never edited.

        The id is the tiebreaker, so two events with the same timestamp always come back in the
        same order (the order itself is arbitrary, since ids are random, but it is stable).
        """
        rows = await ScoreMetadataEvent.filter(score_id=score_id).order_by("-edited_at", "-id")
        return [ScoreMetadataEventSchema.model_validate(row, from_attributes=True) for row in rows]

    async def _insert_reproduction(
        self,
        score_id: UUID,
        *,
        reproduced_by: str,
        submission: ReproductionSubmission,
        benchmark_id: str,
        expect_private: bool,
    ) -> ScoreReproduction:
        """The insert of `record_reproduction`, with the board re-checked first, under its lock.

        WHY a method of its own: the re-check dominates the insert and every exit after it, which
        `test_visibility_exit_guard` can see only when the transaction is not wrapped in the unique
        clash handling of the caller. The board is locked BEFORE any score-side write, the order
        `patch_metadata` takes.
        """
        async with in_transaction(connection_name=DEFAULT_CONNECTION) as connection:
            await self._revalidate_visibility(
                benchmark_id, expect_private, connection=connection, lock=True
            )
            source = await self.metadata_row_query(score_id, connection=connection).first()
            _require_active_score(source)
            row = await ScoreReproduction.create(
                using_db=connection,
                score_id=score_id,
                reproduced_by=reproduced_by,
                run_id=submission.run_id,
                frozen_copy_id=submission.frozen_copy_id,
                client_version=submission.client.version,
            )
        return row

    async def record_reproduction(
        self,
        score_id: UUID,
        *,
        reproduced_by: str,
        submission: ReproductionSubmission,
        benchmark_id: str,
        expect_private: bool,
    ) -> tuple[ReproductionSchema, bool] | None:
        """Store one reproduction; return it and whether it is NEW, or None if the score is gone.

        The CALLER has checked that the score is `complete`, that the body matches it, and that
        ``reproduced_by`` may see it. The board is the one thing re-proved here, under its lock.

        INVARIANT: insert first, and on a unique `(score_id, run_id)` clash re-read the row. A
        pre-check would lose a race to a second request with the same run (R18, R22). Only the
        identity that recorded the row gets it back; any other gets `ReproductionRunIdConflict`,
        which carries nothing about it.

        INVARIANT: ``expect_private`` is what the route's access decision assumed. A mismatch under
        the lock refuses with `BenchmarkVisibilityChanged`, as `patch_metadata` does.

        WHY None: the score was deleted before the insert. That is a 404, not an unavailable store
        (`IntegrityError` subclasses `OperationalError`, which the route maps to 503).
        """
        try:
            row = await self._insert_reproduction(
                score_id,
                reproduced_by=reproduced_by,
                submission=submission,
                benchmark_id=benchmark_id,
                expect_private=expect_private,
            )
            created = True
        except ScoreWithdrawn:
            return None
        except IntegrityError:
            existing = await ScoreReproduction.get_or_none(
                score_id=score_id, run_id=submission.run_id
            )
            if existing is None:
                if not await Score.exists(id=score_id):
                    return None
                raise
            if existing.reproduced_by != reproduced_by:
                raise ReproductionRunIdConflict(submission.run_id) from None
            row, created = existing, False
        # The score id and the outcome only: the identity is an email.
        logger.info(
            "score reproduction score_id=%s status=%s",
            score_id,
            "created" if created else "existing",
        )
        return ReproductionSchema.model_validate(row, from_attributes=True), created

    async def _insert_regrade(
        self, submission: ScoreSubmission, kwargs: dict[str, object]
    ) -> Score | None:
        """The insert of `regrade`, with the board re-checked public first, under its lock.

        WHY a method of its own: the same reason `_insert_reproduction` records — the re-check must
        dominate the insert and every exit after it, which `test_visibility_exit_guard` can see
        only when the transaction is not wrapped in the caller's unique clash handling.
        """
        async with in_transaction(connection_name=DEFAULT_CONNECTION) as connection:
            await self._revalidate_visibility(
                submission.benchmark_id, False, connection=connection, lock=True
            )
            # INVARIANT: one PATCH can change all credit fields and the note together.
            # Copy them from the same locked source as the unrounded cost claim.
            source = (
                await claim_rows("submitted_at", "models", "submitted_by", *_METADATA_FIELDS)
                .filter(id=kwargs["regraded_from_id"], benchmark_id=submission.benchmark_id)
                .using_db(connection)
                .select_for_update()
                .first()
            )
            if source is None:
                return None
            kwargs.update({field: getattr(source, field) for field in _METADATA_FIELDS})
            row = await _create_regrade_with_history(connection, source, kwargs)
            # Insert first so active duplicates retain their specific refusals.
            await self._check_regrade_withdrawals(connection, submission, source.submitted_by)
        return row

    async def _check_regrade_withdrawals(
        self, connection: BaseDBAsyncClient, submission: ScoreSubmission, owner: str | None
    ) -> None:
        # INVARIANT: the source's submitter owns the result, even when someone else regrades it.
        if owner is not None:
            credited = submission.model_copy(update={"submitted_by": owner})
            await self._check_historical_withdrawals(
                connection,
                credited,
                _content_hash(credited, per_submitter=True),
                _content_hash(credited),
            )

    async def regrade(
        self, source: Score, submission: ScoreSubmission, *, regraded_by: str
    ) -> ScoreSchema | None:
        """Store ``submission`` as ``source``'s one re-grade at its revision; None if it is gone.

        FEATURE: OME-1909 — a re-grade is a NEW row, not an edit of the source. The result
        (score, revision, client) is the replay's; everything that says WHO is the source's, and so
        are the cost and the submission time.

        WHY the cost is the source's: a replay serves every Candidate answer from the pinned
        cache, so it reports an unpriced `partial` with no amount. Stored as is, every re-graded
        entry would leave the cost ranking for good (one re-grade per source per revision), though
        the source knows what the Candidate run spent. Example: a source at 12.34 / `complete`
        re-graded by a replay at None / `partial` stores 12.34 / `complete`.

        Stages:
        0. Refuse a replay that is not at the board's registered revision, or that is at the
           source's own revision (`RegradeNotCurrent`). Example: the source ranked at `rev-1`, the
           board moved to `rev-2`; only a replay resolving to `rev-2` is accepted. The revision is
           resolved the way a submission's is, so one named only in `metadata` counts.
        1. Build the row from the replay with the normal submission mapping, then overwrite the
           submitter with the source's `submitted_by`,
           `verified_by_screamingface` with the source's flag and `submitted_at` with the source's
           (owner, 2026-11-20). WHY the time: tied specs rank by the earlier claim, and the
           frontier trend is built by date. Dating rows at re-grade time would rank 130 old
           entries in batch order and put them all on one day. Within one spec the newest
           submission still wins, so a fresh run at the new revision replaces it.
        2. Clear the frozen copy, its capture status and its case digest. The copy belongs to the
           source (one copy, one score, OME-1596), and the digest is only ever set with a status.
        3. Lock the active source and copy its current credit, note and cost before inserting.
           Return None if the source is gone. Roll back if the credited owner
           withdrew this exact result under a previous recipe identity (`_insert_regrade`).
        4. On a unique clash, ask the database what lost: this source's re-grade at this revision
           (`SourceAlreadyRegraded`, naming the re-grade that exists), the same result already on
           the board (`RegradeResultOnBoard`), a withdrawal reserving either unique key
           (`ScoreWithdrawn`), or a source deleted mid-request (None, a 404). If another
           owner released the conflicting result during this request, the re-grade can retry.

        The CALLER has checked who asks, that the source is on a public board, and that the replay
        names the source's benchmark.

        INVARIANT: let the insert decide uniqueness. Checking for a prior re-grade can race a
        second re-grade of the same source; the unique index on (`regraded_from_id`,
        `benchmark_revision`) cannot. A later revision may re-grade the same root again.
        """
        started_at = datetime.now(UTC)
        # Stage 0 — only a replay that will rank in the source's place.
        revision: str | None = _resolve_benchmark_revision(submission)
        registered, _ = await self.benchmark_scope(submission.benchmark_id)
        if registered is None or revision != registered or revision == source.benchmark_revision:
            raise RegradeNotCurrent(str(source.pk))
        # Stage 1 — the public-board recipe hash (OME-391); the caller refused a private source.
        content_hash: str = _content_hash(submission)
        kwargs: dict[str, object] = {
            **_submission_to_kwargs(submission, content_hash),
            "submitted_by": source.submitted_by,
            "verified_by_screamingface": source.verified_by_screamingface,
            "submitted_at": source.submitted_at,
            # Stage 2 — the source's frozen copy stays the source's.
            "frozen_copy_id": None,
            "capture_status": None,
            "case_digest": None,
            "regraded_from_id": source.pk,
            "regraded_by": regraded_by,
        }
        # Stage 3 and 4.
        try:
            row = await self._insert_regrade(submission, kwargs)
        except IntegrityError:
            # Fresh reads outside the failed transaction, which PostgreSQL has already aborted.
            existing: Score | None = (
                await Score.filter(regraded_from_id=source.pk, benchmark_revision=revision)
                .only("id", "withdrawn_at")
                .first()
            )
            if existing is not None:
                _require_active_score(existing)
                raise SourceAlreadyRegraded(existing.id) from None
            matching_result = (
                await Score.filter(content_hash=content_hash).only("withdrawn_at").first()
            )
            if matching_result is not None:
                _require_active_score(matching_result)
                raise RegradeResultOnBoard(str(source.pk)) from None
            if not await Score.exists(id=source.pk):
                return None
            # The conflicting run may have released its hash after the failed insert.
            async with in_transaction(connection_name=DEFAULT_CONNECTION) as connection:
                await self._check_regrade_withdrawals(connection, submission, source.submitted_by)
            await self._check_competing_withdrawal(
                submission.benchmark_id, source.submitted_by, content_hash, started_at
            )
            raise
        if row is None:
            return None
        # The score ids only: the re-grader's identity is an email.
        logger.info("score regrade source_id=%s score_id=%s", source.pk, row.pk)
        return _score_to_schema(row)

    async def reproduction_aggregate(self, score_id: UUID) -> tuple[int, datetime | None]:
        """How many reproductions a score has and when the latest was recorded, in ONE query.

        INVARIANT: derived on read, never stored on `scores`, so two records at the same moment
        cannot lose an update and a deleted score takes its count with it.
        """
        (row,) = await (
            ScoreReproduction.filter(score_id=score_id)
            .annotate(total=Count("id"), latest=Max("reproduced_at"))
            .values("total", "latest")
        )
        return row["total"], row["latest"]

    async def _precheck_copy_claim(
        self,
        connection: Any,
        frozen_copy_id: str | None,
        *,
        other_than: Any,
        same_recipe: str | None = None,
    ) -> None:
        """Refuse a copy another score already names, inside the write's transaction.

        A pre-check for a clear refusal only; the unique index is what guarantees the rule (a
        concurrent claim can commit after this read, and is mapped by `_refuse_claimed_copy`).
        A holder of the same recipe is left to the dedup path (see `_copy_held_elsewhere`).
        """
        if await _copy_held_elsewhere(frozen_copy_id, other_than, connection, same_recipe):
            raise FrozenCopyClaimed(frozen_copy_id)

    async def _refuse_claimed_copy(self, frozen_copy_id: str | None, *, other_than: Any) -> None:
        """After an index violation, raise `FrozenCopyClaimed` if a copy claim is what lost.

        WHY a fresh read and not the database error's text: the error names a constraint in a
        backend-specific message; whether another score now holds the copy is a fact to query.
        Runs outside the failed transaction, which PostgreSQL has already aborted.
        """
        if await _copy_held_elsewhere(frozen_copy_id, other_than, None):
            raise FrozenCopyClaimed(frozen_copy_id)

    async def public_score_for_pinned_cache(self, frozen_copy_id: str) -> Score | None:
        """The score that names this frozen copy; None when there is none or its board is private.

        INVARIANT (OME-894, OME-1596): read the board after the score and return the same None
        for unknown and private copies. This is an initial filter, not a visibility lock:
        the route must recheck visibility immediately before serializing the public response.
        """
        score = await Score.get_or_none(frozen_copy_id=frozen_copy_id, withdrawn_at__isnull=True)
        if score is None or await self._links_to_a_private_board(score):
            return None
        return score

    def visibility_query(
        self,
        benchmark_id: str,
        *,
        connection: Any = None,
        lock: bool = False,
    ) -> QuerySet[Benchmark]:
        """The query `_revalidate_visibility` runs, exposed so a test can render its SQL.

        INVARIANT: a MODEL projection, never `values_list()`. `select_for_update()` sets lock state
        on the QuerySet and `values_list()` builds a fresh `ValuesListQuery` without copying it, so
        projecting silently dropped `FOR UPDATE` and the lock this path claims was never taken —
        while the PR description and a review reply both said it was. `.only(...).first()` keeps it.

        WHY this is a method rather than inline: the lock cannot be observed on SQLite, so the only
        available check is rendering the SQL on the asyncpg dialect — and a test that builds its own
        query proves nothing about this one. `test_the_persist_path_really_locks_the_row` renders
        exactly what runs here (review of PR #719).
        """
        rows = Benchmark.filter(id=benchmark_id)
        if connection is not None:
            rows = rows.using_db(connection)
        if lock:
            rows = rows.select_for_update()
        return rows.only("visibility")

    async def _revalidate_visibility(
        self,
        benchmark_id: str,
        per_submitter: bool,
        *,
        connection: Any = None,
        lock: bool = False,
    ) -> None:
        """Refuse if `visibility` no longer matches what this request decided against."""
        row = await self.visibility_query(benchmark_id, connection=connection, lock=lock).first()
        # A benchmark deleted mid-flight reads as not-private, which is the same conclusion the
        # RESTRICT foreign key would force a moment later.
        still_private = row is not None and row.visibility == "private"
        if still_private != per_submitter:
            raise BenchmarkVisibilityChanged(benchmark_id)

    async def _links_to_a_private_board(self, score: Score) -> bool:
        # `benchmark_id` is the foreign key's shadow column and not a declared attribute, so it is
        # read the way every other call site in this module reads it.
        benchmark = await Benchmark.get_or_none(id=cast(str, getattr(score, "benchmark_id")))
        # Fails closed: a row whose board cannot be established is treated as private rather than
        # served. Unreachable behind the RESTRICT foreign key, kept so it cannot become reachable.
        return benchmark is None or benchmark.visibility == "private"

    async def _reserve_replay_key(
        self, key: str, candidate: Score, connection: Any, submission: ScoreSubmission
    ) -> Score | None:
        # INVARIANT: the board lock excludes a purge, but a withdrawal only locks the score.
        # Hold the score lock through confirmation so a failed replay cannot leave the new
        # key pointing to another participant's withdrawn score.
        if not await self._replayed_row_survives(candidate.id, submission.submitted_by):
            return None
        keys = IdempotencyKey.filter(key=key).using_db(connection).select_for_update()
        binding = await keys.first()
        if binding is None:
            # Different boards can concurrently claim the same public key. Wait for the unique
            # constraint, then lock the actual winner, whether our insert won or lost.
            await IdempotencyKey.bulk_create(
                [
                    IdempotencyKey(
                        key=key,
                        score=candidate,
                        expires_at=datetime.now(UTC) + IDEMPOTENCY_TTL,
                        scheme=KEY_SCHEME,
                    )
                ],
                using_db=connection,
                ignore_conflicts=True,
            )
            binding = await keys.first()
        if binding is None:
            raise ConcurrentScoreUpdate("retry key was removed while binding it")
        now = datetime.now(UTC)
        if binding.expires_at <= now:
            await (
                IdempotencyKey.filter(key=key)
                .using_db(connection)
                .update(score=candidate, expires_at=now + IDEMPOTENCY_TTL, scheme=KEY_SCHEME)
            )
        elif _mapping_is_ours(key, binding):
            # A key someone else won stays theirs, and this replay keeps its content match.
            bound = await _key_identity(binding)
            if bound is not None and _owned_by_caller(
                bound, submission.submitted_by, submission.benchmark_id
            ):
                candidate = bound
        return candidate

    async def submit(
        self,
        submission: ScoreSubmission,
        idempotency_key: str | None = None,
        *,
        identity_verified: bool = False,
    ) -> SubmitOutcome:
        """Persist a submission, or replay the one an earlier identical request created.

        `identity_verified` says whether the caller's `submitted_by` came from a trusted source
        rather than the request body. It defaults to FALSE deliberately: a call site that forgets
        it makes private boards REFUSE writes, which is loud and safe, where the opposite default
        would silently reopen the forged-write hole this argument exists to close (owner decision,
        2026-08-27). Public boards are unaffected either way.
        """
        now_ts = datetime.now(UTC)
        # INVARIANT: ONE read of `visibility`, and every decision that depends on it is taken here
        # — both the identity rule and per-submitter dedup. The route used to read it separately
        # for the identity rule, which raced the seed job (review of PR #719).
        benchmark = await Benchmark.get_or_none(id=submission.benchmark_id)
        per_submitter = benchmark is not None and benchmark.visibility == "private"
        if per_submitter and not identity_verified:
            raise PrivateBoardRequiresIdentity(submission.benchmark_id)
        content_hash = _content_hash(submission, per_submitter=per_submitter)
        # INVARIANT (OME-894): on a private board the idempotency key is scoped to its submitter.
        # `_resolve_existing` consults the key BEFORE the content hash, and the key is stored
        # globally, so without this a second participant reusing a key — guessed, observed, or
        # simply a client that reuses a constant — received the FIRST participant's stored row,
        # url4 and metadata included, and created nothing of their own. The per-submitter content
        # hash cannot help, because the key short-circuits ahead of it.
        # Public boards keep the global key: it is a client's retry token there, and its existing
        # semantics are not this ticket's to change.
        # OME-1728: a key leading to anyone else's score is then dropped (`_caller_key`).
        stored_key = await self._caller_key(
            _scoped_idempotency_key(
                idempotency_key, submission.submitted_by, per_submitter=per_submitter
            ),
            submission,
            per_submitter=per_submitter,
        )
        existing, refused = await self._resolve_owned(
            stored_key,
            content_hash,
            per_submitter=per_submitter,
            submitted_by=submission.submitted_by,
            identity_verified=identity_verified,
            benchmark_id=submission.benchmark_id,
        )
        if existing is not None:
            confirmed = await self._confirm_replayable_with_key(
                existing,
                submission,
                content_hash=content_hash,
                replay_key=stored_key if refused is None else None,
                per_submitter=per_submitter,
                identity_verified=identity_verified,
            )
            # None: the matched row was deleted while this replay waited on it. Nothing stored
            # matches any more, so the submission is new and is stored below.
            if confirmed is not None:
                return SubmitOutcome(score=_score_to_schema(confirmed), created=False)

        previous_hash = (
            _content_hash(submission, per_submitter=not per_submitter)
            if identity_verified and submission.submitted_by is not None
            else None
        )
        try:
            async with in_transaction(connection_name=DEFAULT_CONNECTION) as connection:
                # Prevention, on PostgreSQL: the lock is held until this transaction commits, so a
                # concurrent flip must wait for the insert rather than racing it. SQLite does not
                # implement the lock, so the suite exercises the revalidation behaviourally and
                # `test_the_persist_path_really_locks_the_row` renders THIS query's SQL on the
                # asyncpg dialect to prove `FOR UPDATE` is actually emitted. That check exists
                # because it once was not, unnoticed (review of PR #719).
                await self._revalidate_visibility(
                    submission.benchmark_id, per_submitter, connection=connection, lock=True
                )
                score = await self._insert_new_score(
                    connection,
                    submission=submission,
                    content_hash=content_hash,
                    previous_hash=previous_hash,
                    stored_key=stored_key,
                    refused=refused,
                    now_ts=now_ts,
                    expires_at=now_ts + IDEMPOTENCY_TTL,
                )

            return SubmitOutcome(score=_score_to_schema(score), created=True)
        except IntegrityError:
            # A concurrent request may have won the race on either constraint.
            # INVARIANT: the SCOPED key, matching the pre-insert lookup above. Using the raw key
            # here re-opened the cross-participant leak this ticket closed, for exactly the
            # concurrent case this branch exists to handle (found in review of PR #719).
            stored_key = await self._caller_key(stored_key, submission, per_submitter=per_submitter)
            existing, refused = await self._resolve_owned(
                stored_key,
                content_hash,
                per_submitter=per_submitter,
                submitted_by=submission.submitted_by,
                identity_verified=identity_verified,
                benchmark_id=submission.benchmark_id,
            )
            # Revalidated before BOTH exits, not just the replay. This branch is reached BECAUSE
            # something changed concurrently, so it is the least safe place to trust a read taken
            # before the failed insert — and the persist-path check that already passed cannot
            # speak for the time spent failing.
            #
            # WHY it must also guard the `raise`: `IntegrityError` SUBCLASSES `OperationalError`,
            # so re-raising it is caught by the route's store-unavailable handler and answered
            # `503 score store unavailable`. Nothing is unavailable — the board changed — and a
            # flip is the likeliest reason nothing resolved here, since the privacy gate stops the
            # winner's row being readable once the board is private (review of PR #719).
            if existing is not None:
                confirmed = await self._confirm_replayable_with_key(
                    existing,
                    submission,
                    content_hash=content_hash,
                    replay_key=stored_key if refused is None else None,
                    per_submitter=per_submitter,
                    identity_verified=identity_verified,
                )
                # None: the row this insert collided with was deleted meanwhile. Fall through to
                # the same refusal as when nothing resolved, never a false "already stored".
                if confirmed is not None:
                    return SubmitOutcome(score=_score_to_schema(confirmed), created=False)
            await self._revalidate_visibility(submission.benchmark_id, per_submitter)
            await self._check_unresolved_clash(submission, previous_hash, content_hash, now_ts)
            raise

    async def _check_unresolved_clash(
        self,
        submission: ScoreSubmission,
        previous_hash: str | None,
        content_hash: str,
        started_at: datetime,
    ) -> None:
        # WHY: after the insert collided, the winner may have withdrawn and moved its
        # hash before the second lookup. Its owner still gets 410, even with a copy.
        if previous_hash is not None:
            async with in_transaction(connection_name=DEFAULT_CONNECTION) as connection:
                await self._check_historical_withdrawals(
                    connection, submission, previous_hash, content_hash
                )
        # OME-1596: nothing resolved, so the clash was not a retry of this recipe. If another
        # score now names this copy, the index refused a second claim: say so, not 503.
        await self._refuse_claimed_copy(submission.frozen_copy_id, other_than=None)
        await self._check_competing_withdrawal(
            submission.benchmark_id, submission.submitted_by, content_hash, started_at
        )

    async def _check_competing_withdrawal(
        self, benchmark_id: str, owner: str | None, content_hash: str, started_at: datetime
    ) -> None:
        # Another owner's withdrawal during this request freed the conflicting result.
        # Older withdrawals cannot explain the conflict, so preserve unrelated failures.
        if await (
            Score.filter(
                benchmark_id=benchmark_id,
                released_content_hash=content_hash,
                withdrawn_at__gte=started_at,
            )
            .exclude(submitted_by=owner)
            .exists()
        ):
            raise ConcurrentScoreUpdate("the competing submission was withdrawn")

    async def get_by_idempotency_key(self, key: str) -> ScoreSchema | None:
        """Return the score a live public idempotency key points at, if any.

        INVARIANT (OME-894): this takes NO caller identity, so it cannot scope a read to an owner —
        and therefore it must never serve a private board's row. A caller that needs private access
        has an identity and belongs on `get_score` or `list_owned_entries`, both of which compare
        it. Left unguarded this was a public store method returning any score to whoever held its
        key, bypassing every check the rest of this work added; it has no production caller, which
        is the only reason that was not already a leak (self-review of PR #719).
        """
        now_ts = datetime.now(UTC)
        stored_key = _scoped_idempotency_key(key, None, per_submitter=False)
        score = await Score.filter(
            idempotency_keys__key=stored_key,
            idempotency_keys__expires_at__gt=now_ts,
            withdrawn_at__isnull=True,
        ).first()
        if score is None or await self._links_to_a_private_board(score):
            return None
        return _score_to_schema(score)

    async def cleanup_expired_idempotency_keys(self, now: datetime) -> int:
        return await IdempotencyKey.filter(expires_at__lte=now).delete()

    async def leaderboard(
        self,
        benchmark_id: str,
        top_n: int | None = 50,
        *,
        registered_revision: str | None | _Unset = _UNSET,
        registered_case_count: int | None | _Unset = _UNSET,
        connection: BaseDBAsyncClient | None = None,
    ) -> list[LeaderboardStoreEntry]:
        """The ranked display board. ``top_n=None`` remains available to internal callers.

        ``connection``: a `read_snapshot()` connection, so this read shares one snapshot with the
        route's other reads.
        """
        conn = connection or Tortoise.get_connection("default")
        # The board is defined by the revision its benchmark is registered at; entries measured
        # against anything else are not comparable to it and do not rank (OME-775).
        # INVARIANT: when the caller supplies the revision, it is NOT read again. The route
        # decides whether to compute a frontier at all from `Benchmark.revision`, and this query
        # filters on it — two independent SELECTs of one row meant a re-registration landing
        # between them could open the gate on one value while the query filtered on another,
        # computing a frontier over mixed revisions and reopening the cohort-of-one gap D12
        # closes. One read now decides both (found in review, 2026-09-01).
        if isinstance(registered_revision, _Unset) or isinstance(registered_case_count, _Unset):
            benchmark = await Benchmark.get_or_none(id=benchmark_id)
            if isinstance(registered_revision, _Unset):
                registered_revision = benchmark.revision if benchmark else None
            if isinstance(registered_case_count, _Unset):
                registered_case_count = benchmark.case_count if benchmark else None
        assert not isinstance(registered_revision, _Unset)
        assert not isinstance(registered_case_count, _Unset)
        result = await execute_pypika(
            _build_leaderboard_query(
                benchmark_id,
                top_n,
                registered_revision,
                registered_case_count,
            ),
            using_db=conn,
        )
        rows = _to_python_rows(result.rows)
        for row in rows:
            row["source_id"] = str(row.pop("id"))
            _serve_reproduction_cost(row)
        return [LeaderboardStoreEntry(**row) for row in rows]

    async def leaderboard_count(
        self,
        benchmark_id: str,
        *,
        registered_revision: str | None,
        registered_case_count: int | None,
        connection: BaseDBAsyncClient | None = None,
    ) -> int:
        """Count best complete runs without materializing their display payloads."""
        # INVARIANT: reuse the unbounded ranked projection used by the frontier, including
        # completeness before the window. Only one aggregate row crosses the DB boundary.
        ranked = _build_pareto_inputs_query(
            benchmark_id, registered_revision, registered_case_count
        ).as_("board")
        result = await execute_pypika(
            Query.from_(ranked).select(SQLCount("*").as_("result_count")),
            using_db=connection or Tortoise.get_connection("default"),
        )
        return int(result.rows[0]["result_count"])

    async def benchmark_scope(
        self, benchmark_id: str, *, connection: BaseDBAsyncClient | None = None
    ) -> tuple[str | None, int | None]:
        """The registered revision and case count that decide which rows are comparable.

        INVARIANT (OME-1145 review round 3): a read route calls this INSIDE `read_snapshot()`, so
        the filter and the rows it filters come from one database state. Reading them before the
        snapshot let a re-registration in between pair new-revision rows with the old filter.
        A board deleted mid-request reads as unregistered: no revision, so no frontier claim.
        """
        rows = await (
            Benchmark.filter(id=benchmark_id).using_db(connection).values("revision", "case_count")
        )
        if not rows:
            return None, None
        return cast("str | None", rows[0]["revision"]), cast("int | None", rows[0]["case_count"])

    async def leaderboard_pareto_inputs(
        self,
        benchmark_id: str,
        *,
        registered_revision: str | None,
        registered_case_count: int | None,
        connection: BaseDBAsyncClient | None = None,
    ) -> list[ParetoEntry]:
        """The unbounded, minimal projection needed for a public Pareto frontier."""
        conn = connection or Tortoise.get_connection("default")
        result = await execute_pypika(
            _build_pareto_inputs_query(
                benchmark_id,
                registered_revision,
                registered_case_count,
            ),
            using_db=conn,
        )
        rows = _to_python_rows(result.rows)
        return [
            ParetoEntry(
                source_id=str(row["id"]),
                spec_id=cast(str, row["spec_id"]),
                benchmark_revision=cast(str | None, row["benchmark_revision"]),
                score=cast(float, row["score"]),
                run_cost_usd=_serve_reproduction_cost(row),
            )
            for row in rows
        ]

    async def list_for_spec(
        self,
        benchmark_id: str,
        spec_id: str,
        limit: int = 50,
        owner: str | None = None,
    ) -> list[SpecHistoryRow]:
        # INVARIANT: filter ownership before limiting; no other participant's rows
        # consume this caller's history window. Never load recipe or metadata here.
        rows = await _served_submission_rows(
            benchmark_id, _HISTORY_COLUMNS, owner=owner, spec_id=spec_id, limit=limit
        )
        return [_served_history_row(row) for row in rows]

    async def list_owned_entries(self, benchmark_id: str, owner: str) -> list[LeaderboardEntry]:
        """Every submission `owner` made to `benchmark_id`, newest first, nothing collapsed.

        FEATURE: OME-894 — what a participant sees of their own work on a private board.

        WHY not `leaderboard(owner=...)`: that query is the RANKING, so it collapses to
        best-per-spec (`rn == 1`) and is bounded by the board's `top`. Routing a private view
        through it silently dropped a participant's earlier submission to the same spec, which is
        the invisible-submission failure this ticket exists to avoid — reintroduced one level
        down. Nothing here is ranked, so nothing is collapsed and nothing is capped: these are the
        caller's own rows and the caller is authenticated.
        """
        rows = await _served_submission_rows(benchmark_id, _OWNED_COLUMNS, owner=owner)
        for row in rows:
            _serve_reproduction_cost(row)
        return [LeaderboardEntry(**row) for row in rows]

    async def list_all_for_benchmark(
        self,
        benchmark_id: str,
        *,
        using_db: BaseDBAsyncClient | None = None,
        lock_rows: bool = False,
    ) -> list[StaffScoreExport]:
        """Every submission in the staff export, including retained withdrawals."""
        query = Score.filter(benchmark_id=benchmark_id).using_db(using_db).order_by("submitted_at")
        if lock_rows:
            # The purge already holds the board lock against inserts. Row locks also serialize
            # withdrawal and every other score edit with the digest comparison and deletion.
            query = query.select_for_update()
        return [_staff_export_score(score) for score in await query]

    async def models_for_score_ids(self, score_ids: Sequence[str]) -> dict[str, list[str] | None]:
        """Declared model routes for a given set of score ids, read in chunks.

        FEATURE: OME-1181 — the second query behind the openness statistic. Membership comes
        from `leaderboard_pareto_inputs` + `compute_pareto_frontier_ids`, which stay minimal;
        this fills in only what those deliberately omit.

        INVARIANT: selects `id` and `models` and nothing else. `leaderboard.py:270-275` records
        why the whole-board read is minimal — client-controlled recipes and display metadata
        must never be materialised en masse. This read is scoped to the frontier rather than the
        board, but the frontier is still unbounded, so the same rule applies. Do NOT widen it
        into a general row fetch.

        An id with no row is simply absent from the result; a row with no declared routes maps
        to `None`, which is not the same as absent and must stay distinguishable — the contract
        excludes undeclared rows from the statistic rather than counting them closed.
        """
        return {
            str(row["id"]): cast("list[str] | None", row["models"])
            for row in await _chunked_values(score_ids, "id", "models")
        }

    @asynccontextmanager
    async def read_snapshot(self) -> AsyncIterator[BaseDBAsyncClient]:
        """One consistent view of the board for all of a request's participant reads.

        FEATURE (review round 1, 2026-09-26): the frontier route read the frontier inputs, the
        history and the models in three independent statements, so a submission landing between
        them could make the summary describe one board and the trend another. Inside this block
        every read sees the same snapshot, so the response is assembled from one board.

        INVARIANT: REPEATABLE READ on PostgreSQL, where the default (READ COMMITTED) gives each
        statement its own snapshot. The level must be set before the first query of the
        transaction, which is why it is the first thing here. SQLite serialises a transaction's
        reads already.

        INVARIANT: the privacy re-check (`turned_private`) must run AFTER this block, on the
        default connection. Inside it, a snapshot would still see the visibility the transaction
        started with, and a board flipped private mid-request would go undetected (OME-894).
        """
        async with in_transaction(connection_name=DEFAULT_CONNECTION) as connection:
            if connection.capabilities.dialect == "postgres":
                await connection.execute_script("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            yield connection

    async def frontier_member_models(
        self, score_ids: Sequence[str], *, connection: BaseDBAsyncClient | None = None
    ) -> dict[str, FrontierMember]:
        """What classifying each frontier entry needs: its routes and its override (OME-1145).

        The sibling of `models_for_score_ids`, with the same bounds and the same chunking, plus
        `openness_override`: D-Q4 (owner, 2026-09-25) keeps the operator's per-entry correction
        working. A separate method rather than a wider return type, because that one's contract
        is pinned by OME-1181's tests.

        INVARIANT: selects `id`, `models` and `openness_override` and nothing else, for the reason
        `models_for_score_ids` records.
        """
        return {
            str(row["id"]): FrontierMember(
                source_id=str(row["id"]),
                models=None if row["models"] is None else tuple(row["models"]),
                openness_override=cast("Openness | None", row["openness_override"]),
            )
            for row in await _chunked_values(
                score_ids, "id", "models", "openness_override", connection=connection
            )
        }

    async def pinned_caches_for_score_ids(
        self, score_ids: Sequence[str], *, connection: BaseDBAsyncClient | None = None
    ) -> dict[str, str]:
        """The pinned cache of each listed score whose run was fully captured (OME-1596).

        A score maps to its `frozen_copy_id` only when `capture_status` is `complete` and the id is
        set; every other score is absent, which the route serves as null (nothing to replay).

        INVARIANT: selects `id`, `frozen_copy_id` and `capture_status` and nothing else, bounded by
        the page, for the reason `models_for_score_ids` records.
        """
        return {
            str(row["id"]): str(row["frozen_copy_id"])
            for row in await _chunked_values(
                score_ids, "id", "frozen_copy_id", "capture_status", connection=connection
            )
            if row["capture_status"] == "complete" and row["frozen_copy_id"] is not None
        }

    async def candidate_kinds_for_score_ids(
        self, score_ids: Sequence[str], *, connection: BaseDBAsyncClient | None = None
    ) -> dict[str, CandidateKindVerdict]:
        """Each listed score's composition verdict (OME-1852): circle, square, or unknown.

        The sibling of `frontier_member_models` and `pinned_caches_for_score_ids`, bounded by
        the page the same way and for the same reason `models_for_score_ids` records — a
        separate method rather than widening either of those, because their contracts are
        pinned by other tickets' tests.

        INVARIANT: selects `id` and `metadata` and nothing else, for the reason
        `models_for_score_ids` records.
        """
        return {
            str(row["id"]): classify_candidate_kind(row["metadata"])
            for row in await _chunked_values(score_ids, "id", "metadata", connection=connection)
        }

    async def scores_that_name_a_copy(self) -> list[tuple[str, str]]:
        """The (score id, frozen copy id) of each Score that names a frozen copy (OME-1947).

        All boards, with no filter on the board, in the order of the score id. The claim pass at
        start and `python -m scoreboard.claim_copies` send one claim for each row (contracts.md K9).

        INVARIANT: selects the two ids and nothing else; the pass needs no other field.
        """
        rows = await (
            Score.filter(frozen_copy_id__isnull=False)
            .order_by("id")
            .values_list("id", "frozen_copy_id")
        )
        return [(str(score_id), str(copy_id)) for score_id, copy_id in rows]

    async def frontier_history_inputs(
        self,
        benchmark_id: str,
        *,
        registered_revision: str,
        registered_case_count: int | None,
        connection: BaseDBAsyncClient | None = None,
    ) -> list[HistoryRow]:
        """Every comparable submission, for replaying the frontier over time (OME-1145, D-L).

        INVARIANT: the SAME comparability the ranked query applies (`_build_leaderboard_query`):
        the registered revision only (OME-775) and full coverage (OME-1056). A row the table
        cannot rank must not shape the trend either; the old statistic mixed revisions live.

        INVARIANT: the ranking fields only. Like `leaderboard_pareto_inputs`, this is a whole-board
        read, so recipes and display metadata are never materialised.
        """
        conn = connection or Tortoise.get_connection("default")
        result = await execute_pypika(
            _build_history_inputs_query(benchmark_id, registered_revision, registered_case_count),
            using_db=conn,
        )
        datetimes = Score._meta.fields_map
        current: dict[str, HistoryRow] = {}
        previous: dict[str, list[HistoryRow]] = {}
        for row in _to_python_rows(result.rows):
            source_id = str(row["id"])
            if source_id not in current:
                current[source_id] = HistoryRow(
                    source_id=source_id,
                    spec_id=row["spec_id"],
                    score=row["score"],
                    run_cost_usd=_serve_reproduction_cost(row),
                    submitted_at=datetimes["submitted_at"].to_python_value(row["submitted_at"]),
                    enriched_at=datetimes["enriched_at"].to_python_value(row["enriched_at"]),
                )
            if row["prior_since"] is not None:
                try:
                    valid_from = FrontierState._meta.fields_map["valid_from"].to_python_value(
                        row["prior_since"]
                    )
                except (ValueError, TypeError, OverflowError, OSError) as exc:
                    logger.warning(
                        "Unreadable frontier_states.valid_from on score_id=%s; skipping snapshot.",
                        source_id,
                        exc_info=exc,
                    )
                    continue
                previous.setdefault(source_id, []).append(
                    dataclasses.replace(
                        current[source_id],
                        enriched_at=valid_from,
                        run_cost_usd=row["prior_cost"],
                        use_current_models=row["prior_had_models"] is True,
                    )
                )
        return [
            dataclasses.replace(row, prior_states=tuple(previous[key])) if key in previous else row
            for key, row in current.items()
        ]

    async def mark_verified(self, score_id: UUID | str) -> None:
        await Score.filter(id=score_id).update(verified_by_screamingface=True)
