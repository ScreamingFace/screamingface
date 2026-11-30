"""The strict Router IR ``screamingface.router-spec.v1`` and its revision (contracts C2, C3, C16).

FEATURE: Router Recipe extension, Unit 5.2. The intent of a Router's ADMIT step is this envelope;
the Engine owns its validation and the SDK is only its author. A named profile's dynamic form
normalizes into the same definition ``D`` and hashes it with the same revision.

INVARIANT: every record is a closed union. A value matches exactly one variant, every listed key
is present, ``null`` means "none" and an unlisted key is absent. Anything else is
``router_definition_invalid``, never an ignored extension.
INVARIANT: the revision is computed from the decoded values, never from the transport bytes.
INVARIANT: a refusal names the field path and the rule, never a value of the definition.
WHY ``D`` lives in ``router_definition``: a stored result reads it too, from a shared leaf that
may not import the world. This module re-exports those names unchanged.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    Field,
    ValidationError,
    model_validator,
)

from screamingface_engine.combine.ports import utf8_exceeds
from screamingface_engine.router_definition import (
    MAX_CANDIDATES,
    MAX_DEFINITION_BYTES,
    MAX_DESCRIPTION_CHARS,
    MAX_INSTRUCTIONS_CHARS,
    ChoiceScoring,
    Definition,
    DescribedCandidate,
    FixedScoring,
    LlmSelector,
    ModelRef,
    ModelSynthesizer,
    PlainCandidate,
    RegexSelector,
    UniqueArgmax,
    VoteSynthesizer,
    canonical,
    definition_revision,
    field_rule,
)
from screamingface_engine.router_vocabulary import (
    MAX_LABEL_BYTES,
    REVISION_SCHEME,
    SCORES_CONTRACT,
    Revision,
    RouterBinding,
    RouterPolicy,
    StrictModel,
    strict_json,
)

ROUTER_SPEC_SCHEMA = "screamingface.router-spec.v1"
DEFINITION_INVALID = "router_definition_invalid"
ROUTER_UNSUPPORTED = "router_unsupported"

# C16 bounds.
MAX_SPEC_BYTES = 64 * 1024

_SELECTOR = re.compile(r"selector_[1-9][0-9]*")
_MODEL = re.compile(r"model_[1-9][0-9]*")
_SYNTHESIS = re.compile(r"synthesis_[1-9][0-9]*")


class RouterSpecError(ValueError):
    """A definition that is not exactly one variant of every record; permanent (C11)."""

    code = DEFINITION_INVALID
    permanent = True


# --- field rules ---------------------------------------------------------------------------------


def _binding(pattern: re.Pattern[str], name: str) -> Callable[[str], str]:
    def check(value: str) -> str:
        if pattern.fullmatch(value) is None:
            raise ValueError(f"a {name} binding is {name}_N")
        return value

    return check


SelectorBinding = Annotated[str, AfterValidator(_binding(_SELECTOR, "selector"))]
ModelBinding = Annotated[str, AfterValidator(_binding(_MODEL, "model"))]
SynthesisBinding = Annotated[str, AfterValidator(_binding(_SYNTHESIS, "synthesis"))]


class Calls(StrictModel):
    """The compiler binding each role's model call carries; not part of the revision."""

    classifier: SelectorBinding | None
    candidates: tuple[ModelBinding, ...]
    default: ModelBinding | None
    synthesizer: SynthesisBinding | None

    def bindings(self) -> tuple[str, ...]:
        roles = (self.classifier, *self.candidates, self.default, self.synthesizer)
        return tuple(binding for binding in roles if binding is not None)


class RouterSpec(StrictModel):
    """The validated ``router-spec.v1`` envelope."""

    schema_id: Literal["screamingface.router-spec.v1"] = Field(alias="schema")
    router: RouterBinding
    revision: Revision
    revision_scheme: Literal["router-definition-v1"]
    calls: Calls
    definition: Definition

    @model_validator(mode="after")
    def _check(self) -> RouterSpec:
        definition = self.definition
        if not isinstance(definition.policy, RouterPolicy):
            raise ValueError("a router spec carries a router-policy")
        calls = self.calls
        if (calls.classifier is None) == isinstance(definition.classifier, LlmSelector):
            raise ValueError("calls.classifier names the llm selector call, else null")
        if len(calls.candidates) != len(definition.candidates):
            raise ValueError("calls.candidates names one binding per candidate")
        if (calls.default is None) != (definition.default is None):
            raise ValueError("calls.default names the default call, else null")
        if (calls.synthesizer is None) != (definition.synthesizer is None):
            raise ValueError("calls.synthesizer names the synthesizer call, else null")
        bindings = calls.bindings()
        if len(set(bindings)) != len(bindings):
            raise ValueError("calls bindings are unique")
        return self


def parse_router_spec(text: str) -> RouterSpec:
    """Validate one ``router-spec.v1`` envelope (C2) and recompute its revision (C3).

    INVARIANT: the decoded definition is read once, here, for its revision, and never kept: the
    typed spec is the one form every later reader uses (ADMIT records it for the later steps).

    Raises:
        RouterSpecError: ``router_definition_invalid``; the message names a field and a rule.
    """

    if utf8_exceeds(text, MAX_SPEC_BYTES):
        raise RouterSpecError("router spec is larger than 64 KiB")
    try:
        raw = strict_json(text)
    except ValueError as exc:
        raise RouterSpecError("router spec is not strict JSON") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("definition"), dict):
        raise RouterSpecError("router spec is a JSON object with a definition object")
    try:
        spec = RouterSpec.model_validate_json(text)
    except ValidationError as exc:
        raise RouterSpecError(f"router spec is invalid at {field_rule(exc)}") from None
    if definition_revision(raw["definition"]) != spec.revision:
        raise RouterSpecError("router spec revision does not recompute from its definition")
    return spec


__all__ = [
    "DEFINITION_INVALID",
    "MAX_CANDIDATES",
    "MAX_DEFINITION_BYTES",
    "MAX_DESCRIPTION_CHARS",
    "MAX_INSTRUCTIONS_CHARS",
    "MAX_LABEL_BYTES",
    "MAX_SPEC_BYTES",
    "REVISION_SCHEME",
    "ROUTER_SPEC_SCHEMA",
    "ROUTER_UNSUPPORTED",
    "SCORES_CONTRACT",
    "Calls",
    "ChoiceScoring",
    "DescribedCandidate",
    "Definition",
    "FixedScoring",
    "LlmSelector",
    "ModelRef",
    "ModelSynthesizer",
    "PlainCandidate",
    "RegexSelector",
    "RouterPolicy",
    "RouterSpec",
    "RouterSpecError",
    "UniqueArgmax",
    "VoteSynthesizer",
    "canonical",
    "definition_revision",
    "field_rule",
    "parse_router_spec",
    "strict_json",
]
