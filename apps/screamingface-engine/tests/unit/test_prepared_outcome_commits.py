"""A prepared root GET's terminal proposals, committed over PostgreSQL (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. The App's consumer commits a proposal through the GET's
compare-and-set, appends the committed kind, then applies the proposal's end report.
INVARIANT: the first commit wins: the winner appends its own status and code, and a copy or a
loser appends the committed kind with the fixed code and commits nothing.
INVARIANT: a proposal that names another admission commits nothing and appends nothing.
INVARIANT: an end report completes a stop only when it names the one granted claim, and only after
its own bound stop was sent.
"""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import QUESTION, authority, granted
from prepared_input_support import POSTGRES, World, world
from run_registry_support import postgres_server
from test_prepared_get_terminal import _at, _obligations, _row, _sqlstate, _target, _terminals
from test_prepared_outcomes import _Runner

from screamingface_engine.candidate_outcomes import CandidateOutcome, EndReport
from screamingface_engine.runs.prepared_outcomes import PreparedOutcomes, ProposalNotSettled
from screamingface_engine.runs.prepared_stops import PreparedStops

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]


def _consumer(
    world: World, log: list[tuple[object, ...]], *, sends: bool = True
) -> PreparedOutcomes:
    return PreparedOutcomes(PreparedStops(_terminals(world), _Runner(log, sends=sends)))


async def test_the_first_proposal_commits_and_appends_its_own_frame_and_a_copy_commits_nothing(
    world: World,
) -> None:
    target, log = await _target(world), []
    consumer = _consumer(world, log)
    proposal = CandidateOutcome("timed_out", "deadline_exceeded", admission_id=target.admission_id)

    assert await consumer.settle(target.topic, proposal) is True
    first = await _row(world, target.admission_id)
    assert await consumer.settle(target.topic, proposal) is True

    assert (first["terminal_kind"], (await _row(world, target.admission_id)) == first) == (
        "failed",
        True,
    )
    assert [entry[2:] for entry in log] == [
        ("timed_out", "deadline_exceeded"),
        ("failed", "internal_error"),
    ]


async def test_a_proposal_that_loses_to_a_stop_appends_the_stop_and_its_end_report_completes_it(
    world: World,
) -> None:
    target, log = await _target(world), []
    terminals, auth = _terminals(world), authority(world)
    claim = uuid4()
    token = await granted(auth, target, claim_id=claim)
    assert await auth.read(token, target.generation("question"), target.refs()) == QUESTION
    await terminals.stop(target.topic)
    report = EndReport(claim, 1)
    proposal = CandidateOutcome("succeeded", admission_id=target.admission_id, end_report=report)

    assert await _consumer(world, log).settle(target.topic, proposal) is True

    assert (await _row(world, target.admission_id))["terminal_kind"] == "stopped"
    assert log == [
        ("append", target.topic, "stopped", "cancelled"),
        ("bound stop", target.topic),
    ]
    ((admission_id, completed_at),) = await _obligations(world)
    assert (admission_id, completed_at is not None) == (target.admission_id, True)


async def test_an_end_report_naming_no_granted_claim_leaves_the_stop_pending(world: World) -> None:
    target, log = await _target(world), []
    terminals, auth = _terminals(world), authority(world)
    claim = uuid4()
    token = await granted(auth, target, claim_id=claim)
    assert await auth.read(token, target.generation("question"), target.refs()) == QUESTION
    await terminals.stop(target.topic)

    for report in (EndReport(uuid4(), 1), EndReport(claim, 2)):
        proposal = CandidateOutcome(
            "failed", "worker_lost", admission_id=target.admission_id, end_report=report
        )
        assert await _consumer(world, log).settle(target.topic, proposal) is True

    assert await _obligations(world) == [(target.admission_id, None)]


async def test_an_end_report_whose_bound_stop_was_not_sent_completes_nothing(world: World) -> None:
    target, log = await _target(world), []
    terminals, auth = _terminals(world), authority(world)
    claim = uuid4()
    token = await granted(auth, target, claim_id=claim)
    assert await auth.read(token, target.generation("question"), target.refs()) == QUESTION
    await terminals.stop(target.topic)
    # WHY the granted claim: a report naming it would complete the stop, if it came first.
    proposal = CandidateOutcome(
        "failed", "worker_lost", admission_id=target.admission_id, end_report=EndReport(claim, 1)
    )

    with pytest.raises(ProposalNotSettled):
        await _consumer(world, log, sends=False).settle(target.topic, proposal)

    assert await _obligations(world) == [(target.admission_id, None)]


async def test_a_proposal_naming_another_admission_commits_and_appends_nothing(
    world: World,
) -> None:
    target, log = await _target(world), []
    stranger = CandidateOutcome("succeeded", admission_id=uuid4())

    assert await _consumer(world, log).settle(target.topic, stranger) is False

    assert (await _row(world, target.admission_id))["terminal_kind"] is None
    assert log == []


async def test_a_commit_stamped_behind_t0_is_left_unsettled_and_writes_nothing(
    world: World,
) -> None:
    """The skew case: an App clock behind the GET's ``t0`` writes nothing (SQLSTATE 23514); the
    proposal is not settled, so it is tried again later with a later clock."""
    target, log = await _target(world), []
    t0 = (await _row(world, target.admission_id))["t0"]
    stops = PreparedStops(_terminals(world, clock=_at(t0 - timedelta(seconds=1))), _Runner(log))
    proposal = CandidateOutcome("succeeded", admission_id=target.admission_id)

    with pytest.raises(Exception) as behind:
        await PreparedOutcomes(stops).settle(target.topic, proposal)

    assert _sqlstate(behind.value) == "23514"
    assert (await _row(world, target.admission_id))["terminal_kind"] is None
    assert log == []
