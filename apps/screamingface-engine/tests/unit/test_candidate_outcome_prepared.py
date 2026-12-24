"""A prepared root GET's terminal proposal on the outcome channel (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. A worker proposes a prepared GET's terminal as an outcome
that names the GET's admission, with the grant its child reported when one did.
INVARIANT: both are written only when set, so every other outcome keeps its wire form.
INVARIANT: an end report rides only a proposal that names its admission, and a malformed one is
refused like any malformed outcome.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest

from screamingface_engine.candidate_outcomes import (
    MAX_OUTCOME_BYTES,
    CandidateOutcome,
    EndReport,
    decode_outcome,
    encode_outcome,
    within_cap,
)

TOPIC = "prepared-topic"
ADMISSION = UUID("6a1c0f3e-2b4d-4e5f-8a9b-0c1d2e3f4a5b")
CLAIM = UUID("0f2c3a4e-5b6d-4e7f-8a9b-0c1d2e3f4a5c")
AT = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
PROPOSAL = CandidateOutcome(
    "failed",
    "worker_lost",
    finished_at=AT,
    admission_id=ADMISSION,
    end_report=EndReport(CLAIM, 2),
)


def _body(outcome: CandidateOutcome) -> dict[str, Any]:
    body: dict[str, Any] = json.loads(encode_outcome(TOPIC, outcome))
    return body


def _payload(**changes: Any) -> bytes:
    body = _body(PROPOSAL) | changes
    return json.dumps({key: value for key, value in body.items() if value is not ...}).encode()


def test_a_proposal_round_trips_with_its_admission_and_end_report() -> None:
    topic, outcome = decode_outcome(encode_outcome(TOPIC, PROPOSAL))

    assert topic == TOPIC
    assert outcome == PROPOSAL
    assert (outcome.admission_id, outcome.end_report) == (ADMISSION, EndReport(CLAIM, 2))
    assert _body(PROPOSAL)["admission_id"] == str(ADMISSION)
    assert _body(PROPOSAL)["end_report"] == {"claim_id": str(CLAIM), "epoch": 2}


def test_a_proposal_without_an_end_report_carries_its_admission_alone() -> None:
    proposal = CandidateOutcome("stopped", "cancelled", finished_at=AT, admission_id=ADMISSION)

    decoded = decode_outcome(encode_outcome(TOPIC, proposal))[1]

    assert "end_report" not in _body(proposal)
    assert (decoded.admission_id, decoded.end_report) == (ADMISSION, None)


def test_every_other_outcome_keeps_its_wire_form() -> None:
    ordinary = CandidateOutcome("succeeded", finished_at=AT)

    assert set(_body(ordinary)) == {"topic", "status", "error_code", "cost_usd", "finished_at"}
    decoded = decode_outcome(encode_outcome(TOPIC, ordinary))[1]
    assert (decoded.admission_id, decoded.end_report) == (None, None)


def test_an_end_report_rides_only_a_proposal_that_names_its_admission() -> None:
    with pytest.raises(ValueError, match="end report"):
        CandidateOutcome("failed", "worker_lost", end_report=EndReport(CLAIM, 1))
    with pytest.raises(ValueError, match="end report"):
        decode_outcome(_payload(admission_id=...))


@pytest.mark.parametrize("admission_id", [7, "", "not-a-uuid", ["6a1c0f3e"], {"id": 1}])
def test_a_malformed_admission_id_is_a_malformed_outcome(admission_id: object) -> None:
    with pytest.raises(ValueError, match="admission"):
        decode_outcome(_payload(admission_id=admission_id))


@pytest.mark.parametrize(
    "end_report",
    [
        "claim",
        [str(CLAIM), 1],
        {"epoch": 1},
        {"claim_id": str(CLAIM)},
        {"claim_id": "not-a-uuid", "epoch": 1},
        {"claim_id": 7, "epoch": 1},
        {"claim_id": str(CLAIM), "epoch": 0},
        {"claim_id": str(CLAIM), "epoch": -1},
        {"claim_id": str(CLAIM), "epoch": True},
        {"claim_id": str(CLAIM), "epoch": "1"},
        {"claim_id": str(CLAIM), "epoch": 1.0},
    ],
)
def test_a_malformed_end_report_is_a_malformed_outcome(end_report: object) -> None:
    with pytest.raises(ValueError, match="end report"):
        decode_outcome(_payload(end_report=end_report))


@pytest.mark.parametrize("epoch", [0, -3, True])
def test_an_end_report_names_a_positive_epoch(epoch: int) -> None:
    with pytest.raises(ValueError, match="epoch"):
        EndReport(CLAIM, epoch)


def test_a_record_too_large_is_dropped_but_the_admission_and_end_report_stay() -> None:
    record = {"text": "x" * MAX_OUTCOME_BYTES}
    proposal = CandidateOutcome(
        "succeeded", record=record, admission_id=ADMISSION, end_report=EndReport(CLAIM, 1)
    )

    published = within_cap(TOPIC, proposal)

    assert published.record is None
    assert (published.admission_id, published.end_report) == (ADMISSION, EndReport(CLAIM, 1))


def test_one_verdict_for_one_admission_is_one_outcome_whatever_end_report_it_carries() -> None:
    copy = CandidateOutcome("failed", "worker_lost", finished_at=AT, admission_id=ADMISSION)

    assert copy == PROPOSAL
    assert CandidateOutcome("failed", "worker_lost", admission_id=uuid4()) != PROPOSAL
