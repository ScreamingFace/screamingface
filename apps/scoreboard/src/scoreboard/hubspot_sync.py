"""Send each outside leaderboard submitter's progress to the 😱 SOTA pipeline in HubSpot.

FEATURE: OME-1504 (spec docs/spec/2026-11-18-hubspot-submission-sync.md). Runs as a CronJob every
few minutes: `python -m scoreboard.hubspot_sync [--dry-run]`.

AIDEV-NOTE: do not run it by hand (without `--dry-run`) while the CronJob is enabled. Two runs at
the same moment can both create a card for the same new person; the next run then sees two
cards and stops at `ambiguous_card` until someone merges them in HubSpot. A run marks only the
rows it read, with the verdicts it read, so an overlapping run cannot mark a flag it never
wrote as sent.

One run:
1. Queue every score that has no `hubspot_sync` row yet. Ineligible ones (the team, anything that
   is not an email, private boards) are `skipped` with a reason and never looked at again. Each
   eligible one records whether it earns the SOTA flag (rule B), or that the verdict waits on a
   run whose calls cannot be read; waiting verdicts are decided again on every run.
2. Group the due rows by submitter, so one person is one HubSpot update however many new scores
   they have, and write the card their eligible scores call for.
3. Mark that person's rows `sent`, or `failed` with backoff.

INVARIANT: the submit path never calls HubSpot; this table is the queue, so a HubSpot outage only
delays cards. INVARIANT: every write is computed from ALL of a person's eligible scores, so
repeating one is harmless and a crash between two writes heals on the next run.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from collections.abc import Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from tortoise import BaseDBAsyncClient
from tortoise.expressions import Q, Subquery
from tortoise.transactions import in_transaction

from . import logs
from .classification.recipe_shape import RecipeShape, recipe_shape
from .config import Settings
from .crm.decisions import (
    PROP_STAGE,
    CardState,
    Stages,
    Submission,
    Target,
    card_changes,
    card_name,
    ineligible_reason,
    kept_manual_values,
    last_active_to_write,
    new_card_properties,
    target_for,
)
from .crm.dry_run import DryRunSink
from .crm.hubspot import HubSpotSink, build_client
from .crm.port import Contact, CrmAuthFailed, CrmError, CrmRateLimited, CrmSink
from .crm.settings import HubSpotSyncSettings
from .db import DEFAULT_CONNECTION, close_db, init_db
from .scores.models import Baseline, HubSpotSyncRecord, Score
from .scores.models.hubspot_sync import (
    DUE_STATUSES,
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_SENT,
    STATUS_SKIPPED,
)
from .scores.store import ScoreStore

# INVARIANT: a fixed name, not `__name__`. The CronJob runs `python -m scoreboard.hubspot_sync`,
# where `__name__` is "__main__", outside the `scoreboard` logger tree that `logs.configure()`
# sets up, so every INFO line (the run summary included) was dropped in prod.
logger = logging.getLogger("scoreboard.hubspot_sync")

BACKOFF_START = timedelta(minutes=5)
BACKOFF_CAP = timedelta(hours=6)


@dataclass(frozen=True)
class SyncConfig:
    stages: Stages
    base_url: str
    internal_emails: frozenset[str]


@dataclass
class SyncSummary:
    queued: int = 0
    skipped: int = 0
    sent: int = 0
    failed: int = 0
    # Scores not examined yet plus rows still due: what a run without a token leaves behind.
    waiting: int = 0
    rate_limited: bool = False

    def line(self) -> str:
        # INVARIANT: this summary line carries counts only. The per-write lines of a real run
        # carry HubSpot contact and card ids; no line carries an email or a name.
        return (
            f"hubspot sync: queued={self.queued} skipped={self.skipped} sent={self.sent} "
            f"failed={self.failed} waiting={self.waiting} rate_limited={self.rate_limited}"
        )


def backoff(attempts: int) -> timedelta:
    """How long a submitter waits after their `attempts`-th failure: 5 min doubling, 6 h at most."""
    return min(BACKOFF_START * 2 ** max(attempts - 1, 0), BACKOFF_CAP)


class _Rollback(Exception):  # noqa: N818 - control flow, not an error
    def __init__(self, summary: SyncSummary) -> None:
        self.summary = summary


@dataclass(frozen=True)
class _Board:
    scores_by_id: dict[str, float]
    best_solo: float | None
    # Ranked runs whose calls cannot be read, by score id, with their scores.
    unreadable: dict[str, float]


def _rule_b(
    own: float, best_solo: float | None, unknown: list[float], gone: list[float]
) -> bool | None:
    """Rule B for a fusion scoring `own`: True, False, or None while it could still change.

    `best_solo` is the best known solo reference; `unknown` the scores of runs whose shape is not
    known yet; `gone` the scores of such runs deleted since, whose shape can never be known.

    A fusion that loses to a known solo is decided False. A run that could be a solo scoring at
    least as high holds the win (fail closed: a flag is never cleared); one deleted before it
    could be read means the win can never be shown, so False. With no known solo, only a run
    that scored lower could become the solo the fusion beats; if none did, False (#2074 reviews,
    2026-12-02). WHY explicit comparisons, never `or`: a score of 0.0 is a real score.
    """
    if (best_solo is not None and best_solo >= own) or any(score >= own for score in gone):
        return False
    if best_solo is None:
        return None if any(score < own for score in unknown) else False
    return None if any(score >= own for score in unknown) else True


class _Boards:
    """Rule B's view of each board, read once per run."""

    def __init__(self, connection: BaseDBAsyncClient | None) -> None:
        self._connection = connection
        self._store = ScoreStore()
        self._cache: dict[str, _Board] = {}

    async def get(self, benchmark_id: str) -> _Board:
        if benchmark_id not in self._cache:
            self._cache[benchmark_id] = await self._read(benchmark_id)
        return self._cache[benchmark_id]

    async def _read(self, benchmark_id: str) -> _Board:
        # WHY the store's board: rule B compares against the rows the public board ranks, at the
        # registered revision and Case count, not against every run ever stored.
        rows = await self._store.leaderboard(benchmark_id, None, connection=self._connection)
        shapes = {
            str(row["id"]): recipe_shape(row["url4_expression"])
            for row in await Score.filter(id__in=[row.source_id for row in rows])
            .using_db(self._connection)
            .values("id", "url4_expression")
        }
        solo = [row.score for row in rows if shapes.get(row.source_id) == "solo"]
        unreadable = {row.source_id: row.score for row in rows if shapes.get(row.source_id) is None}
        if unreadable:
            # INVARIANT: no email; the board id and a count say where to look.
            logger.info(
                "hubspot sync: board %s has %d run(s) whose model calls cannot be read; "
                "a fusion's verdict waits while one of them could decide it",
                benchmark_id,
                len(unreadable),
            )
        baselines = await (
            Baseline.filter(benchmark_id=benchmark_id).using_db(self._connection).values("score")
        )
        solo.extend(float(row["score"]) for row in baselines)
        return _Board(
            scores_by_id={row.source_id: row.score for row in rows},
            best_solo=max(solo) if solo else None,
            unreadable=unreadable,
        )

    async def qualifies(self, score: dict[str, Any]) -> tuple[bool | None, dict[str, Any] | None]:
        """Rule B (Filip, 2026-11-20): a fusion that beats every solo reference on its board.

        Solo is one model called once; anything else, one model sampled and combined included,
        is a fusion (OME-1991, decided 2026-11-26), counted from the model calls in its url4.

        Returns the verdict and, when it must wait (None), the snapshot `_recheck` decides it
        against: this board as it is now, with the runs whose calls cannot be read left open.

        INVARIANT: a board with no solo reference gives no flag, and a tie is not a win.
        INVARIANT (fail closed): an unreadable run never yields True.
        """
        shape = recipe_shape(score["url4_expression"])
        if shape == "solo":
            return False, None
        board = await self.get(score["benchmark_id"])
        own = board.scores_by_id.get(str(score["id"]))
        if own is None:
            return False, None
        unknown = {key: value for key, value in board.unreadable.items() if key != str(score["id"])}
        snapshot = {"own": own, "best_solo": board.best_solo, "unknown": unknown, "shape": shape}
        # WHY a run whose own calls cannot be read always waits here: `_recheck`, which runs
        # right after the queue in the same sync run, decides it False when it could not win
        # even as a fusion (#2074 review, 2026-12-02).
        verdict = (
            None if shape is None else _rule_b(own, board.best_solo, list(unknown.values()), [])
        )
        return verdict, (snapshot if verdict is None else None)


async def _record_verdict(connection: BaseDBAsyncClient | None, row_id: int, verdict: bool) -> None:
    """Store a decided verdict; a True on a row already sent queues it again.

    INVARIANT: each update is one conditional statement against the row's CURRENT status and
    verdict, not the status read earlier. Another run may mark the row sent in between; reading
    the status first would then store True on a sent row whose flag was never written (#2074
    review, 2026-12-02). If the status changes between the two statements, neither matches and
    the verdict stays undecided until the next run.
    """
    undecided = HubSpotSyncRecord.filter(id=row_id, sota_qualified__isnull=True).using_db(
        connection
    )
    if verdict:
        await undecided.filter(status=STATUS_SENT).update(
            sota_qualified=True, sota_snapshot=None, status=STATUS_PENDING, next_attempt_at=None
        )
        await undecided.filter(status__in=DUE_STATUSES).update(
            sota_qualified=True, sota_snapshot=None
        )
        return
    await undecided.update(sota_qualified=False, sota_snapshot=None)


async def _snapshot_shapes(
    connection: BaseDBAsyncClient | None,
    unknown: dict[str, float],
    shapes: dict[str, RecipeShape | None],
) -> dict[str, RecipeShape | None]:
    """Read unresolved rivals, sharing each classification across this sync run's snapshots."""
    missing = [key for key in unknown if key not in shapes]
    if missing:
        for row in (
            await Score.filter(id__in=missing).using_db(connection).values("id", "url4_expression")
        ):
            shapes[str(row["id"])] = recipe_shape(row["url4_expression"])
    return {key: shapes[key] for key in unknown if key in shapes}


async def _snapshot_verdict(
    connection: BaseDBAsyncClient | None,
    url4_expression: str | None,
    snapshot: dict[str, Any],
    shapes: dict[str, RecipeShape | None],
) -> bool | None:
    """Decide a waiting verdict against the board it was queued against, with today's parser.

    `shapes` caches each re-read run's shape for the rest of this sync run. The snapshot folds
    in learned classifications so the caller can persist progress even when the verdict waits.
    """
    shape = snapshot.get("shape") or recipe_shape(url4_expression)
    if shape == "solo":
        return False
    unknown: dict[str, float] = snapshot.get("unknown") or {}
    current = await _snapshot_shapes(connection, unknown, shapes)
    solos = [float(value) for key, value in unknown.items() if current.get(key) == "solo"]
    best = snapshot.get("best_solo")
    if best is not None:
        solos.append(float(best))
    best_solo = max(solos) if solos else None
    verdict = _rule_b(
        float(snapshot["own"]),
        best_solo,
        [value for key, value in unknown.items() if key in current and current[key] is None],
        [value for key, value in unknown.items() if key not in current],
    )
    # INVARIANT: once read, a rival never becomes unknown again after deletion or parser drift.
    # Its original score is folded into best_solo, or it is excluded as a known fusion.
    snapshot.update(
        shape=shape,
        best_solo=best_solo,
        unknown={key: value for key, value in unknown.items() if current.get(key) is None},
    )
    # WHY: a run whose own calls still cannot be read waits unless it cannot win even as a fusion.
    return None if shape is None and verdict is not False else verdict


async def _recheck_one(
    connection: BaseDBAsyncClient | None, row_id: int, shapes: dict[str, RecipeShape | None]
) -> bool:
    """Refresh one locked snapshot and persist its progress; return whether it still waits."""
    # WHY re-read under a lock: a later retry must build on another retry's committed evidence,
    # never replace it with an older snapshot. Dry runs already own a rollback transaction.
    transaction = (
        in_transaction(DEFAULT_CONNECTION) if connection is None else nullcontext(connection)
    )
    async with transaction as active:
        row = await (
            HubSpotSyncRecord.filter(
                id=row_id,
                sota_qualified__isnull=True,
                sota_snapshot__isnull=False,
                status__in=(STATUS_PENDING, STATUS_FAILED, STATUS_SENT),
            )
            .using_db(active)
            .select_for_update()
            .first()
        )
        if row is None:
            return False
        [source] = await (
            HubSpotSyncRecord.filter(id=row.id).using_db(active).values("score__url4_expression")
        )
        snapshot = row.sota_snapshot
        verdict = await _snapshot_verdict(
            active, source["score__url4_expression"], snapshot, shapes
        )
        if verdict is None:
            await (
                HubSpotSyncRecord.filter(id=row.id).using_db(active).update(sota_snapshot=snapshot)
            )
        else:
            await _record_verdict(active, row.id, verdict)
        return verdict is None


async def _recheck(connection: BaseDBAsyncClient | None) -> None:
    """Decide again every SOTA verdict that waits on a run whose calls could not be read.

    WHY: a fusion queued while a run on its board could not be read (or before the parser could
    read its own url4) would otherwise lose its flag for good (third review of #2074). It is
    decided against the snapshot taken when it was queued, never the board as it is now
    (#2074 review, 2026-12-02). A sent row that now qualifies is queued again.
    """
    undecided = await (
        HubSpotSyncRecord.filter(
            sota_qualified__isnull=True,
            sota_snapshot__isnull=False,
            status__in=(STATUS_PENDING, STATUS_FAILED, STATUS_SENT),
        )
        .using_db(connection)
        .order_by("id")
        .values("id")
    )
    waiting = 0
    shapes: dict[str, RecipeShape | None] = {}
    for row in undecided:
        waiting += int(await _recheck_one(connection, int(row["id"]), shapes))
    if waiting:
        logger.info("hubspot sync: %d SOTA verdict(s) wait on runs that cannot be read", waiting)
    stranded = await (
        HubSpotSyncRecord.filter(
            sota_qualified__isnull=True,
            sota_snapshot__isnull=True,
            status__in=(STATUS_PENDING, STATUS_FAILED, STATUS_SENT),
        )
        .using_db(connection)
        .count()
    )
    if stranded:
        # WHY a warning, not a guess: a waiting verdict stored before `sota_snapshot` existed has
        # no record of the board it was queued on; only an earlier build of #2074 run for real
        # could leave one. Decide those rows by hand.
        logger.warning(
            "hubspot sync: %d SOTA verdict(s) wait with no snapshot; decide them by hand", stranded
        )


async def _queue(
    connection: BaseDBAsyncClient | None,
    config: SyncConfig,
    summary: SyncSummary,
    boards: _Boards,
) -> None:
    unseen = await (
        Score.filter(~Q(id__in=Subquery(HubSpotSyncRecord.all().values("score_id"))))
        .using_db(connection)
        .values(
            "id",
            "submitted_by",
            "benchmark_id",
            "url4_expression",
            "regraded_from_id",
            "benchmark__visibility",
            "withdrawn_at",
        )
    )
    records: list[HubSpotSyncRecord] = []
    for score in unseen:
        reason = ineligible_reason(score["submitted_by"], internal_emails=config.internal_emails)
        # WHY: a private board exists to keep results unpublished; they never leave the
        # scoreboard (spec decision 5). An unknown visibility reads as public, as on the board.
        if reason is None and (score["benchmark__visibility"] or "public") != "public":
            reason = "private_board"
        # INVARIANT: a re-grade (OME-1909) is the same run graded again, not a new submission;
        # it must not move a card, its link or the person's activity date.
        if reason is None and score["regraded_from_id"] is not None:
            reason = "regrade"
        # FEATURE: OME-1728 — a withdrawn score has left the board and never reaches HubSpot.
        if reason is None and score["withdrawn_at"] is not None:
            reason = "withdrawn"
        if reason is not None:
            records.append(
                HubSpotSyncRecord(score_id=score["id"], status=STATUS_SKIPPED, reason=reason)
            )
            summary.skipped += 1
            continue
        verdict, snapshot = await boards.qualifies(score)
        records.append(
            HubSpotSyncRecord(
                score_id=score["id"],
                status=STATUS_PENDING,
                sota_qualified=verdict,
                sota_snapshot=snapshot,
            )
        )
        summary.queued += 1
    if records:
        await HubSpotSyncRecord.bulk_create(records, using_db=connection)


# An unknown visibility reads as public, as on the board.
_ON_PUBLIC_BOARD = Q(score__benchmark__visibility="public") | Q(
    score__benchmark__visibility__isnull=True
)


async def _revalidate(connection: BaseDBAsyncClient | None, email: str) -> int:
    """Skip this person's due rows withdrawn, or whose board has gone private, since queueing.

    INVARIANT: visibility and withdrawal (OME-1728) are checked again right before any HubSpot
    write, not only when a score is queued; a result hidden since never leaves the scoreboard.
    """
    skipped = await _skip_due(
        connection, email, Q(score__withdrawn_at__isnull=False), reason="withdrawn"
    )
    return skipped + await _skip_due(connection, email, ~_ON_PUBLIC_BOARD, reason="private_board")


async def _skip_due(
    connection: BaseDBAsyncClient | None, email: str, condition: Q, *, reason: str
) -> int:
    hidden = await (
        HubSpotSyncRecord.filter(status__in=DUE_STATUSES, score__submitted_by__iexact=email)
        .filter(condition)
        .using_db(connection)
        .values("id")
    )
    if hidden:
        await (
            HubSpotSyncRecord.filter(id__in=[row["id"] for row in hidden])
            .using_db(connection)
            .update(status=STATUS_SKIPPED, reason=reason, next_attempt_at=None)
        )
    return len(hidden)


async def _due_rows(connection: BaseDBAsyncClient | None, email: str) -> dict[int, bool | None]:
    """This person's due rows and the verdicts they carry, read before the write."""
    rows = await (
        HubSpotSyncRecord.filter(status__in=DUE_STATUSES, score__submitted_by__iexact=email)
        .using_db(connection)
        .values("id", "sota_qualified")
    )
    return {int(row["id"]): row["sota_qualified"] for row in rows}


async def _submissions(connection: BaseDBAsyncClient | None, email: str) -> list[Submission]:
    # INVARIANT: only scores on boards that are public NOW count, never a re-grade and never a
    # withdrawn score (OME-1728); a sent row hidden or withdrawn later drops out of the count.
    rows = await (
        HubSpotSyncRecord.filter(score__submitted_by__iexact=email)
        .exclude(status=STATUS_SKIPPED)
        .filter(
            _ON_PUBLIC_BOARD,
            score__regraded_from_id__isnull=True,
            score__withdrawn_at__isnull=True,
        )
        .using_db(connection)
        .values("score__benchmark_id", "score__spec_id", "score__submitted_at", "sota_qualified")
    )
    return [
        Submission(
            benchmark_id=row["score__benchmark_id"],
            spec_id=row["score__spec_id"],
            submitted_at=row["score__submitted_at"],
            sota_qualified=bool(row["sota_qualified"]),
        )
        for row in rows
    ]


def _fields(properties: dict[str, str]) -> str:
    # WHY names only: the values are public leaderboard links and counts, but a card name is a
    # person's name; the log says WHAT changed, HubSpot holds the values.
    return ", ".join(sorted(key for key in properties if key not in ("dealname", "dealstage")))


def _refusal(cards: list[CardState], stages: Stages) -> str | None:
    if len(cards) > 1:
        return "ambiguous_card"
    if cards and cards[0].stage_id == stages.dropped_out:
        return "dropped_out"
    return None


def _describe(stage_id: str, changes: dict[str, str]) -> str:
    parts = []
    if PROP_STAGE in changes:
        parts.append(f"stage {stage_id} -> {changes[PROP_STAGE]}")
    if _fields(changes):
        parts.append(f"set {_fields(changes)}")
    return ", ".join(parts) or "no change"


async def _write_card(
    sink: CrmSink,
    contact: Contact,
    card: CardState | None,
    properties: dict[str, str],
    *,
    announce: bool,
) -> None:
    """Update the person's card with `properties`, or create it when `card` is None."""
    if card is not None:
        await sink.update_card(card.id, properties)
        # WHY only when something was sent: an empty update makes no HubSpot call.
        if announce and properties:
            logger.info(
                "hubspot sync: card %s for contact %s: %s",
                card.id,
                contact.id,
                _describe(card.stage_id, properties),
            )
        return
    card_id = await sink.create_card(contact.id, properties)
    if announce:
        logger.info(
            "hubspot sync: created card %s for contact %s in stage %s, set %s",
            card_id,
            contact.id,
            properties[PROP_STAGE],
            _fields(properties),
        )


async def _write_last_active(
    sink: CrmSink, contact: Contact, target: Target, *, announce: bool
) -> None:
    day = last_active_to_write(contact.last_active, target.last_active)
    if day is None:
        return
    await sink.set_last_active(contact.id, day)
    if announce:
        # WHY logged after the call: only a write HubSpot accepted is reported as done.
        logger.info(
            "hubspot sync: set last active date %s on contact %s", day.isoformat(), contact.id
        )


async def _apply(
    sink: CrmSink, email: str, target: Target, stages: Stages, *, announce: bool = False
) -> str | None:
    """Bring one person's contact and card in line with `target`; returns a non-send reason.

    INVARIANT (Bennett's rules): match the contact by email and create one only if none exists;
    update the person's one SOTA card rather than add another; never touch a Dropped out card.
    The two refusals are decided BEFORE anything is created.
    """
    contact = await sink.find_contact(email)
    cards = await sink.sota_cards(contact.id) if contact else []
    refusal = _refusal(cards, stages)
    if refusal is not None:
        # WHY also in a dry run: the reviewer of a dry run must see who would be refused.
        if contact is not None:
            logger.info("hubspot sync: contact %s left alone (%s)", contact.id, refusal)
        return refusal
    if contact is None:
        contact = await sink.create_contact(email)
        if announce:
            logger.info("hubspot sync: created contact %s", contact.id)
    await _write_last_active(sink, contact, target, announce=announce)
    if cards:
        properties = card_changes(cards[0], target, stages) or {}
        kept = kept_manual_values(cards[0], target)
        if announce and kept:
            # Spec, "Matching in HubSpot" 3: a value a person or workflow set is left alone.
            logger.info(
                "hubspot sync: card %s kept_manual_value for %s", cards[0].id, ", ".join(kept)
            )
    else:
        name = card_name(contact.first_name, contact.last_name, email)
        properties = new_card_properties(target, name=name)
    await _write_card(
        sink, contact, cards[0] if cards else None, dict(properties), announce=announce
    )
    return None


async def _mark(
    connection: BaseDBAsyncClient | None,
    due: dict[int, bool | None],
    *,
    status: str,
    reason: str | None,
    now: datetime,
) -> datetime | None:
    # INVARIANT: only the rows this run read, and only while they carry the verdict it read. A
    # row another run reopened or decided meanwhile stays due, so its flag is not marked as sent
    # without being written (fourth review of #2074).
    unchanged = Q()
    for verdict in (True, False, None):
        ids = [row_id for row_id, seen in due.items() if seen is verdict]
        if ids:
            same = Q(sota_qualified__isnull=True) if verdict is None else Q(sota_qualified=verdict)
            unchanged |= Q(id__in=ids) & same
    rows = HubSpotSyncRecord.filter(unchanged, status__in=DUE_STATUSES).using_db(connection)
    if status != STATUS_FAILED:
        await rows.update(status=status, reason=reason, next_attempt_at=None)
        return None
    # WHY one backoff per person: their rows succeed or fail together in one HubSpot update.
    seen = await rows.values("attempts")
    if not seen:
        return None  # an overlapping run changed every row meanwhile: nothing to mark here
    attempts = 1 + max(int(row["attempts"]) for row in seen)
    next_attempt = now + backoff(attempts)
    updated = await rows.update(
        status=STATUS_FAILED,
        reason=reason,
        attempts=attempts,
        next_attempt_at=next_attempt,
    )
    # WHY the update count, not the read: another run can take the rows between these awaits.
    return next_attempt if updated else None


async def _fail(
    connection: BaseDBAsyncClient | None,
    due_rows: dict[int, bool | None],
    error: CrmError,
    now: datetime,
) -> bool:
    """Mark the person's rows failed and log it; False when an overlapping run took them over."""
    retry = await _mark(connection, due_rows, status=STATUS_FAILED, reason=str(error), now=now)
    if retry is None:
        return False
    # INVARIANT: no email in the log; the failed rows name the person in the database.
    # WHY the cause's type: `hubspot_bad_response` can also be our own parsing bug.
    cause = f" from {type(error.__cause__).__name__}" if error.__cause__ else ""
    logger.info(
        "hubspot sync: one submitter failed (%s%s), next attempt %s",
        error,
        cause,
        retry.isoformat(),
    )
    return True


async def _process(
    sink: CrmSink,
    connection: BaseDBAsyncClient | None,
    config: SyncConfig,
    now: datetime,
    summary: SyncSummary,
    *,
    announce: bool = False,
) -> None:
    due = await (
        HubSpotSyncRecord.filter(status__in=DUE_STATUSES)
        .filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))
        .using_db(connection)
        .values_list("score__submitted_by", flat=True)
    )
    for email in sorted({str(address).lower() for address in due}):
        summary.skipped += await _revalidate(connection, email)
        due_rows = await _due_rows(connection, email)
        submissions = await _submissions(connection, email)
        if not submissions or not due_rows:
            continue
        target = target_for(submissions, config.stages, config.base_url)
        try:
            refusal = await _apply(sink, email, target, config.stages, announce=announce)
        except CrmRateLimited:
            # WHY no attempt spent: HubSpot asked us to slow down; the next run carries on.
            summary.rate_limited = True
            return
        except CrmAuthFailed:
            raise
        except CrmError as error:
            # WHY only when marked: the summary counts what this run did, not what it attempted.
            summary.failed += int(await _fail(connection, due_rows, error, now))
            continue
        if refusal == "ambiguous_card":
            # WHY failed, not skipped: once a person merges the cards, the retry succeeds.
            retry = await _mark(connection, due_rows, status=STATUS_FAILED, reason=refusal, now=now)
            summary.failed += int(retry is not None)
            continue
        # WHY `sent` for Dropped out: the rows are handled; if the team brings the card back,
        # they must still count toward the person's submissions.
        await _mark(connection, due_rows, status=STATUS_SENT, reason=refusal, now=now)
        summary.sent += 1


async def _waiting(now: datetime) -> int:
    unseen = await Score.filter(
        ~Q(id__in=Subquery(HubSpotSyncRecord.all().values("score_id"))),
        withdrawn_at__isnull=True,
    ).count()
    due = (
        await HubSpotSyncRecord.filter(status__in=DUE_STATUSES, score__withdrawn_at__isnull=True)
        .filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))
        .count()
    )
    return unseen + due


async def run_sync(
    sink: CrmSink | None, config: SyncConfig, *, now: datetime, dry_run: bool = False
) -> SyncSummary:
    """One sync run. `sink=None` (no token) only counts; `dry_run` reads HubSpot, writes nothing.

    INVARIANT: a dry run changes no row either: it runs in one transaction that is rolled back.
    """
    summary = SyncSummary()
    if sink is None:
        summary.waiting = await _waiting(now)
        return summary
    if not dry_run:
        # WHY one board view per run: each board is read, and its unreadable runs logged, once.
        boards = _Boards(None)
        await _queue(None, config, summary, boards)
        await _recheck(None)
        await _process(sink, None, config, now, summary, announce=True)
        summary.waiting = await _waiting(now)
        return summary
    try:
        async with in_transaction(DEFAULT_CONNECTION) as connection:
            boards = _Boards(connection)
            await _queue(connection, config, summary, boards)
            await _recheck(connection)
            await _process(DryRunSink(sink), connection, config, now, summary)
            raise _Rollback(summary)
    except _Rollback as rollback:
        return rollback.summary


async def _main(dry_run: bool) -> SyncSummary:
    settings = Settings()
    sync_settings = HubSpotSyncSettings()
    config = SyncConfig(
        stages=sync_settings.stages() if sync_settings.token else Stages((), ("", "", ""), ""),
        base_url=sync_settings.public_base_url,
        internal_emails=sync_settings.internal_emails,
    )
    await init_db(settings.database_url)
    try:
        if sync_settings.token is None:
            return await run_sync(None, config, now=datetime.now(UTC))
        async with build_client(sync_settings.token.get_secret_value()) as client:
            sink = HubSpotSink(
                client,
                pipeline_id=sync_settings.pipeline_id or "",
                app_id=sync_settings.app_id,
            )
            return await run_sync(sink, config, now=datetime.now(UTC), dry_run=dry_run)
    finally:
        await close_db()


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Send outside leaderboard submitters' progress to the SOTA pipeline in HubSpot."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="read HubSpot and log every change it would make; send nothing and change no row",
    )
    args = parser.parse_args(argv)
    logs.configure()
    try:
        summary = asyncio.run(_main(args.dry_run))
    except CrmAuthFailed as error:
        # WHY loud: no submitter can succeed with a bad token; a failed CronJob run is the alert.
        raise SystemExit(f"hubspot sync stopped: HubSpot refused the token ({error})") from error
    logger.info(summary.line())
    if summary.waiting and not HubSpotSyncSettings().token:
        logger.info("hubspot sync: no token configured, nothing was sent")


if __name__ == "__main__":
    main()
