"""Valid ``router-answer.v1`` envelopes for the inline sf.Router call tests (C13, C5).

FEATURE: the inline Router entry (C13, Unit 6). The shapes are the ones the private reader's own
tests decode (``test_router_answer_reader.py``): a C5 record that passes the lock-step validator,
inside the closed envelope. Labels are ``code`` (index 0) and ``math`` (index 1).
"""

from __future__ import annotations

import json
from typing import Any

REV = "sha256:" + "a" * 64
SCHEME = "router-definition-v1"
CODE, MATH, FALLBACK = "acme/code", "acme/math", "acme/fallback"
CLASSIFIER = "acme/clf"
BEST_ONE = {"type": "router-policy", "version": 1, "match": "best", "select": "one"}
EXACT_ONE = {"type": "router-policy", "version": 1, "match": "exact", "select": "one"}
EXACT_ALL = {"type": "router-policy", "version": 1, "match": "exact", "select": "all"}
_BILLED = {"engine_attempts": 1, "upstream_attempts": None, "possibly_billed": True}
_FREE = {"engine_attempts": 1, "upstream_attempts": 0, "possibly_billed": False}
REGEX_NONE = {"source": "regex", "labels": [], "unknown": [], "parse": "no_match"}
SELECTOR_SUBSET = {"source": "llm", "labels": ["math", "code"], "unknown": [], "parse": "ok"}


def scores(code: float, math: float) -> dict[str, Any]:
    rows = [{"label": "code", "score": code}, {"label": "math", "score": math}]
    return {
        "source": "scoring",
        "model": CLASSIFIER,
        "contract": "classification-scores-v1",
        "scores": rows,
    }


def call(binding: str = "router_1", *, billed: bool = True) -> dict[str, Any]:
    return {"binding": binding, "cost": None, **(_BILLED if billed else _FREE)}


def branch(
    role: str, model: str, index: int | None = None, label: str | None = None, **changes: Any
) -> dict[str, Any]:
    attempts = _BILLED if changes.pop("billed", True) else _FREE
    return {
        "role": role,
        "index": index,
        "label": label,
        "model": model,
        "status": "answered",
        "code": None,
        **attempts,
        **changes,
    }


def synthesis(
    kind: str,
    status: str,
    reason: str | None = None,
    code: str | None = None,
    *,
    billed: bool | None = None,
) -> dict[str, Any]:
    """A subset's synthesis; a ``vote`` makes no call, so it carries no attempts (``billed``
    None)."""

    doc: dict[str, Any] = {"kind": kind, "status": status, "reason": reason, "code": code}
    return doc if billed is None else {**doc, **(_BILLED if billed else _FREE)}


def decision(**changes: Any) -> dict[str, Any]:
    """An answered single-select record: the scoring classifier picks ``code``."""

    base = {
        "schema": "screamingface.router-decision.v1",
        "router": "router_1",
        "revision": REV,
        "revision_scheme": SCHEME,
        "policy": dict(BEST_ONE),
        "evidence": scores(0.9, 0.1),
        "outcome": "selected",
        "reason": "unique_max",
        "unknown_labels": [],
        "quorum": None,
        "selected": [{"index": 0, "label": "code", "model": CODE}],
        "classifier_call": call(),
        "branches": [branch("candidate", CODE, 0, "code")],
        "synthesis": None,
        "status": "answered",
        "failure": None,
    }
    return {**base, **changes}


def default_route() -> dict[str, Any]:
    """A tie: no candidate is selected, and the default Model answers."""

    return decision(
        evidence=scores(0.5, 0.5),
        outcome="default",
        reason="tie",
        selected=[],
        branches=[branch("default", FALLBACK)],
    )


def no_selection() -> dict[str, Any]:
    return decision(
        policy=dict(EXACT_ONE),
        evidence=REGEX_NONE,
        outcome="no_selection",
        reason="empty",
        selected=[],
        classifier_call=None,
        branches=[],
        status="abstained",
    )


def subset(synth: dict[str, Any], status: str) -> dict[str, Any]:
    """Both candidates selected by the `llm` selector source, then synthesized; nothing billed."""

    return decision(
        policy=dict(EXACT_ALL),
        evidence=SELECTOR_SUBSET,
        outcome="selected",
        reason="exact",
        selected=[
            {"index": 1, "label": "math", "model": MATH},
            {"index": 0, "label": "code", "model": CODE},
        ],
        classifier_call=call("selector_1", billed=False),
        branches=[
            branch("candidate", CODE, 0, "code", billed=False),
            branch("candidate", MATH, 1, "math", billed=False),
        ],
        quorum={"floor": 2, "selected": 2, "answered": 2},
        synthesis=synth,
        status=status,
    )


def failed(phase: str, code: str, **changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "classifier_call": None,
        "evidence": None,
        "outcome": "failed",
        "reason": None,
        "selected": [],
        "unknown_labels": [],
        "branches": [],
        "quorum": None,
        "synthesis": None,
        "status": "failed",
        "failure": {"phase": phase, "code": code},
    }
    if phase in ("input", "admit"):
        base.update(revision=None, revision_scheme=None, policy=None)
    return decision(**{**base, **changes})


def generate_failed() -> dict[str, Any]:
    """The selected Model failed after a billed attempt."""

    return decision(
        classifier_call=call(billed=False),
        branches=[branch("candidate", CODE, 0, "code", status="failed", code="aigateway_http_503")],
        status="failed",
        failure={"phase": "generate", "code": "aigateway_http_503"},
    )


def envelope(record: dict[str, Any], answer: str | None = None, **changes: Any) -> str:
    """The closed envelope around ``record``, as the Engine writes the run's result text."""

    doc = {
        "contract": "router-answer.v1",
        "status": record["status"],
        "answer": answer,
        "abstain_reason": changes.pop("abstain", None),
        "failure": changes.pop("fail", None),
        "decision": record,
        **changes,
    }
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":"))


def failure(phase: str, code: str, billed: bool) -> dict[str, Any]:
    return {"phase": phase, "code": code, "may_have_billed": billed}
