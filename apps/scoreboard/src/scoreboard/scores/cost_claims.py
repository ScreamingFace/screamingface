"""Keep old SDK cost claims separate from publishable costs (OME-1442)."""

from packaging.version import InvalidVersion, Version

from .models import Score
from .schemas import ScoreSubmission

_COST_FLOOR = Version("0.1.2")
MONEY_FIELDS = ("run_cost_usd", "cache_saved_cost_usd", "cache_saved_cost_archive_usd")
CLAIM_FIELDS = tuple(f"claimed_{field}" for field in MONEY_FIELDS)


def demote_cost(submission: ScoreSubmission) -> bool:
    client = submission.client
    if submission.run_cost_status != "complete" or client is None or client.name != "screamingface":
        return False
    try:
        return Version(client.version or "") < _COST_FLOOR
    except InvalidVersion:
        # WHY accept invalid versions: the result still ranks; only its cost is untrustworthy.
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


def has_unpublished_claim(row: Score) -> bool:
    return (
        row.run_cost_status == "partial"
        and row.claimed_run_cost_usd is not None
        and all(getattr(row, field) is None for field in MONEY_FIELDS)
    )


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
        has_unpublished_claim(existing)
        and submission.run_cost_status == "complete"
        and not demote_cost(submission)
    )
    if empty or corrected:
        return submission_cost(submission)
    if existing.run_cost_status is None and existing.run_cost_usd is not None:
        # INVARIANT: legacy priced rows have a null status. The AMOUNT is the fill-only sentinel.
        return {"run_cost_status": "complete"}
    return {}
