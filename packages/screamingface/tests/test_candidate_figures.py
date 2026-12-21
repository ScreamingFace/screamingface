"""OME-2168: full cost, the figure the live table's Full cost column shows."""

from decimal import Decimal

from screamingface._ui.candidate_figures import full_cost_usd


def test_full_cost_adds_the_provider_priced_cache_saving() -> None:
    # pareto_cross on the 2026-12-16 draco-3pass run: spend plus the saving of its two cache hits.
    assert full_cost_usd(Decimal("6.57158154347"), Decimal("0.91803469618")) == Decimal(
        "7.48961623965"
    )


def test_full_cost_equals_spend_when_nothing_was_saved() -> None:
    # INVARIANT: None means "nothing priceable observed"; it adds nothing, it is not unknown.
    assert full_cost_usd(Decimal("4.75930276606"), None) == Decimal("4.75930276606")
    assert full_cost_usd(Decimal("0"), None) == Decimal("0")


def test_full_cost_is_unknown_when_spend_is_unknown() -> None:
    # INVARIANT: an unknown spend never becomes a plausible total from the saving alone.
    assert full_cost_usd(None, None) is None
    assert full_cost_usd(None, Decimal("0.5")) is None
