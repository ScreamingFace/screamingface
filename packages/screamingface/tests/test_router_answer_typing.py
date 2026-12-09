"""The two `Client.route_answer` overloads give each profile kind its own result type (C13).

FEATURE: the inline Router entry (C13, Unit 6). The public-surface snapshot records only the
implementation signature, `(profile: str | Router, input: str) -> RoutedAnswer | RouterAnswer`, so
the pairing of each argument type with its result type is pinned here instead: pyright checks
`_typed` (the gate runs pyright on `tests/`), and the run time checks that both overloads exist.
STORY: as a researcher, my editor tells me `route_answer("expert_router_v1", q)` gives a
`RoutedAnswer` and `route_answer(router, q)` gives an `sf.RouterAnswer`, without a cast.
"""

from __future__ import annotations

from typing import assert_type, get_overloads

import screamingface as sf


def _typed(client: sf.Client, router: sf.Router) -> None:
    """Never called; pyright reads it."""

    assert_type(client.route_answer("expert_router_v1", "question"), sf.RoutedAnswer)
    assert_type(client.route_answer(router, "question"), sf.RouterAnswer)
    assert_type(client.route_answer(profile=router, input="question"), sf.RouterAnswer)


def test_route_answer_declares_one_overload_per_profile_kind() -> None:
    overloads = get_overloads(sf.Client.route_answer)

    assert [list(o.__annotations__) for o in overloads] == [
        ["profile", "input", "return"],
        ["profile", "input", "capture", "pinned_cache", "return"],
    ]
