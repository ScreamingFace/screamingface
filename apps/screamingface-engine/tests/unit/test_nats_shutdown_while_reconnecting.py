"""A NATS adapter's `close()` ends its client in any connection state, and the worker's shutdown
closes every client it opened even when one of those closes raises.

FEATURE: the run-queue worker's clean shutdown (topic claims, candidate outcomes, control).
STORY: as an operator, I stop a worker whose link to the claims bucket was cut and is still
reconnecting; the worker still closes every connection it opened and reports what failed,
instead of the first `ConnectionReconnectingError` skipping the closes after it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import pytest
from nats.aio.client import Client
from nats.errors import ConnectionReconnectingError

from screamingface_engine.adapters import factory
from screamingface_engine.adapters.candidate_outcomes_jetstream import (
    JetStreamCandidateOutcomeStream,
)
from screamingface_engine.adapters.topic_claims_jetstream import JetStreamTopicClaims
from screamingface_engine.config import Settings
from screamingface_engine.worker import loop as worker_loop

Adapter = JetStreamTopicClaims | JetStreamCandidateOutcomeStream

# WHY these two: they are the NATS adapters whose close() drained the client; the others close
# it. Each keeps a second handle beside its client (`_kv`, `_js`) that close() must drop too.
ADAPTERS: list[tuple[Callable[[], Adapter], str]] = [
    (lambda: JetStreamTopicClaims("nats://unused:4222"), "_kv"),
    (lambda: JetStreamCandidateOutcomeStream("nats://unused:4222"), "_js"),
]
ADAPTER_IDS = ["topic-claims", "candidate-outcomes"]
PENDING = [Client.CONNECTING, Client.RECONNECTING]
PENDING_IDS = ["connecting", "reconnecting"]


class _HeldClient(Client):
    """A real nats-py client held in one connection state.

    WHY real: its own `drain()` runs unchanged, so a client still connecting or reconnecting
    raises nats-py's `ConnectionReconnectingError` exactly as a live one does. Only `close()` is
    replaced (recorded), because closing a client that never connected needs a socket.
    """

    def __init__(self, status: int, *, fails: Exception | None = None) -> None:
        super().__init__()
        self._status = status
        self.fails = fails
        self.closes = 0

    async def close(self) -> None:
        self.closes += 1
        self._status = Client.CLOSED
        if self.fails is not None:
            raise self.fails


class _FailingClient(_HeldClient):
    """A connected client whose shutdown fails, whichever call the adapter makes."""

    def __init__(self) -> None:
        super().__init__(Client.CONNECTED, fails=RuntimeError("the socket would not close"))

    async def drain(self) -> None:
        assert self.fails is not None
        raise self.fails


@pytest.mark.asyncio
@pytest.mark.parametrize("status", PENDING, ids=PENDING_IDS)
@pytest.mark.parametrize(("make", "handle"), ADAPTERS, ids=ADAPTER_IDS)
async def test_close_ends_a_client_that_is_still_reconnecting(
    make: Callable[[], Adapter], handle: str, status: int
) -> None:
    """INVARIANT: a shutdown never depends on the broker answering. A client whose link was cut
    is closed, not drained, and the adapter forgets both of its handles."""
    held = _HeldClient(status)
    with pytest.raises(ConnectionReconnectingError):  # WHY: the premise, nats-py's own refusal
        await held.drain()
    adapter = make()
    adapter._nc = held
    setattr(adapter, handle, object())

    await adapter.close()

    assert (held.closes, held.is_closed) == (1, True)
    assert (adapter._nc, getattr(adapter, handle)) == (None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize(("make", "handle"), ADAPTERS, ids=ADAPTER_IDS)
async def test_a_close_that_fails_still_drops_the_handles(
    make: Callable[[], Adapter], handle: str
) -> None:
    """INVARIANT: the adapter forgets its client even when closing it fails, so nothing reuses a
    half-closed connection; the failure still reaches the caller."""
    adapter = make()
    adapter._nc = _FailingClient()
    setattr(adapter, handle, object())

    with pytest.raises(RuntimeError, match="would not close"):
        await adapter.close()

    assert (adapter._nc, getattr(adapter, handle)) == (None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize(("make", "handle"), ADAPTERS, ids=ADAPTER_IDS)
async def test_close_does_nothing_when_unopened_or_already_closed(
    make: Callable[[], Adapter], handle: str
) -> None:
    """Guard: close() stays idempotent; it never closes a closed client a second time."""
    adapter = make()
    await adapter.close()  # never opened
    closed = _HeldClient(Client.CLOSED)
    adapter._nc = closed

    await adapter.close()
    await adapter.close()

    assert closed.closes == 0
    assert (adapter._nc, getattr(adapter, handle)) == (None, None)


class _Closes:
    """Records each client's close, in order, and raises from the ones told to fail."""

    def __init__(self, failing: tuple[str, ...]) -> None:
        self.order: list[str] = []
        self.errors = {name: RuntimeError(f"{name} did not close") for name in failing}

    def of(self, name: str) -> Callable[[], Awaitable[None]]:
        async def close() -> None:
            self.order.append(name)
            if name in self.errors:
                raise self.errors[name]

        return close


def _run_worker(monkeypatch: pytest.MonkeyPatch, closes: _Closes) -> None:
    """`run_worker` with its three clients faked and a worker that returns at once.

    WHY the composition root itself: the shutdown under test is its `finally`, so only a run of
    `run_worker` shows which closes a raising one skips."""

    async def nothing(*args: Any, **kwargs: Any) -> None:
        return None

    queue = SimpleNamespace(ensure_stream=nothing)
    publisher = SimpleNamespace(
        declare_events_stream=nothing, delete_stream=nothing, trim_retained=nothing
    )
    outcomes = SimpleNamespace(ensure_stream=nothing, close=closes.of("outcomes"))
    claims = SimpleNamespace(ensure_bucket=nothing, close=closes.of("claims"))
    control = SimpleNamespace(publish=nothing, close=closes.of("nc"))

    async def connect(url: str) -> SimpleNamespace:
        return control

    class _Worker:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

        async def run(self) -> None:
            return None

    monkeypatch.setattr(worker_loop, "worker_composition", lambda settings: (queue, publisher))
    monkeypatch.setattr(factory, "build_candidate_outcome_stream", lambda settings: outcomes)
    monkeypatch.setattr(factory, "build_topic_claims", lambda settings: claims)
    monkeypatch.setattr(worker_loop, "register_events_publish_conflicts_metrics", lambda m, p: None)
    monkeypatch.setattr(worker_loop, "build_deletion_cost_publisher", lambda *a, **k: None)
    monkeypatch.setattr(worker_loop.nats, "connect", connect)
    monkeypatch.setattr(worker_loop, "Worker", _Worker)
    worker_loop.run_worker(Settings(worker_metrics_port=0))


@pytest.mark.parametrize(
    "failing",
    [("claims",), ("outcomes",), ("claims", "outcomes")],
    ids=["claims-raises", "outcomes-raises", "both-raise"],
)
def test_shutdown_closes_every_client_when_a_close_raises(
    monkeypatch: pytest.MonkeyPatch, failing: tuple[str, ...]
) -> None:
    """INVARIANT: one close that raises never skips the closes after it, and its error is never
    swallowed: the last error surfaces, carrying the earlier one as its context."""
    closes = _Closes(failing)

    with pytest.raises(RuntimeError) as raised:
        _run_worker(monkeypatch, closes)

    assert closes.order == ["claims", "outcomes", "nc"]
    errors = [closes.errors[name] for name in failing]
    assert raised.value is errors[-1]
    assert raised.value.__context__ is (errors[0] if len(errors) > 1 else None)


def test_a_clean_shutdown_closes_the_three_clients_in_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Guard: claims, then outcomes, then the control connection, as before."""
    closes = _Closes(())

    _run_worker(monkeypatch, closes)

    assert closes.order == ["claims", "outcomes", "nc"]
