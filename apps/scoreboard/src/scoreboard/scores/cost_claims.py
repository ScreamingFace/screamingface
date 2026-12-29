"""Keep old SDK cost claims separate from publishable costs (OME-1442)."""

from decimal import Decimal, InvalidOperation

from packaging.version import Version
from tortoise.expressions import RawSQL
from tortoise.queryset import QuerySet

from .credit_metadata import validate_storable_json
from .models import Score
from .schemas import COST_CEILING, COST_QUANTUM, ScoreSubmission

_COST_FLOOR = Version("0.1.2")
MONEY_FIELDS = ("run_cost_usd", "cache_saved_cost_usd", "cache_saved_cost_archive_usd")
CLAIM_FIELDS = tuple(f"claimed_{field}" for field in MONEY_FIELDS)


def _sdk_cost_version(submission: ScoreSubmission) -> str | None:
    """None skips the policy. A missing SDK version counts as empty."""
    client = submission.client
    if submission.run_cost_status != "complete" or client is None or client.name != "screamingface":
        return None
    return client.version or ""


def stored_client_version(submission: ScoreSubmission) -> str | None:
    """Preserve the original version whenever it fits, never truncate it for comparison."""
    version = _sdk_cost_version(submission)
    if version is not None:
        if len(version) > Score._meta.fields_map["client_version"].constraints["max_length"]:
            return None
        try:
            validate_storable_json(version)
        except ValueError:
            return None
    return submission.client.version if submission.client else None


def demote_cost(submission: ScoreSubmission) -> bool:
    version = _sdk_cost_version(submission)
    if version is None:
        return False
    try:
        return Version(version) < _COST_FLOOR
    except ValueError:
        # Includes InvalidVersion and Python's integer digit limit on numeric components.
        return True


def submission_cost(submission: ScoreSubmission) -> dict[str, object]:
    demoted = demote_cost(submission)
    values: dict[str, object] = {
        "run_cost_status": "partial" if demoted else submission.run_cost_status,
    }
    for field in MONEY_FIELDS:
        values[field] = None if demoted else getattr(submission, field)
        values[f"claimed_{field}"] = getattr(submission, field) if demoted else None
    return values


def is_unpriced_partial(row: Score) -> bool:
    return row.run_cost_status == "partial" and all(
        getattr(row, field) is None for field in MONEY_FIELDS
    )


class RestorationRefused(ValueError):
    """The selection cannot be safely restored; no rows changed."""


def claim_rows() -> QuerySet[Score]:
    # SQLite stores decimals as text. DecimalField rounds on read, which could
    # turn an invalid sub-microdollar claim into a publishable zero.
    return (
        Score.all()
        .only("id", "run_cost_status", "enriched_at", *MONEY_FIELDS)
        .annotate(**{f"raw_{name}": RawSQL(f'CAST("{name}" AS TEXT)') for name in CLAIM_FIELDS})
    )


def read_claim(row: Score) -> dict[str, Decimal | None]:
    if not is_unpriced_partial(row) or getattr(row, "raw_claimed_run_cost_usd") is None:
        raise RestorationRefused(f"{row.id}: no unpublished demoted cost claim")
    values: dict[str, Decimal | None] = {}
    for field in MONEY_FIELDS:
        raw = getattr(row, f"raw_claimed_{field}")
        try:
            value = None if raw is None else Decimal(raw)
        except InvalidOperation as exc:
            raise RestorationRefused(f"{row.id}: invalid cost claim") from exc
        if value is not None and (
            not value.is_finite()
            or not 0 <= value <= COST_CEILING
            or value != value.quantize(COST_QUANTUM)
        ):
            raise RestorationRefused(f"{row.id}: invalid cost claim")
        values[field] = value
    return values


async def regrade_cost(source: Score) -> dict[str, object]:
    """Copy the source snapshot, discarding a claim that could not be restored as-is."""
    claim = None
    if source.claimed_run_cost_usd is not None:
        # Re-read public amounts and the timestamp together with the unrounded claim
        # in case a restore or a corrected submission already replaced it.
        current = await claim_rows().filter(id=source.pk).first()
        if current is not None:
            source = current
            try:
                claim = read_claim(source)
            except RestorationRefused:
                claim = None
    return {
        "run_cost_status": source.run_cost_status,
        "enriched_at": source.enriched_at,
        **{field: getattr(source, field) for field in MONEY_FIELDS},
        **{f"claimed_{field}": claim[field] if claim else None for field in MONEY_FIELDS},
    }


def replay_cost(submission: ScoreSubmission, existing: Score) -> dict[str, object]:
    """Fill one entire execution snapshot, never overwrite a published amount.

    INVARIANT (OME-1325): spending $2 in one run and saving $2 in a later cached run
    must not turn into a fictional $4 cost. Spend and both savings always move together.
    OME-1442 adds one exception to fill-only: replacing an unpublished demoted claim.
    """
    empty = existing.run_cost_status is None and all(
        getattr(existing, field) is None for field in (*MONEY_FIELDS, *CLAIM_FIELDS)
    )
    corrected = (
        is_unpriced_partial(existing)
        and existing.claimed_run_cost_usd is not None
        and submission.run_cost_status == "complete"
        and not demote_cost(submission)
    )
    if empty or corrected:
        return submission_cost(submission)
    if existing.run_cost_status is None and existing.run_cost_usd is not None:
        # INVARIANT: legacy priced rows have a null status. The AMOUNT is the fill-only sentinel.
        return {"run_cost_status": "complete"}
    return {}
