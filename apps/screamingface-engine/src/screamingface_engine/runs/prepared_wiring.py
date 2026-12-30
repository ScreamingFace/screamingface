"""The prepared Router input parts of the Runs lifecycle (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. `runs.wiring` opens them with the registry and closes them
before it: the store behind the PUT and the prepared GET, the server of the workers' begins and
reads, the hosted sweep of expired inputs, the stop decisions of prepared GETs, the commit
signals their pending responses wake on, and the sweep of their terminals and stops.

INVARIANT: the admission store and the signals are None unless the node advertises the capability
(`runs.prepared_inputs.prepared_input_store`). The stop decisions, their outcome consumer and the
server also run on the settlement store, which every hosted node on PostgreSQL opens while the
fleet switch is on (`fleet_settlement_store`), so a node that stops admitting still settles what
was admitted. With neither store, the stop entries take the queue path alone, with no lookup.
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
    PreparedInputConfigError,
    PreparedInputServing,
    prepared_input_serving,
)
from screamingface_engine.runs.prepared_input_sweep import prepared_input_sweeper
from screamingface_engine.runs.prepared_inputs import (
    PREPARED_INPUT_CAPABILITY_ID,
    PreparedInputStore,
    prepared_settlement_store,
)
from screamingface_engine.runs.prepared_marker_budget import MarkerBudget
from screamingface_engine.runs.prepared_outcomes import PreparedOutcomes
from screamingface_engine.runs.prepared_signals import LISTEN_CONNECTIONS, TerminalSignals
from screamingface_engine.runs.prepared_stops import PreparedStops
from screamingface_engine.runs.prepared_terminals import PreparedTerminals
from screamingface_engine.runs.topic_owners import TopicOwners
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
    # The ordinary root GET's topic claim: on every hosted PostgreSQL App while the switch is on.
    owners: TopicOwners | None = None


def clear_prepared(state: Any) -> None:
    """Withdraw every prepared part from the App: before it starts, and at stop."""
    publish_prepared(state, PreparedParts(None, None, None))
    for name in PREPARED_TASKS:
        setattr(state, name, None)


def check_fleet_switch(settings: Settings, *, hosted: bool) -> None:
    """Refuse a ``hosted`` node with Runs on that would admit while the fleet switch is off.

    WHY: its peers would then settle nothing it admits, and its own stops would skip the lookup
    that finds a prepared GET (C14), so the start fails before anything opens.

    Raises:
        PreparedInputConfigError: the node advertises ``router-input-ref-v1`` with the switch off.
    """
    advertised = PREPARED_INPUT_CAPABILITY_ID in settings.advertised_capabilities
    if hosted and advertised and not settings.prepared_input_fleet_enabled:
        raise PreparedInputConfigError(
            f"URL4_CLOUD_ADVERTISED_CAPABILITIES names {PREPARED_INPUT_CAPABILITY_ID} while "
            "URL4_CLOUD_PREPARED_INPUT_FLEET_ENABLED is false; turn the fleet switch on for "
            "every App first"
        )


def check_fleet_store(
    settings: Settings, settling: PreparedInputStore | None, *, local: bool
) -> None:
    """Refuse a hosted App with the fleet switch on and no settlement store (`settling`): Runs
    off, or a database other than PostgreSQL.

    WHY at start, not per request: it could not claim a root topic, so it would start ordinary
    runs on topics a peer's prepared GET may own (C14); the configuration fails the deploy, and an
    owner unreadable on a started App stays the claim's 503. A local App never admits, so the
    switch is not its own.

    Raises:
        PreparedInputConfigError: the switch is on and this hosted App has no settlement store.
    """
    if settings.prepared_input_fleet_enabled and not local and settling is None:
        raise PreparedInputConfigError(
            "URL4_CLOUD_PREPARED_INPUT_FLEET_ENABLED is true, but this hosted App has no "
            "PostgreSQL Runs database (URL4_CLOUD_DATABASE_URL) to claim root topics on; set it, "
            "or turn the fleet switch off"
        )


def fleet_settlement_store(
    settings: Settings, context: TortoiseContext | None, *, local: bool
) -> PreparedInputStore | None:
    """The settlement store while the fleet switch is on (`prepared_settlement_store`), else
    None: a fleet that never enabled prepared admission, or has drained it, looks nothing up."""
    if not settings.prepared_input_fleet_enabled:
        return None
    return prepared_settlement_store(context, local=local)


def publish_prepared(state: Any, parts: PreparedParts) -> None:
    """Hand the App the parts its routes and its /metrics read: the store, the stop decisions,
    the signals, the ordinary topic claim and the outcome consumer."""
    state.prepared_inputs = parts.inputs
    state.prepared_stops = parts.stops
    state.prepared_signals = parts.signals
    state.topic_owners = parts.owners
    state.prepared_outcomes = parts.outcomes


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
    stops = PreparedStops(terminals, job_runner, MarkerBudget(usable))
    # The stops count what the runner's prepared appends find already on the stream.
    job_runner.observe_prepared_terminals(stops.observe_terminal)
    return stops


def open_prepared(
    settings: Settings,
    inputs: PreparedInputStore | None,
    context: TortoiseContext | None,
    *,
    job_runner: JobRunner | None,
    settling: PreparedInputStore | None = None,
) -> PreparedParts:
    """Build the parts around the admission store ``inputs`` (None while closed) on ``context``.

    ``settling``: the store behind prepared work already admitted (`fleet_settlement_store`).
    While ``inputs`` is closed, the stops, their outcome consumer and the server run on it, so a
    node that admits nothing still settles, stops and serves what was admitted (C14 G6).
    A grant key too short to sign with fails here, before any task starts.
    """
    machinery = inputs if inputs is not None else settling
    # WHY no server for an unkeyed node that admits nothing: none of its inputs go unserved, so it
    # has nothing to warn of; a keyed one serves the begins and reads of work admitted elsewhere.
    served = prepared_input_serving(
        settings, machinery if inputs is not None or _keyed(settings) else None
    )
    signals = None if inputs is None or context is None else TerminalSignals(context)
    # WHY: the signals' listen holds a connection of the same pool while the App runs.
    held = 0 if signals is None else LISTEN_CONNECTIONS
    stops = prepared_stops(settings, machinery, job_runner, held=held)
    outcomes = None if stops is None else PreparedOutcomes(stops)
    # INVARIANT (C14): the ordinary GET claims its topic exactly where a prepared GET may be
    # admitted or settled: the switch on, on the settlement store. Elsewhere (a local App, the
    # switch off) the legacy path; a hosted App with the switch on and no store never started
    # (`check_fleet_store`).
    owners = (
        TopicOwners(settling)
        if settings.prepared_input_fleet_enabled and settling is not None
        else None
    )
    return PreparedParts(inputs, served, stops, signals, outcomes, owners)


def _keyed(settings: Settings) -> bool:
    """Whether a grant key is set; its length is checked where the server is built."""
    key = settings.prepared_input_grant_key
    return key is not None and bool(key.get_secret_value())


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
    "check_fleet_store",
    "check_fleet_switch",
    "clear_prepared",
    "fleet_settlement_store",
    "open_prepared",
    "prepared_stops",
    "publish_prepared",
    "start_prepared_tasks",
]
