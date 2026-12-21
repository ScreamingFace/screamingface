"""A stop's new marker is charged to its verified caller under this App's caps (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. `PreparedStops` hands the marker step the verified caller
and the per-caller cap, so the database counts that caller's markers whichever App writes them.
INVARIANT: every verified caller is charged, the shared key of hosted callers with no identity
included; no caller is turned into an uncharged one.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import cast

import pytest
from _fakes import RecordingJobRunner

from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_marker_budget import (
    CALLER_MARKERS,
    GLOBAL_MARKERS,
    MarkerBudget,
)
from screamingface_engine.runs.prepared_stops import PreparedStops, StopAnswer, Stopper
from screamingface_engine.runs.prepared_terminals import PreparedTerminals, StopDecision
from screamingface_engine.runs.records import owner_key

TOPIC = "prepared-charge-topic"
EXP = datetime(2026, 7, 21, 9, 0, tzinfo=UTC)
Mark = tuple[str, datetime, int, str | None, int]


class _Charged(PreparedTerminals):
    """No decision holds any topic; records each marker step and what it was charged to."""

    def __init__(self) -> None:
        super().__init__(cast(PreparedInputStore, object()), lost_after=timedelta(hours=48))
        self.marks: list[Mark] = []

    async def stop(self, topic: str) -> StopDecision | None:
        return None

    async def mark(
        self,
        topic: str,
        expires_at: datetime,
        cap: int,
        *,
        caller: str | None = None,
        caller_cap: int = CALLER_MARKERS,
    ) -> StopDecision:
        self.marks.append((topic, expires_at, cap, caller, caller_cap))
        return StopDecision(None)


def test_the_per_caller_cap_is_the_qualified_256() -> None:
    assert (CALLER_MARKERS, MarkerBudget(5).caller_cap) == (256, 256)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "caller", [owner_key("alice@example.com"), ""], ids=["verified", "hosted with no identity"]
)
async def test_a_new_marker_is_charged_to_the_stops_caller_under_this_apps_caps(
    caller: str,
) -> None:
    terminals = _Charged()
    stops = PreparedStops(terminals, RecordingJobRunner(), MarkerBudget(5, cap=7, caller_cap=3))

    assert await stops.stop(TOPIC, Stopper(caller, EXP)) is StopAnswer.ORDINARY

    assert terminals.marks == [(TOPIC, EXP, 7, caller, 3)]


@pytest.mark.asyncio
async def test_the_default_budget_charges_at_the_qualified_caps() -> None:
    terminals, caller = _Charged(), owner_key("bob@example.com")

    await PreparedStops(terminals, RecordingJobRunner()).stop(TOPIC, Stopper(caller, EXP))

    assert terminals.marks == [(TOPIC, EXP, GLOBAL_MARKERS, caller, CALLER_MARKERS)]
