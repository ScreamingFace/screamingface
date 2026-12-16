"""The combine route's checked Vote claim, its outcome and receipt, and JOIN's Vote reading (C4).

FEATURE: Router Recipe extension, the standalone Vote slice.
STORY: as JOIN, I publish a Vote synthesis only when the combine call that consumed FLOOR's exact
panel ended once, under its claim, with the evidence it recorded.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from typing import Any

import pytest
from router_subset_support import expected_gb_gd
from router_support import QUESTION, envelope, subset_definition, text
from router_vote_support import combine_spec

from screamingface_engine.combine.builtins import BUILTIN_OPERATORS
from screamingface_engine.combine.endpoint import COMBINE_ROUTE, MAX_SPEC_BYTES, CombineOutcome
from screamingface_engine.combine.evidence import (
    CombineEvidence,
    GateRecord,
    PendingCombine,
    ResultRecord,
)
from screamingface_engine.combine.ports import SpecInvalid
from screamingface_engine.operation_calls import OperationCall, capture_operation_calls
from screamingface_engine.operation_provenance import (
    AttemptFact,
    CallOutcome,
    ProvenanceConflict,
    SynthesisReceipt,
    SynthesisReservation,
    call_outcome,
    record_attempt_fact,
    record_step,
    synthesis_receipt,
)
from screamingface_engine.world import combine as world_combine
from screamingface_engine.world.combine import CombineRoute
from screamingface_engine.world.router_floor import FloorProof
from screamingface_engine.world.router_spec import parse_router_spec
from screamingface_engine.world.router_steps import Accepted, compact_json
from screamingface_engine.world.router_synthesis import MAX_SYNTHESIS_CONTEXT_BYTES
from screamingface_engine.world.router_vote import VoteReading, read_vote
from url4.core.errors import ResolutionError
from url4.peer.server import Request

ROUTER, BINDING = "router_1", "synthesis_1"
MARKED = {"binding": BINDING, "router_floor": ROUTER}
PANEL = expected_gb_gd("GB+")["expected"]["combine_input"]["panel"]
EMPTY = expected_gb_gd("GB-abstain")["expected"]["combine_input"]["panel"]
ANSWERED = {"kind": "vote", "status": "answered", "reason": None, "code": None}
DUPLICATE = (
    f'{{"input":{json.dumps(QUESTION)},"input":{json.dumps(QUESTION)},"panel":{json.dumps(PANEL)}}}'
)
GATE = GateRecord(
    observe="agreement",
    observed=0.34,
    cmp=">=",
    threshold=0.7,
    passed=False,
    branch="fallback",
    otherwise="judge",
)


def _admit(
    *, kind: Any = "vote", route: str = COMBINE_ROUTE, floor: bool = True, panel: str = PANEL
):
    """ADMIT's reservation and FLOOR's proof for one Vote occurrence, as the steps record them."""
    definition = subset_definition(default=None)
    definition["quorum"] = 2
    admitted = parse_router_spec(text(envelope(definition)))
    record_step(
        "admit",
        ROUTER,
        {"input": QUESTION, "spec": envelope(definition)},
        Accepted(QUESTION, admitted),
        reservation=SynthesisReservation(ROUTER, BINDING, kind, route),
    )
    encoded = panel.encode("utf-8")
    proof = FloorProof(2, 2, 2, len(encoded), hashlib.sha256(encoded).hexdigest())
    if floor:
        record_step("floor", ROUTER, proof.document(), proof)
    return proof


def _call(params: dict[str, str] | None = None, *, context: str | None = None, panel: str = PANEL):
    body = compact_json({"input": QUESTION, "panel": panel}) if context is None else context
    request = Request(COMBINE_ROUTE, body, combine_spec(), MARKED if params is None else params)
    return CombineRoute(BUILTIN_OPERATORS)(request)


def _core(monkeypatch: pytest.MonkeyPatch, result: Any = None) -> list[dict[str, str]]:
    """Count combine-core invocations; ``result`` replaces the core's answer when given."""
    seen: list[dict[str, str]] = []
    original = world_combine.run_combine_call

    def spy(registry: Any, params: Any, context: str, intent: str, **kwargs: Any) -> Any:
        seen.append(dict(params))
        if isinstance(result, BaseException):
            raise result
        return original(registry, params, context, intent, **kwargs) if result is None else result

    monkeypatch.setattr(world_combine, "run_combine_call", spy)
    return seen


def _combines(calls: list[OperationCall]) -> list[OperationCall]:
    return [call for call in calls if call.combine is not None]


def test_a_checked_vote_is_claimed_once_and_its_receipt_links_outcome_and_evidence() -> None:
    with capture_operation_calls() as calls:
        proof = _admit()
        assert _call() == "4"
        receipt, outcome = synthesis_receipt(ROUTER), call_outcome(BINDING)
        [combine] = _combines(calls)
        assert outcome == CallOutcome(BINDING, COMBINE_ROUTE, "answered", "4")
        assert receipt is not None and receipt.outcome is outcome and receipt.claim.proof is proof
        assert receipt.evidence is combine.combine
        # INVARIANT (C4): a duplicate is refused before any record; the first ending stands.
        with pytest.raises(ResolutionError, match="claimed twice") as refused:
            _call()
        assert (refused.value.code, refused.value.permanent) == ("benchmark_contract_error", True)
        assert call_outcome(BINDING) is outcome
        assert synthesis_receipt(ROUTER) is receipt
        assert len(_combines(calls)) == 1


def test_a_vote_call_without_a_floor_proof_is_refused_before_any_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _core(monkeypatch)
    with capture_operation_calls() as calls:
        _admit(floor=False)
        with pytest.raises(ResolutionError, match="no successful FLOOR proof"):
            _call()
        assert (call_outcome(BINDING), synthesis_receipt(ROUTER)) == (None, None)
        assert (seen, list(calls)) == ([], [])


@pytest.mark.parametrize(
    ("admit", "call"),
    [
        ({}, {"params": {"binding": "synthesis_9", "router_floor": ROUTER}}),
        ({}, {"params": {"binding": BINDING}}),
        ({}, {"params": {**MARKED, "phase": "decide"}}),
        ({}, {"params": {"binding": BINDING, "router_floor": "router_2"}}),
        ({}, {"params": {**MARKED, "extra": "1"}}),
        ({"kind": "model", "route": "anthropic/claude-haiku-4-5"}, {}),
        ({"route": "/ensemble/combine/v2"}, {}),
        ({}, {"panel": PANEL + " "}),
        ({}, {"panel": PANEL.replace('"4"', '"5"', 1)}),
        ({}, {"context": compact_json({"input": "another question", "panel": PANEL})}),
        ({}, {"context": compact_json({"input": QUESTION, "panel": PANEL, "x": ""})}),
        ({}, {"context": compact_json({"input": QUESTION, "outputs": PANEL})}),
        ({}, {"context": compact_json({"input": QUESTION, "panel": json.loads(PANEL)})}),
        ({}, {"context": DUPLICATE}),
        ({}, {"context": "not json"}),
        ({}, {"context": " " * (MAX_SYNTHESIS_CONTEXT_BYTES + 1)}),
    ],
    ids=[
        "marker-without-reservation",
        "reserved-without-marker",
        "phase-decide",
        "other-occurrence",
        "extra-param",
        "model-reservation",
        "other-route",
        "panel-whitespace",
        "panel-reply",
        "question",
        "extra-key",
        "outputs-key",
        "panel-not-string",
        "duplicate-key",
        "not-json",
        "over-cap",
    ],
)
def test_a_refused_claim_records_nothing_and_never_reaches_the_core(
    admit: dict[str, Any], call: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _core(monkeypatch)
    with capture_operation_calls() as calls:
        _admit(**admit)
        with pytest.raises(ResolutionError) as refused:
            _call(**call)
        assert (refused.value.code, refused.value.permanent) == ("benchmark_contract_error", True)
        assert (call_outcome(BINDING), synthesis_receipt(ROUTER)) == (None, None)
        assert (seen, list(calls)) == ([], [])


def test_ordinary_bound_combine_calls_record_one_outcome_each_and_no_receipt() -> None:
    with capture_operation_calls():
        assert _call({"binding": "synthesis_7"}) == "4"
        assert call_outcome("synthesis_7") == CallOutcome(
            "synthesis_7", COMBINE_ROUTE, "answered", "4"
        )
        assert synthesis_receipt(ROUTER) is None
        # WHY: a second ending only marks the binding ambiguous; the route itself never raises.
        assert _call({"binding": "synthesis_7"}) == "4"
        with pytest.raises(ProvenanceConflict):
            call_outcome("synthesis_7")


def test_an_ordinary_combine_failure_records_its_code_permanent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _core(monkeypatch, SpecInvalid("refused"))
    with capture_operation_calls():
        with pytest.raises(ResolutionError) as failed:
            _call({"binding": "synthesis_7"})
        assert (failed.value.code, failed.value.permanent) == ("combine_spec_invalid", True)
        wanted = CallOutcome(
            "synthesis_7", COMBINE_ROUTE, "failed", "", "combine_spec_invalid", True
        )
        assert call_outcome("synthesis_7") == wanted


def _answered_elsewhere() -> CombineOutcome:
    """A real Vote answer and its evidence, produced in a scope of its own."""
    with capture_operation_calls() as calls:
        _admit()
        assert _call() == "4"
        [combine] = _combines(calls)
    assert combine.combine is not None
    return CombineOutcome("4", combine.combine)


@pytest.mark.parametrize(
    "result",
    [lambda: SpecInvalid("refused"), lambda: PendingCombine(GATE, "A"), _answered_elsewhere],
    ids=["failed", "pending", "answered"],
)
def test_a_deferred_decision_call_records_no_outcome_whatever_its_ending(
    result: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _core(monkeypatch, result())
    with capture_operation_calls():
        try:
            _call({"binding": "synthesis_7", "phase": "decide"})
        except ResolutionError as failed:
            assert failed.code == "combine_spec_invalid"
        assert call_outcome("synthesis_7") is None


def _consumed(
    monkeypatch: pytest.MonkeyPatch, panel: str, result: ResultRecord | None = None
) -> tuple[CallOutcome, SynthesisReceipt]:
    """A real checked combine call in the live scope; ``result`` replaces its evidence result."""
    if result is not None:
        original = world_combine.run_combine_call

        def answer(registry: Any, params: Any, context: str, intent: str, **kwargs: Any) -> Any:
            found = original(registry, params, context, intent, **kwargs)
            assert isinstance(found, CombineOutcome)
            evidence = found.evidence.model_copy(update={"result": result})
            return CombineOutcome(result.value or "", evidence)

        monkeypatch.setattr(world_combine, "run_combine_call", answer)
    _admit(panel=panel)
    _call(panel=panel)
    outcome, receipt = call_outcome(BINDING), synthesis_receipt(ROUTER)
    assert outcome is not None and receipt is not None
    return outcome, receipt


def test_an_empty_vote_answer_stays_answered_and_an_abstention_abstains(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty = ResultRecord(member_id="member_2", value="", status="answered", reason=None)
    with capture_operation_calls():
        outcome, receipt = _consumed(monkeypatch, PANEL, empty)
        assert read_vote("", ROUTER, outcome, receipt) == VoteReading("", "answered", ANSWERED)
    monkeypatch.undo()
    with capture_operation_calls():
        outcome, receipt = _consumed(monkeypatch, EMPTY)
        reading = read_vote("", ROUTER, outcome, receipt)
    abstained = {**ANSWERED, "status": "abstained", "reason": "no_votes"}
    assert (outcome.output, reading) == ("", VoteReading("", "abstained", abstained))


def _copy(receipt: SynthesisReceipt) -> CombineEvidence:
    """Equal evidence that is not the object the combine call recorded."""
    assert isinstance(receipt.evidence, CombineEvidence)
    return receipt.evidence.model_copy()


def _changed_receipt(receipt: SynthesisReceipt, **changes: Any) -> SynthesisReceipt:
    reservation = replace(receipt.claim.reservation, **changes)
    return replace(receipt, claim=replace(receipt.claim, reservation=reservation))


@pytest.mark.parametrize(
    "change",
    [
        lambda outcome, receipt: ("5", outcome, receipt),
        lambda outcome, receipt: ("4", outcome, replace(receipt, evidence=None)),
        lambda outcome, receipt: ("4", outcome, replace(receipt, evidence=_copy(receipt))),
        lambda outcome, receipt: ("4", replace(outcome, path="/ensemble/combine/v2"), receipt),
        lambda outcome, receipt: ("4", outcome, _changed_receipt(receipt, kind="model")),
        lambda outcome, receipt: ("4", outcome, _changed_receipt(receipt, model="/x")),
    ],
    ids=["row", "no-evidence", "foreign-evidence", "route", "kind", "reservation-route"],
)
def test_join_refuses_a_vote_answer_that_is_not_its_combine_call(
    change: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with capture_operation_calls():
        outcome, receipt = _consumed(monkeypatch, PANEL)
        row, outcome, receipt = change(outcome, receipt)
        with pytest.raises(ResolutionError, match="router join") as refused:
            read_vote(row, ROUTER, outcome, receipt)
    assert refused.value.code == "benchmark_contract_error"


def test_join_refuses_a_vote_with_a_provider_attempt_fact(monkeypatch: pytest.MonkeyPatch) -> None:
    with capture_operation_calls():
        outcome, receipt = _consumed(monkeypatch, PANEL)
        record_attempt_fact(AttemptFact(BINDING, "answered", None, 1, None, True))
        with pytest.raises(ResolutionError, match="router join"):
            read_vote("4", ROUTER, outcome, receipt)


def test_join_reads_a_vote_failure_only_from_its_error_row(monkeypatch: pytest.MonkeyPatch) -> None:
    _core(monkeypatch, SpecInvalid("refused"))
    row = json.dumps({"error": {"kind": "x", "message": "m", "code": "combine_spec_invalid"}})
    with capture_operation_calls():
        _admit()
        with pytest.raises(ResolutionError):
            _call()
        outcome, receipt = call_outcome(BINDING), synthesis_receipt(ROUTER)
        assert outcome is not None and receipt is not None and receipt.evidence is None
        failed = {**ANSWERED, "status": "failed", "code": "combine_spec_invalid"}
        wanted = VoteReading("", "failed", failed, ("combine_spec_invalid", True))
        assert read_vote(row, ROUTER, outcome, receipt) == wanted
        with pytest.raises(ResolutionError, match="router join"):
            read_vote(row.replace("combine_spec_invalid", "other_code"), ROUTER, outcome, receipt)
        with pytest.raises(ResolutionError, match="router join"):
            read_vote(row, ROUTER, outcome, replace(receipt, evidence=object()))


# WHY (C4): the reservation proves the binding is a Vote's, not that the intent runs a Vote.
PICK = combine_spec().replace('"reducer":"vote"', '"reducer":"pick"', 1)


def _intent_call(intent: str, params: dict[str, str]) -> str:
    body = compact_json({"input": QUESTION, "panel": PANEL})
    return CombineRoute(BUILTIN_OPERATORS)(Request(COMBINE_ROUTE, body, intent, params))


@pytest.mark.parametrize(
    "intent",
    [PICK, "not a combine spec", combine_spec() + " " * MAX_SPEC_BYTES],
    ids=["pick", "not-a-spec", "over-cap"],
)
def test_a_vote_claim_whose_intent_is_not_a_vote_is_refused_before_the_core(
    intent: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _core(monkeypatch)
    with capture_operation_calls() as calls:
        _admit()
        with pytest.raises(ResolutionError, match="not the admitted Vote") as refused:
            _intent_call(intent, MARKED)
        assert (refused.value.code, refused.value.permanent) == ("benchmark_contract_error", True)
        # INVARIANT (C4): the consumer kind is checked before the core: no reducer runs, and no
        # outcome, evidence or receipt is recorded.
        assert (call_outcome(BINDING), synthesis_receipt(ROUTER)) == (None, None)
        assert (seen, list(calls)) == ([], [])


def test_an_ordinary_call_with_the_same_pick_intent_still_runs_as_a_pick() -> None:
    with capture_operation_calls() as calls:
        assert _intent_call(PICK, {"binding": "synthesis_7"}) == "4"
        [combine] = _combines(calls)
    assert combine.combine is not None and combine.combine.reducer == "pick"


def _another_reducer(monkeypatch: pytest.MonkeyPatch) -> None:
    """The checked call passes the guard; its core then records another reducer's evidence."""
    original = world_combine.run_combine_call

    def run(registry: Any, params: Any, context: str, intent: str, **kwargs: Any) -> Any:
        found = original(registry, params, context, intent, **kwargs)
        assert isinstance(found, CombineOutcome)
        return CombineOutcome(found.output, found.evidence.model_copy(update={"reducer": "pick"}))

    monkeypatch.setattr(world_combine, "run_combine_call", run)


@pytest.mark.parametrize(
    ("panel", "row"), [(PANEL, "4"), (EMPTY, "")], ids=["answered", "abstained"]
)
def test_join_refuses_a_vote_whose_combine_evidence_ran_another_reducer(
    panel: str, row: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _another_reducer(monkeypatch)
    with capture_operation_calls():
        outcome, receipt = _consumed(monkeypatch, panel)
        assert isinstance(receipt.evidence, CombineEvidence)
        assert receipt.evidence.reducer == "pick"
        with pytest.raises(ResolutionError, match="another reducer") as refused:
            read_vote(row, ROUTER, outcome, receipt)
    assert refused.value.code == "benchmark_contract_error"
