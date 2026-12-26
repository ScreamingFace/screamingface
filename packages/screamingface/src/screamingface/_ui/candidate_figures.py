"""Per-Candidate figures shared by the live table and the Report (OME-2168, OME-2169)."""

from __future__ import annotations

from decimal import Decimal


def full_cost_usd(cost_usd: Decimal | None, cache_saved_cost_usd: Decimal | None) -> Decimal | None:
    """What the work would have cost with no cache: spend plus the provider-priced saving.

    FEATURE: full cost (OME-2168), reused by the Report (OME-2169).
    INVARIANT: an unknown spend stays unknown; a ``None`` saving means nothing priceable was
    observed and adds nothing.
    WHY not ``cache_saved_cost_archive_usd``: that amount comes from a different call of the
    same model, so it proves nothing about this Candidate's own calls (see ``sf.Span``).
    """
    if cost_usd is None:
        return None
    if cache_saved_cost_usd is None:
        return cost_usd
    return cost_usd + cache_saved_cost_usd


__all__: list[str] = []
