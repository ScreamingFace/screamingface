"""The prepared Router input parts of the Runs lifecycle (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. `runs.wiring` opens them with the registry and closes them
before it: the store behind the PUT and the prepared GET, the server of the workers' begins and
reads, the hosted sweep of expired inputs, the stop decisions of prepared GETs, the commit
signals their pending responses wake on, and the sweep of their terminals and stops.

INVARIANT: the store, its server, its stop decisions and its signals are None unless the store is
open (`runs.prepared_inputs`, never on this release); the stop entries then take the queue path
alone.
INVARIANT: every part shares the registry's database context, so each is withdrawn from the App
before the registry closes.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Final

from tortoise.context import TortoiseContext

from screamingface_engine.config import Settings
from screamingface_engine.ports import IdentityAwareJobRunner
from screamingface_engine.runs.prepared_get_sweep import PreparedGetSweeper
from screamingface_engine.runs.prepared_input_serving import (
    PreparedInputServing,
    prepared_input_serving,
)
from screamingface_engine.runs.prepared_input_sweep import prepared_input_sweeper
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_marker_budget import MarkerBudget
from screamingface_engine.runs.prepared_outcomes import PreparedOutcomes
from screamingface_engine.runs.prepared_signals import LISTEN_CONNECTIONS, TerminalSignals
from screamingface_engine.runs.prepared_stops import PreparedStops
from screamingface_engine.runs.prepared_terminals import PreparedTerminals
from url4.streaming.interfaces import JobRunner

# The App's background tasks for prepared inputs, cancelled with the Run sweep at stop.
PREPARED_TASKS: Final = (
    "prepared_input_sweep_task",
    "prepared_input_serving_task",
    "prepared_signals_task",
    "prepared_get_sweep_task",
)


@dataclass(frozen=True, slots=True)
class PreparedParts:
    """What `open_prepared` built; nothing runs until `start_prepared_tasks`."""

    inputs: PreparedInputStore | None
    served: PreparedInputServing | None
    stops: PreparedStops | None
    signals: TerminalSignals | None = None
    # The outcome writer's consumer of terminal proposals: wherever stops are decided.
    outcomes: PreparedOutcomes | None = None


def clear_prepared(state: Any) -> None:
    """Withdraw every prepared part from the App: before it starts, and at stop."""
    publish_prepared(state, PreparedParts(None, None, None))
    for name in PREPARED_TASKS:
        setattr(state, name, None)


def publish_prepared(state: Any, parts: PreparedParts) -> None:
    """Hand the App the parts its routes read: the store, the stop decisions and the signals."""
    state.prepared_inputs = parts.inputs
    state.prepared_stops = parts.stops
    state.prepared_signals = parts.signals


def prepared_stops(
    settings: Settings,
    inputs: PreparedInputStore | None,
    job_runner: JobRunner | None,
    *,
    held: int = 0,
) -> PreparedStops | None:
    """The stop decisions of prepared GETs, or None while the store is closed. ``held``: the
    connections of the store's pool that this App holds for its life.

    WHY the budget from the store's own pool, less ``held``: marker work must leave its reserved
    share of the very connections that stops of admitted and live work take (C14 gate 3), and a
    connection held for good is taken by neither.
    """
    if inputs is None or not isinstance(job_runner, IdentityAwareJobRunner):
        return None
    terminals = PreparedTerminals(inputs, lost_after=timedelta(seconds=settings.run_lost_after_s))
    usable = max(0, inputs.pool_size() - held)
    return PreparedStops(terminals, job_runner, MarkerBudget(usable))


def open_prepared(
    settings: Settings,
    inputs: PreparedInputStore | None,
    context: TortoiseContext | None,
    *,
    job_runner: JobRunner | None,
) -> PreparedParts:
    """Build the parts around the store ``inputs`` (None while closed) on ``context``.

    A grant key too short to sign with fails here, before any task starts.
    """
    served = prepared_input_serving(settings, inputs)
    signals = None if inputs is None or context is None else TerminalSignals(context)
    # WHY: the signals' listen holds a connection of the same pool while the App runs.
    held = 0 if signals is None else LISTEN_CONNECTIONS
    stops = prepared_stops(settings, inputs, job_runner, held=held)
    outcomes = None if stops is None else PreparedOutcomes(stops)
    return PreparedParts(inputs, served, stops, signals, outcomes)


def start_prepared_tasks(
    state: Any,
    parts: PreparedParts,
    context: TortoiseContext | None,
    *,
    local: bool,
    loop: asyncio.AbstractEventLoop,
) -> None:
    """Start the sweep, the server, the signals' listen and the GETs' sweep.

    WHY the sweep is not gated like the PUT: stored inputs still expire after a restart that
    stops advertising, and the sweep never accepts a PUT.
    WHY the GETs' sweep only where stops are decided: it settles, repairs and stops through them.
    """
    if (sweeper := prepared_input_sweeper(context, local=local)) is not None:
        state.prepared_input_sweep_task = loop.create_task(sweeper.run())
    if parts.served is not None:
        state.prepared_input_serving_task = loop.create_task(parts.served.run())
    if parts.signals is not None:
        state.prepared_signals_task = loop.create_task(parts.signals.run())
    if parts.stops is not None:
        state.prepared_get_sweep_task = loop.create_task(PreparedGetSweeper(parts.stops).run())


__all__ = [
    "PREPARED_TASKS",
    "PreparedParts",
    "clear_prepared",
    "open_prepared",
    "prepared_stops",
    "publish_prepared",
    "start_prepared_tasks",
]
