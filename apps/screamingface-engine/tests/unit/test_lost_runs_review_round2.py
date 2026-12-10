"""The lost-run sweep's second review round (OME-2058, PR #2302 review 2), with no broker.

FEATURE: find and fail a run the queue will never start (GitHub #2107).

RULE: never fail a run that can still start; when in doubt the sweep answers unknown.

(Case 1 of the review, a consumer recreated while the probe runs, is covered in
`test_lost_runs_verdict_recheck.py`.)

2. A probe whose control connection dropped while it was in flight is unknown, even when the
   connection is back by the time the timeout is handled.
3. A CLOSED control client does not block the probe: the probe redials.
4. The raw frame read answers "no frame" only on a confirmed absence; a JetStream 500/503 is
   unknown.
"""

from types import SimpleNamespace
from typing import Any

import pytest
from nats.js.errors import NotFoundError, ServerError, ServiceUnavailableError
from test_lost_runs_review_fixes import _publisher, _runner

from screamingface_engine.adapters import queue_runner as queue_runner_module
from screamingface_engine.adapters.queue_runner import ControlClient
from screamingface_engine.ports import QueueReadError

# --- 2. a probe interrupted in flight is unknown -----------------------------------------------


class _BlipDuringRequest:
    """Connected before and after; the connection dropped and came back while the request was
    in flight, so the worker's reply was lost."""

    def __init__(self) -> None:
        self.is_disconnected = False
        self.interruptions = 3
        self.requests = 0

    async def request(self, subject: str, payload: bytes, *, timeout: float) -> Any:
        self.requests += 1
        self.interruptions += 1
        raise TimeoutError


@pytest.mark.asyncio
async def test_a_probe_interrupted_in_flight_is_unknown_even_after_reconnect() -> None:
    control = _BlipDuringRequest()

    with pytest.raises(QueueReadError):
        await _runner(control=control).owned_by_worker("t")
    assert control.requests == 1


@pytest.mark.asyncio
async def test_the_control_client_counts_each_disconnection(monkeypatch: Any) -> None:
    seen: dict[str, Any] = {}

    async def _connect(url: str, **kwargs: Any) -> Any:
        seen.update(kwargs)
        return SimpleNamespace(is_connected=True, is_closed=False)

    monkeypatch.setattr(queue_runner_module.nats, "connect", _connect)
    client = ControlClient("nats://unused:4222")
    assert client.interruptions == 0

    await client._client()
    await seen["disconnected_cb"]()
    await seen["disconnected_cb"]()

    assert client.interruptions == 2


# --- 3. a closed control client redials on the next probe --------------------------------------


class _Nc:
    def __init__(self, *, connected: bool, closed: bool, reply: bool = True) -> None:
        self.is_connected = connected
        self.is_closed = closed
        self.reply = reply
        self.requests = 0

    async def request(self, subject: str, payload: bytes, *, timeout: float) -> Any:
        self.requests += 1
        if self.reply:
            return SimpleNamespace(data=b"w")
        raise TimeoutError


def test_a_closed_control_client_is_not_disconnected_its_next_request_redials() -> None:
    client = ControlClient("nats://unused:4222")
    client._nc = _Nc(connected=False, closed=True)  # type: ignore[assignment]

    assert client.is_disconnected is False


@pytest.mark.asyncio
async def test_the_probe_recovers_on_its_own_after_the_control_client_closed(
    monkeypatch: Any,
) -> None:
    fresh = _Nc(connected=True, closed=False)

    async def _connect(url: str, **kwargs: Any) -> Any:
        return fresh

    monkeypatch.setattr(queue_runner_module.nats, "connect", _connect)
    client = ControlClient("nats://unused:4222")
    client._nc = _Nc(connected=False, closed=True)  # type: ignore[assignment]

    assert await _runner(control=client).owned_by_worker("t") is True
    assert fresh.requests == 1


@pytest.mark.asyncio
async def test_a_reconnecting_control_client_is_still_unknown_and_not_sent() -> None:
    client = ControlClient("nats://unused:4222")
    stuck = _Nc(connected=False, closed=False)
    client._nc = stuck  # type: ignore[assignment]

    with pytest.raises(QueueReadError):
        await _runner(control=client).owned_by_worker("t")
    assert stuck.requests == 0


# --- 4. only a confirmed absence is "no frame" -------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("exc", [ServiceUnavailableError(), ServerError()])
async def test_a_jetstream_5xx_on_the_raw_read_is_unknown(exc: Exception) -> None:
    with pytest.raises(QueueReadError):
        await _publisher(exc).has_any_frame("t")


@pytest.mark.asyncio
async def test_a_not_found_is_still_a_confirmed_absence() -> None:
    assert await _publisher(NotFoundError()).has_any_frame("t") is False


# --- review 3: "no responders" across an interruption is unknown too ---------------------------


class _NoRespondersAfterBlip:
    """The connection dropped and came back while the request was in flight, and the broker
    answered "no responders" before any worker had re-subscribed."""

    def __init__(self, *, blips: int) -> None:
        self.is_disconnected = False
        self.interruptions = 3
        self._blips = blips

    async def request(self, subject: str, payload: bytes, *, timeout: float) -> Any:
        self.interruptions += self._blips
        raise queue_runner_module.NoRespondersError


@pytest.mark.asyncio
async def test_no_responders_across_an_interruption_is_unknown() -> None:
    with pytest.raises(QueueReadError):
        await _runner(control=_NoRespondersAfterBlip(blips=1)).owned_by_worker("t")


@pytest.mark.asyncio
async def test_no_responders_on_a_steady_connection_is_still_not_held() -> None:
    assert await _runner(control=_NoRespondersAfterBlip(blips=0)).owned_by_worker("t") is False
