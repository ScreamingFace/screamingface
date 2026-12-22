"""Whether a prepared run's failure is permanent travels from its child to the App's frame (C14).

FEATURE: Unit 6 prepared Router inputs. STORY: as a researcher whose sync prepared root GET failed
on a prepared definition it can never read (missing, denied or corrupt), I get ``502
internal_error`` with ``permanent: true`` and do not retry; when the App's store was only down,
``permanent: false``.

INVARIANT: the run's own terminal frame decides ``permanent``: the child's watch keeps it, the
SETTLED line and the outcome carry it, and only a winning proposal's frame shows it.
INVARIANT: written only when known: an outcome or SETTLED line without it keeps its wire form and
reads back None, which a frame shows as False.
INVARIANT: a value that is not a bool is refused, never guessed.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import pytest
from test_prepared_outcomes import ADMISSION as OUTCOME_ADMISSION
from test_prepared_outcomes import TOPIC as OUTCOME_TOPIC
from test_prepared_outcomes import Log, _consumer, _Runner
from test_run_evidence_settlement import _finished_task
from test_supervisor_prepared_proposals import _Exits, _Get, _one, _rig, _Spawns

from screamingface_engine.adapters.memory import InMemoryEventStream
from screamingface_engine.candidate_outcomes import (
    CandidateOutcome,
    decode_outcome,
    encode_outcome,
)
from screamingface_engine.child_protocol import (
    ProtocolError,
    Settled,
    decode_settled,
    encode_settled,
)
from screamingface_engine.run_evidence import SettlementWatch, settlement_of
from screamingface_engine.runner import main
from screamingface_engine.runs.prepared_terminal_rows import Committed
from url4.streaming.protocol import TerminatedData, TerminatedEvent, source_for
from url4.streaming.protocol.taxonomy import ErrorInfo

TOPIC = "prepared-topic"
UNAVAILABLE = "router_input_unavailable"


def _terminated(status: Any, error: ErrorInfo | None) -> TerminatedEvent:
    return TerminatedEvent(
        id="term",
        source=source_for(TOPIC),
        subject=TOPIC,
        data=TerminatedData(status=status, error=error),
    )


# --- the outcome on the wire ---------------------------------------------------------------------


def test_an_outcome_whose_permanence_is_unknown_keeps_its_wire_form() -> None:
    payload = encode_outcome(TOPIC, CandidateOutcome("failed", UNAVAILABLE))

    assert "permanent" not in json.loads(payload)
    assert decode_outcome(payload)[1].permanent is None


@pytest.mark.parametrize("permanent", [True, False])
def test_an_outcomes_permanence_survives_the_wire(permanent: bool) -> None:
    payload = encode_outcome(TOPIC, CandidateOutcome("failed", UNAVAILABLE, permanent=permanent))

    assert json.loads(payload)["permanent"] is permanent
    assert decode_outcome(payload)[1].permanent is permanent


def test_two_outcomes_that_differ_only_in_permanence_are_one_verdict() -> None:
    """WHY: copies of one verdict from an older producer may not carry it."""
    known = CandidateOutcome("failed", UNAVAILABLE, permanent=True)

    assert known == CandidateOutcome("failed", UNAVAILABLE)


@pytest.mark.parametrize("value", [1, 0, "true", [True]])
def test_a_permanence_that_is_not_a_bool_is_refused(value: Any) -> None:
    """WHY ``Any``: the value is a producer's mistake no type check stops at runtime."""
    body = json.loads(encode_outcome(TOPIC, CandidateOutcome("failed", UNAVAILABLE)))
    body["permanent"] = value

    with pytest.raises(ValueError, match="permanent"):
        decode_outcome(json.dumps(body).encode())
    with pytest.raises(ValueError, match="permanent"):
        CandidateOutcome("failed", UNAVAILABLE, permanent=value)


# --- the child's SETTLED line --------------------------------------------------------------------


@pytest.mark.parametrize("permanent", [True, False, None])
def test_a_settled_lines_permanence_survives_the_pipe(permanent: bool | None) -> None:
    settled = Settled("failed", UNAVAILABLE, None, permanent=permanent)

    line = encode_settled(settled)

    assert (b'"permanent"' in line) is (permanent is not None)
    assert decode_settled(line).permanent is permanent


@pytest.mark.parametrize("value", ["1", '"true"', "[]"])
def test_a_settled_permanence_that_is_not_a_bool_is_refused(value: str) -> None:
    line = encode_settled(Settled("failed", UNAVAILABLE, None)).rstrip(b"}\n")
    line += b',"permanent":' + value.encode() + b"}\n"

    with pytest.raises(ProtocolError, match="permanent"):
        decode_settled(line)


def test_the_child_reports_the_permanence_its_outcome_carries() -> None:
    outcome = CandidateOutcome("failed", UNAVAILABLE, permanent=True)

    assert main._settled(outcome).permanent is True
    assert main._settled(CandidateOutcome("succeeded")).permanent is None


# --- the child's watch of its own terminal frame -------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("permanent", [True, False])
async def test_the_landed_terminal_frame_decides_the_permanence(permanent: bool) -> None:
    watch = SettlementWatch(InMemoryEventStream())
    error = ErrorInfo(code=UNAVAILABLE, message="details", permanent=permanent)
    await watch.publish(TOPIC, _terminated("failed", error))

    outcome = settlement_of(watch, await _finished_task())

    assert (outcome.error_code, outcome.permanent) == (UNAVAILABLE, permanent)


@pytest.mark.asyncio
async def test_a_frame_with_no_error_leaves_the_permanence_unknown() -> None:
    watch = SettlementWatch(InMemoryEventStream())
    earlier = ErrorInfo(code=UNAVAILABLE, message="details", permanent=True)
    await watch.publish(TOPIC, _terminated("failed", earlier))
    await watch.publish(TOPIC, _terminated("succeeded", None))

    outcome = settlement_of(watch, await _finished_task())

    assert (outcome.status, outcome.permanent) == ("succeeded", None)


# --- the supervisor's proposal of the child's exit -----------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("permanent", [True, False])
async def test_the_childs_permanence_rides_its_proposal(permanent: bool) -> None:
    settled = Settled("failed", UNAVAILABLE, None, permanent=permanent)
    rig, channel = _rig(_Spawns(lambda: _Exits(0), settled))

    await rig.supervisor.supervise(_Get())

    assert _one(channel).permanent is permanent


@pytest.mark.asyncio
async def test_a_proposal_the_worker_classified_leaves_the_permanence_unknown() -> None:
    rig, channel = _rig(_Spawns(lambda: _Exits(0)))

    await rig.supervisor.supervise(_Get())

    assert _one(channel).permanent is None


# --- the App's frame for a proposal --------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(("permanent", "shown"), [(True, True), (False, False), (None, False)])
async def test_the_winning_proposals_frame_shows_its_permanence(
    permanent: bool | None, shown: bool
) -> None:
    log: Log = []
    runner = _Runner(log)
    proposal = CandidateOutcome(
        "failed", UNAVAILABLE, admission_id=OUTCOME_ADMISSION, permanent=permanent
    )

    assert await _consumer(log, runner).settle(OUTCOME_TOPIC, proposal) is True

    ((status, error),) = runner.frames
    assert status == "failed"
    assert error is not None
    assert (error.code, error.permanent) == (UNAVAILABLE, shown)


@pytest.mark.asyncio
async def test_a_losing_proposal_shows_only_the_committed_kind() -> None:
    """WHY False: the store keeps the kind alone, so the winner's permanence is not known here."""
    log: Log = []
    runner = _Runner(log)
    proposal = CandidateOutcome(
        "failed", UNAVAILABLE, admission_id=OUTCOME_ADMISSION, permanent=True
    )
    standing = Committed(OUTCOME_ADMISSION, False, "failed")

    assert await _consumer(log, runner, standing=standing).settle(OUTCOME_TOPIC, proposal) is True

    ((_, error),) = runner.frames
    assert error is not None
    assert (error.code, error.permanent) == ("internal_error", False)


def test_a_cost_and_permanence_ride_one_outcome() -> None:
    outcome = CandidateOutcome("failed", UNAVAILABLE, Decimal("0.01"), permanent=True)

    decoded = decode_outcome(encode_outcome(TOPIC, outcome))[1]

    assert (decoded.cost_usd, decoded.permanent) == (Decimal("0.01"), True)
