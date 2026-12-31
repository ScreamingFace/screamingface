"""Where the deployed worker asks the App for a prepared run's grant (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs: the worker begins each prepared run on its own control
connection, and its supervisors decide the run from the answer (`worker.prepared_start`).
INVARIANT: the composition root hands the worker one begin client, on the control connection,
bounded by `BEGIN_BUDGET_S`; the worker hands that client to its supervisor unchanged. A worker
built without one asks nothing, so its prepared runs are released, never run.
INVARIANT: the worker waits longer than the App's own budget, so an answer the App gives in time
is never read as an outage.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, cast

import pytest

from screamingface_engine.adapters import factory
from screamingface_engine.candidate_outcomes import CandidateOutcome, OutcomeNotAccepted
from screamingface_engine.config import Settings
from screamingface_engine.prepared_begin import BeginAnswer, BeginKey, ClaimProof, encode_answer
from screamingface_engine.runs.prepared_begin_service import DEFAULT_BUDGET_S as APP_BUDGET_S
from screamingface_engine.subjects import PREPARED_INPUT_BEGIN_SUBJECT
from screamingface_engine.worker import loop as worker_loop
from screamingface_engine.worker.prepared_start import BEGIN_BUDGET_S, PreparedBegin

PROOF = ClaimProof("c" * 64, "runner-0:1", 7, BeginKey())
GRANT = "v1.grant.mac"


class _Sub:
    def __init__(self) -> None:
        self.inbox: asyncio.Queue[bytes] = asyncio.Queue()

    async def next_msg(self, timeout: float | None = None) -> Any:
        data = await asyncio.wait_for(self.inbox.get(), timeout)
        return SimpleNamespace(data=data)

    async def unsubscribe(self) -> None:
        return None


class _Control:
    """The worker's control connection; the App answers ``answer`` on a begin's inbox, if any."""

    def __init__(self, answer: bytes | None) -> None:
        self._answer = answer
        self.subs: dict[str, _Sub] = {}
        self.sent: list[str] = []

    def new_inbox(self) -> str:
        return f"_INBOX.worker.{len(self.subs)}"

    async def subscribe(self, subject: str, *, max_msgs: int = 0) -> _Sub:
        del max_msgs
        self.subs[subject] = _Sub()
        return self.subs[subject]

    async def publish(self, subject: str, payload: bytes = b"", reply: str = "") -> None:
        del payload
        self.sent.append(subject)
        if self._answer is not None and reply:
            self.subs[reply].inbox.put_nowait(self._answer)

    async def close(self) -> None:
        return None


def _composed(
    monkeypatch: pytest.MonkeyPatch, control: _Control, outcomes: SimpleNamespace | None = None
) -> dict[str, Any]:
    """`run_worker` with its clients faked; the keyword arguments it built the worker with."""

    async def nothing(*args: Any, **kwargs: Any) -> None:
        del args, kwargs

    queue = SimpleNamespace(ensure_stream=nothing)
    publisher = SimpleNamespace(
        declare_events_stream=nothing, delete_stream=nothing, trim_retained=nothing
    )
    outcomes = outcomes or SimpleNamespace(ensure_stream=nothing, close=nothing)
    claims = SimpleNamespace(ensure_bucket=nothing, close=nothing)
    built: dict[str, Any] = {}

    async def connect(url: str) -> _Control:
        del url
        return control

    class _Worker:
        def __init__(self, **kwargs: Any) -> None:
            built.update(kwargs)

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
    return built


def test_the_deployed_worker_begins_on_its_control_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    control = _Control(encode_answer(BeginAnswer(grant=GRANT)))

    prepared = _composed(monkeypatch, control)["prepared"]

    assert isinstance(prepared, PreparedBegin)
    assert asyncio.run(prepared.begin(PROOF)) == BeginAnswer(grant=GRANT)
    assert control.sent == [PREPARED_INPUT_BEGIN_SUBJECT]


def test_the_deployed_worker_waits_its_begin_budget_and_no_longer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(worker_loop, "BEGIN_BUDGET_S", 0.05)
    prepared = _composed(monkeypatch, _Control(None))["prepared"]

    async def begin() -> BeginAnswer:
        async with asyncio.timeout(5):
            return await prepared.begin(PROOF)

    assert asyncio.run(begin()) == BeginAnswer(refusal="outage")


def test_the_worker_waits_longer_than_the_app_answers() -> None:
    assert BEGIN_BUDGET_S > APP_BUDGET_S


class _Starts:
    async def begin(self, proof: ClaimProof) -> BeginAnswer:
        del proof
        return BeginAnswer(refusal="unavailable")


def _supervisor_kwargs(monkeypatch: pytest.MonkeyPatch, **extra: Any) -> dict[str, Any]:
    seen: dict[str, Any] = {}

    class _Supervisor:
        def __init__(self, **kwargs: Any) -> None:
            seen.update(kwargs)

    async def spawn(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs

    monkeypatch.setattr(worker_loop, "RunSupervisor", _Supervisor)
    worker_loop.Worker(
        queue=cast(Any, SimpleNamespace()),
        publisher=cast(Any, SimpleNamespace()),
        slots=1,
        drain_grace_s=0.1,
        io_capacity=1,
        memory_budget_bytes=1024**3,
        spawn=spawn,
        **extra,
    )
    return seen


def test_the_worker_hands_its_begin_client_to_its_supervisor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    starts = _Starts()

    assert _supervisor_kwargs(monkeypatch, prepared=starts)["prepared"] is starts


def test_a_worker_built_without_a_begin_client_gives_its_supervisor_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _supervisor_kwargs(monkeypatch)["prepared"] is None


def test_the_deployed_worker_exposes_its_outcome_metrics(monkeypatch: pytest.MonkeyPatch) -> None:
    """E5 P2 spec R6: the backlog, and the stream's permission errors, reach the registry the
    worker serves."""

    async def refuse(topic: str, outcome: Any) -> None:
        raise OutcomeNotAccepted("the broker is unreachable")

    built = _composed(monkeypatch, _Control(None))
    outcomes, metrics = built["outcomes"], built["metrics"]
    outcomes.acl_errors, outcomes.publish = 2, refuse
    monkeypatch.undo()
    retries = _supervisor_kwargs(monkeypatch, outcomes=outcomes, metrics=metrics)["outcome_retries"]

    async def pending() -> float | None:
        await retries.publish("t", CandidateOutcome("succeeded", None, None))
        return metrics.registry.get_sample_value(f"{_PREFIX}_outcome_retries_pending")

    assert asyncio.run(pending()) == 1
    assert metrics.registry.get_sample_value(f"{_PREFIX}_outcome_nats_acl_errors_total") == 2


_PREFIX = "screamingface_engine_worker"


def test_the_deployed_worker_leaves_the_apps_consumer_as_it_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The App and the runner pool roll out apart: a runner of another release used to put its own
    `ack_wait` on the consumer the App's writer reads."""
    declared: list[dict[str, bool]] = []

    async def ensure_stream(**kwargs: bool) -> None:
        declared.append(kwargs)

    async def close() -> None:
        return None

    outcomes = SimpleNamespace(ensure_stream=ensure_stream, close=close)

    _composed(monkeypatch, _Control(None), outcomes)

    assert declared == [{"update": True, "update_consumer": False}]
