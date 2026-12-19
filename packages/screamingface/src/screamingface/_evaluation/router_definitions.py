"""Strict reader for stored Router definitions (``router_definitions``) and their revisions.

FEATURE: Router Recipe extension (contracts C2, C3, C15, C16). A stored Candidate result keeps each
prepared Router's ``D`` as a ``router_definitions`` row ``{binding, revision, definition}``. This
module reads the rows and recomputes each revision with the standard library only. The decision
record (``router_records``) reads its binding, revision and policy words from here too.
STORY: as a reader of a stored result, I accept exactly the Router definitions the Engine accepts.

INVARIANT: lock-step with the Engine (`router_definition.py`, `router_vocabulary.py`). A refusal
raises ``ExecutionError`` naming a field and a rule, never a value, a parameter name or a pattern.
INVARIANT: a row is returned as read and its revision recomputed from that ``D``, so writing it
back keeps the bytes the revision covers.
WHY `check_regex` and not RE2: the base SDK has no RE2, so the two checks differ on some patterns.
Only the Engine's RE2 refuses, for example, a program over its instruction limit, ``\\Z`` or a
comment group; only this check refuses, for example, ``\\Q...\\E`` or ``[[:class:]]``. The shared
table pins the known differences and does not claim to list them all.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from typing import Any, cast

from screamingface._evaluation.operation_accounting import _mapping
from screamingface._evaluation.router_fields import (
    _boolean,
    _bounded,
    _Check,
    _integer,
    _items,
    _label,
    _matching,
    _model,
    _nullable,
    _object,
    _record,
    _refuse,
    _string,
    _tagged,
    _text,
    _word,
    strict_json,
)
from screamingface._regex_rule import check_regex

REVISION_SCHEME = "router-definition-v1"
MAX_DEFINITION_BYTES = 64 * 1024
MAX_ROUTERS = 256

type _Rows = list[Mapping[str, Any]]

_ROUTER = re.compile(r"router_[1-9][0-9]*")
_REVISION = re.compile(r"sha256:[0-9a-f]{64}")
# C16 bounds.
_MAX_CANDIDATES = 32
_MAX_DESCRIPTION_CHARS = 1024
_MAX_INSTRUCTIONS_CHARS = 4096
_MAX_PATTERN_CHARS = 256


_ROUTER_BINDING = _matching(_ROUTER, "a router binding is router_N")
_REVISION_TEXT = _matching(_REVISION, "a revision is sha256:<64 hex>")
_POLICY_FIELDS: dict[str, _Check] = {
    "type": _word("router-policy"),
    "version": _integer(1, 1),
    "match": _word("best", "exact"),
    "select": _word("one", "all"),
}
_CONTRACT = _word("classification-scores-v1")
_SCORING: dict[str, _Check] = {"source": _word("scoring"), "model": _model, "contract": _CONTRACT}


# --- the definition D (C2, Engine `router_definition`) --------------------------------------------


def _params(value: object, label: str) -> None:
    # INVARIANT: a parameter name is authored text, so a refusal names only `params`.
    if not all(isinstance(item, str) for item in _mapping(value, label).values()):
        raise _refuse(label, "every parameter is text")


def _regex_rule(value: object, label: str) -> None:
    """One rule as ``RegexClassifier`` writes it; ``ignore_case`` may be absent, meaning false."""
    rule = _mapping(value, label)
    if not {"label", "pattern"} <= set(rule) <= {"label", "pattern", "ignore_case"}:
        raise _refuse(label, "a rule has a label, a pattern and an optional ignore_case")
    _label(rule["label"], f"{label}.label")
    _text(rule["pattern"], f"{label}.pattern", _MAX_PATTERN_CHARS)
    ignore_case = rule.get("ignore_case", False)
    _boolean(ignore_case, f"{label}.ignore_case")
    try:
        check_regex({"pattern": rule["pattern"], "ignore_case": ignore_case}, label)
    except (TypeError, ValueError):
        # INVARIANT: not chained and not quoted; the check's message may describe the pattern.
        raise _refuse(f"{label}.pattern", "a rule pattern is one RE2 can run") from None


_PROMPT = _nullable(_string)
_MODEL_REF = _record({"model": _model, "prompt": _PROMPT, "params": _params})
_FIXED = _record({**_SCORING, "input": _word("text")})
_INSTRUCTIONS = _bounded(_MAX_INSTRUCTIONS_CHARS)
_CHOICE = _record({**_SCORING, "input": _word("choice"), "instructions": _INSTRUCTIONS})
_LLM: dict[str, _Check] = {"source": _word("llm"), "model": _MODEL_REF, "prompt": _PROMPT}
_LABELS = _items(_label, low=1, high=_MAX_CANDIDATES)
_RULES = _items(_regex_rule, low=1, high=_MAX_CANDIDATES)
_SELECTORS = {
    "llm": _record({**_LLM, "labels": _LABELS, "multi": _boolean}),
    "regex": _record({"source": _word("regex"), "rules": _RULES, "multi": _boolean}),
}
_PLAIN: dict[str, _Check] = {"label": _label, "model": _MODEL_REF}
_CANDIDATES = {
    "plain": _record(_PLAIN),
    "described": _record({**_PLAIN, "description": _bounded(_MAX_DESCRIPTION_CHARS)}),
}
_ARGMAX = _record({"type": _word("unique-argmax-v1")})
_POLICY = _tagged("type", {"router-policy": _record(_POLICY_FIELDS), "unique-argmax-v1": _ARGMAX})
_STEP = _nullable(_record({"op": _model, "args": _object}))
_SYNTHESIZERS = {
    "model": _record({"kind": _word("model"), "model": _MODEL_REF}),
    "vote": _record({"kind": _word("vote"), "extract": _STEP, "normalize": _STEP}),
}


def _classifier(value: object, label: str) -> None:
    mapping = _mapping(value, label)
    if mapping.get("source") != "scoring":
        _tagged("source", _SELECTORS)(mapping, label)
    # WHY (Engine `_classifier_tag`): instructions or a choice input make it a choice classifier.
    elif "instructions" in mapping or mapping.get("input") == "choice":
        _CHOICE(mapping, label)
    else:
        _FIXED(mapping, label)


def _candidate(value: object, label: str) -> None:
    mapping = _mapping(value, label)
    # WHY (Engine `_candidate_tag`): a description key makes it a described candidate.
    _CANDIDATES["described" if "description" in mapping else "plain"](mapping, label)


def _quorum(value: object, label: str) -> None:
    if value is not None and value != "all":
        _integer(1)(value, label)


_DEFINITION = _record(
    {
        "classifier": _classifier,
        "policy": _POLICY,
        "candidates": _items(_candidate, low=1, high=_MAX_CANDIDATES),
        "default": _nullable(_MODEL_REF),
        "synthesizer": _nullable(_tagged("kind", _SYNTHESIZERS)),
        "quorum": _quorum,
    }
)


def _check_definition(definition: Mapping[str, Any]) -> None:
    """The Engine's ``Definition._check``: labels, candidate forms and the policy's needs."""
    candidates, classifier = definition["candidates"], definition["classifier"]
    labels = [candidate["label"] for candidate in candidates]
    if len(set(labels)) != len(labels):
        raise ValueError("candidate labels are unique")
    described = [("description" in candidate) for candidate in candidates]
    if classifier["source"] != "scoring":
        selector = classifier["source"] == "llm"
        declared = classifier["labels"] if selector else [r["label"] for r in classifier["rules"]]
        if len(set(declared)) != len(declared) or set(declared) != set(labels):
            raise ValueError("selector labels are unique and equal the candidate labels")
    elif classifier["input"] == "choice" and not all(described):
        raise ValueError("choice scoring candidates each carry a description")
    elif classifier["input"] == "text" and any(described):
        raise ValueError("fixed-label scoring candidates carry no description")
    rules = _policy_rules(definition, classifier["source"] == "scoring")
    if broken := next((rule for failed, rule in rules if failed), None):
        raise ValueError(broken)


def _policy_rules(definition: Mapping[str, Any], scoring: bool) -> tuple[tuple[bool, str], ...]:
    policy, quorum = definition["policy"], definition["quorum"]
    tail = (definition["synthesizer"], quorum)
    if policy["type"] == "unique-argmax-v1":
        unused = (definition["default"], *tail) != (None, None, None)
        return (
            (not scoring, "unique-argmax-v1 reads a scoring classifier"),
            (unused, "unique-argmax-v1 has no default, synthesizer or quorum"),
        )
    best, one = policy["match"] == "best", policy["select"] == "one"
    counted = isinstance(quorum, int) and not 1 <= quorum <= len(definition["candidates"])
    return (
        (best != scoring, "match best reads a scoring classifier and exact a selector"),
        (best and not one, "match best selects one"),
        (one and tail != (None, None), "select one has no synthesizer or quorum"),
        (not one and None in tail, "select all has a synthesizer and a quorum"),
        (counted, "quorum is all or 1..the candidate count"),
    )


def canonical(value: object) -> bytes:
    """The C3 canonical JSON bytes of ``value``, as the Engine writes them."""

    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode()


def definition_revision(definition: object) -> str:
    """``"sha256:" + hex(sha256(canonical({"scheme": ..., "definition": D})))`` (C3)."""

    preimage = canonical({"scheme": REVISION_SCHEME, "definition": definition})
    return "sha256:" + hashlib.sha256(preimage).hexdigest()


def definition_digest(definition: object) -> str:
    """``"sha256:" + hex(sha256(canonical(D)))``: a prepared reference's digest of ``D`` (C2).

    WHY a second digest: it covers the raw canonical bytes C14 stores, while the revision covers
    the domain-separated preimage, so neither is derived from the other and both are checked.
    """

    return "sha256:" + hashlib.sha256(canonical(definition)).hexdigest()


def check_definition(value: object, label: str) -> None:
    """Check one decoded ``D`` (C2, C16); a ``unique-argmax-v1`` profile ``D`` is one too."""

    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        size = len(canonical(value))
    except (TypeError, ValueError):
        # WHY: the Engine reads `D` from JSON text, which holds no lone surrogate and no NaN.
        raise _refuse(label, "UTF-8 JSON with finite numbers") from None
    if size > MAX_DEFINITION_BYTES:
        raise _refuse(label, "at most 64 KiB of canonical JSON")
    _DEFINITION(value, label)
    try:
        _check_definition(cast(Mapping[str, Any], value))
    except ValueError as exc:
        raise _refuse(label, str(exc)) from None


# --- the stored snapshot rows (C15) ---------------------------------------------------------------


def _row(row: Mapping[str, Any]) -> str | None:
    # WHY (C9, C15): the stored set holds `router-spec.v1` intents' `D`, and those carry a
    # router-policy; a named profile's `unique-argmax-v1` never runs as a prepared Router.
    if row["definition"]["policy"]["type"] != "router-policy":
        return "a stored definition carries a router-policy"
    if definition_revision(row["definition"]) != row["revision"]:
        return "the revision recomputes from its definition"
    return None


_ROW = _record(
    {"binding": _ROUTER_BINDING, "revision": _REVISION_TEXT, "definition": check_definition}, _row
)


def read_router_definitions(text: str, label: str = "router_definitions") -> _Rows:
    """Read the stored rows from their raw JSON text, strictly (no repeated key, no NaN)."""

    return check_router_definitions(strict_json(text, label), label)


def check_router_definitions(value: object, label: str) -> _Rows:
    """Check already decoded rows; a repeated key they lost is the raw reader's to refuse."""

    _items(_ROW, low=1, high=MAX_ROUTERS)(value, label)
    rows = cast(_Rows, value)
    bindings = [row["binding"] for row in rows]
    # INVARIANT (C15): one ascending string order, so `router_10` comes before `router_2`; a
    # strictly greater binding also rules out a repeated one.
    if any(later <= earlier for earlier, later in zip(bindings, bindings[1:], strict=False)):
        raise _refuse(label, "rows are sorted by binding, each binding once")
    return rows


def check_record_revisions(
    rows: _Rows, records: Iterable[Mapping[str, Any]], label: str = "router_definitions"
) -> None:
    """Refuse a read Router record whose revision is not its binding's stored row revision (C15).

    INVARIANT: lock-step with the Engine's ``check_record_revisions``. A record with a revision and
    a row for its binding name one revision, so a stale or swapped ``D`` never reads back.
    WHY no other pair is compared: an inline Router keeps its ``D`` in the url4 and has no row; a
    prepared Router that did not run has a row and no record; an input or admit failure has no
    revision. Which Routers are prepared is the url4's to say, so the rebuild checks the rest.
    """

    stored = {row["binding"]: row["revision"] for row in rows}
    for record in records:
        row, revision = stored.get(record["router"]), record["revision"]
        if revision is not None and row is not None and revision != row:
            raise _refuse(label, "a router record names its binding's row revision")


__all__: list[str] = []
