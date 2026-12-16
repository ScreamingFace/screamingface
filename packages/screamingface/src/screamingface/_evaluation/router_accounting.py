from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from screamingface._operation_bindings import block_join
from screamingface.errors import ExecutionError

if TYPE_CHECKING:
    from screamingface._evaluation.topology import _RouterCalls
    from screamingface.case_result import CaseOperation
    from screamingface.operation import OperationInfo


@dataclass(frozen=True, slots=True)
class _RouterAccountingPlan:
    join: str
    revision: tuple[str, str]
    policy: tuple[str, str]
    synthesis_kind: str | None
    quorum: int | str | None
    classifier: tuple[str, str | None, str | None, bool | None]
    candidates: tuple[str, ...]
    candidate_labels: tuple[str, ...]
    candidate_models: tuple[str, ...]
    default: str | None
    default_model: str | None
    synthesis: str | None

    def proven_unopened(self, operations: Sequence[CaseOperation] | None) -> frozenset[str]:
        retained = self._retained(operations)
        if retained is None:
            return frozenset()
        ids, record = retained
        unopened = self._outcome(record)
        return (
            frozenset() if unopened is None or unopened.intersection(ids) else frozenset(unopened)
        )

    def _retained(
        self, operations: Sequence[CaseOperation] | None
    ) -> tuple[set[str], Mapping[str, object]] | None:
        retained = tuple(operations or ())
        ids = [operation.operation_id for operation in retained]
        joins = [
            operation.router
            for operation in retained
            if operation.operation_id == self.join and operation.router is not None
        ]
        valid = (
            len(set(ids)) == len(ids)
            and len(joins) == 1
            and self._same_router(joins[0])
            and self._same_record_contract(joins[0])
            and joins[0].get("status") in {"answered", "abstained"}
        )
        return (set(ids), joins[0]) if valid else None

    def _outcome(self, record: Mapping[str, object]) -> set[str] | None:
        selected = self._selected(record.get("selected"))
        result = None
        if selected is not None:
            unopened = {
                operation
                for index, operation in enumerate(self.candidates)
                if index not in selected
            }
            outcome = record.get("outcome")
            if outcome == "selected":
                result = self._selected_outcome(selected, unopened)
            elif outcome == "default":
                result = self._default_outcome(record, selected, unopened)
            elif outcome == "no_selection":
                result = self._no_selection(selected, unopened)
        return result

    def _selected_outcome(self, selected: dict[int, str], unopened: set[str]) -> set[str] | None:
        if not selected:
            return None
        if self.default is not None:
            unopened.add(self.default)
        return unopened

    def _default_outcome(
        self, record: Mapping[str, object], selected: dict[int, str], unopened: set[str]
    ) -> set[str] | None:
        if selected or not self._default_answered(record):
            return None
        if self.synthesis is not None:
            unopened.add(self.synthesis)
        return unopened

    def _no_selection(self, selected: dict[int, str], unopened: set[str]) -> set[str] | None:
        if selected or self.default is not None:
            return None
        if self.synthesis is not None:
            unopened.add(self.synthesis)
        return unopened

    def _same_router(self, record: Mapping[str, object]) -> bool:
        return (
            record.get("router") == self.join.removeprefix("op_")
            and record.get("revision") == self.revision[0]
            and record.get("revision_scheme") == self.revision[1]
        )

    def _same_record_contract(self, record: Mapping[str, object]) -> bool:
        raw_synthesis = record.get("synthesis")
        if record.get("outcome") != "selected" or self.synthesis_kind is None:
            synthesis_matches = raw_synthesis is None
        else:
            synthesis_matches = (
                isinstance(raw_synthesis, Mapping)
                and raw_synthesis.get("kind") == self.synthesis_kind
            )
        return (
            _policy(record.get("policy")) == self.policy
            and synthesis_matches
            and self._same_classifier(record)
            and self._same_quorum(record)
        )

    def _same_classifier(self, record: Mapping[str, object]) -> bool:
        evidence = record.get("evidence")
        source = evidence.get("source") if isinstance(evidence, Mapping) else None
        classifier_call = record.get("classifier_call")
        binding = classifier_call.get("binding") if isinstance(classifier_call, Mapping) else None
        call_matches = (
            classifier_call is None if self.classifier[1] is None else binding == self.classifier[1]
        )
        evidence_matches = (
            self._same_scores(record)
            if self.classifier[0] == "scoring"
            else self._same_unknown_tokens(record)
        )
        return source == self.classifier[0] and call_matches and evidence_matches

    def _same_scores(self, record: Mapping[str, object]) -> bool:
        evidence = record.get("evidence")
        scores = evidence.get("scores") if isinstance(evidence, Mapping) else None
        unknown = record.get("unknown_labels")
        if (
            not isinstance(evidence, Mapping)
            or not isinstance(scores, Sequence)
            or isinstance(scores, str | bytes)
            or not isinstance(unknown, Sequence)
            or isinstance(unknown, str | bytes)
        ):
            return False
        labels = [row.get("label") for row in scores if isinstance(row, Mapping)]
        candidates = set(self.candidate_labels)
        expected_unknown = [label for label in labels if label not in candidates]
        return (
            evidence.get("model") == self.classifier[2]
            and candidates <= set(labels)
            and list(unknown) == expected_unknown
        )

    def _same_unknown_tokens(self, record: Mapping[str, object]) -> bool:
        evidence = record.get("evidence")
        recognized = evidence.get("labels") if isinstance(evidence, Mapping) else None
        unknown = record.get("unknown_labels")
        if not all(
            isinstance(value, Sequence) and not isinstance(value, str | bytes)
            for value in (recognized, unknown)
        ):
            return False
        found = cast("Sequence[object]", recognized)
        values = cast("Sequence[object]", unknown)
        labels = {label.lower() for label in self.candidate_labels}
        folded = {label.lower() for label in found if isinstance(label, str)}
        multi_count = len(found) if self.classifier[0] == "regex" else len(folded) + len(values)
        return (
            all(isinstance(label, str) and label in self.candidate_labels for label in found)
            and (self.classifier[3] is not False or multi_count <= 1)
            and all(
                isinstance(token, str) and not (len(token) < 64 and token.lower() in labels)
                for token in values
            )
        )

    def _same_quorum(self, record: Mapping[str, object]) -> bool:
        raw = record.get("quorum")
        if self.policy[1] != "all" or record.get("outcome") != "selected":
            return raw is None
        selected = record.get("selected")
        if (
            self.quorum is None
            or not isinstance(raw, Mapping)
            or not isinstance(selected, Sequence)
            or isinstance(selected, str | bytes)
        ):
            return False
        expected = len(selected) if self.quorum == "all" else min(self.quorum, len(selected))
        return raw.get("floor") == expected

    def _selected(self, raw: object) -> dict[int, str] | None:
        selected: dict[int, str] = {}
        if isinstance(raw, Sequence) and not isinstance(raw, str | bytes):
            values = raw
            valid = True
        else:
            values = ()
            valid = False
        for value in values:
            valid = isinstance(value, Mapping) and self._add_selected(selected, value)
            if not valid:
                break
        return selected if valid else None

    def _add_selected(self, selected: dict[int, str], value: Mapping[str, object]) -> bool:
        index, label, model = value.get("index"), value.get("label"), value.get("model")
        valid = (
            not isinstance(index, bool)
            and isinstance(index, int)
            and 0 <= index < len(self.candidates)
            and isinstance(label, str)
            and label == self.candidate_labels[index]
            and isinstance(model, str)
            and model == self.candidate_models[index]
            and index not in selected
        )
        if valid:
            assert isinstance(index, int) and not isinstance(index, bool)
            assert isinstance(label, str)
            assert isinstance(model, str)
            selected[index] = model
        return valid

    def _default_answered(self, record: Mapping[str, object]) -> bool:
        branches = record.get("branches")
        if (
            self.default is None
            or self.default_model is None
            or not isinstance(branches, Sequence)
            or isinstance(branches, str | bytes)
            or len(branches) != 1
        ):
            return False
        branch = branches[0]
        return (
            isinstance(branch, Mapping)
            and branch.get("role") == "default"
            and branch.get("model") == self.default_model
            and branch.get("status") == "answered"
        )


def router_accounting_plan(
    kind: str, url4: str, operations: Sequence[OperationInfo]
) -> _RouterAccountingPlan | None:
    plan = None
    if kind == "router":
        try:
            plan = _checked_plan(url4, operations)
        except (ExecutionError, TypeError, ValueError):
            pass
    return plan


def _checked_plan(url4: str, operations: Sequence[OperationInfo]) -> _RouterAccountingPlan | None:
    from screamingface._evaluation.router_topology import check_router_admit
    from screamingface.url4 import _decode_candidate

    decoded = _decode_candidate(url4)
    topology = decoded.topology
    calls = topology.router
    plan = None
    if topology.kind == "router" and calls is not None:
        routes = {name: value.model for name, value in decoded.calls.items()}
        envelope = check_router_admit(decoded.candidate, topology, routes)
        plan = _plan(topology.binding, calls, envelope, operations)
    return plan


def _plan(
    binding: str,
    calls: _RouterCalls,
    envelope: Mapping[str, object],
    operations: Sequence[OperationInfo],
) -> _RouterAccountingPlan | None:
    kinds = {operation.id: operation.kind for operation in operations}
    candidates = tuple(f"op_{value}" for value in calls.candidates)
    classifier = None if calls.classifier is None else f"op_{calls.classifier}"
    default = None if calls.default is None else f"op_{calls.default}"
    raw_synthesis = None if calls.synthesizer is None else f"op_{calls.synthesizer}"
    join = f"op_{block_join(binding)}"
    definition = envelope.get("definition")
    labels, models, default_model = _definition_candidates(definition, len(candidates))
    policy = _policy(definition.get("policy")) if isinstance(definition, Mapping) else None
    classifier_contract = _classifier_contract(definition, calls, binding)
    quorum_valid, quorum = _definition_quorum(definition, policy)
    revision, scheme = envelope.get("revision"), envelope.get("revision_scheme")
    expected_synthesis_kind = "combine" if calls.synthesizer_kind == "vote" else "synthesis"
    valid = (
        len(kinds) == len(operations)
        and _call_ids_distinct(join, candidates, classifier, default, raw_synthesis)
        and _operations_match(
            kinds,
            join,
            candidates,
            classifier,
            default,
            raw_synthesis,
            expected_synthesis_kind,
        )
        and labels is not None
        and models is not None
        and policy is not None
        and classifier_contract is not None
        and quorum_valid
        and (default is None) == (default_model is None)
        and isinstance(revision, str)
        and isinstance(scheme, str)
    )
    plan = None
    if valid:
        assert labels is not None and models is not None and policy is not None
        assert classifier_contract is not None
        assert isinstance(revision, str) and isinstance(scheme, str)
        synthesis = (
            raw_synthesis
            if raw_synthesis is not None and calls.synthesizer_kind == "model"
            else None
        )
        plan = _RouterAccountingPlan(
            join,
            (revision, scheme),
            policy,
            None if raw_synthesis is None else calls.synthesizer_kind,
            quorum,
            classifier_contract,
            candidates,
            labels,
            models,
            default,
            default_model,
            synthesis,
        )
    return plan


def _operations_match(
    kinds: Mapping[str, str],
    join: str,
    candidates: tuple[str, ...],
    classifier: str | None,
    default: str | None,
    synthesis: str | None,
    synthesis_kind: str,
) -> bool:
    candidate_kinds = all(kinds.get(value) == "model" for value in candidates)
    classifier_kind = classifier is None or kinds.get(classifier) == "selector"
    default_kind = default is None or kinds.get(default) == "model"
    correct_synthesis = synthesis is None or kinds.get(synthesis) == synthesis_kind
    expected = {join, *candidates, *(() if classifier is None else (classifier,))}
    expected.update(() if default is None else (default,))
    expected.update(() if synthesis is None else (synthesis,))
    return (
        set(kinds) == expected
        and kinds.get(join) == "router"
        and candidate_kinds
        and classifier_kind
        and default_kind
        and correct_synthesis
    )


def _call_ids_distinct(
    join: str,
    candidates: tuple[str, ...],
    classifier: str | None,
    default: str | None,
    synthesis: str | None,
) -> bool:
    call_ids = (join, *candidates, *((classifier,) if classifier is not None else ()))
    call_ids += (default,) if default is not None else ()
    call_ids += (synthesis,) if synthesis is not None else ()
    return len(set(call_ids)) == len(call_ids)


def _definition_candidates(
    definition: object, count: int
) -> tuple[tuple[str, ...] | None, tuple[str, ...] | None, str | None]:
    if not isinstance(definition, Mapping):
        return None, None, None
    raw_candidates = definition.get("candidates")
    values = (
        tuple((_text(value, "label"), _candidate_model(value)) for value in raw_candidates)
        if isinstance(raw_candidates, Sequence) and not isinstance(raw_candidates, str | bytes)
        else ()
    )
    valid = len(values) == count and all(
        label is not None and model is not None for label, model in values
    )
    labels = tuple(label for label, _ in values if label is not None) if valid else None
    models = tuple(model for _, model in values if model is not None) if valid else None
    return labels, models, _text(definition.get("default"), "model")


def _policy(value: object) -> tuple[str, str] | None:
    if not isinstance(value, Mapping):
        return None
    match, select = value.get("match"), value.get("select")
    return (match, select) if isinstance(match, str) and isinstance(select, str) else None


def _classifier_contract(
    definition: object, calls: _RouterCalls, binding: str
) -> tuple[str, str | None, str | None, bool | None] | None:
    classifier = definition.get("classifier") if isinstance(definition, Mapping) else None
    source = classifier.get("source") if isinstance(classifier, Mapping) else None
    multi = classifier.get("multi") if isinstance(classifier, Mapping) else None
    expected, model = calls.classifier, None
    if source == "scoring":
        expected = block_join(binding)
        raw_model = classifier.get("model") if isinstance(classifier, Mapping) else None
        model = raw_model if isinstance(raw_model, str) else None
    elif source == "regex":
        expected = None
    valid = (
        source in {"llm", "regex", "scoring"}
        and (source != "llm" or expected is not None)
        and (source != "scoring" or model is not None)
        and (source == "scoring" or isinstance(multi, bool))
    )
    return (source, expected, model, multi) if valid and isinstance(source, str) else None


def _definition_quorum(
    definition: object, policy: tuple[str, str] | None
) -> tuple[bool, int | str | None]:
    value = definition.get("quorum") if isinstance(definition, Mapping) else None
    numeric = isinstance(value, int) and not isinstance(value, bool) and value > 0
    valid = (policy is not None and policy[1] == "one" and value is None) or (
        policy is not None and policy[1] == "all" and (numeric or value == "all")
    )
    return valid, value if numeric or value == "all" else None


def _text(value: object, key: str) -> str | None:
    found = value.get(key) if isinstance(value, Mapping) else None
    return found if isinstance(found, str) else None


def _candidate_model(value: object) -> str | None:
    model = value.get("model") if isinstance(value, Mapping) else None
    return _text(model, "model")
