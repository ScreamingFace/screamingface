"""Strict reader for a Router's completed decision record (``screamingface.router-decision.v1``).

FEATURE: Router Recipe extension (contracts C5, C15). The Engine stores the completed record of one
Router on that Router's JOIN operation ``op_router_<n>``, the way it stores a Gate's decision on
``op_gate_<n>``. This module reads it with the standard library only, so the base SDK gains no
dependency.
STORY: as a reader of a stored result, I accept exactly the Router records the Engine accepts.

INVARIANT: lock-step with the Engine's reader (`router_decision.py`, `router_record_parts.py` and
`router_vocabulary.py`): both sides accept and refuse the same records. A repeated or unknown key,
a wrong type, a Boolean posing as a number, a non-finite number or an inconsistent combination
raises ``ExecutionError`` naming a field and a rule, never a value.
INVARIANT: a record is returned as it was read, so writing it back keeps its bytes.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from screamingface._evaluation.operation_accounting import _mapping
from screamingface._evaluation.router_definitions import (
    _POLICY_FIELDS,
    _REVISION_TEXT,
    _ROUTER_BINDING,
    _SCORING,
)
from screamingface._evaluation.router_fields import (
    _boolean,
    _Check,
    _integer,
    _items,
    _label,
    _matching,
    _model,
    _nullable,
    _number,
    _record,
    _refuse,
    _tagged,
    _token,
    _word,
    strict_json,
)
from screamingface.answer import ABSTAIN_REASONS

ROUTER_DECISION_SCHEMA = "screamingface.router-decision.v1"

_CALL_BINDING = re.compile(r"(?:router|selector|model|synthesis)_[1-9][0-9]*")
_CODE = re.compile(r"[a-z][a-z0-9_.]{0,63}")
_PHASES = ("input", "admit", "classify", "decide", "generate", "default", "synthesize")
_DECISION_PHASES = frozenset(_PHASES[:4])
_UNDEFINED_PHASES = frozenset(_PHASES[:2])
_SELECTED_REASONS = frozenset({"unique_max", "exact"})
_REASONS = (
    *("unique_max", "exact", "tie", "empty"),
    *("unknown_only", "unknown_selected", "multiple_selected"),
)
# INVARIANT (C5, C10): a synthesis runs only on a selected subset, so it never abstains with
# no_selection, the outcome of selecting none; every other answer.v1 abstain word stays.
_SYNTHESIS_REASONS = ABSTAIN_REASONS - {"no_selection"}
_MAX_TOKENS = 32


# --- the record's evidence and parts (Engine `router_vocabulary`, `router_record_parts`) ---------


def _scores(part: Mapping[str, Any]) -> str | None:
    labels = [row["label"] for row in part["scores"]]
    return "scores name each label once" if len(set(labels)) != len(labels) else None


def _selector(part: Mapping[str, Any]) -> str | None:
    """The C5 evidence form a selector reading must have (Engine `selector_rule`)."""
    source, labels, unknown, parse = part["source"], part["labels"], part["unknown"], part["parse"]
    allowed = ("ok", "no_match") if source == "regex" else ("ok", "unrecognized", "unparsed")
    repeated = len(set(labels)) != len(labels) or len(set(unknown)) != len(unknown)
    rules = (
        (parse not in allowed, "parse is one the source writes"),
        (repeated, "labels and unknown name each token once"),
        (parse != "unrecognized" and bool(unknown), "only an unrecognized reply keeps tokens"),
        ((parse == "ok") != bool(labels) and parse != "unrecognized", "ok names a label"),
        (parse == "unrecognized" and not unknown, "an unrecognized reply keeps its tokens"),
    )
    return next((rule for broken, rule in rules if broken), None)


def _billed(part: Mapping[str, Any]) -> str | None:
    upstream = part["upstream_attempts"]
    if upstream is not None and part["possibly_billed"] != (upstream > 0):
        return "a known upstream count decides possibly_billed"
    return None


def _branch(part: Mapping[str, Any]) -> str | None:
    default, index, label = part["role"] == "default", part["index"], part["label"]
    if default != (index is None) or (index is None) != (label is None):
        return "a candidate names its index and label, the default neither"
    if (part["code"] is None) != (part["status"] == "answered"):
        return "a branch has a code exactly when it failed"
    return _billed(part)


def _quorum(part: Mapping[str, Any]) -> str | None:
    if part["floor"] > part["selected"] or part["answered"] > part["selected"]:
        return "floor and answered are at most the selected count"
    return None


def _synthesis(part: Mapping[str, Any]) -> str | None:
    status, reason, code = part["status"], part["reason"], part["code"]
    if (reason is not None) != (status == "abstained") or (code is not None) != (
        status == "failed"
    ):
        return "reason is present exactly when abstained and code when failed"
    if reason is not None and reason not in _SYNTHESIS_REASONS:
        return "a synthesis reason is never no_selection, the outcome of selecting none"
    return _billed(part) if "possibly_billed" in part else None


_SELECTOR_FIELDS: dict[str, _Check] = {
    "source": _word("llm", "regex"),
    "labels": _items(_label, high=_MAX_TOKENS),
    "unknown": _items(_token, high=_MAX_TOKENS),
    "parse": _word("ok", "no_match", "unrecognized", "unparsed"),
}
_SCORE_ROWS = _items(_record({"label": _label, "score": _number(0, 1)}), low=1)
_SELECTOR_EVIDENCE = _record(_SELECTOR_FIELDS, _selector)
_EVIDENCE = _tagged(
    "source",
    {
        "scoring": _record({**_SCORING, "scores": _SCORE_ROWS}, _scores),
        "llm": _SELECTOR_EVIDENCE,
        "regex": _SELECTOR_EVIDENCE,
    },
)
_CODE_CHECK = _matching(_CODE, "a code is 1-64 of a-z, 0-9, _ and . from a letter")
_ATTEMPTS: dict[str, _Check] = {
    "engine_attempts": _integer(1),
    "upstream_attempts": _nullable(_integer(0)),
    "possibly_billed": _boolean,
}
_VOTE: dict[str, _Check] = {
    "kind": _word("vote"),
    "status": _word("answered", "abstained", "failed"),
    "reason": _nullable(_word(*sorted(ABSTAIN_REASONS))),
    "code": _nullable(_CODE_CHECK),
}
_CALL: dict[str, _Check] = {
    "binding": _matching(_CALL_BINDING, "a call binding is <role>_N"),
    "cost": _nullable(_number(0)),
}
_BRANCH: dict[str, _Check] = {
    "role": _word("candidate", "default"),
    "index": _nullable(_integer(0)),
    "label": _nullable(_label),
    "model": _model,
    "status": _word("answered", "failed"),
    "code": _nullable(_CODE_CHECK),
}
_SYNTHESES = {
    "model": _record({**_VOTE, "kind": _word("model"), **_ATTEMPTS}, _synthesis),
    "vote": _record(_VOTE, _synthesis),
}
_FIELDS: dict[str, _Check] = {
    "schema": _word(ROUTER_DECISION_SCHEMA),
    "router": _ROUTER_BINDING,
    "revision": _nullable(_REVISION_TEXT),
    "revision_scheme": _nullable(_word("router-definition-v1")),
    "policy": _nullable(_record(_POLICY_FIELDS)),
    "evidence": _nullable(_EVIDENCE),
    "outcome": _word("selected", "default", "no_selection", "failed"),
    "reason": _nullable(_word(*_REASONS)),
    "selected": _items(_record({"index": _integer(0), "label": _label, "model": _model})),
    "unknown_labels": _items(_token),
    "classifier_call": _nullable(_record({**_CALL, **_ATTEMPTS}, _billed)),
    "branches": _items(_record({**_BRANCH, **_ATTEMPTS}, _branch)),
    "quorum": _nullable(
        _record({"floor": _integer(1), "selected": _integer(1), "answered": _integer(0)}, _quorum)
    ),
    "synthesis": _nullable(_tagged("kind", _SYNTHESES)),
    "status": _word("answered", "abstained", "failed"),
    "failure": _nullable(_record({"phase": _word(*_PHASES), "code": _CODE_CHECK})),
}


# --- the record's consistency (Engine `RouterDecision`) -------------------------------------------


def _check_record(record: Mapping[str, Any]) -> None:
    failure = record["failure"]
    if (failure is None) == (record["status"] == "failed"):
        raise ValueError("failure is present exactly when the status failed")
    phase = None if failure is None else failure["phase"]
    if record["outcome"] == "failed":
        _check_failed(record, phase)
    else:
        _check_decision(record)
    _check_status(record, phase)
    _check_classifier_call(record)
    _check_selected_labels(record)
    _check_branches(record)


def _check_failed(record: Mapping[str, Any], phase: str | None) -> None:
    if phase is None:
        raise ValueError("a failed outcome names its phase")
    if phase not in _DECISION_PHASES:
        raise ValueError("a failed outcome fails before any branch")
    if any(record[key] for key in ("evidence", "reason", "selected", "unknown_labels")):
        raise ValueError("a failure keeps no evidence, reason or labels")
    nulls = [record[key] is None for key in ("revision", "revision_scheme", "policy")]
    if not (all(nulls) if phase in _UNDEFINED_PHASES else not any(nulls)):
        raise ValueError("definition fields are null exactly at input and admit")


def _check_decision(record: Mapping[str, Any]) -> None:
    policy, evidence = record["policy"], record["evidence"]
    if None in (policy, evidence, record["revision"], record["revision_scheme"]):
        raise ValueError("a decision carries its definition and evidence")
    scoring = evidence["source"] == "scoring"
    if (policy["match"] == "best") != scoring:
        raise ValueError("best reads scores and exact a selector")
    # INVARIANT (C6): the reason is the one C6 gives this evidence, never a choice.
    expected = (
        _best_reason(evidence["scores"], record["unknown_labels"])
        if scoring
        else _exact_reason(policy["select"], evidence["parse"], len(evidence["labels"]))
    )
    chosen = record["outcome"] == "selected"
    if record["reason"] != expected or (expected in _SELECTED_REASONS) != chosen:
        raise ValueError("reason is the one C6 gives the evidence, and fits the outcome")
    _check_selection(record, policy, evidence)


def _best_reason(scores: list[Mapping[str, Any]], unknown: list[str]) -> str:
    top = max(row["score"] for row in scores)
    leaders = [row["label"] for row in scores if row["score"] == top]
    if len(leaders) > 1:
        return "tie"
    return "unknown_selected" if leaders[0] in unknown else "unique_max"


def _exact_reason(select: str, parse: str, recognized: int) -> str:
    if parse in ("no_match", "unparsed"):
        return "empty"
    if recognized:
        return "multiple_selected" if select == "one" and recognized > 1 else "exact"
    return "unknown_selected" if select == "one" else "unknown_only"


def _check_selection(
    record: Mapping[str, Any], policy: Mapping[str, Any], evidence: Mapping[str, Any]
) -> None:
    selected = [entry["index"] for entry in record["selected"]]
    chosen, unknown = record["outcome"] == "selected", record["unknown_labels"]
    if bool(selected) != chosen or len(set(selected)) != len(selected):
        raise ValueError("selected names distinct candidates exactly when one was selected")
    if policy["select"] == "one" and chosen and len(selected) != 1:
        raise ValueError("select one selects one")
    if evidence["source"] != "scoring":
        if chosen and len(selected) != len(evidence["labels"]):
            raise ValueError("a selector selects every recognized label")
        if unknown != evidence["unknown"]:
            raise ValueError("unknown_labels are the selector's unknown tokens")
        return
    returned = iter(row["label"] for row in evidence["scores"])
    if not all(label in returned for label in unknown):
        raise ValueError("unknown_labels are returned labels in returned order")


def _subset(record: Mapping[str, Any]) -> bool:
    return record["policy"] is not None and record["policy"]["select"] == "all"


def _check_status(record: Mapping[str, Any], phase: str | None) -> None:
    outcome, status, subset = record["outcome"], record["status"], _subset(record)
    expected = {
        "generate": outcome == "selected" and not subset,
        "default": outcome == "default",
        "synthesize": outcome == "selected" and subset,
    }
    rules = (
        (outcome == "failed" and status != "failed", "a failed outcome fails the record"),
        (
            status == "failed" and outcome != "failed" and not expected.get(phase or ""),
            "the failing phase is the step the decision was executing",
        ),
        (
            status == "answered" and outcome not in ("selected", "default"),
            "an answer comes from a selection or the default",
        ),
        (
            status == "abstained"
            and not (outcome == "no_selection" or (subset and outcome == "selected")),
            "an abstention is no_selection or an abstained synthesis",
        ),
        (outcome == "no_selection" and status != "abstained", "no_selection abstains"),
        (
            (record["quorum"] is not None or record["synthesis"] is not None)
            != (subset and outcome == "selected" and record["quorum"] is not None),
            "quorum and synthesis belong to a selected subset",
        ),
    )
    if broken := next((rule for failed, rule in rules if failed), None):
        raise ValueError(broken)


def _check_classifier_call(record: Mapping[str, Any]) -> None:
    """C5/C8: scores and an llm selector exist only because their call ran under its binding."""
    call, evidence, failure = record["classifier_call"], record["evidence"], record["failure"]
    if evidence is not None and evidence["source"] == "regex":
        if call is not None:
            raise ValueError("a regex classifier makes no call")
        return
    if record["outcome"] == "failed" and failure is not None:
        if failure["phase"] in _UNDEFINED_PHASES and (call is not None or record["branches"]):
            raise ValueError("nothing ran before ADMIT accepted")
    if call is None:
        if evidence is not None:
            raise ValueError("classifier_call is the evidence's call under its binding")
        return
    policy = record["policy"]
    scoring = (
        evidence["source"] == "scoring"
        if evidence is not None
        else policy is not None and policy["match"] == "best"
    )
    binding = call["binding"]
    if binding != record["router"] if scoring else not binding.startswith("selector_"):
        raise ValueError("classifier_call is the classifier's call under its binding")


def _check_selected_labels(record: Mapping[str, Any]) -> None:
    evidence = record["evidence"]
    if record["outcome"] != "selected" or evidence is None:
        return
    if evidence["source"] == "scoring":
        expected = [max(evidence["scores"], key=lambda row: row["score"])["label"]]
    else:
        expected = list(evidence["labels"])
    if [entry["label"] for entry in record["selected"]] != expected:
        raise ValueError("selected names the labels the evidence selected, in its order")


def _runs_as(branch: Mapping[str, Any], entry: Mapping[str, Any]) -> bool:
    return all(branch[key] == entry[key] for key in ("index", "label", "model"))


def _check_branches(record: Mapping[str, Any]) -> None:
    """C5: the branches are the calls the outcome ran, and the status theirs."""
    outcome, status, branches = record["outcome"], record["status"], record["branches"]
    role = {"selected": "candidate", "default": "default"}.get(outcome)
    if any(branch["role"] != role for branch in branches):
        raise ValueError("only a selection runs a candidate and only a default the default")
    if _subset(record) and outcome == "selected":
        _check_members(record)
        _check_synthesis(record)
        return
    branch = branches[0] if len(branches) == 1 else None
    if len(branches) > 1 or (
        branch is not None and outcome == "selected" and not _runs_as(branch, record["selected"][0])
    ):
        raise ValueError("one branch runs, and it is the selected candidate's")
    if status == "answered" and (branch is None or branch["status"] != "answered"):
        raise ValueError("an answer comes from its answered branch")
    failure = record["failure"]
    if status == "failed" and branch is not None:
        if branch["status"] != "failed" or failure is None or branch["code"] != failure["code"]:
            raise ValueError("a failed branch carries the record's failure code")


def _check_members(record: Mapping[str, Any]) -> None:
    entries = {entry["index"]: entry for entry in record["selected"]}
    branches = record["branches"]
    indices = [branch["index"] for branch in branches]
    if len(set(indices)) != len(indices) or not all(
        branch["index"] in entries and _runs_as(branch, entries[branch["index"]])
        for branch in branches
        if branch["index"] is not None
    ):
        raise ValueError("each branch is a distinct selected member")
    quorum = record["quorum"]
    answered = sum(branch["status"] == "answered" for branch in branches)
    if quorum is None or (quorum["selected"], quorum["answered"]) != (
        len(record["selected"]),
        answered,
    ):
        raise ValueError("quorum counts the selected members and their answers")


def _check_synthesis(record: Mapping[str, Any]) -> None:
    quorum, synthesis, failure = record["quorum"], record["synthesis"], record["failure"]
    # INVARIANT (C5): a subset has a synthesis once its quorum was met, unless its Model
    # synthesizer failed before any Engine attempt; that record fails with its own code.
    met = quorum is not None and quorum["answered"] >= quorum["floor"]
    if synthesis is None:
        if record["status"] != "failed" or (
            met and (failure is None or failure["code"] == "quorum_not_met")
        ):
            raise ValueError("a subset with no synthesis failed its quorum")
        return
    if not met:
        raise ValueError("synthesis runs only once the quorum was met")
    if synthesis["status"] != record["status"] or (
        failure is not None and failure["code"] != synthesis["code"]
    ):
        raise ValueError("the record's status and code are the synthesis's")


# --- readers --------------------------------------------------------------------------------------


def read_router_decision(text: str, label: str = "router decision") -> Mapping[str, object]:
    """Read the completed record from its raw JSON text, strictly (no repeated key, no NaN)."""

    return check_router_decision(strict_json(text, label), label)


def check_router_decision(value: object, label: str) -> Mapping[str, object]:
    """Check an already decoded record; a repeated key it lost is the raw reader's to refuse."""

    _record(_FIELDS)(value, label)
    record = _mapping(value, label)
    try:
        _check_record(record)
    except ValueError as exc:
        raise _refuse(label, str(exc)) from None
    return record


def check_router_operation(operation: Mapping[str, object], label: str) -> None:
    """A stored operation that carries a Router record is that Router's JOIN, never a provider call.

    INVARIANT (C15): the record names its own operation ``op_<router>``, and the JOIN carries no
    provider accounting or charges, no combine evidence and no Gate decision.
    """

    value = operation.get("router")
    if value is None:
        return
    record = check_router_decision(value, f"{label}.router")
    if operation.get("operation_id") != f"op_{record['router']}":
        raise _refuse(label, "a router record belongs to its own JOIN operation")
    if any(operation.get(key) is not None for key in ("accounting", "charges")):
        raise _refuse(label, "a router JOIN carries no provider accounting")
    if any(operation.get(key) is not None for key in ("combine", "decision")):
        raise _refuse(label, "a router JOIN is neither a combine step nor a Gate")


__all__: list[str] = []
