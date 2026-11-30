"""The Router definition ``D``, its revision and the stored snapshot rows (contracts C2, C3, C15).

FEATURE: Router Recipe extension. ``D`` is everything that enters a Router's revision: the ADMIT
intent ``world.router_spec`` carries it, a named profile normalizes into it, and a stored Candidate
result keeps each prepared Router's ``D`` as ``router_definitions`` (C15).

WHY a shared leaf and not `world/`: `benchmarks.contract` reads the stored snapshot rows and is a
shared leaf that may not import the world. `world.router_spec` re-exports these names unchanged.

INVARIANT: every record is a closed union. A value matches exactly one variant, every listed key
is present, ``null`` means "none" and an unlisted key is absent. Anything else is
``router_definition_invalid``, never an ignored extension.
INVARIANT: the revision is computed from the decoded values, never from the transport bytes, and
never from a re-dump of the typed model, which would add a default such as ``ignore_case``.
INVARIANT: a refusal names the field path and the rule, never a value of the definition.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Annotated, Any, Literal, cast

from pydantic import Discriminator, Field, Tag, ValidationError, model_validator

from screamingface_engine.combine.ports import CombineError
from screamingface_engine.router_vocabulary import (
    REVISION_SCHEME,
    Label,
    Revision,
    RouterBinding,
    RouterPolicy,
    StrictModel,
    strict_json,
)
from screamingface_engine.router_vocabulary import field_rule as masked_field_rule

# C16 bounds.
MAX_DEFINITION_BYTES = 64 * 1024
MAX_CANDIDATES = 32
MAX_DESCRIPTION_CHARS = 1024
MAX_INSTRUCTIONS_CHARS = 4096
MAX_RULE_PATTERN_CHARS = 256
MAX_ROUTERS = 256
"""Routers in one run, each binding once (C16): the most rows a stored snapshot holds."""

# WHY: a key under these fields is authored data, so a refusal path never repeats it.
_AUTHORED_MAPS = frozenset({"params", "args"})


def canonical(value: object) -> bytes:
    """The C3 canonical JSON bytes of ``value``."""

    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode()


def definition_revision(definition: object) -> str:
    """``"sha256:" + hex(sha256(canonical({"scheme": ..., "definition": D})))`` (C3)."""

    preimage = canonical({"scheme": REVISION_SCHEME, "definition": definition})
    return "sha256:" + hashlib.sha256(preimage).hexdigest()


# --- field rules ---------------------------------------------------------------------------------


Description = Annotated[str, Field(min_length=1, max_length=MAX_DESCRIPTION_CHARS)]
Instructions = Annotated[str, Field(min_length=1, max_length=MAX_INSTRUCTIONS_CHARS)]
RouteId = Annotated[str, Field(min_length=1)]


class ModelRef(StrictModel):
    """C2 ``Model``: the canonical Model ID, its prompt and exactly the call's parameters."""

    model: RouteId
    prompt: str | None
    params: dict[str, str]


class FixedScoring(StrictModel):
    source: Literal["scoring"]
    model: RouteId
    contract: Literal["classification-scores-v1"]
    input: Literal["text"]


class ChoiceScoring(StrictModel):
    source: Literal["scoring"]
    model: RouteId
    contract: Literal["classification-scores-v1"]
    input: Literal["choice"]
    instructions: Instructions


class LlmSelector(StrictModel):
    source: Literal["llm"]
    model: ModelRef
    labels: tuple[Label, ...] = Field(min_length=1, max_length=MAX_CANDIDATES)
    prompt: str | None
    multi: bool


class RegexRule(StrictModel):
    """One rule as ``RegexClassifier._spec()["rules"]`` writes it (the E4c Keywords rule)."""

    label: Label
    pattern: str = Field(min_length=1, max_length=MAX_RULE_PATTERN_CHARS)
    ignore_case: bool = False

    @model_validator(mode="after")
    def _runs(self) -> RegexRule:
        # WHY imported here: `extract` imports RE2 (google-re2), an Engine dependency that a
        # world-file reader such as the SDK runtime may lack; only a regex rule needs it.
        # INVARIANT: without RE2 this raises ModuleNotFoundError, which pydantic does not turn
        # into a refusal, so a regex selector is never admitted (fail closed, before any read).
        from screamingface_engine.combine.operators.extract import compile_regex

        try:
            compile_regex({"pattern": self.pattern, "ignore_case": self.ignore_case})
        except CombineError as exc:
            raise ValueError("a rule pattern is one RE2 can run") from exc
        return self


class RegexSelector(StrictModel):
    source: Literal["regex"]
    rules: tuple[RegexRule, ...] = Field(min_length=1, max_length=MAX_CANDIDATES)
    multi: bool


def _classifier_tag(value: object) -> str | None:
    if not isinstance(value, dict):
        return None
    source = value.get("source")
    if source == "scoring":
        return "choice" if "instructions" in value or value.get("input") == "choice" else "fixed"
    return source if source in ("llm", "regex") else None


Classifier = Annotated[
    Annotated[FixedScoring, Tag("fixed")]
    | Annotated[ChoiceScoring, Tag("choice")]
    | Annotated[LlmSelector, Tag("llm")]
    | Annotated[RegexSelector, Tag("regex")],
    Discriminator(_classifier_tag),
]


class PlainCandidate(StrictModel):
    label: Label
    model: ModelRef


class DescribedCandidate(StrictModel):
    label: Label
    model: ModelRef
    description: Description


def _candidate_tag(value: object) -> str | None:
    if not isinstance(value, dict):
        return None
    return "described" if "description" in value else "plain"


Candidate = Annotated[
    Annotated[PlainCandidate, Tag("plain")] | Annotated[DescribedCandidate, Tag("described")],
    Discriminator(_candidate_tag),
]


class UniqueArgmax(StrictModel):
    type: Literal["unique-argmax-v1"]


Policy = Annotated[RouterPolicy | UniqueArgmax, Field(discriminator="type")]


class ModelSynthesizer(StrictModel):
    kind: Literal["model"]
    model: ModelRef


class PinnedStep(StrictModel):
    """A combine-spec pinned step: the operator id and its arguments."""

    op: Annotated[str, Field(min_length=1)]
    args: dict[str, Any]


class VoteSynthesizer(StrictModel):
    kind: Literal["vote"]
    extract: PinnedStep | None
    normalize: PinnedStep | None


Synthesizer = Annotated[ModelSynthesizer | VoteSynthesizer, Field(discriminator="kind")]


class Definition(StrictModel):
    """C2 ``D``: everything that enters the revision."""

    classifier: Classifier
    policy: Policy
    candidates: tuple[Candidate, ...] = Field(min_length=1, max_length=MAX_CANDIDATES)
    default: ModelRef | None
    synthesizer: Synthesizer | None
    quorum: Literal["all"] | int | None

    @property
    def labels(self) -> tuple[str, ...]:
        return tuple(candidate.label for candidate in self.candidates)

    @model_validator(mode="after")
    def _check(self) -> Definition:
        labels = self.labels
        if len(set(labels)) != len(labels):
            raise ValueError("candidate labels are unique")
        self._check_candidates(labels)
        if isinstance(self.policy, UniqueArgmax):
            if not isinstance(self.classifier, FixedScoring | ChoiceScoring):
                raise ValueError("unique-argmax-v1 reads a scoring classifier")
            if (self.default, self.synthesizer, self.quorum) != (None, None, None):
                raise ValueError("unique-argmax-v1 has no default, synthesizer or quorum")
            return self
        self._check_policy(self.policy)
        return self

    def _check_candidates(self, labels: tuple[str, ...]) -> None:
        classifier = self.classifier
        if isinstance(classifier, FixedScoring):
            if not all(isinstance(candidate, PlainCandidate) for candidate in self.candidates):
                raise ValueError("fixed-label scoring candidates carry no description")
        elif isinstance(classifier, ChoiceScoring):
            if not all(isinstance(candidate, DescribedCandidate) for candidate in self.candidates):
                raise ValueError("choice scoring candidates each carry a description")
        else:
            declared = (
                classifier.labels
                if isinstance(classifier, LlmSelector)
                else tuple(rule.label for rule in classifier.rules)
            )
            if len(set(declared)) != len(declared) or set(declared) != set(labels):
                raise ValueError("selector labels are unique and equal the candidate labels")

    def _check_policy(self, policy: RouterPolicy) -> None:
        scoring = isinstance(self.classifier, FixedScoring | ChoiceScoring)
        if (policy.match == "best") != scoring:
            raise ValueError("match best reads a scoring classifier and exact a selector")
        if policy.match == "best" and policy.select == "all":
            raise ValueError("match best selects one")
        if policy.select == "one" and (self.synthesizer, self.quorum) != (None, None):
            raise ValueError("select one has no synthesizer or quorum")
        if policy.select == "all" and (self.synthesizer is None or self.quorum is None):
            raise ValueError("select all has a synthesizer and a quorum")
        if isinstance(self.quorum, int) and not 1 <= self.quorum <= len(self.candidates):
            raise ValueError("quorum is all or 1..the candidate count")


def field_rule(exc: ValidationError) -> str:
    """The first failing field path and its rule, with authored map keys masked."""
    return masked_field_rule(exc, _AUTHORED_MAPS)


# --- stored snapshots (C15) ----------------------------------------------------------------------


class _Row(StrictModel):
    """One ``router_definitions`` row: a prepared Router's binding, revision and ``D``."""

    binding: RouterBinding
    revision: Revision
    definition: Definition


def parse_definition_rows(text: str) -> list[dict[str, Any]]:
    """Read a stored ``router_definitions`` list from its JSON text (C15).

    INVARIANT: strict throughout. A repeated key or a non-finite number at any depth is refused,
    never collapsed to its last copy, so the ``D`` that is hashed is the one that was stored.

    Raises:
        ValueError: the list or a row is invalid; the message names a row, a field and a rule.
    """

    try:
        rows = strict_json(text)
    except ValueError:
        raise ValueError("router_definitions is not strict JSON") from None
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROUTERS:
        raise ValueError(f"router_definitions is a list of 1-{MAX_ROUTERS} rows")
    previous = ""
    for index, row in enumerate(cast(list[object], rows)):
        binding = _read_row(row, f"router_definitions[{index}]")
        # INVARIANT (C15): one ascending string order, so `router_10` comes before `router_2`;
        # a strictly greater binding also rules out a repeated one.
        if binding <= previous:
            raise ValueError("router_definitions are sorted by binding, each binding once")
        previous = binding
    return cast(list[dict[str, Any]], rows)


def read_definition_rows(value: object) -> list[dict[str, Any]]:
    """Read decoded ``router_definitions`` rows through their JSON text (C15).

    INVARIANT: the same rows and the same refusals as :func:`parse_definition_rows`.

    Raises:
        ValueError: the value is not JSON, or :func:`parse_definition_rows` refuses it.
    """

    try:
        text = json.dumps(value, allow_nan=False)
    except (TypeError, ValueError):
        raise ValueError("router_definitions is not a JSON list") from None
    return parse_definition_rows(text)


def check_record_revisions(
    rows: Sequence[Mapping[str, Any]], records: Iterable[tuple[str, str | None]]
) -> None:
    """Refuse a Router record whose revision is not its binding's stored row revision (C15).

    ``records`` are the ``(router, revision)`` pairs of the retained C5 records.
    INVARIANT (C15): a record with a revision and a row for its binding name one revision, so a
    stale or swapped stored ``D`` never reads back as the definition that ran.
    WHY no other pair is compared: an inline Router keeps its ``D`` in the url4 and has no row; a
    prepared Router that did not run has a row and no record; an input or admit failure has no
    revision. Which Routers are prepared is the url4's to say, so the rebuild checks the rest.

    Raises:
        ValueError: a record names another revision than its binding's row.
    """

    stored = {row["binding"]: row["revision"] for row in rows}
    for binding, revision in records:
        row = stored.get(binding)
        if revision is not None and row is not None and revision != row:
            raise ValueError("router_definitions: a router record names its binding's row revision")


def _read_row(row: object, label: str) -> str:
    definition = row.get("definition") if isinstance(row, dict) else None
    # WHY before the typed read: `params` and `args` are open maps, so only this bound limits them.
    if isinstance(definition, dict) and len(canonical(definition)) > MAX_DEFINITION_BYTES:
        raise ValueError(f"{label}.definition is larger than 64 KiB of canonical JSON")
    try:
        typed = _Row.model_validate_json(json.dumps(row))
    except ValidationError as exc:
        raise ValueError(f"{label} is invalid at {field_rule(exc)}") from None
    # WHY (C9, C15): the stored set holds `router-spec.v1` intents' `D`, and those carry a
    # router-policy; a named profile's `unique-argmax-v1` never runs as a prepared Router.
    if not isinstance(typed.definition.policy, RouterPolicy):
        raise ValueError(f"{label}.definition carries a router-policy")
    if definition_revision(definition) != typed.revision:
        raise ValueError(f"{label}.revision does not recompute from its definition")
    return typed.binding


__all__ = [
    "MAX_CANDIDATES",
    "MAX_DEFINITION_BYTES",
    "MAX_DESCRIPTION_CHARS",
    "MAX_INSTRUCTIONS_CHARS",
    "MAX_ROUTERS",
    "MAX_RULE_PATTERN_CHARS",
    "Candidate",
    "ChoiceScoring",
    "Classifier",
    "DescribedCandidate",
    "Definition",
    "Description",
    "FixedScoring",
    "Instructions",
    "LlmSelector",
    "ModelRef",
    "ModelSynthesizer",
    "PinnedStep",
    "PlainCandidate",
    "Policy",
    "RegexRule",
    "RegexSelector",
    "RouteId",
    "Synthesizer",
    "UniqueArgmax",
    "VoteSynthesizer",
    "canonical",
    "check_record_revisions",
    "definition_revision",
    "field_rule",
    "parse_definition_rows",
    "read_definition_rows",
]
