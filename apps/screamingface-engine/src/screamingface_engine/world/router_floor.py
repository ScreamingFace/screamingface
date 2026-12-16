"""Router subset FLOOR: prove selected member outcomes, panel bytes and quorum (C4/C5)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from screamingface_engine.benchmarks.failure_classes import benchmark_contract_error
from screamingface_engine.operation_calls import AttemptFact, latest_attempt_fact
from screamingface_engine.operation_provenance import (
    CallOutcome,
    ProvenanceConflict,
    call_outcome,
    record_step,
)
from screamingface_engine.router_decision import RouterDraft
from screamingface_engine.router_definition import Definition, ModelSynthesizer, VoteSynthesizer
from screamingface_engine.router_vocabulary import RouterPolicy
from screamingface_engine.world.errors import RunnerRequestError
from screamingface_engine.world.models.registry import decode_route_id
from screamingface_engine.world.router_evidence import bounded_code
from screamingface_engine.world.router_provenance import first_run, proven_admit, proven_draft
from screamingface_engine.world.router_steps import Accepted, StepCall, step_binding, step_object


@dataclass(frozen=True, slots=True)
class Member:
    index: int
    label: str
    model: str
    outcome: CallOutcome
    fact: AttemptFact | None
    code: str | None = None
    permanent: bool | None = None


@dataclass(frozen=True, slots=True)
class FloorProof:
    floor: int
    selected: int
    answered: int
    byte_len: int
    sha256: str

    def document(self) -> dict[str, object]:
        return {
            "floor": self.floor,
            "selected": self.selected,
            "answered": self.answered,
            "bytes": self.byte_len,
            "sha256": self.sha256,
        }


@dataclass(frozen=True, slots=True)
class Verdict:
    """FLOOR's reading of the selected members.

    INVARIANT (C4): ``expected_panel`` is what url4 hands FLOOR and ``returned_panel`` what FLOOR
    returns and proves. A Model's text panel is both; a Vote's broadcast rows arrive at the
    runtime rank among the selected and leave at the declared ``member_<K+1>`` position.
    """

    members: tuple[Member, ...]
    floor: int
    selected: int
    answered: int
    expected_panel: str
    returned_panel: str
    failure: tuple[str, bool] | None

    def proof(self) -> FloorProof:
        try:
            encoded = self.returned_panel.encode("utf-8")
        except UnicodeEncodeError:
            raise benchmark_contract_error("router floor: the panel is not strict UTF-8") from None
        return FloorProof(
            self.floor,
            self.selected,
            self.answered,
            len(encoded),
            hashlib.sha256(encoded).hexdigest(),
        )


def selected_model_subset(
    context: dict[str, object], step: str, router: str
) -> tuple[Accepted, RouterDraft]:
    admission = proven_admit(context["admit"], step, router)
    draft = proven_draft(context["decision"], step, router)
    if not isinstance(admission, Accepted):
        raise benchmark_contract_error(f"router {step}: an unadmitted occurrence has no panel")
    definition = admission.admitted.definition
    policy = definition.policy
    # INVARIANT (C4, C6): an authored default never runs for a selected subset; it may only be
    # present, and only beside `quorum: all` (the approved slice). A numeric quorum with a default
    # keeps the old hold. JOIN proves the default slot stayed closed.
    if (
        draft.revision != admission.admitted.revision
        or draft.policy != policy
        or draft.failure is not None
        or draft.outcome != "selected"
        or not isinstance(policy, RouterPolicy)
        or policy.select != "all"
        or not (isinstance(definition.synthesizer, ModelSynthesizer) or _lifted_vote(definition))
        or definition.quorum is None
        or (definition.default is not None and definition.quorum != "all")
        or any(index >= len(definition.candidates) for index in draft.selected)
    ):
        raise benchmark_contract_error(f"router {step}: not a selected Model subset")
    return admission, draft


def _lifted_vote(definition: Definition) -> bool:
    """The approved Vote shape (golden GB): a numeric quorum and no default. A Vote with a default
    or with `quorum: all` stays held until its own golden is approved."""
    return (
        isinstance(definition.synthesizer, VoteSynthesizer)
        and definition.default is None
        and isinstance(definition.quorum, int)
    )


def panel_value(output: str) -> str:
    """The text url4 contributes for one visible structured or plain member reply."""
    if output[:1] in ("[", "{"):
        try:
            return json.dumps(json.loads(output))
        except (ValueError, RecursionError):
            pass
    return output


def verdict(admission: Accepted, draft: RouterDraft) -> Verdict:
    definition, calls = admission.admitted.definition, admission.admitted.calls
    members = tuple(
        _member(
            index,
            calls.candidates[index],
            definition.candidates[index].label,
            definition.candidates[index].model.model,
        )
        for index in sorted(draft.selected)
    )
    answered = tuple(member for member in members if member.outcome.status == "answered")
    if isinstance(definition.synthesizer, VoteSynthesizer):
        # WHY enumerate over every selected member: url4 ranks a failed member's slot too.
        ranked = list(enumerate(members, 1))
        expected = _rows([(rank, member) for rank, member in ranked if member in answered])
        returned = _rows([(member.index + 1, member) for member in answered])
    else:
        expected = returned = "\n".join(
            f"member_{member.index + 1}: {panel_value(member.outcome.output)}"
            for member in answered
        )
    quorum = definition.quorum
    if quorum == "all":
        floor = len(members)
        failed = next((member for member in members if member.outcome.status == "failed"), None)
        failure = None if failed is None else (str(failed.code), bool(failed.permanent))
    elif isinstance(quorum, int):
        floor = min(quorum, len(members))
        failure = ("quorum_not_met", True) if len(answered) < floor else None
    else:
        raise benchmark_contract_error("router floor: a subset has a quorum")
    return Verdict(members, floor, len(members), len(answered), expected, returned, failure)


def _rows(rows: list[tuple[int, Member]]) -> str:
    """A Vote's broadcast panel: one row per answered member at ``position``, by json defaults."""
    return json.dumps(
        [
            {
                "source_position": position,
                "source_name": f"member_{member.index + 1}",
                "result": panel_value(member.outcome.output),
            }
            for position, member in rows
        ]
    )


def _member(index: int, binding: str, label: str, model: str) -> Member:
    try:
        outcome = call_outcome(binding)
    except ProvenanceConflict:
        raise benchmark_contract_error("router floor: a selected member ended twice") from None
    if (
        outcome is None
        or outcome.status == "cancelled"
        or decode_route_id(outcome.path.removeprefix("/")) != model
    ):
        raise benchmark_contract_error(
            "router floor: a selected member has no terminal call of its Model"
        )
    fact = latest_attempt_fact(binding)
    if outcome.status == "answered":
        if fact is None or fact.status != "answered" or outcome.engine_entered_attempt is False:
            raise benchmark_contract_error("router floor: an answer has no answered attempt fact")
        return Member(index, label, model, outcome, fact)
    if fact is None:
        if outcome.engine_entered_attempt is not False:
            raise benchmark_contract_error("router floor: a failed member lost its attempt fact")
    elif fact.status != "failed" or outcome.engine_entered_attempt is False:
        raise benchmark_contract_error("router floor: a failed member has incoherent attempts")
    code = bounded_code(outcome.code if fact is None or fact.code is None else fact.code)
    return Member(index, label, model, outcome, fact, code, outcome.permanent is not False)


def floor(call: StepCall) -> str:
    router = step_binding(call.params, "floor")
    first_run("floor", router)
    if call.intent:
        raise benchmark_contract_error("router floor takes no intent")
    context = step_object(call.context, "floor")
    if context.keys() != {"admit", "decision", "panel"} or not isinstance(context["panel"], str):
        raise benchmark_contract_error(
            "router floor context is exactly admit, decision and a text panel"
        )
    admission, draft = selected_model_subset(context, "floor", router)
    found = verdict(admission, draft)
    if context["panel"] != found.expected_panel:
        raise benchmark_contract_error("router floor: the panel is not its members' answers")
    if found.failure is not None:
        code, permanent = found.failure
        raise RunnerRequestError(
            f"the Router {router} panel is below its floor", code=code, permanent=permanent
        )
    proof = found.proof()
    try:
        record_step("floor", router, proof.document(), proof)
    except ProvenanceConflict as conflict:
        raise benchmark_contract_error(str(conflict)) from None
    return found.returned_panel


__all__ = ["FloorProof", "Member", "Verdict", "floor", "selected_model_subset", "verdict"]
